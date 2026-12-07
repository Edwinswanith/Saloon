"""Branch-scoped customer inactivity and WhatsApp follow-up APIs."""

import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta

from bson import ObjectId
from flask import Blueprint, jsonify, request
from mongoengine import Q
from mongoengine.errors import NotUniqueError

from models import (
    CampaignWhatsAppRecipient,
    Customer,
    CustomerFollowUp,
    CustomerFollowUpReasonAudit,
    OfferCampaign,
)
from routes.campaign_routes import _campaign_summary, _process_campaign_batch
from utils.auth import require_role
from utils.branch_filter import (
    apply_branch_scope,
    get_selected_branch,
    is_demo_branch,
)
from utils.campaign_whatsapp import (
    CAMPAIGN_TEMPLATE_LANGUAGE,
    FOLLOWUP_CAMPAIGN_TEMPLATE_NAME,
    campaign_flag_enabled,
    normalize_indian_campaign_phone,
    refresh_campaign_aggregates,
    reserve_campaign_recipients,
    validate_campaign_template,
)
from utils.customer_followup import (
    FOLLOWUP_REASON_CODES,
    FOLLOWUP_REASON_LABELS,
    completed_visit_history,
    inactivity_snapshot,
    reconcile_followup_return,
)
from utils.env_config import RuntimeConfigurationError, get_app_runtime
from utils.meta_whatsapp_service import (
    MetaWhatsAppError,
    MetaWhatsAppService,
    sanitize_meta_error_text,
)


customer_followup_bp = Blueprint('customer_followups', __name__)
ALLOWED_INACTIVITY_DAYS = {7, 15, 30, 60, 90}
FOLLOWUP_COOLDOWN_DAYS = 7


def _iso(value):
    return value.isoformat() + ('Z' if value and value.tzinfo is None else '') if value else None


def _customer_name(customer):
    return f"{customer.first_name or ''} {customer.last_name or ''}".strip() or 'Customer'


def _safe_error(error, service=None):
    return sanitize_meta_error_text(
        str(error), getattr(service, 'access_token', '') if service else ''
    )


def _parse_date(name):
    value = str(request.args.get(name, '') or '').strip()
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except ValueError as exc:
        raise ValueError(f'{name} must use YYYY-MM-DD.') from exc


def _latest_followups(customer_ids, branch, current_user):
    if not customer_ids:
        return {}
    query = CustomerFollowUp.objects(customer__in=customer_ids)
    query = apply_branch_scope(query, branch, current_user)
    latest = {}
    for follow_up in query.order_by('-created_at'):
        key = str(follow_up.customer.id)
        if key not in latest:
            latest[key] = reconcile_followup_return(follow_up)
    return latest


def _business_status(follow_up):
    if not follow_up:
        return 'not_contacted'
    if follow_up.returned_at:
        return 'returned'
    return follow_up.followup_status or 'not_contacted'


def _followup_payload(follow_up):
    if not follow_up:
        return None
    return {
        'id': str(follow_up.id),
        'channel': follow_up.channel,
        'meta_status': follow_up.followup_status,
        'business_status': _business_status(follow_up),
        'sent_at': _iso(follow_up.followup_sent_at),
        'delivered_at': _iso(follow_up.delivered_at),
        'read_at': _iso(follow_up.read_at),
        'failed_at': _iso(follow_up.failed_at),
        'failure_code': follow_up.failure_code,
        'reason': follow_up.reason,
        'reason_label': FOLLOWUP_REASON_LABELS.get(follow_up.reason),
        'reason_notes': follow_up.reason_notes,
        'reason_recorded_by_name': follow_up.reason_recorded_by_name,
        'reason_recorded_at': _iso(follow_up.reason_recorded_at),
        'returned': bool(follow_up.returned_at),
        'returned_at': _iso(follow_up.returned_at),
        'return_invoice_id': (
            str(follow_up.return_invoice.id) if follow_up.return_invoice else None
        ),
        'return_invoice_number': (
            follow_up.return_invoice.invoice_number if follow_up.return_invoice else None
        ),
        'created_at': _iso(follow_up.created_at),
    }


def _metrics(rows):
    contacted = [row for row in rows if row['follow_up']]
    sent = [
        row for row in contacted
        if row['follow_up']['meta_status'] in (
            'accepted', 'sent', 'delivered', 'read'
        )
    ]
    delivered = [
        row for row in contacted
        if row['follow_up']['meta_status'] in ('delivered', 'read')
    ]
    read = [row for row in contacted if row['follow_up']['meta_status'] == 'read']
    failed = [row for row in contacted if row['follow_up']['meta_status'] == 'failed']
    returned = [row for row in contacted if row['follow_up']['returned']]
    return {
        'inactive': len(rows),
        'contacted': len(contacted),
        'sent': len(sent),
        'delivered': len(delivered),
        'read': len(read),
        'failed': len(failed),
        'returned': len(returned),
        'delivery_rate': round((len(delivered) / len(sent) * 100), 1) if sent else 0,
        'read_rate': round((len(read) / len(delivered) * 100), 1) if delivered else 0,
        'return_conversion_rate': round(
            (len(returned) / len(delivered) * 100), 1
        ) if delivered else 0,
        'rate_denominators': {
            'delivery': 'delivered / sent',
            'read': 'read / delivered',
            'return_conversion': 'returned / delivered',
        },
    }


@customer_followup_bp.get('')
@customer_followup_bp.get('/')
@require_role('manager', 'owner')
def list_customer_followups(current_user=None):
    try:
        branch = get_selected_branch(request, current_user)
        raw_min_days = request.args.get('min_days', '30')
        min_days = int(raw_min_days)
        if min_days not in ALLOWED_INACTIVITY_DAYS:
            return jsonify({'error': 'min_days must be 7, 15, 30, 60, or 90.'}), 400
        last_visit_from = _parse_date('last_visit_from')
        last_visit_to = _parse_date('last_visit_to')
        if last_visit_from and last_visit_to and last_visit_from > last_visit_to:
            return jsonify({'error': 'Custom date range is invalid.'}), 400

        search = str(request.args.get('search', '') or '').strip()
        query = Customer.objects(branch__ne=None, merged_into=None)
        query = apply_branch_scope(query, branch, current_user)
        if search:
            query = query.filter(
                Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
                | Q(mobile__icontains=search)
            )
        customers = list(query.order_by('first_name', 'last_name'))
        customer_ids = [customer.id for customer in customers]
        snapshots = inactivity_snapshot(branch, current_user, customer_ids)
        followups = _latest_followups(customer_ids, branch, current_user)

        consent_filter = request.args.get('consent')
        status_filter = str(request.args.get('followup_status', '') or '').strip()
        returned_filter = str(request.args.get('returned', '') or '').strip().lower()
        reason_filter = str(request.args.get('reason', '') or '').strip()
        rows = []
        for customer in customers:
            customer_id = str(customer.id)
            snapshot = snapshots.get(customer_id)
            if not snapshot or snapshot['days_since_last_visit'] < min_days:
                continue
            visit_date = snapshot['visited_at'].date()
            if last_visit_from and visit_date < last_visit_from:
                continue
            if last_visit_to and visit_date > last_visit_to:
                continue
            follow_up = followups.get(customer_id)
            business_status = _business_status(follow_up)
            if status_filter and business_status != status_filter:
                continue
            if reason_filter and (not follow_up or follow_up.reason != reason_filter):
                continue
            if returned_filter in ('yes', 'true') and not (follow_up and follow_up.returned_at):
                continue
            if returned_filter in ('no', 'false') and follow_up and follow_up.returned_at:
                continue
            if consent_filter == 'true' and customer.whatsapp_consent is not True:
                continue
            if consent_filter == 'false' and customer.whatsapp_consent is True:
                continue

            normalized_phone = normalize_indian_campaign_phone(customer.mobile)
            invoice = snapshot['invoice']
            row = {
                'customer_id': customer_id,
                'customer_name': _customer_name(customer),
                'first_name': customer.first_name or '',
                'mobile': customer.mobile,
                'last_visit_at': _iso(snapshot['visited_at']),
                'days_since_last_visit': snapshot['days_since_last_visit'],
                'last_invoice_id': str(invoice.id) if invoice else None,
                'last_invoice_number': invoice.invoice_number if invoice else None,
                'last_services': snapshot['services'],
                'last_branch': {
                    'id': str(snapshot['bill'].branch.id) if snapshot['bill'].branch else None,
                    'name': snapshot['bill'].branch.name if snapshot['bill'].branch else 'Unknown',
                },
                'whatsapp_consent': customer.whatsapp_consent is True,
                'valid_whatsapp_phone': bool(normalized_phone),
                'whatsapp_eligible': bool(
                    customer.whatsapp_consent is True and normalized_phone
                ),
                'follow_up': _followup_payload(follow_up),
            }
            rows.append(row)

        page = max(1, int(request.args.get('page', 1)))
        per_page = max(1, min(int(request.args.get('per_page', 100)), 200))
        start = (page - 1) * per_page
        paginated = rows[start:start + per_page]
        return jsonify({
            'customers': paginated,
            'count': len(paginated),
            'total': len(rows),
            'page': page,
            'per_page': per_page,
            'metrics': _metrics(rows),
            'reasons': FOLLOWUP_REASON_LABELS,
            'sms_configured': False,
        })
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception as exc:
        return jsonify({'error': 'Customer follow-up data could not be loaded.'}), 500


@customer_followup_bp.get('/template-status')
@require_role('manager', 'owner')
def followup_template_status(current_user=None):
    try:
        service = MetaWhatsAppService(production=True)
        service.assert_configured()
        template = next((
            item for item in service.get_templates(status='APPROVED')
            if item.get('name') == FOLLOWUP_CAMPAIGN_TEMPLATE_NAME
            and item.get('language') == CAMPAIGN_TEMPLATE_LANGUAGE
        ), None)
        active = validate_campaign_template(template, 'followup', None)
        return jsonify({
            'active': active,
            'template_name': FOLLOWUP_CAMPAIGN_TEMPLATE_NAME,
            'language': CAMPAIGN_TEMPLATE_LANGUAGE,
            'category': 'MARKETING',
            'message': (
                'WhatsApp follow-up template is active.' if active
                else 'WhatsApp follow-up template awaiting Meta approval.'
            ),
        })
    except Exception:
        return jsonify({
            'active': False,
            'template_name': FOLLOWUP_CAMPAIGN_TEMPLATE_NAME,
            'language': CAMPAIGN_TEMPLATE_LANGUAGE,
            'category': 'MARKETING',
            'message': 'WhatsApp follow-up template awaiting Meta approval.',
        })


def _request_hash(customer_ids, branch_id):
    canonical = json.dumps({
        'customer_ids': sorted(customer_ids),
        'branch_id': branch_id or '',
        'template_name': FOLLOWUP_CAMPAIGN_TEMPLATE_NAME,
        'language': CAMPAIGN_TEMPLATE_LANGUAGE,
        'channel': 'whatsapp',
    }, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


@customer_followup_bp.post('/send')
@require_role('manager', 'owner')
def send_customer_followups(current_user=None):
    data = request.get_json(silent=True) or {}
    branch = get_selected_branch(request, current_user)
    try:
        if get_app_runtime() != 'production' or is_demo_branch(branch):
            return jsonify({'error': 'Production follow-ups are unavailable in this runtime.'}), 403
    except RuntimeConfigurationError:
        return jsonify({'error': 'Application runtime is not configured.'}), 503
    if not campaign_flag_enabled('WHATSAPP_PRODUCTION_SEND_ENABLED'):
        return jsonify({'error': 'Production sending is disabled.'}), 403
    if not campaign_flag_enabled('WHATSAPP_CAMPAIGN_SEND_ENABLED'):
        return jsonify({'error': 'Campaign sending is disabled.'}), 403
    if data.get('channel', 'whatsapp') == 'sms':
        return jsonify({'error': 'SMS integration not configured.'}), 422
    if data.get('channel', 'whatsapp') != 'whatsapp':
        return jsonify({'error': 'Unsupported follow-up channel.'}), 422
    if data.get('template_name') not in (None, FOLLOWUP_CAMPAIGN_TEMPLATE_NAME):
        return jsonify({'error': 'The follow-up template is fixed by the server.'}), 422
    if data.get('language') not in (None, CAMPAIGN_TEMPLATE_LANGUAGE):
        return jsonify({'error': 'The follow-up language is fixed by the server.'}), 422

    request_id = str(
        request.headers.get('Idempotency-Key') or data.get('request_id') or ''
    ).strip()
    try:
        if str(uuid.UUID(request_id)) != request_id:
            raise ValueError
    except (ValueError, AttributeError):
        return jsonify({'error': 'A valid request_id is required.'}), 400
    requested_ids = data.get('customer_ids')
    if not isinstance(requested_ids, list) or not requested_ids:
        return jsonify({'error': 'Select at least one customer.'}), 400
    requested_ids = list(dict.fromkeys(str(value) for value in requested_ids))
    if any(not ObjectId.is_valid(value) for value in requested_ids):
        return jsonify({'error': 'One or more customer IDs are invalid.'}), 400

    request_hash = _request_hash(requested_ids, str(branch.id) if branch else '')
    existing = OfferCampaign.objects(client_request_id=request_id).first()
    if existing:
        if existing.request_hash != request_hash or existing.campaign_type != 'followup':
            return jsonify({'error': 'This request ID belongs to another request.'}), 409
        refresh_campaign_aggregates(existing)
        return jsonify({**_campaign_summary(existing, duplicate=True), 'duplicate': True}), 200

    customer_query = Customer.objects(id__in=requested_ids, branch__ne=None, merged_into=None)
    customers = list(apply_branch_scope(customer_query, branch, current_user))
    customer_map = {str(customer.id): customer for customer in customers}
    snapshots = inactivity_snapshot(branch, current_user, [item.id for item in customers])
    cutoff = datetime.utcnow() - timedelta(days=FOLLOWUP_COOLDOWN_DAYS)
    eligible = []
    exclusions = {
        'not_found': 0,
        'no_consent': 0,
        'invalid_phone': 0,
        'not_inactive': 0,
        'cooldown': 0,
    }
    for customer_id in requested_ids:
        customer = customer_map.get(customer_id)
        if not customer:
            exclusions['not_found'] += 1
            continue
        snapshot = snapshots.get(customer_id)
        if not snapshot or snapshot['days_since_last_visit'] < 7:
            exclusions['not_inactive'] += 1
            continue
        if customer.whatsapp_consent is not True:
            exclusions['no_consent'] += 1
            continue
        phone = normalize_indian_campaign_phone(customer.mobile)
        if not phone:
            exclusions['invalid_phone'] += 1
            continue
        recent = CustomerFollowUp.objects(
            customer=customer,
            branch=customer.branch,
            channel='whatsapp',
            created_at__gte=cutoff,
            followup_status__nin=['failed', 'unknown'],
        ).first()
        if recent:
            exclusions['cooldown'] += 1
            continue
        eligible.append((customer, phone))

    service = None
    try:
        service = MetaWhatsAppService(production=True)
        service.assert_configured()
        sender = service.get_sender()
        if sender.get('phone_status') != 'CONNECTED':
            raise MetaWhatsAppError(
                'The production WhatsApp sender is not connected.',
                http_status=503,
                code='sender_not_connected',
            )
        template = next((
            item for item in service.get_templates(status='APPROVED')
            if item.get('name') == FOLLOWUP_CAMPAIGN_TEMPLATE_NAME
            and item.get('language') == CAMPAIGN_TEMPLATE_LANGUAGE
        ), None)
        if not validate_campaign_template(template, 'followup', None):
            return jsonify({
                'error': 'Customer follow-up WhatsApp template is not active yet.',
                'error_code': 'followup_template_not_active',
            }), 422
    except MetaWhatsAppError as exc:
        return jsonify({
            'error': _safe_error(exc, service),
            'error_code': exc.code or 'followup_validation_failed',
        }), exc.http_status

    campaign = OfferCampaign(
        name=data.get('name') or 'Customer Follow-Up',
        message_text='Customer inactivity follow-up',
        filter_type='customer_followup',
        campaign_type='followup',
        branch=branch,
        client_request_id=request_id,
        request_hash=request_hash,
        template_name=FOLLOWUP_CAMPAIGN_TEMPLATE_NAME,
        language_code=CAMPAIGN_TEMPLATE_LANGUAGE,
        requested_count=len(requested_ids),
        eligible_count=len(eligible),
        excluded_count=sum(exclusions.values()),
        excluded_no_consent=exclusions['no_consent'],
        excluded_invalid_phone=exclusions['invalid_phone'],
        excluded_not_found=exclusions['not_found'],
        status='pending',
        created_by_id=str(current_user.get('user_id', '')),
        created_by_name=current_user.get('name', 'Unknown'),
    )
    try:
        campaign.save(force_insert=True)
    except NotUniqueError:
        existing = OfferCampaign.objects(client_request_id=request_id).first()
        if existing and existing.request_hash == request_hash:
            return jsonify({**_campaign_summary(existing, duplicate=True), 'duplicate': True}), 200
        return jsonify({'error': 'This request ID belongs to another request.'}), 409

    followups_by_customer = {}
    for customer, _phone in eligible:
        snapshot = snapshots[str(customer.id)]
        follow_up = CustomerFollowUp(
            customer=customer,
            branch=customer.branch,
            campaign=campaign,
            client_request_id=request_id,
            reference_last_visit_at=snapshot['visited_at'],
            reference_last_invoice=snapshot['invoice'],
            channel='whatsapp',
            followup_status='queued',
            template_name=FOLLOWUP_CAMPAIGN_TEMPLATE_NAME,
            language_code=CAMPAIGN_TEMPLATE_LANGUAGE,
            created_by=str(current_user.get('user_id', '')),
            created_by_name=current_user.get('name', 'Unknown'),
        ).save()
        followups_by_customer[str(customer.id)] = follow_up

    account = {
        'waba_id': service.business_account_id,
        'phone_number_id': service.phone_number_id,
    }
    reservation = reserve_campaign_recipients(
        campaign,
        eligible,
        None,
        account,
        followups_by_customer=followups_by_customer,
    )
    for recipient in CampaignWhatsAppRecipient.objects(campaign=campaign):
        follow_up = getattr(recipient, 'follow_up', None)
        if follow_up:
            follow_up.update(set__campaign_recipient=recipient)
    campaign.update(set__duplicate_count=reservation['duplicate_count'])
    refresh_campaign_aggregates(campaign)
    first_batch = _process_campaign_batch(str(campaign.id))
    summary = first_batch.get('campaign') or _campaign_summary(campaign)
    return jsonify({
        **summary,
        'message': 'Follow-up messages queued successfully.',
        'duplicate': False,
        'excluded_cooldown': exclusions['cooldown'],
        'excluded_not_inactive': exclusions['not_inactive'],
        'first_batch': {
            key: first_batch[key] for key in (
                'processed', 'batch_size', 'claimed_count', 'accepted_in_batch',
                'failed_in_batch', 'unknown_in_batch', 'paused', 'deferred',
            ) if key in first_batch
        },
    }), 202


@customer_followup_bp.post('/customer/<customer_id>/reason')
@require_role('manager', 'owner')
def record_followup_reason(customer_id, current_user=None):
    if not ObjectId.is_valid(customer_id):
        return jsonify({'error': 'Customer not found.'}), 404
    data = request.get_json(silent=True) or {}
    reason = str(data.get('reason', '') or '').strip()
    notes = str(data.get('reason_notes', '') or '').strip()
    if reason not in FOLLOWUP_REASON_CODES:
        return jsonify({'error': 'Select a valid follow-up reason.'}), 400
    if len(notes) > 1000:
        return jsonify({'error': 'Reason notes are too long.'}), 400
    branch = get_selected_branch(request, current_user)
    customer = apply_branch_scope(
        Customer.objects(id=customer_id), branch, current_user
    ).first()
    if not customer:
        return jsonify({'error': 'Customer not found.'}), 404
    follow_up_id = data.get('followup_id')
    follow_up = None
    if follow_up_id and ObjectId.is_valid(str(follow_up_id)):
        follow_up = apply_branch_scope(
            CustomerFollowUp.objects(id=follow_up_id, customer=customer),
            branch,
            current_user,
        ).first()
    if not follow_up:
        snapshot = inactivity_snapshot(branch, current_user, [customer.id]).get(customer_id)
        if not snapshot:
            return jsonify({'error': 'No completed customer visit was found.'}), 422
        follow_up = CustomerFollowUp(
            customer=customer,
            branch=customer.branch,
            client_request_id=str(uuid.uuid4()),
            reference_last_visit_at=snapshot['visited_at'],
            reference_last_invoice=snapshot['invoice'],
            channel='whatsapp',
            followup_status='not_contacted',
            created_by=str(current_user.get('user_id', '')),
            created_by_name=current_user.get('name', 'Unknown'),
        ).save()
    previous_reason = follow_up.reason
    previous_notes = follow_up.reason_notes
    now = datetime.utcnow()
    follow_up.update(
        set__reason=reason,
        set__reason_notes=notes or None,
        set__reason_recorded_by=str(current_user.get('user_id', '')),
        set__reason_recorded_by_name=current_user.get('name', 'Unknown'),
        set__reason_recorded_at=now,
        set__updated_at=now,
    )
    CustomerFollowUpReasonAudit(
        follow_up=follow_up,
        customer=customer,
        branch=customer.branch,
        previous_reason=previous_reason,
        previous_notes=previous_notes,
        reason=reason,
        reason_notes=notes or None,
        recorded_by=str(current_user.get('user_id', '')),
        recorded_by_name=current_user.get('name', 'Unknown'),
        recorded_by_role=current_user.get('role'),
    ).save()
    follow_up.reload()
    return jsonify({'message': 'Follow-up reason saved.', 'follow_up': _followup_payload(follow_up)})


@customer_followup_bp.get('/customer/<customer_id>')
@require_role('manager', 'owner')
def customer_followup_history(customer_id, current_user=None):
    if not ObjectId.is_valid(customer_id):
        return jsonify({'error': 'Customer not found.'}), 404
    branch = get_selected_branch(request, current_user)
    customer = apply_branch_scope(
        Customer.objects(id=customer_id), branch, current_user
    ).first()
    if not customer:
        return jsonify({'error': 'Customer not found.'}), 404
    visits = completed_visit_history(branch, current_user, [customer.id]).get(customer_id, [])
    followups = list(apply_branch_scope(
        CustomerFollowUp.objects(customer=customer), branch, current_user
    ).order_by('-created_at'))
    reason_audits = list(apply_branch_scope(
        CustomerFollowUpReasonAudit.objects(customer=customer), branch, current_user
    ).order_by('-created_at'))
    return jsonify({
        'customer': {
            'id': str(customer.id),
            'name': _customer_name(customer),
            'mobile': customer.mobile,
            'whatsapp_consent': customer.whatsapp_consent is True,
        },
        'visits': [{
            'visited_at': _iso(visit['visited_at']),
            'bill_id': str(visit['bill'].id),
            'bill_number': visit['bill'].bill_number,
            'invoice_id': str(visit['invoice'].id) if visit['invoice'] else None,
            'invoice_number': visit['invoice'].invoice_number if visit['invoice'] else None,
            'services': visit['services'],
            'branch_name': visit['bill'].branch.name if visit['bill'].branch else 'Unknown',
        } for visit in visits],
        'followups': [_followup_payload(reconcile_followup_return(item)) for item in followups],
        'reason_history': [{
            'id': str(item.id),
            'reason': item.reason,
            'reason_label': FOLLOWUP_REASON_LABELS.get(item.reason),
            'reason_notes': item.reason_notes,
            'recorded_by_name': item.recorded_by_name,
            'recorded_by_role': item.recorded_by_role,
            'recorded_at': _iso(item.created_at),
        } for item in reason_audits],
    })
