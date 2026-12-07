"""Regression coverage for Manager/Owner daily staff performance metrics."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bson import ObjectId
from flask import Flask

os.environ.setdefault('APP_RUNTIME', 'production')
os.environ.setdefault('JWT_SECRET', 'synthetic-staff-performance-secret')

from routes import dashboard_routes, report_routes  # noqa: E402


OWNER = {'role': 'owner', 'user_id': '000000000000000000000001'}


def undecorated(view):
    while hasattr(view, '__wrapped__'):
        view = view.__wrapped__
    return view


class StaffDailyPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)

    def test_top_services_rank_by_count_then_revenue(self):
        summary = dashboard_routes._summarize_top_services([
            {'name': 'Hair Spa', 'quantity': 1, 'revenue': 500},
            {'name': 'Facial', 'quantity': 2, 'revenue': 600},
            {'name': 'hair spa', 'quantity': 2, 'revenue': 800},
            {'name': 'Threading', 'quantity': 1, 'revenue': 100},
        ], limit=2)

        self.assertEqual(summary, [
            {'name': 'Hair Spa', 'count': 3, 'revenue': 1300.0},
            {'name': 'Facial', 'count': 2, 'revenue': 600.0},
        ])

    def test_staff_endpoint_returns_exact_business_metrics(self):
        staff_id = ObjectId('000000000000000000000010')
        bill_one = ObjectId('000000000000000000000101')
        bill_two = ObjectId('000000000000000000000102')
        customer_one = ObjectId('000000000000000000000201')
        customer_two = ObjectId('000000000000000000000202')
        aggregate_row = {
            '_id': staff_id,
            'staff_id': str(staff_id),
            'staff_name': 'Nisha R',
            'staff_status': 'active',
            'total_revenue': 2500.0,
            'total_services': 5,
            'bill_ids': [bill_one, bill_two],
            'customer_ids': [customer_one, customer_two, customer_one],
            'service_count': 4,
            'package_count': 1,
            'product_count': 0,
            'membership_count': 0,
            'commission_earned': 250.0,
            'service_items': [
                {'name': 'Facial', 'quantity': 3, 'revenue': 1800.0},
                {'name': 'Hair Spa', 'quantity': 1, 'revenue': 700.0},
            ],
        }
        branch = object()

        with self.app.test_request_context(
            '/api/dashboard/staff-performance?start_date=2026-12-07&end_date=2026-12-07'
        ), patch.object(
            dashboard_routes, 'get_selected_branch', return_value=branch
        ), patch.object(
            dashboard_routes, 'apply_branch_scope_to_match'
        ) as branch_scope, patch.object(
            dashboard_routes.Bill, 'objects'
        ) as bill_objects, patch.object(
            dashboard_routes.Appointment, 'objects'
        ) as appointment_objects, patch.object(
            dashboard_routes.Staff, 'objects'
        ) as staff_objects, patch.object(
            dashboard_routes, 'apply_branch_scope', return_value=[]
        ):
            bill_objects.aggregate.return_value = [aggregate_row]
            appointment_objects.aggregate.return_value = [
                {'_id': staff_id, 'count': 2}
            ]
            staff_objects.return_value = []
            response = undecorated(dashboard_routes.get_staff_performance)(
                current_user=OWNER
            )

        payload = response.get_json()
        self.assertEqual(len(payload), 1)
        self.assertEqual(payload[0]['bill_count'], 2)
        self.assertEqual(payload[0]['customer_count'], 2)
        self.assertEqual(payload[0]['service_count'], 4)
        self.assertEqual(payload[0]['completed_appointments'], 2)
        self.assertEqual(payload[0]['top_services'][0], {
            'name': 'Facial', 'count': 3, 'revenue': 1800.0,
        })
        self.assertEqual(branch_scope.call_count, 2)

        pipeline = bill_objects.aggregate.call_args.args[0]
        group_stage = next(stage['$group'] for stage in pipeline if '$group' in stage)
        self.assertEqual(group_stage['bill_ids'], {'$addToSet': '$_id'})
        self.assertEqual(group_stage['customer_ids'], {'$addToSet': '$customer'})

    def test_staff_combined_report_is_authenticated_and_branch_scoped(self):
        branch = object()
        query = object()
        with self.app.test_request_context('/api/reports/staff-combined'), patch.object(
            report_routes, 'get_selected_branch', return_value=branch
        ) as selected_branch, patch.object(
            report_routes.Bill, 'objects'
        ) as bill_objects, patch.object(
            report_routes, 'apply_branch_scope', return_value=[]
        ) as branch_scope:
            bill_objects.filter.return_value = query
            response = undecorated(report_routes.staff_combined_report)(
                current_user=OWNER
            )

        self.assertEqual(response.get_json(), [])
        selected_branch.assert_called_once()
        branch_scope.assert_called_once_with(query, branch, OWNER)

    def test_active_staff_without_daily_activity_is_included_with_zero_metrics(self):
        staff_id = ObjectId('000000000000000000000099')
        inactive_for_period = SimpleNamespace(
            id=staff_id,
            first_name='Malar',
            last_name='S',
        )

        with self.app.test_request_context(
            '/api/dashboard/staff-performance?start_date=2026-12-07&end_date=2026-12-07'
        ), patch.object(
            dashboard_routes, 'get_selected_branch', return_value=object()
        ), patch.object(
            dashboard_routes, 'apply_branch_scope_to_match'
        ), patch.object(
            dashboard_routes.Bill, 'objects'
        ) as bill_objects, patch.object(
            dashboard_routes.Staff, 'objects'
        ) as staff_objects, patch.object(
            dashboard_routes, 'apply_branch_scope', return_value=[inactive_for_period]
        ):
            bill_objects.aggregate.return_value = []
            staff_objects.return_value = object()
            response = undecorated(dashboard_routes.get_staff_performance)(
                current_user=OWNER
            )

        payload = response.get_json()
        self.assertEqual(payload, [{
            'staff_id': str(staff_id),
            'staff_name': 'Malar S',
            'staff_status': 'active',
            'total_revenue': 0,
            'total_services': 0,
            'bill_count': 0,
            'customer_count': 0,
            'service_count': 0,
            'package_count': 0,
            'product_count': 0,
            'membership_count': 0,
            'commission_earned': 0,
            'completed_appointments': 0,
            'top_services': [],
        }])

    def test_staff_bill_details_returns_exact_bills_and_assigned_items(self):
        staff_id = '000000000000000000000010'
        branch = object()
        bill_id = ObjectId('000000000000000000000101')
        bill_date = dashboard_routes.datetime(2026, 12, 7, 10, 30)
        aggregate_row = {
            '_id': bill_id,
            'bill_number': 'BILL-101',
            'bill_date': bill_date,
            'customer_first_name': 'Priya',
            'customer_last_name': 'S',
            'final_amount': 1200.0,
            'payment_mode': 'upi',
            'staff_revenue': 800.0,
            'service_count': 2,
            'items': [
                {'name': 'Hair Spa', 'type': 'service', 'quantity': 2, 'revenue': 800.0},
            ],
        }

        with self.app.test_request_context(
            '/api/dashboard/staff-performance/'
            f'{staff_id}/bills?start_date=2026-12-07&end_date=2026-12-07'
        ), patch.object(
            dashboard_routes, 'get_selected_branch', return_value=branch
        ), patch.object(
            dashboard_routes, 'apply_branch_scope_to_match'
        ) as branch_scope, patch.object(
            dashboard_routes.Bill, 'objects'
        ) as bill_objects:
            bill_objects.aggregate.return_value = [aggregate_row]
            response = undecorated(dashboard_routes.get_staff_bill_details)(
                staff_id,
                current_user=OWNER,
            )

        payload = response.get_json()
        self.assertEqual(payload['bill_count'], 1)
        self.assertEqual(payload['bills'][0]['bill_number'], 'BILL-101')
        self.assertEqual(payload['bills'][0]['customer_name'], 'Priya S')
        self.assertEqual(payload['bills'][0]['service_count'], 2)
        self.assertEqual(payload['bills'][0]['items'][0], {
            'name': 'Hair Spa',
            'type': 'service',
            'quantity': 2,
            'attributed_revenue': 800.0,
        })

        scoped_match = branch_scope.call_args.args[0]
        self.assertEqual(scoped_match['items.staff'], ObjectId(staff_id))
        self.assertFalse(scoped_match['is_deleted'])


if __name__ == '__main__':
    unittest.main()
