"""Dry-run planning tests for the DLF retail inventory seed."""

import unittest

import mongomock

from migrations.seed_dlf_retail_inventory import (
    DLF_RETAIL_PRODUCTS,
    EXPECTED_OPENING_TOTAL,
    EXPECTED_PRODUCT_COUNT,
    build_plan,
    validate_manifest,
)


class DlfRetailInventorySeedTests(unittest.TestCase):
    def setUp(self):
        self.client = mongomock.MongoClient()
        self.db = self.client['seed-tests']
        self.branch_id = self.db.branches.insert_one({'name': 'DLF'}).inserted_id
        self.category_id = self.db.product_categories.insert_one({'name': 'Retail'}).inserted_id
        self.branch = {'_id': self.branch_id, 'name': 'DLF'}

    def test_manifest_is_exactly_twelve_products_and_thirty_five_units(self):
        validate_manifest()
        self.assertEqual(len(DLF_RETAIL_PRODUCTS), EXPECTED_PRODUCT_COUNT)
        self.assertEqual(
            sum(item['opening_stock'] for item in DLF_RETAIL_PRODUCTS),
            EXPECTED_OPENING_TOTAL,
        )

    def test_existing_alias_preserves_stock_instead_of_overwriting_it(self):
        self.db.products.insert_one({
            'name': 'Wella Professionals Invigo Nutri-Enrich Shampoo',
            'branch': self.branch_id,
            'price': 650,
            'category': self.category_id,
            'stock_quantity': 10,
        })

        plan = build_plan(self.db, self.branch)
        shampoo = next(row for row in plan if row['item']['name'] == 'Enrich Shampoo')

        self.assertEqual(shampoo['action'], 'preserve_existing')
        self.assertEqual(shampoo['existing_stock'], 10)
        self.assertEqual(shampoo['item']['opening_stock'], 3)

    def test_missing_price_is_blocked_and_never_invented(self):
        plan = build_plan(self.db, self.branch)
        colour = next(
            row for row in plan
            if row['item']['name'] == 'Colour Brilliance Shampoo'
        )
        self.assertEqual(colour['action'], 'blocked')
        self.assertIn('price', colour['error'])

    def test_explicit_price_and_category_override_can_plan_creation(self):
        key = 'Colour Brilliance Shampoo|250 ml'
        plan = build_plan(self.db, self.branch, {
            key: {'price': 999, 'category_name': 'Retail'},
        })
        colour = next(row for row in plan if row['item']['name'] == 'Colour Brilliance Shampoo')
        self.assertEqual(colour['action'], 'create')
        self.assertEqual(colour['configuration']['price'], 999)
        self.assertEqual(colour['configuration']['category_id'], self.category_id)


if __name__ == '__main__':
    unittest.main()
