"""Safety and output tests for the read-only Phase 4 index auditor."""

import ast
import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault('APP_RUNTIME', 'production')
os.environ.setdefault('JWT_SECRET', 'synthetic-phase4-performance-secret')

from tools import analyze_query_indexes as audit  # noqa: E402
from utils.env_config import RuntimeConfigurationError  # noqa: E402


class Phase4DatabasePerformanceTests(unittest.TestCase):
    def test_explain_summary_contains_only_sanitized_statistics(self):
        explain = {
            'queryPlanner': {
                'winningPlan': {
                    'stage': 'FETCH',
                    'inputStage': {
                        'stage': 'IXSCAN',
                        'indexName': 'branch_1_bill_date_-1',
                    },
                },
            },
            'executionStats': {
                'nReturned': 25,
                'totalDocsExamined': 30,
                'totalKeysExamined': 30,
                'executionTimeMillis': 4,
            },
        }

        result = audit.summarize_explain('bill_history', 'bills', explain)

        self.assertEqual(result['indexes'], ['branch_1_bill_date_-1'])
        self.assertEqual(result['stages'], ['FETCH', 'IXSCAN'])
        self.assertEqual(result['docs_per_result'], 1.2)
        self.assertFalse(result['collection_scan'])
        serialized = str(result)
        self.assertNotIn('filter', serialized)
        self.assertNotIn('ObjectId', serialized)

    def test_collection_scan_is_reported_without_query_values(self):
        result = audit.summarize_explain(
            'customer_list',
            'customers',
            {
                'queryPlanner': {'winningPlan': {'stage': 'COLLSCAN'}},
                'executionStats': {
                    'nReturned': 100,
                    'totalDocsExamined': 18000,
                    'totalKeysExamined': 0,
                    'executionTimeMillis': 80,
                },
            },
        )
        self.assertTrue(result['collection_scan'])
        self.assertEqual(result['docs_per_result'], 180.0)

    def test_main_fails_closed_outside_demo_runtime(self):
        with patch.object(audit, 'get_app_runtime', return_value='production'):
            with self.assertRaises(RuntimeConfigurationError):
                audit.main()

    def test_main_fails_closed_for_non_demo_database(self):
        with patch.object(audit, 'get_app_runtime', return_value='demo'), patch.object(
            audit, 'get_mongodb_db', return_value='Saloon_prod'
        ):
            with self.assertRaises(RuntimeConfigurationError):
                audit.main()

    def test_auditor_source_contains_no_database_write_operations(self):
        path = Path(audit.__file__)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        forbidden = {
            'create_index', 'drop_index', 'insert_one', 'insert_many',
            'update_one', 'update_many', 'delete_one', 'delete_many', 'replace_one',
        }
        calls = {
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        }
        self.assertTrue(forbidden.isdisjoint(calls), calls & forbidden)

    def test_local_audit_environment_filename_is_git_ignored_by_policy(self):
        gitignore = Path(__file__).parents[1] / '.gitignore'
        content = gitignore.read_text(encoding='utf-8')
        self.assertIn('.env*', content)
        self.assertEqual(audit.LOCAL_AUDIT_ENV.name, '.env.phase4.local')

    def test_audit_uses_execution_stats_and_never_returns_filters(self):
        database = MagicMock()
        database.__getitem__.side_effect = lambda name: {
            'branches': MagicMock(find_one=MagicMock(return_value={'_id': 'branch'})),
            'offer_campaigns': MagicMock(find_one=MagicMock(return_value={'_id': 'campaign'})),
        }.get(name, MagicMock())
        database.command.return_value = {
            'queryPlanner': {'winningPlan': {'stage': 'IXSCAN', 'indexName': 'safe_index'}},
            'executionStats': {
                'nReturned': 1,
                'totalDocsExamined': 1,
                'totalKeysExamined': 1,
                'executionTimeMillis': 1,
            },
        }

        results = audit.audit_demo_database(database)

        self.assertEqual(len(results), len(audit.QUERY_SPECS))
        self.assertTrue(all('filter' not in row for row in results))
        self.assertTrue(all('query' in row for row in results))
        for call in database.command.call_args_list:
            self.assertEqual(call.kwargs.get('verbosity'), 'executionStats')


if __name__ == '__main__':
    unittest.main()
