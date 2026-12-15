import os
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from bson import ObjectId
from flask import Flask

os.environ.setdefault('APP_RUNTIME', 'production')
os.environ.setdefault('JWT_SECRET', 'branch-password-management-test-secret')

from routes import branch_routes


class BranchStaffPasswordManagementTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.branch_id = ObjectId()
        self.branch = SimpleNamespace(
            id=self.branch_id,
            name='DLF',
            is_active=True,
            staff_login_password_hash='old-branch-hash',
        )
        self.owner = SimpleNamespace(password_hash='owner-hash')
        self.current_user = {
            'user_id': str(ObjectId()),
            'name': 'Test Owner',
            'role': 'owner',
        }

    def _branch_model(self):
        model = MagicMock()
        model.objects.return_value.first.return_value = self.branch
        return model

    def _owner_model(self):
        model = MagicMock()
        model.objects.return_value.only.return_value.first.return_value = self.owner
        return model

    def _update(self, body):
        persist = MagicMock(
            return_value=datetime(2026, 12, 15, 10, 0, 0)
        )
        with self.app.test_request_context(
            f'/api/branches/{self.branch_id}/staff-login-password',
            method='PUT',
            json=body,
        ):
            with patch.multiple(
                branch_routes,
                Branch=self._branch_model(),
                Owner=self._owner_model(),
                get_demo_branch_for_user=MagicMock(return_value=None),
                is_demo_branch=MagicMock(return_value=False),
                verify_password=MagicMock(return_value=True),
                hash_password=MagicMock(return_value='new-secure-hash'),
                _persist_branch_staff_password_change=persist,
            ):
                result = branch_routes.update_staff_login_password.__wrapped__(
                    str(self.branch_id),
                    current_user=self.current_user,
                )
                return result, persist

    def test_owner_can_change_one_branch_password_without_returning_secrets(self):
        result, persist = self._update({
            'owner_password': 'OwnerPassword123',
            'password': 'BranchPassword123',
            'confirm_password': 'BranchPassword123',
        })

        response, status = result if isinstance(result, tuple) else (result, 200)
        payload = response.get_json()

        self.assertEqual(status, 200)
        self.assertEqual(payload['branch']['id'], str(self.branch_id))
        self.assertTrue(payload['branch']['password_configured'])
        self.assertNotIn('new-secure-hash', str(payload))
        self.assertNotIn('BranchPassword123', str(payload))
        persist.assert_called_once_with(
            self.branch,
            'new-secure-hash',
            self.current_user,
        )

    def test_incorrect_owner_password_is_rejected_without_writing(self):
        with self.app.test_request_context(
            f'/api/branches/{self.branch_id}/staff-login-password',
            method='PUT',
            json={
                'owner_password': 'wrong-password',
                'password': 'BranchPassword123',
                'confirm_password': 'BranchPassword123',
            },
        ):
            persist = MagicMock()
            with patch.multiple(
                branch_routes,
                Branch=self._branch_model(),
                Owner=self._owner_model(),
                get_demo_branch_for_user=MagicMock(return_value=None),
                is_demo_branch=MagicMock(return_value=False),
                verify_password=MagicMock(return_value=False),
                _persist_branch_staff_password_change=persist,
            ):
                response, status = branch_routes.update_staff_login_password.__wrapped__(
                    str(self.branch_id),
                    current_user=self.current_user,
                )

        self.assertEqual(status, 401)
        self.assertEqual(response.get_json()['error'], 'Current Owner password is incorrect')
        persist.assert_not_called()

    def test_mismatched_or_short_password_is_rejected(self):
        for password, confirmation, expected in (
            ('short', 'short', 'at least 8 characters'),
            ('BranchPassword123', 'DifferentPassword123', 'do not match'),
        ):
            result, persist = self._update({
                'owner_password': 'OwnerPassword123',
                'password': password,
                'confirm_password': confirmation,
            })
            response, status = result
            self.assertEqual(status, 400)
            self.assertIn(expected, response.get_json()['error'])
            persist.assert_not_called()

    def test_manager_is_denied_by_owner_only_decorator(self):
        with self.app.test_request_context(
            f'/api/branches/{self.branch_id}/staff-login-password',
            method='PUT',
        ):
            with patch('utils.auth.get_current_user', return_value={
                'user_id': str(ObjectId()),
                'role': 'manager',
            }):
                response, status = branch_routes.update_staff_login_password(
                    str(self.branch_id)
                )

        self.assertEqual(status, 403)
        self.assertEqual(response.get_json()['error'], 'Insufficient permissions')

    def test_demo_owner_is_rejected_without_writing(self):
        with self.app.test_request_context(
            f'/api/branches/{self.branch_id}/staff-login-password',
            method='PUT',
            json={
                'owner_password': 'OwnerPassword123',
                'password': 'BranchPassword123',
                'confirm_password': 'BranchPassword123',
            },
        ):
            persist = MagicMock()
            with patch.multiple(
                branch_routes,
                get_demo_branch_for_user=MagicMock(return_value=self.branch),
                _persist_branch_staff_password_change=persist,
            ):
                response, status = branch_routes.update_staff_login_password.__wrapped__(
                    str(self.branch_id),
                    current_user=self.current_user,
                )

        self.assertEqual(status, 403)
        self.assertEqual(response.get_json()['error'], 'Demo account is restricted')
        persist.assert_not_called()

    def test_persistence_audit_contains_metadata_but_no_password_material(self):
        database = MagicMock()
        collection = MagicMock()
        audit_collection = MagicMock()
        collection.update_one.return_value.matched_count = 1
        database.__getitem__.return_value = audit_collection

        with patch.object(branch_routes.Branch, '_get_db', return_value=database), \
                patch.object(branch_routes.Branch, '_get_collection', return_value=collection):
            branch_routes._persist_branch_staff_password_change(
                self.branch,
                'new-secure-hash',
                self.current_user,
            )

        update_document = collection.update_one.call_args.args[1]
        self.assertEqual(
            update_document['$set']['staff_login_password_hash'],
            'new-secure-hash',
        )
        audit_document = audit_collection.insert_one.call_args.args[0]
        self.assertEqual(audit_document['branch'], self.branch_id)
        self.assertEqual(audit_document['changed_by_role'], 'owner')
        self.assertNotIn('password_hash', audit_document)
        self.assertNotIn('staff_login_password_hash', audit_document)
        self.assertNotIn('new-secure-hash', str(audit_document))

    def test_status_returns_only_boolean_configuration_state(self):
        configured = SimpleNamespace(
            id=ObjectId(), name='DLF', staff_login_password_hash='secret-hash'
        )
        unconfigured = SimpleNamespace(
            id=ObjectId(), name='Main Road', staff_login_password_hash=None
        )
        model = MagicMock()
        model.objects.return_value.only.return_value.order_by.return_value = [
            configured, unconfigured,
        ]

        with self.app.test_request_context(
            '/api/branches/staff-login-password-status', method='GET'
        ):
            with patch.multiple(
                branch_routes,
                Branch=model,
                get_demo_branch_for_user=MagicMock(return_value=None),
                is_demo_branch=MagicMock(return_value=False),
            ):
                response = branch_routes.get_staff_login_password_status.__wrapped__(
                    current_user=self.current_user
                )

        payload = response.get_json()
        self.assertEqual(payload['branches'][0]['name'], 'DLF')
        self.assertTrue(payload['branches'][0]['password_configured'])
        self.assertFalse(payload['branches'][1]['password_configured'])
        self.assertNotIn('secret-hash', str(payload))


if __name__ == '__main__':
    unittest.main()
