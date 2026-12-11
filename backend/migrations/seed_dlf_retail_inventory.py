"""Safely plan or seed the approved DLF retail inventory.

Dry-run is the default. Existing product stock is never overwritten. Applying
requires an explicit production database, branch confirmation, opening-total
confirmation, and a positive configured selling price for every new product.

Examples:
  python backend/migrations/seed_dlf_retail_inventory.py --database Saloon_prod
  python backend/migrations/seed_dlf_retail_inventory.py --database Saloon_prod \
      --prices-json dlf-retail-prices.json --apply \
      --confirm-branch DLF --confirm-opening-total 35
"""

import argparse
from datetime import datetime
import json
import os
import re
import sys
import uuid

from bson import ObjectId
from pymongo import MongoClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from utils.env_config import get_mongodb_uri, load_env  # noqa: E402


DLF_RETAIL_PRODUCTS = (
    {'name': 'Enrich Shampoo', 'size': '250 ml', 'opening_stock': 3,
     'aliases': ('Wella Professionals Invigo Nutri-Enrich Shampoo',)},
    {'name': 'Enrich Mask', 'size': '150 ml', 'opening_stock': 2,
     'aliases': ('Wella Professionals Invigo Nutri-Enrich Mask',)},
    {'name': 'Colour Brilliance Shampoo', 'size': '250 ml', 'opening_stock': 2},
    {'name': 'Colour Brilliance Mask', 'size': '150 ml', 'opening_stock': 2},
    {'name': 'Aroma Magic Almond Moisturizer', 'size': '200 ml', 'opening_stock': 3},
    {'name': 'Aroma Magic Neem Tea Tree Face Wash', 'size': '100 ml', 'opening_stock': 2,
     'aliases': ('Aroma Magic Neem & Tea Tree Face Wash',)},
    {'name': 'Aroma Magic Grapefruit Face Wash', 'size': '100 ml', 'opening_stock': 3},
    {'name': 'Aroma Magic Lavender Face Wash', 'size': '100 ml', 'opening_stock': 3},
    {'name': 'Aroma Magic Aloe Vera Sunscreen Gel', 'size': '100 ml', 'opening_stock': 6},
    {'name': 'Aroma Magic Aromatic Skin Toner', 'size': '100 ml', 'opening_stock': 4},
    {'name': 'Aroma Magic Vitamin C Skin Brightening Gel', 'size': '100 g', 'opening_stock': 2},
    {'name': 'Aroma Magic Sunblock Lotion', 'size': '50 ml', 'opening_stock': 3},
)

EXPECTED_PRODUCT_COUNT = 12
EXPECTED_OPENING_TOTAL = 35


def normalize(value):
    return re.sub(r'\s+', ' ', str(value or '').strip()).lower()


def inventory_key(branch_id, name, size):
    return '|'.join((str(branch_id), normalize(name), normalize(size)))


def manifest_key(item):
    return f"{item['name']}|{item['size']}"


def validate_manifest():
    if len(DLF_RETAIL_PRODUCTS) != EXPECTED_PRODUCT_COUNT:
        raise RuntimeError('DLF product manifest count is not 12')
    total = sum(item['opening_stock'] for item in DLF_RETAIL_PRODUCTS)
    if total != EXPECTED_OPENING_TOTAL:
        raise RuntimeError('DLF opening stock manifest total is not 35')
    keys = [manifest_key(item).lower() for item in DLF_RETAIL_PRODUCTS]
    if len(keys) != len(set(keys)):
        raise RuntimeError('DLF product manifest contains duplicate variants')


def load_price_overrides(path):
    if not path:
        return {}
    with open(path, encoding='utf-8') as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError('Price override file must contain a JSON object')
    return data


def find_product(products, branch_id, item):
    accepted_names = {normalize(item['name'])}
    accepted_names.update(normalize(alias) for alias in item.get('aliases', ()))
    candidates = [
        product for product in products
        if product.get('branch') == branch_id
        and normalize(product.get('name')) in accepted_names
    ]
    if len(candidates) > 1:
        return None, 'multiple branch products match this requested variant'
    return (candidates[0], None) if candidates else (None, None)


def resolve_configuration(db, products, item, overrides):
    override = overrides.get(manifest_key(item), {})
    if override and not isinstance(override, dict):
        return None, 'price override must be an object'

    accepted_names = {normalize(item['name'])}
    accepted_names.update(normalize(alias) for alias in item.get('aliases', ()))
    references = [
        product for product in products
        if normalize(product.get('name')) in accepted_names
        and float(product.get('price') or 0) > 0
    ]
    reference = references[0] if references else None

    price = override.get('price') if override else None
    if price is None and reference:
        price = reference.get('price')
    try:
        price = float(price)
    except (TypeError, ValueError):
        price = 0
    if price <= 0:
        return None, 'positive selling price is required; none was invented'

    category = None
    category_name = str(override.get('category_name') or '').strip() if override else ''
    if category_name:
        matches = list(db.product_categories.find(
            {'name': {'$regex': f'^{re.escape(category_name)}$', '$options': 'i'}},
            {'_id': 1, 'name': 1},
        ))
        if len(matches) != 1:
            return None, f'category_name must resolve exactly once: {category_name}'
        category = matches[0]
    elif reference and reference.get('category'):
        category = db.product_categories.find_one(
            {'_id': reference['category']}, {'_id': 1, 'name': 1}
        )
    if not category:
        return None, 'existing category or category_name override is required'

    return {
        'price': price,
        'cost': float(override.get('cost') or (reference or {}).get('cost') or 0),
        'category_id': category['_id'],
        'category_name': category.get('name'),
        'stock_unit': str(override.get('stock_unit') or (reference or {}).get('stock_unit') or 'units')[:20],
    }, None


def build_plan(db, branch, overrides=None):
    overrides = overrides or {}
    products = list(db.products.find({}, {
        '_id': 1, 'name': 1, 'size': 1, 'branch': 1, 'price': 1, 'cost': 1,
        'category': 1, 'stock_quantity': 1, 'stock_unit': 1, 'inventory_key': 1,
    }))
    plan = []
    for item in DLF_RETAIL_PRODUCTS:
        existing, error = find_product(products, branch['_id'], item)
        if error:
            plan.append({'item': item, 'action': 'blocked', 'error': error})
            continue
        if existing:
            plan.append({
                'item': item,
                'action': 'preserve_existing',
                'product_id': existing['_id'],
                'existing_stock': float(existing.get('stock_quantity') or 0),
                'updates': {
                    'size': existing.get('size') or item['size'],
                    'inventory_key': inventory_key(branch['_id'], existing['name'], existing.get('size') or item['size']),
                },
            })
            continue

        configuration, config_error = resolve_configuration(db, products, item, overrides)
        if config_error:
            plan.append({'item': item, 'action': 'blocked', 'error': config_error})
            continue
        plan.append({'item': item, 'action': 'create', 'configuration': configuration})
    return plan


def apply_plan(db, branch, plan):
    if any(row['action'] == 'blocked' for row in plan):
        raise RuntimeError('Blocked products must be resolved before applying')

    now = datetime.utcnow()
    with db.client.start_session() as session:
        with session.start_transaction():
            for row in plan:
                item = row['item']
                if row['action'] == 'preserve_existing':
                    db.products.update_one(
                        {'_id': row['product_id'], 'branch': branch['_id']},
                        {'$set': {**row['updates'], 'updated_at': now}},
                        session=session,
                    )
                    continue

                configuration = row['configuration']
                product_id = ObjectId()
                opening_stock = float(item['opening_stock'])
                key = inventory_key(branch['_id'], item['name'], item['size'])
                db.products.insert_one({
                    '_id': product_id,
                    'name': item['name'],
                    'size': item['size'],
                    'inventory_key': key,
                    'category': configuration['category_id'],
                    'price': configuration['price'],
                    'cost': configuration['cost'],
                    'stock_quantity': opening_stock,
                    'min_stock_level': 0.0,
                    'stock_unit': configuration['stock_unit'],
                    'branch': branch['_id'],
                    'status': 'active',
                    'created_at': now,
                    'updated_at': now,
                }, session=session)
                db.product_consumption_logs.insert_one({
                    '_id': ObjectId(),
                    'product': product_id,
                    'branch': branch['_id'],
                    'quantity': opening_stock,
                    'unit': configuration['stock_unit'],
                    'consumption_date': datetime(now.year, now.month, now.day),
                    'service_name': 'Opening stock',
                    'period_label': 'DLF retail inventory seed',
                    'reason': 'Approved DLF opening stock',
                    'consumption_type': 'opening',
                    'quantity_change': opening_stock,
                    'stock_before': 0.0,
                    'stock_after': opening_stock,
                    'movement_key': f'dlf-opening:{key}',
                    'reference_type': 'inventory_seed',
                    'created_by_name': 'DLF inventory migration',
                    'created_at': now,
                    'updated_at': now,
                }, session=session)


def parse_args():
    parser = argparse.ArgumentParser(description='Plan or seed DLF retail inventory')
    parser.add_argument('--database', required=True)
    parser.add_argument('--branch-name', default='DLF')
    parser.add_argument('--prices-json')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--confirm-branch')
    parser.add_argument('--confirm-opening-total', type=int)
    return parser.parse_args()


def main():
    validate_manifest()
    args = parse_args()
    load_env()
    client = MongoClient(get_mongodb_uri(), serverSelectionTimeoutMS=10000)
    db = client[args.database]
    branches = list(db.branches.find(
        {'name': {'$regex': f'^{re.escape(args.branch_name)}$', '$options': 'i'}},
        {'_id': 1, 'name': 1, 'location': 1},
    ))
    if len(branches) != 1:
        raise RuntimeError('Branch name must resolve to exactly one existing branch')

    branch = branches[0]
    plan = build_plan(db, branch, load_price_overrides(args.prices_json))
    summary = {
        'mode': 'apply' if args.apply else 'dry-run',
        'database': args.database,
        'branch': branch.get('name'),
        'manifest_products': EXPECTED_PRODUCT_COUNT,
        'manifest_opening_total': EXPECTED_OPENING_TOTAL,
        'create': sum(row['action'] == 'create' for row in plan),
        'preserve_existing': sum(row['action'] == 'preserve_existing' for row in plan),
        'blocked': sum(row['action'] == 'blocked' for row in plan),
        'items': [{
            'name': row['item']['name'],
            'size': row['item']['size'],
            'requested_opening_stock': row['item']['opening_stock'],
            'action': row['action'],
            'existing_stock': row.get('existing_stock'),
            'blocker': row.get('error'),
        } for row in plan],
    }
    print(json.dumps(summary, indent=2, default=str))

    if not args.apply:
        return
    if args.database != 'Saloon_prod':
        raise RuntimeError('Apply is restricted to the explicitly named Saloon_prod database')
    if args.confirm_branch != branch.get('name'):
        raise RuntimeError('Apply requires --confirm-branch matching the resolved branch name')
    if args.confirm_opening_total != EXPECTED_OPENING_TOTAL:
        raise RuntimeError('Apply requires --confirm-opening-total 35')
    apply_plan(db, branch, plan)
    print(json.dumps({'status': 'applied', 'operation_id': uuid.uuid4().hex}, indent=2))


if __name__ == '__main__':
    main()
