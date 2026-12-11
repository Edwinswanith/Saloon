"""Inventory checkout/cancellation tests with no external database I/O."""

import unittest

import mongomock
from mongoengine import connect, disconnect

from models import (
    Bill,
    BillItemEmbedded,
    Branch,
    Product,
    ProductCategory,
    ProductConsumptionLog,
)
from utils.inventory_stock import (
    InventoryBranchError,
    InsufficientStockError,
    cancel_bill_and_restore_inventory,
    commit_checkout_inventory,
)


class InventoryStockTransactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        disconnect(alias='default')
        connect(
            'inventory-stock-tests',
            alias='default',
            mongo_client_class=mongomock.MongoClient,
        )

    @classmethod
    def tearDownClass(cls):
        disconnect(alias='default')

    def setUp(self):
        ProductConsumptionLog.drop_collection()
        Bill.drop_collection()
        Product.drop_collection()
        ProductCategory.drop_collection()
        Branch.drop_collection()
        self.branch = Branch(name='DLF').save()
        self.other_branch = Branch(name='Main Road').save()
        self.category = ProductCategory(name='Retail').save()

    def product(self, stock=3, branch=None):
        return Product(
            name='Enrich Shampoo',
            size='250 ml',
            category=self.category,
            price=650,
            stock_quantity=stock,
            stock_unit='units',
            branch=branch or self.branch,
        ).save()

    def bill(self, product, quantity=1, branch=None):
        return Bill(
            bill_number=f'INV-{Bill.objects.count() + 1}',
            branch=branch or self.branch,
            final_amount=product.price * quantity,
            payment_mode='upi',
            booking_status='service-completed',
            items=[BillItemEmbedded(
                item_type='product',
                name=product.name,
                product=product,
                price=product.price,
                quantity=quantity,
                total=product.price * quantity,
            )],
        ).save()

    def test_checkout_deducts_once_and_records_signed_movement(self):
        product = self.product(stock=3)
        bill = self.bill(product, quantity=1)

        first = commit_checkout_inventory(bill, {'name': 'Owner'})
        second = commit_checkout_inventory(bill, {'name': 'Owner'})

        product.reload()
        bill.reload()
        movement = ProductConsumptionLog.objects.get(bill=bill, consumption_type='sale')
        self.assertTrue(first['deducted'])
        self.assertTrue(second['already_processed'])
        self.assertEqual(product.stock_quantity, 2)
        self.assertEqual(ProductConsumptionLog.objects(bill=bill).count(), 1)
        self.assertEqual(movement.quantity_change, -1)
        self.assertEqual(movement.stock_before, 3)
        self.assertEqual(movement.stock_after, 2)
        self.assertIsNotNone(bill.inventory_deducted_at)

    def test_insufficient_stock_fails_without_partial_changes(self):
        first = self.product(stock=1)
        second = Product(
            name='Enrich Mask',
            size='150 ml',
            category=self.category,
            price=747,
            stock_quantity=1,
            branch=self.branch,
        ).save()
        bill = Bill(
            bill_number='INV-INSUFFICIENT',
            branch=self.branch,
            final_amount=2144,
            payment_mode='upi',
            booking_status='service-completed',
            items=[
                BillItemEmbedded(item_type='product', name=first.name, product=first,
                                 price=first.price, quantity=1, total=first.price),
                BillItemEmbedded(item_type='product', name=second.name, product=second,
                                 price=second.price, quantity=2, total=second.price * 2),
            ],
        ).save()

        with self.assertRaises(InsufficientStockError):
            commit_checkout_inventory(bill)

        first.reload()
        second.reload()
        bill.reload()
        self.assertEqual(first.stock_quantity, 1)
        self.assertEqual(second.stock_quantity, 1)
        self.assertEqual(ProductConsumptionLog.objects(bill=bill).count(), 0)
        self.assertIsNone(bill.inventory_transaction_id)

    def test_duplicate_cart_rows_are_aggregated_before_stock_validation(self):
        product = self.product(stock=3)
        bill = Bill(
            bill_number='INV-DUPLICATE-ROWS',
            branch=self.branch,
            final_amount=product.price * 4,
            payment_mode='upi',
            booking_status='service-completed',
            items=[
                BillItemEmbedded(item_type='product', name=product.name, product=product,
                                 price=product.price, quantity=2, total=product.price * 2),
                BillItemEmbedded(item_type='product', name=product.name, product=product,
                                 price=product.price, quantity=2, total=product.price * 2),
            ],
        ).save()

        with self.assertRaises(InsufficientStockError):
            commit_checkout_inventory(bill)

        product.reload()
        self.assertEqual(product.stock_quantity, 3)
        self.assertEqual(ProductConsumptionLog.objects(bill=bill).count(), 0)

    def test_second_bill_cannot_race_stock_below_zero(self):
        product = self.product(stock=1)
        first_bill = self.bill(product, quantity=1)
        second_bill = Bill(
            bill_number='INV-CONCURRENT-SECOND',
            branch=self.branch,
            final_amount=product.price,
            payment_mode='upi',
            booking_status='service-completed',
            items=[BillItemEmbedded(
                item_type='product', name=product.name, product=product,
                price=product.price, quantity=1, total=product.price,
            )],
        ).save()

        commit_checkout_inventory(first_bill)
        with self.assertRaises(InsufficientStockError):
            commit_checkout_inventory(second_bill)

        product.reload()
        self.assertEqual(product.stock_quantity, 0)
        self.assertEqual(ProductConsumptionLog.objects(consumption_type='sale').count(), 1)

    def test_product_from_another_branch_fails_closed(self):
        product = self.product(stock=3, branch=self.other_branch)
        bill = self.bill(product, branch=self.branch)

        with self.assertRaises(InventoryBranchError):
            commit_checkout_inventory(bill)

        product.reload()
        self.assertEqual(product.stock_quantity, 3)
        self.assertEqual(ProductConsumptionLog.objects(bill=bill).count(), 0)

    def test_cancellation_restores_once_and_keeps_both_movements(self):
        product = self.product(stock=3)
        bill = self.bill(product, quantity=2)
        commit_checkout_inventory(bill)

        first = cancel_bill_and_restore_inventory(bill, 'Customer cancellation', {'name': 'Owner'})
        second = cancel_bill_and_restore_inventory(bill, 'Customer cancellation', {'name': 'Owner'})

        product.reload()
        bill.reload()
        movements = list(ProductConsumptionLog.objects(bill=bill).order_by('created_at'))
        self.assertTrue(first['restored'])
        self.assertTrue(second['already_processed'])
        self.assertEqual(product.stock_quantity, 3)
        self.assertTrue(bill.is_deleted)
        self.assertEqual(len(movements), 2)
        self.assertEqual([row.quantity_change for row in movements], [-2, 2])
        self.assertEqual(movements[-1].stock_after, 3)


if __name__ == '__main__':
    unittest.main()
