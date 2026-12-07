"""Customer follow-up workflow tests with isolated MongoDB and no external I/O."""
import os
import unittest
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import mongomock
from flask import Flask
from mongoengine import connect, disconnect

os.environ.setdefault('APP_RUNTIME', 'production')
os.environ.setdefault('JWT_SECRET', 'synthetic-followup-test-jwt-secret')

from models import (
    Bill,
    BillItemEmbedded,
    Branch,
    CampaignWhatsAppRecipient,
    Customer,
    CustomerFollowUp,
    CustomerFollowUpReasonAudit,
    Invoice,
    OfferCampaign,
)
from routes import customer_followup_routes as routes
from routes.campaign_routes import _campaign_first_name
from utils import auth as auth_utils
from utils.campaign_whatsapp import (
    CAMPAIGN_TEMPLATE_LANGUAGE,
    FOLLOWUP_CAMPAIGN_TEMPLATE_NAME,
    expire_ambiguous_recipient_claims,
    set_recipient_status,
    update_campaign_recipient_status,
    validate_campaign_template,
)
from utils.customer_followup import (
    completed_visit_history,
    mark_return_for_finalized_invoice,
)
from utils.meta_whatsapp_service import (
    MetaWhatsAppService,
    SALON_PRODUCTION_PHONE_NUMBER_ID,
    SALON_PRODUCTION_WABA_ID,
)


OWNER = {
    'role': 'owner',
    'user_type': 'owner',
    'user_id': '000000000000000000000001',
    'name': 'Test Owner',
}
ENV = {
    'APP_RUNTIME': 'production',
    'JWT_SECRET': 'synthetic-followup-test-jwt-secret',
    'WHATSAPP_PRODUCTION_SEND_ENABLED': 'true',
    'WHATSAPP_CAMPAIGN_SEND_ENABLED': 'true',
    'META_GRAPH_API_VERSION': 'v26.0',
    'META_WA_ACCESS_TOKEN': 'synthetic-followup-token',
    'META_WA_PHONE_NUMBER_ID': SALON_PRODUCTION_PHONE_NUMBER_ID,
    'META_WA_BUSINESS_ACCOUNT_ID': SALON_PRODUCTION_WABA_ID,
    'META_WA_APP_SECRET': 'synthetic-followup-secret',
    'META_WA_WEBHOOK_VERIFY_TOKEN': 'synthetic-followup-verify-token',
}
APPROVED_TEMPLATE = {
    'name': FOLLOWUP_CAMPAIGN_TEMPLATE_NAME,
    'language': CAMPAIGN_TEMPLATE_LANGUAGE,
    'status': 'APPROVED',
    'category': 'MARKETING',
    'components': [{
        'type': 'BODY',
        'text': 'Hi {{1}}, we would love to welcome you back.',
    }],
}


class FakeResponse:
    status_code = 200
    headers = {}

    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


class CustomerFollowUpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        disconnect()
        connect(
            'customer_followup_test',
            host='mongodb://localhost',
            mongo_client_class=mongomock.MongoClient,
        )

    @classmethod
    def tearDownClass(cls):
        disconnect()

    def setUp(self):
        for model in (
            CampaignWhatsAppRecipient,
            CustomerFollowUpReasonAudit,
            CustomerFollowUp,
            OfferCampaign,
            Invoice,
            Bill,
            Customer,
            Branch,
        ):
            model.drop_collection()
        self.branch = Branch(name='Main Road').save()
        self.other_branch = Branch(name='DLF').save()
        app = Flask(__name__)
        app.register_blueprint(
            routes.customer_followup_bp,
            url_prefix='/api/customer-followups',
        )
        self.client = app.test_client()
        self.auth = patch.object(auth_utils, 'get_current_user', return_value=OWNER)
        self.auth.start()
        self.addCleanup(self.auth.stop)
        self.headers = {'X-Branch-Id': str(self.branch.id)}

    def customer(self, index, *, branch=None, consent=True, first_name='Priya', mobile=None):
        return Customer(
            mobile=mobile or f'987650{index:04d}',
            first_name=first_name,
            branch=branch or self.branch,
            whatsapp_consent=consent,
        ).save()

    def visit(
        self,
        customer,
        days_ago,
        *,
        booking_status='service-completed',
        payment_mode='upi',
        deleted=False,
        invoice_status='finalized',
        service_name='Hair Spa',
    ):
        visited_at = datetime.utcnow() - timedelta(days=days_ago)
        bill = Bill(
            bill_number=f'B-{uuid.uuid4().hex[:12]}',
            customer=customer,
            branch=customer.branch,
            bill_date=visited_at,
            final_amount=750,
            payment_mode=payment_mode,
            booking_status=booking_status,
            is_deleted=deleted,
            items=[BillItemEmbedded(
                item_type='service',
                name=service_name,
                price=750,
                total=750,
            )],
        ).save()
        invoice = None
        if invoice_status is not None:
            invoice = Invoice(
                bill=bill,
                invoice_number=f'INV-{uuid.uuid4().hex[:12]}',
                customer=customer,
                branch=customer.branch,
                invoice_data={'total': 750},
                generated_at=visited_at,
                invoice_status=invoice_status,
                finalized_at=(visited_at if invoice_status == 'finalized' else None),
            ).save()
            bill.update(set__invoice=invoice)
            bill.reload()
        return bill, invoice

    def campaign_records(self, customer, *, status='queued', message_id=None):
        campaign = OfferCampaign(
            name='Follow-Up',
            message_text='Customer inactivity follow-up',
            filter_type='customer_followup',
            campaign_type='followup',
            branch=customer.branch,
            client_request_id=str(uuid.uuid4()),
            request_hash='a' * 64,
            template_name=FOLLOWUP_CAMPAIGN_TEMPLATE_NAME,
            language_code=CAMPAIGN_TEMPLATE_LANGUAGE,
            requested_count=1,
            eligible_count=1,
            status='queued',
        ).save()
        follow_up = CustomerFollowUp(
            customer=customer,
            branch=customer.branch,
            campaign=campaign,
            client_request_id=campaign.client_request_id,
            reference_last_visit_at=datetime.utcnow() - timedelta(days=30),
            channel='whatsapp',
            followup_status=status,
            template_name=FOLLOWUP_CAMPAIGN_TEMPLATE_NAME,
            language_code=CAMPAIGN_TEMPLATE_LANGUAGE,
            meta_message_id=message_id,
        ).save()
        recipient = CampaignWhatsAppRecipient(
            campaign=campaign,
            customer=customer,
            branch=customer.branch,
            follow_up=follow_up,
            waba_id=SALON_PRODUCTION_WABA_ID,
            phone_number_id=SALON_PRODUCTION_PHONE_NUMBER_ID,
            template_name=FOLLOWUP_CAMPAIGN_TEMPLATE_NAME,
            language_code=CAMPAIGN_TEMPLATE_LANGUAGE,
            normalized_recipient='919876543210',
            status=status,
            meta_message_id=message_id,
        ).save()
        follow_up.update(set__campaign_recipient=recipient)
        return campaign, follow_up, recipient

    def test_inactivity_thresholds_use_only_completed_finalized_visits(self):
        expected_by_threshold = {
            7: {'Day8', 'Day16', 'Day31', 'Day61', 'Day91'},
            15: {'Day16', 'Day31', 'Day61', 'Day91'},
            30: {'Day31', 'Day61', 'Day91'},
            60: {'Day61', 'Day91'},
            90: {'Day91'},
        }
        for days in (8, 16, 31, 61, 91):
            customer = self.customer(days, first_name=f'Day{days}')
            self.visit(customer, days)

        pending = self.customer(200, first_name='PendingInvoice')
        self.visit(pending, 120, invoice_status='awaiting_customer_confirmation')
        cancelled = self.customer(201, first_name='Cancelled')
        self.visit(cancelled, 120, booking_status='cancelled')
        deleted = self.customer(202, first_name='Deleted')
        self.visit(deleted, 120, deleted=True)

        for threshold, expected in expected_by_threshold.items():
            response = self.client.get(
                f'/api/customer-followups/?min_days={threshold}',
                headers=self.headers,
            )
            self.assertEqual(response.status_code, 200, response.get_json())
            names = {row['customer_name'] for row in response.get_json()['customers']}
            self.assertEqual(names, expected)

    def test_branch_scope_search_filters_and_metrics_do_not_leak(self):
        main = self.customer(1, first_name='Main Customer')
        other = self.customer(2, branch=self.other_branch, first_name='DLF Customer')
        self.visit(main, 40)
        self.visit(other, 40)
        follow_up = CustomerFollowUp(
            customer=main,
            branch=self.branch,
            client_request_id=str(uuid.uuid4()),
            reference_last_visit_at=datetime.utcnow() - timedelta(days=40),
            channel='whatsapp',
            followup_status='delivered',
            followup_sent_at=datetime.utcnow() - timedelta(days=2),
            delivered_at=datetime.utcnow() - timedelta(days=2),
        ).save()

        response = self.client.get(
            '/api/customer-followups/?min_days=30&search=Main&consent=true',
            headers=self.headers,
        )
        body = response.get_json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual(body['total'], 1)
        self.assertEqual(body['customers'][0]['customer_id'], str(main.id))
        self.assertEqual(body['metrics']['delivered'], 1)
        self.assertEqual(body['metrics']['rate_denominators'], {
            'delivery': 'delivered / sent',
            'read': 'read / delivered',
            'return_conversion': 'returned / delivered',
        })
        self.assertEqual(follow_up.branch.id, self.branch.id)

    def test_list_paginates_in_mongodb_and_preserves_full_total(self):
        customers = [
            self.customer(30 + index, first_name=f'Customer {index}')
            for index in range(5)
        ]
        for customer in customers:
            self.visit(customer, 40)

        first = self.client.get(
            '/api/customer-followups/?min_days=30&page=1&per_page=2',
            headers=self.headers,
        ).get_json()
        third = self.client.get(
            '/api/customer-followups/?min_days=30&page=3&per_page=2',
            headers=self.headers,
        ).get_json()

        self.assertEqual(first['total'], 5)
        self.assertEqual(first['count'], 2)
        self.assertEqual(first['metrics']['inactive'], 5)
        self.assertEqual(third['total'], 5)
        self.assertEqual(third['count'], 1)

    def test_other_branch_followup_does_not_hide_selected_branch_customer(self):
        customer = self.customer(40, first_name='Branch Safe')
        self.visit(customer, 40)
        CustomerFollowUp(
            customer=customer,
            branch=self.other_branch,
            client_request_id=str(uuid.uuid4()),
            reference_last_visit_at=datetime.utcnow() - timedelta(days=40),
            channel='whatsapp',
            followup_status='failed',
        ).save()

        response = self.client.get(
            '/api/customer-followups/?min_days=30',
            headers=self.headers,
        )
        body = response.get_json()

        self.assertEqual(response.status_code, 200, body)
        self.assertEqual(body['total'], 1)
        self.assertIsNone(body['customers'][0]['follow_up'])
        self.assertEqual(body['metrics']['failed'], 0)

    def test_reason_endpoint_keeps_current_reason_and_append_only_audit(self):
        customer = self.customer(3)
        self.visit(customer, 35)
        first = self.client.post(
            f'/api/customer-followups/customer/{customer.id}/reason',
            headers=self.headers,
            json={'reason': 'busy_schedule', 'reason_notes': 'Call next month'},
        )
        self.assertEqual(first.status_code, 200, first.get_json())
        follow_up_id = first.get_json()['follow_up']['id']
        second = self.client.post(
            f'/api/customer-followups/customer/{customer.id}/reason',
            headers=self.headers,
            json={
                'followup_id': follow_up_id,
                'reason': 'pricing_concern',
                'reason_notes': 'Asked about packages',
            },
        )
        self.assertEqual(second.status_code, 200, second.get_json())
        follow_up = CustomerFollowUp.objects(id=follow_up_id).first()
        self.assertEqual(follow_up.reason, 'pricing_concern')
        audits = list(CustomerFollowUpReasonAudit.objects(follow_up=follow_up).order_by('created_at'))
        self.assertEqual([item.reason for item in audits], ['busy_schedule', 'pricing_concern'])
        self.assertEqual(audits[1].previous_reason, 'busy_schedule')

    def test_template_is_fixed_approved_marketing_text_only(self):
        self.assertTrue(validate_campaign_template(APPROVED_TEMPLATE, 'followup', None))
        for mutation in (
            {**APPROVED_TEMPLATE, 'status': 'PENDING'},
            {**APPROVED_TEMPLATE, 'category': 'UTILITY'},
            {**APPROVED_TEMPLATE, 'name': 'arbitrary_template'},
            {
                **APPROVED_TEMPLATE,
                'components': [
                    {'type': 'HEADER', 'format': 'IMAGE'},
                    *APPROVED_TEMPLATE['components'],
                ],
            },
        ):
            self.assertFalse(validate_campaign_template(mutation, 'followup', None))

    def test_template_payload_has_only_first_name_and_safe_fallback(self):
        captured = []

        def request_func(method, url, **kwargs):
            captured.append(kwargs['json'])
            return FakeResponse({'messages': [{'id': f'wamid.{len(captured)}'}]})

        with patch.dict(os.environ, ENV, clear=True):
            service = MetaWhatsAppService(production=True, request_func=request_func)
            service.send_template(
                '919876543210',
                FOLLOWUP_CAMPAIGN_TEMPLATE_NAME,
                CAMPAIGN_TEMPLATE_LANGUAGE,
                body_parameters=['Priya'],
            )
        template = captured[0]['template']
        self.assertEqual(template['name'], FOLLOWUP_CAMPAIGN_TEMPLATE_NAME)
        self.assertEqual(template['language'], {'code': 'en_US'})
        self.assertEqual(template['components'], [{
            'type': 'body',
            'parameters': [{'type': 'text', 'text': 'Priya'}],
        }])
        self.assertEqual(
            _campaign_first_name(SimpleNamespace(customer=SimpleNamespace(first_name=''))),
            'Customer',
        )

    def test_send_rejects_sms_arbitrary_template_and_unapproved_template(self):
        customer = self.customer(4)
        self.visit(customer, 30)
        request_id = str(uuid.uuid4())
        with patch.dict(os.environ, ENV, clear=True):
            sms = self.client.post(
                '/api/customer-followups/send',
                headers={**self.headers, 'Idempotency-Key': request_id},
                json={'customer_ids': [str(customer.id)], 'channel': 'sms'},
            )
            arbitrary = self.client.post(
                '/api/customer-followups/send',
                headers={**self.headers, 'Idempotency-Key': str(uuid.uuid4())},
                json={
                    'customer_ids': [str(customer.id)],
                    'template_name': 'another_template',
                },
            )
            service = MagicMock(unsafe=True)
            service.assert_configured = MagicMock()
            service.access_token = 'synthetic-followup-token'
            service.business_account_id = SALON_PRODUCTION_WABA_ID
            service.phone_number_id = SALON_PRODUCTION_PHONE_NUMBER_ID
            service.get_sender.return_value = {'phone_status': 'CONNECTED'}
            service.get_templates.return_value = [{**APPROVED_TEMPLATE, 'status': 'PENDING'}]
            with patch.object(routes, 'MetaWhatsAppService', return_value=service):
                pending = self.client.post(
                    '/api/customer-followups/send',
                    headers={**self.headers, 'Idempotency-Key': str(uuid.uuid4())},
                    json={'customer_ids': [str(customer.id)]},
                )
        self.assertEqual(sms.status_code, 422)
        self.assertEqual(arbitrary.status_code, 422)
        self.assertEqual(pending.status_code, 422)
        self.assertEqual(pending.get_json()['error_code'], 'followup_template_not_active')
        self.assertEqual(OfferCampaign.objects.count(), 0)

    def test_send_classifies_consent_phone_cooldown_and_is_idempotent(self):
        eligible = self.customer(5, first_name='Eligible')
        no_consent = self.customer(6, consent=False, first_name='No Consent')
        invalid = self.customer(7, mobile='12345', first_name='Invalid Phone')
        for customer in (eligible, no_consent, invalid):
            self.visit(customer, 30)
        service = MagicMock(unsafe=True)
        service.assert_configured = MagicMock()
        service.access_token = 'synthetic-followup-token'
        service.business_account_id = SALON_PRODUCTION_WABA_ID
        service.phone_number_id = SALON_PRODUCTION_PHONE_NUMBER_ID
        service.get_sender.return_value = {'phone_status': 'CONNECTED'}
        service.get_templates.return_value = [APPROVED_TEMPLATE]
        request_id = str(uuid.uuid4())
        first_batch = {
            'processed': True,
            'batch_size': 20,
            'claimed_count': 0,
            'accepted_in_batch': 0,
            'failed_in_batch': 0,
            'unknown_in_batch': 0,
            'paused': False,
            'deferred': False,
        }
        with patch.dict(os.environ, ENV, clear=True), patch.object(
            routes, 'MetaWhatsAppService', return_value=service
        ), patch.object(
            routes,
            'reserve_campaign_recipients',
            return_value={'created_count': 1, 'duplicate_count': 0},
        ), patch.object(routes, '_process_campaign_batch', return_value=first_batch):
            response = self.client.post(
                '/api/customer-followups/send',
                headers={**self.headers, 'Idempotency-Key': request_id},
                json={'customer_ids': [
                    str(eligible.id), str(no_consent.id), str(invalid.id),
                ]},
            )
            duplicate = self.client.post(
                '/api/customer-followups/send',
                headers={**self.headers, 'Idempotency-Key': request_id},
                json={'customer_ids': [
                    str(eligible.id), str(no_consent.id), str(invalid.id),
                ]},
            )
        self.assertEqual(response.status_code, 202, response.get_json())
        self.assertEqual(duplicate.status_code, 200, duplicate.get_json())
        self.assertTrue(duplicate.get_json()['duplicate'])
        campaign = OfferCampaign.objects.first()
        self.assertEqual(campaign.campaign_type, 'followup')
        self.assertEqual(campaign.eligible_count, 1)
        self.assertEqual(campaign.excluded_no_consent, 1)
        self.assertEqual(campaign.excluded_invalid_phone, 1)
        self.assertEqual(CustomerFollowUp.objects.count(), 1)

    def test_queue_and_webhook_statuses_mirror_monotonically(self):
        customer = self.customer(8)
        _, follow_up, recipient = self.campaign_records(customer)
        set_recipient_status(recipient, 'accepted', message_id='wamid.followup.1')
        follow_up.reload()
        self.assertEqual(follow_up.followup_status, 'accepted')
        self.assertIsNotNone(follow_up.followup_sent_at)

        self.assertTrue(update_campaign_recipient_status(
            'wamid.followup.1',
            'delivered',
            account={
                'waba_id': SALON_PRODUCTION_WABA_ID,
                'phone_number_id': SALON_PRODUCTION_PHONE_NUMBER_ID,
            },
        ))
        self.assertTrue(update_campaign_recipient_status(
            'wamid.followup.1',
            'read',
            account={
                'waba_id': SALON_PRODUCTION_WABA_ID,
                'phone_number_id': SALON_PRODUCTION_PHONE_NUMBER_ID,
            },
        ))
        self.assertFalse(update_campaign_recipient_status('wamid.followup.1', 'sent'))
        follow_up.reload()
        self.assertEqual(follow_up.followup_status, 'read')
        self.assertIsNotNone(follow_up.delivered_at)
        self.assertIsNotNone(follow_up.read_at)

    def test_delayed_failure_and_expired_claim_mirror_to_followup(self):
        failed_customer = self.customer(9)
        _, failed_follow_up, _ = self.campaign_records(
            failed_customer,
            status='accepted',
            message_id='wamid.followup.failed',
        )
        self.assertTrue(update_campaign_recipient_status(
            'wamid.followup.failed',
            'failed',
            error_code='131049',
            error_message='Frequency cap',
        ))
        failed_follow_up.reload()
        self.assertEqual(failed_follow_up.followup_status, 'failed')
        self.assertEqual(failed_follow_up.failure_code, '131049')

        unknown_customer = self.customer(10)
        campaign, unknown_follow_up, recipient = self.campaign_records(
            unknown_customer,
            status='processing',
        )
        recipient.update(set__lease_expires_at=datetime.utcnow() - timedelta(seconds=1))
        self.assertEqual(expire_ambiguous_recipient_claims(campaign), 1)
        unknown_follow_up.reload()
        self.assertEqual(unknown_follow_up.followup_status, 'unknown')

    def test_finalized_later_visit_marks_return_but_older_visit_does_not(self):
        customer = self.customer(11)
        _, follow_up, _ = self.campaign_records(customer, status='delivered')
        sent_at = datetime.utcnow() - timedelta(days=10)
        follow_up.update(
            set__followup_sent_at=sent_at,
            set__delivered_at=sent_at,
        )
        old_bill, old_invoice = self.visit(customer, 20)
        self.assertFalse(mark_return_for_finalized_invoice(old_invoice, old_bill))
        new_bill, new_invoice = self.visit(customer, 2)
        self.assertTrue(mark_return_for_finalized_invoice(new_invoice, new_bill))
        follow_up.reload()
        self.assertEqual(follow_up.return_invoice.id, new_invoice.id)
        self.assertIsNotNone(follow_up.returned_at)

    def test_completed_history_lists_services_and_excludes_cancelled(self):
        customer = self.customer(12)
        self.visit(customer, 10, service_name='Hair Cut')
        self.visit(customer, 5, booking_status='cancelled', service_name='Do Not Count')
        history = completed_visit_history(self.branch, OWNER, [customer.id])
        self.assertEqual(len(history[str(customer.id)]), 1)
        self.assertEqual(history[str(customer.id)][0]['services'], ['Hair Cut'])


if __name__ == '__main__':
    unittest.main()
