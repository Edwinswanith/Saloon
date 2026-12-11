"""Atomic, branch-scoped inventory movements for bill checkout and cancellation."""

from datetime import datetime
import uuid

from bson import ObjectId
from mongoengine.connection import get_db
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError


class InventoryStockError(RuntimeError):
    """Base inventory error safe for route-level handling."""


class InventoryBranchError(InventoryStockError):
    pass


class InventoryConflictError(InventoryStockError):
    pass


class InsufficientStockError(InventoryStockError):
    def __init__(self, product_name, available, required):
        self.product_name = product_name
        self.available = float(available or 0)
        self.required = float(required or 0)
        super().__init__(
            f'Insufficient stock for {product_name}. '
            f'Available: {self.available:g}, Required: {self.required:g}'
        )


def _raw_reference_id(document, field_name):
    raw = getattr(document, '_data', {}).get(field_name)
    if raw is None:
        raw = getattr(document, field_name, None)
    if hasattr(raw, 'id'):
        raw = raw.id
    return ObjectId(str(raw)) if raw else None


def product_requirements_for_bill(bill):
    """Aggregate duplicate product lines into one required quantity per product."""
    requirements = {}
    for item in bill.items or []:
        if item.item_type != 'product':
            continue
        product_id = _raw_reference_id(item, 'product')
        if not product_id:
            continue
        quantity = int(item.quantity or 1)
        if quantity <= 0:
            raise InventoryStockError('Product quantity must be greater than zero')
        key = str(product_id)
        requirements[key] = requirements.get(key, 0) + quantity
    return requirements


def _actor_name(current_user):
    if not isinstance(current_user, dict):
        return None
    return (
        current_user.get('name')
        or current_user.get('email')
        or current_user.get('mobile')
    )


def _movement_document(
    *, product_id, branch_id, bill_id, quantity, quantity_change,
    stock_before, stock_after, movement_type, movement_key, actor_name, now,
    stock_unit, bill_number,
):
    return {
        '_id': ObjectId(),
        'product': ObjectId(str(product_id)),
        'branch': ObjectId(str(branch_id)),
        'quantity': float(quantity),
        'unit': stock_unit or 'units',
        'consumption_date': datetime(now.year, now.month, now.day),
        'service_name': 'Product sale' if movement_type == 'sale' else 'Stock restoration',
        'period_label': 'Bill checkout' if movement_type == 'sale' else 'Bill cancellation',
        'reason': f'Bill #{bill_number}' if bill_number else f'Bill inventory {movement_type}',
        'consumption_type': movement_type,
        'bill': ObjectId(str(bill_id)),
        'quantity_change': float(quantity_change),
        'stock_before': float(stock_before),
        'stock_after': float(stock_after),
        'movement_key': movement_key,
        'reference_type': 'bill',
        'created_by_name': actor_name,
        'created_at': now,
        'updated_at': now,
    }


def _is_test_database(db):
    return db.client.__class__.__module__.split('.')[0] == 'mongomock'


def _run_transaction(db, operation):
    """Run with a real transaction; allow sessionless execution only in mongomock."""
    if _is_test_database(db):
        return operation(None)

    try:
        with db.client.start_session() as session:
            with session.start_transaction():
                return operation(session)
    except InventoryStockError:
        raise
    except PyMongoError as exc:
        raise InventoryStockError('Inventory transaction failed') from exc


def _session_kwargs(session):
    return {'session': session} if session is not None else {}


def _deduct_and_store_bill(
    db, *, bill, bill_document, requirements, branch_id, transaction_id,
    actor_name, now, session,
):
    kwargs = _session_kwargs(session)
    products = db['products']
    movements = db['product_consumption_logs']
    bills = db['bills']
    changed = []
    movement_keys = []

    try:
        existing_bill = bills.find_one(
            {'_id': bill.id},
            {'inventory_transaction_id': 1},
            **kwargs,
        )
        existing_transaction = (existing_bill or {}).get('inventory_transaction_id')
        if existing_transaction:
            return {'deducted': False, 'already_processed': True}

        movement_docs = []
        for product_id, quantity in sorted(requirements.items()):
            before = products.find_one_and_update(
                {
                    '_id': ObjectId(product_id),
                    'branch': ObjectId(str(branch_id)),
                    'stock_quantity': {'$gte': quantity},
                },
                {
                    '$inc': {'stock_quantity': -quantity},
                    '$set': {'updated_at': now},
                },
                return_document=ReturnDocument.BEFORE,
                **kwargs,
            )
            if before is None:
                product = products.find_one(
                    {'_id': ObjectId(product_id)},
                    {'name': 1, 'stock_quantity': 1, 'branch': 1},
                    **kwargs,
                )
                if not product:
                    raise InventoryStockError(f'Product not found: {product_id}')
                if str(product.get('branch')) != str(branch_id):
                    raise InventoryBranchError(
                        f"Product {product.get('name') or product_id} belongs to a different branch"
                    )
                raise InsufficientStockError(
                    product.get('name') or product_id,
                    product.get('stock_quantity') or 0,
                    quantity,
                )

            changed.append((ObjectId(product_id), quantity))
            stock_before = float(before.get('stock_quantity') or 0)
            movement_key = f'bill-sale:{bill.id}:{product_id}'
            movement_keys.append(movement_key)
            movement_docs.append(_movement_document(
                product_id=product_id,
                branch_id=branch_id,
                bill_id=bill.id,
                quantity=quantity,
                quantity_change=-quantity,
                stock_before=stock_before,
                stock_after=stock_before - quantity,
                movement_type='sale',
                movement_key=movement_key,
                actor_name=actor_name,
                now=now,
                stock_unit=before.get('stock_unit') or 'units',
                bill_number=getattr(bill, 'bill_number', None),
            ))

        if movement_docs:
            movements.insert_many(movement_docs, ordered=True, **kwargs)

        result = bills.replace_one(
            {
                '_id': bill.id,
                '$or': [
                    {'inventory_transaction_id': {'$exists': False}},
                    {'inventory_transaction_id': None},
                ],
            },
            bill_document,
            **kwargs,
        )
        if result.matched_count != 1:
            raise InventoryConflictError('Bill inventory was already processed')

        return {'deducted': True, 'already_processed': False}
    except Exception:
        if session is None:
            for product_id, quantity in changed:
                products.update_one(
                    {'_id': product_id, 'branch': ObjectId(str(branch_id))},
                    {'$inc': {'stock_quantity': quantity}},
                )
            if movement_keys:
                movements.delete_many({'movement_key': {'$in': movement_keys}})
        raise


def commit_checkout_inventory(bill, current_user=None, skip_inventory=False):
    """Persist a completed bill and deduct its branch stock exactly once."""
    requirements = product_requirements_for_bill(bill)
    if skip_inventory or not requirements:
        bill.save()
        return {'deducted': False, 'already_processed': bool(skip_inventory)}

    branch_id = _raw_reference_id(bill, 'branch')
    if not branch_id:
        raise InventoryBranchError('Bill branch is required for product checkout')

    if getattr(bill, 'inventory_transaction_id', None):
        bill.save()
        return {'deducted': False, 'already_processed': True}

    now = datetime.utcnow()
    transaction_id = f'bill-sale:{bill.id}:{uuid.uuid4().hex}'
    bill.inventory_transaction_id = transaction_id
    bill.inventory_deducted_at = now
    bill.inventory_restore_transaction_id = None
    bill.inventory_restored_at = None
    bill.validate(clean=True)
    bill_document = bill.to_mongo().to_dict()
    bill_document['_id'] = bill.id

    db = get_db()
    result = _run_transaction(
        db,
        lambda session: _deduct_and_store_bill(
            db,
            bill=bill,
            bill_document=bill_document,
            requirements=requirements,
            branch_id=branch_id,
            transaction_id=transaction_id,
            actor_name=_actor_name(current_user),
            now=now,
            session=session,
        ),
    )
    bill.reload()
    return result


def _restore_and_delete_bill(
    db, *, bill, bill_document, requirements, branch_id, actor_name, now,
    session,
):
    kwargs = _session_kwargs(session)
    products = db['products']
    movements = db['product_consumption_logs']
    bills = db['bills']
    changed = []
    movement_keys = []

    try:
        existing_bill = bills.find_one(
            {'_id': bill.id},
            {'is_deleted': 1, 'inventory_restored_at': 1},
            **kwargs,
        )
        if (existing_bill or {}).get('is_deleted') or (existing_bill or {}).get('inventory_restored_at'):
            return {'restored': False, 'already_processed': True}

        movement_docs = []
        for product_id, quantity in sorted(requirements.items()):
            before = products.find_one_and_update(
                {
                    '_id': ObjectId(product_id),
                    'branch': ObjectId(str(branch_id)),
                },
                {
                    '$inc': {'stock_quantity': quantity},
                    '$set': {'updated_at': now},
                },
                return_document=ReturnDocument.BEFORE,
                **kwargs,
            )
            if before is None:
                raise InventoryBranchError(
                    f'Product {product_id} is missing or belongs to a different branch'
                )

            changed.append((ObjectId(product_id), quantity))
            stock_before = float(before.get('stock_quantity') or 0)
            movement_key = f'bill-cancel:{bill.id}:{product_id}'
            movement_keys.append(movement_key)
            movement_docs.append(_movement_document(
                product_id=product_id,
                branch_id=branch_id,
                bill_id=bill.id,
                quantity=quantity,
                quantity_change=quantity,
                stock_before=stock_before,
                stock_after=stock_before + quantity,
                movement_type='cancellation',
                movement_key=movement_key,
                actor_name=actor_name,
                now=now,
                stock_unit=before.get('stock_unit') or 'units',
                bill_number=getattr(bill, 'bill_number', None),
            ))

        if movement_docs:
            movements.insert_many(movement_docs, ordered=True, **kwargs)

        result = bills.replace_one(
            {
                '_id': bill.id,
                'is_deleted': {'$ne': True},
                '$or': [
                    {'inventory_restored_at': {'$exists': False}},
                    {'inventory_restored_at': None},
                ],
            },
            bill_document,
            **kwargs,
        )
        if result.matched_count != 1:
            raise InventoryConflictError('Bill inventory restoration was already processed')

        return {'restored': True, 'already_processed': False}
    except Exception:
        if session is None:
            for product_id, quantity in changed:
                products.update_one(
                    {'_id': product_id, 'branch': ObjectId(str(branch_id))},
                    {'$inc': {'stock_quantity': -quantity}},
                )
            if movement_keys:
                movements.delete_many({'movement_key': {'$in': movement_keys}})
        raise


def cancel_bill_and_restore_inventory(bill, deletion_reason, current_user=None):
    """Soft-delete a bill and restore previously sold stock exactly once."""
    if bill.is_deleted:
        return {'restored': False, 'already_processed': True}

    now = datetime.utcnow()
    requirements = product_requirements_for_bill(bill)
    was_checked_out = bool(
        getattr(bill, 'inventory_deducted_at', None)
        or (bill.payment_mode and bill.booking_status == 'service-completed')
    )

    bill.is_deleted = True
    bill.deleted_at = now
    bill.deletion_reason = deletion_reason or ''
    bill.updated_at = now

    if not requirements or not was_checked_out:
        bill.save()
        return {'restored': False, 'already_processed': False}

    branch_id = _raw_reference_id(bill, 'branch')
    if not branch_id:
        raise InventoryBranchError('Bill branch is required for stock restoration')

    bill.inventory_restore_transaction_id = f'bill-cancel:{bill.id}:{uuid.uuid4().hex}'
    bill.inventory_restored_at = now
    bill.validate(clean=True)
    bill_document = bill.to_mongo().to_dict()
    bill_document['_id'] = bill.id

    db = get_db()
    result = _run_transaction(
        db,
        lambda session: _restore_and_delete_bill(
            db,
            bill=bill,
            bill_document=bill_document,
            requirements=requirements,
            branch_id=branch_id,
            actor_name=_actor_name(current_user),
            now=now,
            session=session,
        ),
    )
    bill.reload()
    return result
