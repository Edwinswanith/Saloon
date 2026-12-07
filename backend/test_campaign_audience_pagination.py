"""Campaign audience pagination tests using only an in-memory MongoDB."""

import json
import os
import unittest
from datetime import date

import mongomock
from bson import ObjectId
from flask import Flask
from mongoengine import connect, disconnect

os.environ.setdefault('APP_RUNTIME', 'production')
os.environ.setdefault('JWT_SECRET', 'synthetic-campaign-pagination-secret')

from models import Branch, Customer
from routes import campaign_routes as routes
from utils.auth import generate_jwt_token


class CampaignAudiencePaginationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        disconnect()
        connect(
            'campaign_audience_pagination_tests',
            host='mongodb://localhost',
            mongo_client_class=mongomock.MongoClient,
        )
        cls.app = Flask(__name__)
        cls.app.register_blueprint(routes.campaign_bp, url_prefix='/api/campaigns')
        cls.client = cls.app.test_client()
        cls.token = generate_jwt_token(
            ObjectId(), 'owner', user_type='owner', name='Test Owner'
        )

    @classmethod
    def tearDownClass(cls):
        disconnect()

    def setUp(self):
        Customer.drop_collection()
        Branch.drop_collection()
        self.branch = Branch(name='Campaign Branch').save()
        self.other_branch = Branch(name='Other Branch').save()

    def headers(self, branch=None):
        return {
            'Authorization': f'Bearer {self.token}',
            'X-Branch-Id': str((branch or self.branch).id),
        }

    def insert_customers(self, count, *, branch=None, birthday=False):
        branch = branch or self.branch
        customers = []
        for index in range(count):
            customers.append(Customer(
                mobile=str(9000000000 + index),
                first_name=(
                    'UniqueNeedle' if index == count - 1 else f'Customer{index:04d}'
                ),
                last_name='Campaign',
                dob=date(1990, 5, (index % 28) + 1) if birthday else None,
                whatsapp_consent=index % 2 == 0,
                branch=branch,
            ))
        if customers:
            Customer.objects.insert(customers, load_bulk=False)

    def get_json(self, path):
        response = self.client.get(path, headers=self.headers())
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response, response.get_json()

    def test_general_audience_is_paginated_and_searchable_server_side(self):
        self.insert_customers(1200)
        Customer(
            mobile='9888888888',
            first_name='OtherBranchCustomer',
            whatsapp_consent=True,
            branch=self.other_branch,
        ).save()

        _, page = self.get_json(
            '/api/campaigns/customers?filter=all&page=2&per_page=100'
            '&include_summary=true'
        )
        self.assertEqual(len(page['customers']), 100)
        self.assertEqual(page['pagination']['total'], 1200)
        self.assertEqual(page['pagination']['page'], 2)
        self.assertEqual(page['summary']['total_count'], 1200)
        self.assertEqual(page['summary']['consented_count'], 600)
        self.assertEqual(page['summary']['eligible_count'], 600)

        _, search = self.get_json(
            '/api/campaigns/customers?filter=all&page=1&per_page=100'
            '&search=UniqueNeedle'
        )
        self.assertEqual(search['pagination']['total'], 1)
        self.assertEqual(search['customers'][0]['name'], 'UniqueNeedle Campaign')

    def test_processing_page_size_does_not_limit_campaign_audience(self):
        self.insert_customers(1200)
        consented = list(Customer.objects(whatsapp_consent=True).order_by('id'))
        excluded = [str(consented[0].id), str(consented[1].id)]

        customers, requested_ids, error = (
            routes._resolve_all_consented_campaign_audience(
                {
                    'campaign_type': 'general',
                    'selection_search': '',
                    'excluded_customer_ids': excluded,
                },
                'all',
                self.branch,
                {'role': 'owner', 'user_id': str(ObjectId())},
            )
        )

        self.assertIsNone(error)
        self.assertEqual(len(customers), 598)
        self.assertEqual(len(requested_ids), 598)
        self.assertTrue(all(customer.whatsapp_consent for customer in customers))
        self.assertTrue(all(customer.branch.id == self.branch.id for customer in customers))
        self.assertTrue(set(excluded).isdisjoint(requested_ids))

        _, capped_page = self.get_json(
            '/api/campaigns/customers?filter=all&page=1&per_page=500'
        )
        self.assertEqual(capped_page['pagination']['per_page'], 200)
        self.assertEqual(capped_page['pagination']['total'], 1200)

    def test_birthday_audience_uses_same_pagination_and_branch_scope(self):
        self.insert_customers(230, birthday=True)
        Customer(
            mobile='9777777777',
            first_name='OutsideBirthday',
            dob=date(1995, 5, 1),
            whatsapp_consent=True,
            branch=self.other_branch,
        ).save()

        _, page = self.get_json(
            '/api/campaigns/birthday-customers?month=5&page=2&per_page=100'
        )
        self.assertEqual(page['pagination']['total'], 230)
        self.assertEqual(len(page['customers']), 100)
        self.assertEqual(page['summary']['consented_count'], 115)

    def test_name_search_does_not_match_every_mobile(self):
        customers = [
            {'name': 'Priya Raman', 'mobile': '9876543210'},
            {'name': 'Anita Devi', 'mobile': '9123456780'},
        ]
        matches = [
            customer for customer in customers
            if routes._campaign_payload_matches_search(customer, 'Priya')
        ]
        self.assertEqual(matches, [customers[0]])

    def test_paginated_payload_is_substantially_smaller_than_legacy_payload(self):
        self.insert_customers(1200)
        _, legacy = self.get_json('/api/campaigns/customers?filter=all')
        _, page = self.get_json(
            '/api/campaigns/customers?filter=all&page=1&per_page=100'
        )
        legacy_size = len(json.dumps(legacy, separators=(',', ':')))
        page_size = len(json.dumps(page, separators=(',', ':')))
        self.assertLess(page_size, legacy_size * 0.15)


if __name__ == '__main__':
    unittest.main()
