"""Regression tests for the low-risk Phase 3 backend optimizations."""

import inspect
import os
import unittest
from datetime import date, datetime
from pathlib import Path

import mongomock
from bson import ObjectId
from flask import Flask, jsonify
from mongoengine import connect, disconnect

os.environ.setdefault('APP_RUNTIME', 'production')
os.environ.setdefault('JWT_SECRET', 'synthetic-phase3-performance-secret')
os.environ['DEMO_BRANCH_ID'] = ''
os.environ['DEMO_USER_IDS'] = ''
os.environ['DEMO_USER_EMAILS'] = ''
os.environ['DEMO_USER_MOBILES'] = ''

from migrations.cleanup_legacy_indexes_and_fields import (  # noqa: E402
    cleanup_legacy_indexes_and_fields,
)
from models import (  # noqa: E402
    Appointment,
    Bill,
    Branch,
    Customer,
    Expense,
    ExpenseCategory,
    Service,
    ServiceGroup,
    Staff,
)
from routes import appointment_routes, dashboard_routes  # noqa: E402
from utils import redis_cache  # noqa: E402
from utils.auth import generate_jwt_token  # noqa: E402


class Phase3BackendPerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        disconnect()
        connect(
            'phase3_backend_performance_tests',
            host='mongodb://localhost',
            mongo_client_class=mongomock.MongoClient,
        )
        cls.app = Flask(__name__)
        cls.app.register_blueprint(appointment_routes.appointment_bp, url_prefix='/api')
        cls.app.register_blueprint(dashboard_routes.dashboard_bp, url_prefix='/api/dashboard')
        cls.client = cls.app.test_client()
        cls.token = generate_jwt_token(
            ObjectId(), 'owner', user_type='owner', name='Performance Owner'
        )

    @classmethod
    def tearDownClass(cls):
        disconnect()

    def setUp(self):
        for model in (
            Appointment, Bill, Customer, Expense, ExpenseCategory,
            Service, ServiceGroup, Staff, Branch,
        ):
            model.drop_collection()
        redis_cache.clear_cache()
        self.branch = Branch(name='Performance Branch').save()

    def headers(self):
        return {
            'Authorization': f'Bearer {self.token}',
            'X-Branch-Id': str(self.branch.id),
        }

    def test_appointment_list_batches_references_without_changing_payload(self):
        customer = Customer(
            mobile='9000000001', first_name='Test', last_name='Customer',
            branch=self.branch,
        ).save()
        staff = Staff(
            mobile='9000000002', first_name='Test', last_name='Stylist',
            branch=self.branch,
        ).save()
        group = ServiceGroup(name='Hair').save()
        service = Service(
            name='Hair Cut', group=group, price=500, duration=30,
            branch=self.branch,
        ).save()
        Appointment.objects.insert([
            Appointment(
                customer=customer,
                staff=staff,
                service=service,
                branch=self.branch,
                appointment_date=date(2026, 12, 7),
                start_time=f'{9 + (index // 60):02d}:{index % 60:02d}:00',
                end_time='10:00:00',
                status='confirmed',
                notes=f'Appointment {index}',
            )
            for index in range(300)
        ], load_bulk=False)

        response = self.client.get(
            '/api/appointments?per_page=300&sort_order=asc',
            headers=self.headers(),
        )

        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        payload = response.get_json()
        self.assertEqual(payload['pagination']['total'], 300)
        self.assertEqual(len(payload['data']), 300)
        first = payload['data'][0]
        self.assertEqual(first['customer_name'], 'Test Customer')
        self.assertEqual(first['customer_mobile'], '9000000001')
        self.assertEqual(first['staff_name'], 'Test Stylist')
        self.assertEqual(first['service_name'], 'Hair Cut')

        calendar_response = self.client.get(
            '/api/appointments/calendar?view=day&date=2026-12-07',
            headers=self.headers(),
        )
        self.assertEqual(
            calendar_response.status_code,
            200,
            calendar_response.get_data(as_text=True),
        )
        calendar_payload = calendar_response.get_json()
        self.assertEqual(len(calendar_payload['appointments']), 300)
        self.assertEqual(
            calendar_payload['appointments'][0]['customer_name'],
            'Test Customer',
        )

        source = inspect.getsource(appointment_routes.get_appointments.__wrapped__)
        self.assertIn('.no_dereference()', source)
        self.assertIn('_load_appointment_reference_maps', source)

    def test_dashboard_stats_preserve_values_with_consolidated_queries(self):
        in_range = datetime(2026, 12, 5, 10, 0)
        Bill(
            bill_number='PERF-ACTIVE', branch=self.branch,
            bill_date=in_range, final_amount=1000, tax_amount=100,
            card_fee_amount=20, is_deleted=False,
        ).save()
        Bill(
            bill_number='PERF-DELETED', branch=self.branch,
            bill_date=in_range, final_amount=400, is_deleted=True,
        ).save()
        Customer(
            mobile='9000000010', first_name='Old', branch=self.branch,
            created_at=datetime(2026, 11, 1),
        ).save()
        customer = Customer(
            mobile='9000000011', first_name='New', branch=self.branch,
            created_at=in_range,
        ).save()
        Staff(
            mobile='9000000012', first_name='Active', branch=self.branch,
            status='active',
        ).save()
        staff = Staff(
            mobile='9000000013', first_name='Inactive', branch=self.branch,
            status='inactive',
        ).save()
        category = ExpenseCategory(name='Utilities').save()
        Expense(
            category=category, branch=self.branch, name='Power', amount=250,
            expense_date=date(2026, 12, 5),
        ).save()
        Appointment(
            customer=customer, staff=staff, branch=self.branch,
            appointment_date=date(2026, 12, 5), start_time='10:00:00',
            status='completed',
        ).save()
        Appointment(
            customer=customer, staff=staff, branch=self.branch,
            appointment_date=date(2026, 12, 6), start_time='11:00:00',
            status='confirmed',
        ).save()
        other_branch = Branch(name='Other Performance Branch').save()
        Bill(
            bill_number='PERF-OTHER-BRANCH', branch=other_branch,
            bill_date=in_range, final_amount=9999, is_deleted=False,
        ).save()
        Customer(
            mobile='9000000014', first_name='Other', branch=other_branch,
            created_at=in_range,
        ).save()

        response = self.client.get(
            '/api/dashboard/stats?start_date=2026-12-01&end_date=2026-12-07',
            headers=self.headers(),
        )

        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        payload = response.get_json()
        self.assertEqual(payload['revenue']['total'], 1000)
        self.assertEqual(payload['transactions']['total'], 1)
        self.assertEqual(payload['tax']['total'], 100)
        self.assertEqual(payload['card_fee']['total'], 20)
        self.assertEqual(payload['deleted_bills'], {'count': 1, 'amount': 400})
        self.assertEqual(payload['expenses']['total'], 250)
        self.assertEqual(payload['customers'], {'total': 2, 'new': 1})
        self.assertEqual(payload['staff']['active'], 1)
        self.assertEqual(
            payload['appointments'],
            {'total': 2, 'completed': 1, 'completion_rate': 50.0},
        )

        source = inspect.getsource(dashboard_routes.get_dashboard_stats)
        self.assertEqual(source.count('Bill.objects.aggregate'), 1)
        self.assertEqual(source.count('Customer.objects.aggregate'), 1)
        self.assertEqual(source.count('Appointment.objects.aggregate'), 1)
        self.assertIn('"$facet"', source)

    def test_redis_connection_is_lazy_and_attempted_once(self):
        class FakeClient:
            def __init__(self, calls):
                self.calls = calls

            def ping(self):
                self.calls.append('ping')

            def get(self, _key):
                return None

            def setex(self, *_args):
                return True

        class FakeRedisFactory:
            calls = []

            class Redis:
                @staticmethod
                def from_url(*_args, **_kwargs):
                    FakeRedisFactory.calls.append('from_url')
                    return FakeClient(FakeRedisFactory.calls)

        original = (
            redis_cache.redis,
            redis_cache.REDIS_AVAILABLE,
            redis_cache.redis_client,
            redis_cache._redis_initialization_attempted,
            os.environ.get('REDIS_URL'),
            os.environ.get('APP_RUNTIME'),
            os.environ.get('MONGODB_DB_DEMO'),
        )
        try:
            redis_cache.redis = FakeRedisFactory
            redis_cache.REDIS_AVAILABLE = True
            redis_cache.redis_client = None
            redis_cache._redis_initialization_attempted = False
            redis_cache.fallback_cache_store.clear()
            os.environ['REDIS_URL'] = 'redis://synthetic.invalid/0'
            os.environ['APP_RUNTIME'] = 'demo'
            os.environ['MONGODB_DB_DEMO'] = 'Saloon_demo'

            app = Flask('lazy-redis-test')

            @app.route('/cached')
            @redis_cache.cache_response(ttl=30)
            def cached():
                return jsonify({'ok': True})

            self.assertEqual(FakeRedisFactory.calls, [])
            client = app.test_client()
            self.assertEqual(client.get('/cached').status_code, 200)
            self.assertEqual(client.get('/cached').status_code, 200)
            self.assertEqual(FakeRedisFactory.calls, ['from_url', 'ping'])
        finally:
            (
                redis_cache.redis,
                redis_cache.REDIS_AVAILABLE,
                redis_cache.redis_client,
                redis_cache._redis_initialization_attempted,
                old_url,
                old_runtime,
                old_demo_database,
            ) = original
            if old_url is None:
                os.environ.pop('REDIS_URL', None)
            else:
                os.environ['REDIS_URL'] = old_url
            if old_runtime is None:
                os.environ.pop('APP_RUNTIME', None)
            else:
                os.environ['APP_RUNTIME'] = old_runtime
            if old_demo_database is None:
                os.environ.pop('MONGODB_DB_DEMO', None)
            else:
                os.environ['MONGODB_DB_DEMO'] = old_demo_database
            redis_cache.fallback_cache_store.clear()

    def test_legacy_cleanup_is_manual_and_idempotent(self):
        source = Path(__file__).with_name('app.py').read_text(encoding='utf-8')
        self.assertNotIn('index_information()', source)
        self.assertNotIn('staff_temp_assignments.drop()', source)
        self.assertNotIn("staff_leaves.update_many", source)

        client = mongomock.MongoClient()
        database = client['phase3_migration_test']
        database.customers.create_index('mobile', name='mobile_1')
        database.customers.create_index('referral_code', name='referral_code_1')
        database.appointments.create_index(
            [('staff', 1)], name='idx_appointments_staff_date_status_perf'
        )
        database.staffs.create_index('mobile', name='mobile_1')
        database.staff_temp_assignments.insert_one({'legacy': True})
        database.staff_leaves.insert_one({'covered_by': ObjectId()})

        first_changes = cleanup_legacy_indexes_and_fields(database)
        second_changes = cleanup_legacy_indexes_and_fields(database)

        self.assertGreaterEqual(len(first_changes), 6)
        self.assertEqual(second_changes, [])
        self.assertNotIn('staff_temp_assignments', database.list_collection_names())
        self.assertNotIn('covered_by', database.staff_leaves.find_one({}))

    def test_create_appointment_does_not_re_read_after_successful_save(self):
        source = inspect.getsource(appointment_routes.create_appointment.__wrapped__)
        self.assertNotIn('Appointment.objects.get(id=appointment.id)', source)
        self.assertIn("conflicts.only('id').first()", source)


if __name__ == '__main__':
    unittest.main()
