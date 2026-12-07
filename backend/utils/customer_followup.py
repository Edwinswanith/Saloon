"""Customer inactivity, follow-up status, and return conversion helpers."""

from datetime import datetime, timedelta

from models import Bill, CustomerFollowUp, Invoice
from utils.branch_filter import apply_branch_scope


IST_OFFSET = timedelta(hours=5, minutes=30)
FOLLOWUP_REASON_CODES = {
    'changed_location',
    'not_satisfied',
    'pricing_concern',
    'busy_schedule',
    'another_salon',
    'other',
}
FOLLOWUP_REASON_LABELS = {
    'changed_location': 'Changed Location',
    'not_satisfied': 'Not Satisfied With Service',
    'pricing_concern': 'Pricing Concern',
    'busy_schedule': 'Busy Schedule',
    'another_salon': 'Visited Another Salon',
    'other': 'Other',
}


def _reference_id(value):
    return str(getattr(value, 'id', value)) if value else None


def _invoice_map_for_bills(bills):
    if not bills:
        return {}
    invoices = Invoice.objects(bill__in=bills)
    return {_reference_id(invoice.bill): invoice for invoice in invoices}


def _is_completed_bill(bill, invoice=None):
    if getattr(bill, 'is_deleted', False):
        return False
    if getattr(bill, 'booking_status', None) != 'service-completed':
        return False
    if not getattr(bill, 'payment_mode', None):
        return False
    # Legacy paid bills may predate invoices. Once an invoice exists, only its
    # finalized state is a legitimate completed visit.
    return invoice is None or invoice.invoice_status == 'finalized'


def _visit_services(bill):
    names = []
    for item in getattr(bill, 'items', None) or []:
        if getattr(item, 'item_type', None) not in ('service', 'package'):
            continue
        name = str(getattr(item, 'name', '') or '').strip()
        if name and name not in names:
            names.append(name)
    return names


def _ist_date(value):
    if not value:
        return None
    return (value + IST_OFFSET).date()


def completed_visit_history(branch, current_user=None, customer_ids=None):
    """Return valid visits newest-first, grouped by customer ID."""
    query = Bill.objects(
        is_deleted=False,
        booking_status='service-completed',
        payment_mode__nin=[None, ''],
        customer__ne=None,
    )
    query = apply_branch_scope(query, branch, current_user)
    if customer_ids:
        query = query.filter(customer__in=list(customer_ids))
    bills = list(query.order_by('-bill_date'))
    invoice_map = _invoice_map_for_bills(bills)
    history = {}
    for bill in bills:
        invoice = invoice_map.get(_reference_id(bill))
        if not _is_completed_bill(bill, invoice):
            continue
        customer_id = _reference_id(bill.customer)
        history.setdefault(customer_id, []).append({
            'bill': bill,
            'invoice': invoice,
            'visited_at': bill.bill_date,
            'services': _visit_services(bill),
        })
    return history


def inactivity_snapshot(branch, current_user=None, customer_ids=None, *, now=None):
    """Derive current inactivity from visit history; never persists inactivity."""
    now = now or datetime.utcnow()
    today = _ist_date(now)
    history = completed_visit_history(branch, current_user, customer_ids)
    result = {}
    for customer_id, visits in history.items():
        latest = visits[0]
        visit_date = _ist_date(latest['visited_at'])
        result[customer_id] = {
            **latest,
            'days_since_last_visit': max(0, (today - visit_date).days),
        }
    return result


def mark_return_for_finalized_invoice(invoice, bill):
    """Atomically link the latest unresolved follow-up to a finalized return."""
    if not invoice or not bill or not bill.customer or not bill.branch:
        return False
    returned_at = invoice.finalized_at or datetime.utcnow()
    follow_up = CustomerFollowUp.objects(
        customer=bill.customer,
        branch=bill.branch,
        returned_at=None,
        followup_sent_at__ne=None,
        followup_sent_at__lt=returned_at,
    ).order_by('-followup_sent_at').first()
    if not follow_up:
        return False
    updated = CustomerFollowUp.objects(
        id=follow_up.id,
        returned_at=None,
    ).update_one(
        set__returned_at=returned_at,
        set__return_invoice=invoice,
        set__updated_at=datetime.utcnow(),
    )
    return bool(updated)


def reconcile_followup_return(follow_up):
    """Backfill a missed return link from the first completed later visit."""
    if not follow_up or follow_up.returned_at or not follow_up.followup_sent_at:
        return follow_up
    query = Bill.objects(
        customer=follow_up.customer,
        branch=follow_up.branch,
        is_deleted=False,
        booking_status='service-completed',
        payment_mode__nin=[None, ''],
        bill_date__gt=follow_up.followup_sent_at,
    ).order_by('bill_date')
    bills = list(query)
    invoice_map = _invoice_map_for_bills(bills)
    for bill in bills:
        invoice = invoice_map.get(_reference_id(bill))
        if not _is_completed_bill(bill, invoice):
            continue
        if invoice is None:
            # A legacy bill cannot be linked as a return invoice; wait for a
            # finalized invoice rather than fabricating that relationship.
            continue
        CustomerFollowUp.objects(id=follow_up.id, returned_at=None).update_one(
            set__returned_at=invoice.finalized_at or bill.bill_date,
            set__return_invoice=invoice,
            set__updated_at=datetime.utcnow(),
        )
        follow_up.reload()
        break
    return follow_up
