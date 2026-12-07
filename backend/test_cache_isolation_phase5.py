import os
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask, jsonify, request

from utils import redis_cache


PRODUCTION_ENV = {
    'APP_RUNTIME': 'production',
    'MONGODB_DB': 'phase5_production_test',
    'VERCEL_ENV': 'preview',
}


class CacheIsolationPhase5Tests(unittest.TestCase):
    def setUp(self):
        self.original_state = (
            redis_cache.REDIS_AVAILABLE,
            redis_cache.redis_client,
            redis_cache._redis_initialization_attempted,
        )
        redis_cache.REDIS_AVAILABLE = False
        redis_cache.redis_client = None
        redis_cache._redis_initialization_attempted = False
        redis_cache.fallback_cache_store.clear()
        self.environment = patch.dict(os.environ, PRODUCTION_ENV, clear=False)
        self.environment.start()

    def tearDown(self):
        self.environment.stop()
        (
            redis_cache.REDIS_AVAILABLE,
            redis_cache.redis_client,
            redis_cache._redis_initialization_attempted,
        ) = self.original_state
        redis_cache.fallback_cache_store.clear()

    @staticmethod
    def _cached_app():
        app = Flask('phase5-cache-isolation')
        calls = {'count': 0}

        @redis_cache.cache_response(ttl=300)
        def payload(current_user=None):
            calls['count'] += 1
            return jsonify({
                'call': calls['count'],
                'user_id': current_user['user_id'],
                'branch_id': request.headers.get('x-branch-id'),
            })

        @app.get('/api/test')
        def cached_route():
            return payload(current_user={
                'user_id': request.headers.get('x-test-user'),
                'role': request.headers.get('x-test-role', 'owner'),
                'user_type': 'manager',
            })

        return app, calls

    def test_cache_is_isolated_by_user_branch_and_query(self):
        app, calls = self._cached_app()
        client = app.test_client()

        first = client.get(
            '/api/test?view=sales',
            headers={'x-test-user': 'owner-a', 'x-branch-id': 'branch-a'},
        ).get_json()
        repeated = client.get(
            '/api/test?view=sales&_t=ignored',
            headers={'x-test-user': 'owner-a', 'x-branch-id': 'branch-a'},
        ).get_json()
        other_user = client.get(
            '/api/test?view=sales',
            headers={'x-test-user': 'owner-b', 'x-branch-id': 'branch-a'},
        ).get_json()
        other_branch = client.get(
            '/api/test?view=sales',
            headers={'x-test-user': 'owner-a', 'x-branch-id': 'branch-b'},
        ).get_json()
        other_query = client.get(
            '/api/test?view=staff',
            headers={'x-test-user': 'owner-a', 'x-branch-id': 'branch-a'},
        ).get_json()

        self.assertEqual(first, repeated)
        self.assertEqual(first['user_id'], 'owner-a')
        self.assertEqual(other_user['user_id'], 'owner-b')
        self.assertEqual(other_branch['branch_id'], 'branch-b')
        self.assertEqual(calls['count'], 4)
        self.assertNotEqual(first['call'], other_query['call'])

    def test_runtime_and_database_namespaces_do_not_share(self):
        app, calls = self._cached_app()
        client = app.test_client()
        headers = {'x-test-user': 'owner-a', 'x-branch-id': 'branch-a'}

        production = client.get('/api/test', headers=headers).get_json()
        with patch.dict(os.environ, {
            'APP_RUNTIME': 'demo',
            'MONGODB_DB_DEMO': 'Saloon_demo',
            'VERCEL_ENV': 'preview',
        }, clear=False):
            demo = client.get('/api/test', headers=headers).get_json()

        self.assertEqual(calls['count'], 2)
        self.assertNotEqual(production['call'], demo['call'])

    def test_unknown_runtime_bypasses_cache(self):
        app, calls = self._cached_app()
        client = app.test_client()
        headers = {'x-test-user': 'owner-a'}
        with patch.dict(os.environ, {'APP_RUNTIME': 'unknown'}, clear=False):
            first = client.get('/api/test', headers=headers).get_json()
            second = client.get('/api/test', headers=headers).get_json()
        self.assertEqual(calls['count'], 2)
        self.assertNotEqual(first['call'], second['call'])

    def test_successful_resource_write_invalidates_cached_resource(self):
        app = Flask('phase5-resource-invalidation')
        app.after_request(redis_cache.invalidate_cache_after_mutation)
        calls = {'count': 0}

        @redis_cache.cache_response(ttl=300)
        def products(current_user=None):
            calls['count'] += 1
            return jsonify({'call': calls['count']})

        @app.route('/api/products', methods=['GET', 'POST'])
        def products_route():
            if request.method == 'POST':
                return jsonify({'created': True}), 201
            return products(current_user={'user_id': 'owner-a', 'role': 'owner'})

        client = app.test_client()
        self.assertEqual(client.get('/api/products').get_json()['call'], 1)
        self.assertEqual(client.get('/api/products').get_json()['call'], 1)
        self.assertEqual(client.post('/api/products').status_code, 201)
        self.assertEqual(client.get('/api/products').get_json()['call'], 2)

    def test_failed_write_does_not_invalidate(self):
        app = Flask('phase5-failed-write')
        app.after_request(redis_cache.invalidate_cache_after_mutation)
        calls = {'count': 0}

        @redis_cache.cache_response(ttl=300)
        def products(current_user=None):
            calls['count'] += 1
            return jsonify({'call': calls['count']})

        @app.route('/api/products', methods=['GET', 'POST'])
        def products_route():
            if request.method == 'POST':
                return jsonify({'error': 'invalid'}), 400
            return products(current_user={'user_id': 'owner-a', 'role': 'owner'})

        client = app.test_client()
        self.assertEqual(client.get('/api/products').get_json()['call'], 1)
        self.assertEqual(client.post('/api/products').status_code, 400)
        self.assertEqual(client.get('/api/products').get_json()['call'], 1)

    def test_bill_write_invalidates_dashboard_and_product_cache(self):
        self.assertEqual(
            redis_cache.cache_namespaces_for_mutation('/api/bills/123/checkout'),
            ['/api/dashboard', '/api/products'],
        )

    def test_irrelevant_write_does_not_flush_dashboard(self):
        self.assertEqual(
            redis_cache.cache_namespaces_for_mutation('/api/auth/switch-branch'),
            [],
        )
        self.assertEqual(
            redis_cache.cache_namespaces_for_mutation('/api/notifications/resolve'),
            [],
        )

    def test_redis_invalidation_uses_scan_not_keys(self):
        namespace = redis_cache._runtime_namespace()
        matching = f'cache:v2:{namespace}:/api/products:one'
        unrelated = f'cache:v2:{namespace}:/api/services:two'

        class FakeRedis:
            def __init__(self):
                self.values = {matching, unrelated}
                self.patterns = []

            def scan_iter(self, match=None, count=None):
                self.patterns.append((match, count))
                prefix = match.rstrip('*')
                return iter([key for key in self.values if key.startswith(prefix)])

            def delete(self, *keys):
                removed = 0
                for key in keys:
                    if key in self.values:
                        self.values.remove(key)
                        removed += 1
                return removed

            def keys(self, *_args, **_kwargs):
                raise AssertionError('Redis KEYS must not be used')

        fake = FakeRedis()
        redis_cache.redis_client = fake
        redis_cache._redis_initialization_attempted = True
        removed = redis_cache.clear_cache('/api/products')
        self.assertEqual(removed, 1)
        self.assertNotIn(matching, fake.values)
        self.assertIn(unrelated, fake.values)
        self.assertEqual(fake.patterns[0][1], 100)

    def test_no_store_response_is_not_cached(self):
        app = Flask('phase5-no-store')
        calls = {'count': 0}

        @app.get('/api/private')
        @redis_cache.cache_response(ttl=300)
        def private():
            calls['count'] += 1
            response = jsonify({'call': calls['count']})
            response.headers['Cache-Control'] = 'no-store'
            return response

        client = app.test_client()
        self.assertEqual(client.get('/api/private').get_json()['call'], 1)
        self.assertEqual(client.get('/api/private').get_json()['call'], 2)

    def test_cache_stats_do_not_expose_cache_keys(self):
        app, _calls = self._cached_app()
        app.test_client().get('/api/test', headers={'x-test-user': 'owner-a'})
        stats = redis_cache.get_cache_stats()
        self.assertEqual(stats['size'], 1)
        self.assertRegex(stats['entries'][0], r'^[0-9a-f]{12}$')
        self.assertNotIn('/api/test', stats['entries'][0])

    def test_source_does_not_log_redis_url(self):
        source = Path(__file__).with_name('utils').joinpath('redis_cache.py').read_text(
            encoding='utf-8'
        )
        self.assertNotIn('Redis connected successfully: {redis_url}', source)
        self.assertNotIn('redis_client.keys(', source)


if __name__ == '__main__':
    unittest.main()
