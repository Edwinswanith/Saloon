from flask import Blueprint, request, jsonify, make_response
from models import Bill, Customer, Product, BillItemEmbedded, DiscountApprovalRequest, ApprovalCode, Staff, Membership, Branch, CashTransaction, Service, Package, MembershipPlan, ReferralProgramSettings, Referral, Invoice, Notification, Offer, InvoiceLifecycleEvent, ProductConsumptionLog, WhatsAppInvoiceNotification
from datetime import datetime, timezone, timedelta
from bson import ObjectId
from mongoengine import Q
from utils.auth import get_current_user, require_auth, require_role, JWT_SECRET
from utils.branch_filter import apply_branch_scope, get_selected_branch
from utils.date_utils import get_ist_date_range
import uuid
import re
import base64
import hashlib
import json
import os
from io import BytesIO
from utils.approval_codes import hash_approval_code, is_code_expired, can_use_code
from utils.invoice_whatsapp import (
    INVOICE_NOTIFICATION_TYPE,
    ensure_invoice_share_code,
    get_invoice_notification_result,
    mark_invoice_shared,
    process_queued_invoice_whatsapp,
    queue_paid_invoice_whatsapp,
    try_send_paid_invoice_whatsapp,
)
from utils.customer_followup import mark_return_for_finalized_invoice

# Customer Signature feature — acknowledgment statement shown above the pad.
# Bump the version string (and add the old text to ACK_STATEMENT_TEXT below)
# whenever the wording changes, so historical invoices retain proof of exactly
# what the customer agreed to.
SIGNATURE_ACK_VERSION = 'salon_invoice_confirmation_v1'
ACK_STATEMENT_TEXT = {
    'salon_invoice_confirmation_v1': (
        'I confirm that I have reviewed the services, products, charges, '
        'discounts, taxes, and final amount shown on this invoice.'
    ),
}

# Material fields — anything that changes the customer's financial obligation
# or the identity of the transaction. Only these are hashed for snapshot binding.
_MATERIAL_ITEM_KEYS = ('type', 'name', 'price', 'discount', 'quantity', 'total')


def _material_snapshot(invoice_data):
    """Extract just the material fields from an invoice_data dict, in a stable
    shape, so the same bill content always hashes identically."""
    items = [
        {k: item.get(k) for k in _MATERIAL_ITEM_KEYS}
        for item in (invoice_data.get('items') or [])
    ]
    summary = invoice_data.get('summary') or {}
    customer = invoice_data.get('customer') or {}
    branch = invoice_data.get('branch') or {}
    payment = invoice_data.get('payment') or {}
    return {
        'items': items,
        'subtotal': summary.get('subtotal'),
        'discount': summary.get('discount'),
        'referral_discount': summary.get('referral_discount'),
        'tax': summary.get('tax'),
        'tax_rate': summary.get('tax_rate'),
        'card_fee_percent': summary.get('card_fee_percent'),
        'card_fee_amount': summary.get('card_fee_amount'),
        'total': summary.get('total'),
        'payment_mode': payment.get('mode'),
        'customer_id': customer.get('id'),
        'branch_id': branch.get('id'),
        'applied_offer': invoice_data.get('applied_offer'),
    }


def compute_snapshot_hash(invoice_data):
    """sha256 of the canonical material-fields snapshot. Two calls with the
    same bill content always produce the same hash regardless of key order."""
    canonical = json.dumps(_material_snapshot(invoice_data), sort_keys=True, default=str, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def compute_request_hash(action, invoice_version, snapshot_hash, signature_hash=None,
                          skip_reason=None, acknowledgment_version=None):
    """sha256 binding what was actually submitted, so a reused idempotency key
    with different content is rejected instead of silently replayed."""
    canonical = json.dumps({
        'action': action,
        'invoice_version': invoice_version,
        'snapshot_hash': snapshot_hash,
        'signature_hash': signature_hash,
        'skip_reason': skip_reason,
        'acknowledgment_version': acknowledgment_version,
    }, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def validate_and_normalize_signature(data_url):
    """Decode, verify, and re-encode a client-submitted signature PNG.

    Never trusts the client-supplied MIME prefix or dimensions. Returns
    (normalized_data_url, signature_hash) or raises ValueError with a
    user-facing message.
    """
    from PIL import Image

    if not data_url or not isinstance(data_url, str):
        raise ValueError('signature_image is required')

    if ',' in data_url:
        raw_b64 = data_url.split(',', 1)[1]
    else:
        raw_b64 = data_url

    try:
        raw_bytes = base64.b64decode(raw_b64, validate=True)
    except Exception:
        raise ValueError('signature_image is not valid base64')

    if len(raw_bytes) > 300 * 1024:
        raise ValueError('Signature image is too large')

    try:
        img = Image.open(BytesIO(raw_bytes))
        img.verify()
        img = Image.open(BytesIO(raw_bytes))  # verify() invalidates the handle — reopen
        if img.format != 'PNG':
            raise ValueError('Signature must be a PNG image')
    except Exception:
        raise ValueError('Signature image is not a valid PNG')

    width, height = img.size
    if width > 1600 or height > 600:
        raise ValueError('Signature image dimensions are too large')

    img = img.convert('RGBA')

    # Bounding box + coverage of non-transparent/non-white pixels, computed
    # relative to the drawn bounding box (not the whole canvas) so a small,
    # legitimate single-stroke signature isn't penalized for not filling the pad.
    pixels = img.load()
    min_x, min_y, max_x, max_y = width, height, -1, -1
    non_blank = 0
    for y in range(height):
        for x in range(width):
            r, g, b, a = pixels[x, y]
            is_blank = a == 0 or (r > 250 and g > 250 and b > 250)
            if not is_blank:
                non_blank += 1
                if x < min_x: min_x = x
                if x > max_x: max_x = x
                if y < min_y: min_y = y
                if y > max_y: max_y = y

    if non_blank == 0 or max_x < 0:
        raise ValueError('Signature appears blank. Please sign again.')

    box_w = max_x - min_x + 1
    box_h = max_y - min_y + 1
    if box_w < 20 or box_h < 10:
        raise ValueError('Signature appears too small. Please sign again.')

    coverage = non_blank / float(box_w * box_h)
    if coverage < 0.02:
        raise ValueError('Signature appears blank. Please sign again.')

    # Normalize: strip metadata, re-encode onto a clean canvas.
    clean = Image.new('RGBA', img.size, (255, 255, 255, 0))
    clean.paste(img, (0, 0), img)
    out_buffer = BytesIO()
    clean.save(out_buffer, format='PNG')
    normalized_bytes = out_buffer.getvalue()

    signature_hash = hashlib.sha256(normalized_bytes).hexdigest()
    normalized_data_url = 'data:image/png;base64,' + base64.b64encode(normalized_bytes).decode('ascii')
    return normalized_data_url, signature_hash


def reject_if_not_finalized(invoice):
    """Backend enforcement for Download/WhatsApp/public PDF routes — a frontend
    disabled button alone is not sufficient. Only blocks while genuinely
    'awaiting_customer_confirmation'; 'finalized' and 'voided' (compliance
    access to a superseded original) both pass, as does a missing/legacy
    invoice with no invoice_status field at all."""
    if invoice and invoice.invoice_status == 'awaiting_customer_confirmation':
        return True
    return False


def reject_if_finalized(bill):
    """Guard used by every route that can mutate material bill content.
    Returns a (response, status) tuple to return early with if the bill's
    linked invoice is already finalized/voided, else None.
    """
    invoice = Invoice.objects(bill=bill.id).first()
    if invoice and invoice.invoice_status in ('finalized', 'voided'):
        response = jsonify({
            'error': 'invoice_finalized',
            'message': 'This bill has already been finalized and signed. It can no longer be edited.'
        })
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 409
    return None


def refresh_pending_snapshot(bill):
    """Called after a material edit to a bill that's still awaiting the
    customer's signature. Rebuilds the frozen snapshot and bumps the version,
    which invalidates any signature attempt already in flight against the
    old version (the client's next finalize call gets 409 invoice_changed).
    No-op if the bill has no linked invoice yet (pre-checkout).
    """
    try:
        invoice = Invoice.objects(bill=bill.id).first()
        if not invoice or invoice.invoice_status != 'awaiting_customer_confirmation':
            return
        invoice_data = _build_invoice_data_live(bill)
        Invoice.objects(id=invoice.id).update_one(
            set__invoice_data=invoice_data,
            inc__invoice_version=1,
            set__snapshot_hash=compute_snapshot_hash(invoice_data),
        )
    except Exception as e:
        print(f"[SIGNATURE] Warning: failed to refresh pending snapshot for bill {bill.id}: {e}")

# Discount limits by role - Only owner can apply discounts
DISCOUNT_LIMITS = {
    'staff': 0,      # No discount access
    'manager': 0,   # No discount access
    'owner': 100    # Unlimited (only owner)
}

bill_bp = Blueprint('bill', __name__)

def is_mobile_device():
    """Detect if the request is from a mobile device based on User-Agent"""
    user_agent = request.headers.get('User-Agent', '').lower()
    mobile_patterns = [
        r'android', r'iphone', r'ipad', r'ipod',
        r'blackberry', r'windows phone', r'mobile',
        r'opera mini', r'opera mobi', r'fennec'
    ]
    return any(re.search(pattern, user_agent) for pattern in mobile_patterns)

def get_safe_customer_info(customer_ref):
    """Safely extract customer info, handling deleted references"""
    if not customer_ref:
        return {'name': 'Walk-in', 'mobile': None, 'id': None}
    
    try:
        # Try to reload if it's a DBRef
        if hasattr(customer_ref, 'reload'):
            try:
                customer_ref.reload()
            except:
                # Customer deleted, return default
                return {'name': 'Walk-in', 'mobile': None, 'id': None}
        
        # Check if customer has required attributes
        if hasattr(customer_ref, 'first_name'):
            return {
                'name': f"{customer_ref.first_name or ''} {customer_ref.last_name or ''}".strip() or 'Walk-in',
                'mobile': getattr(customer_ref, 'mobile', None),
                'id': str(customer_ref.id) if hasattr(customer_ref, 'id') else None
            }
    except Exception:
        pass
    
    return {'name': 'Walk-in', 'mobile': None, 'id': None}

def generate_bill_number():
    """Generate unique bill number"""
    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
    random_suffix = str(uuid.uuid4().hex[:4]).upper()
    return f"BILL-{timestamp}-{random_suffix}"

def generate_invoice_number():
    """Generate sequential invoice number in format INV-000400"""
    try:
        # Find the highest existing invoice number to avoid duplicates
        last_invoice = Invoice.objects.order_by('-invoice_number').first()
        if last_invoice and last_invoice.invoice_number:
            # Extract number from last invoice (e.g., "INV-000015" -> 15)
            try:
                last_num = int(last_invoice.invoice_number.replace('INV-', '').lstrip('0') or '0')
                invoice_num = last_num + 1
            except (ValueError, AttributeError):
                # Fallback: count existing invoices
                invoice_num = Invoice.objects.count() + 1
        else:
            # No invoices exist, start from 1
            invoice_num = 1
        
        invoice_number = f"INV-{invoice_num:06d}"
        
        # Double-check for duplicates (race condition protection)
        while Invoice.objects(invoice_number=invoice_number).first():
            invoice_num += 1
            invoice_number = f"INV-{invoice_num:06d}"
        
        return invoice_number
    except Exception as e:
        # Fallback to timestamp-based if error occurs
        timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
        return f"INV-{timestamp[:6]}"

def _get_raw_ref_id(embedded_item, field_name):
    """Extract raw ObjectId from an EmbeddedDocument's field without triggering lazy load.

    Uses _data dict to bypass MongoEngine's dereference mechanism.
    """
    try:
        raw = embedded_item._data.get(field_name)
        if raw is None:
            return None
        # raw might be an ObjectId directly, or a DBRef, or a lazy-ref wrapper
        if isinstance(raw, ObjectId):
            return raw
        if hasattr(raw, 'id'):
            return raw.id
        if hasattr(raw, 'pk'):
            return raw.pk
    except Exception:
        pass
    return None


def _resolve_bill_items(bill):
    """Batch-resolve all bill item references in 4 queries instead of N*4.

    Returns list of item dicts ready for JSON serialization.
    """
    items_raw = bill.items or []
    if not items_raw:
        return []

    # Collect unique IDs by type using _data dict (avoids triggering lazy loads)
    service_ids = set()
    package_ids = set()
    product_ids = set()
    membership_ids = set()
    staff_ids = set()

    for item in items_raw:
        ref_id = _get_raw_ref_id(item, 'service')
        if ref_id:
            service_ids.add(ref_id)
        ref_id = _get_raw_ref_id(item, 'package')
        if ref_id:
            package_ids.add(ref_id)
        ref_id = _get_raw_ref_id(item, 'product')
        if ref_id:
            product_ids.add(ref_id)
        ref_id = _get_raw_ref_id(item, 'membership')
        if ref_id:
            membership_ids.add(ref_id)
        ref_id = _get_raw_ref_id(item, 'staff')
        if ref_id:
            staff_ids.add(ref_id)

    # Batch fetch in 4 queries (only if IDs exist)
    service_map = {}
    if service_ids:
        for svc in Service.objects(id__in=list(service_ids)):
            service_map[str(svc.id)] = svc.name

    package_map = {}
    if package_ids:
        for pkg in Package.objects(id__in=list(package_ids)):
            package_map[str(pkg.id)] = pkg.name

    product_map = {}
    if product_ids:
        for prod in Product.objects(id__in=list(product_ids)):
            product_map[str(prod.id)] = prod.name

    membership_map = {}
    if membership_ids:
        for m in Membership.objects(id__in=list(membership_ids)):
            membership_map[str(m.id)] = m.name

    staff_map = {}
    if staff_ids:
        for s in Staff.objects(id__in=list(staff_ids)):
            staff_map[str(s.id)] = f"{s.first_name or ''} {s.last_name or ''}".strip()

    # Build item list
    items = []
    for idx, item in enumerate(items_raw):
        item_type = item.item_type or 'service'

        # Resolve name: 1) denormalized name, 2) batch-fetched name, 3) fallback
        item_name = item.name if hasattr(item, 'name') and item.name else None
        if not item_name:
            ref_id = _get_raw_ref_id(item, 'service')
            if item_type == 'service' and ref_id:
                item_name = service_map.get(str(ref_id), 'Service')
            ref_id = _get_raw_ref_id(item, 'package')
            if item_type == 'package' and ref_id:
                item_name = package_map.get(str(ref_id), 'Package')
            ref_id = _get_raw_ref_id(item, 'product')
            if item_type == 'product' and ref_id:
                item_name = product_map.get(str(ref_id), 'Product')
            ref_id = _get_raw_ref_id(item, 'membership')
            if item_type == 'membership' and ref_id:
                item_name = membership_map.get(str(ref_id), 'Membership')
        if not item_name:
            item_name = 'Membership' if item_type == 'membership' else 'Item'

        # Resolve staff name
        staff_name = 'N/A'
        staff_ref_id = _get_raw_ref_id(item, 'staff')
        if staff_ref_id:
            staff_name = staff_map.get(str(staff_ref_id), 'N/A')

        # Calculate proportional tax
        item_tax = 0.0
        if bill.tax_amount and bill.subtotal and float(bill.subtotal) > 0:
            item_tax = (float(item.total or 0) / float(bill.subtotal)) * float(bill.tax_amount)

        membership_discount_amt = float(getattr(item, 'membership_discount', 0) or 0)
        item_total_for_pct = float(item.total or 0)
        membership_discount_pct = (
            round(membership_discount_amt / item_total_for_pct * 100, 1)
            if item_total_for_pct > 0 and membership_discount_amt > 0
            else 0
        )

        items.append({
            'id': idx + 1,
            'name': item_name,
            'type': item_type,
            'staff_name': staff_name,
            'quantity': int(item.quantity) if item.quantity else 1,
            'price': float(item.price) if item.price else 0.0,
            'tax': round(item_tax, 2),
            'discount': round(float(item.price or 0) * float(item.quantity or 1) * float(item.discount or 0) / 100.0, 2),
            'total': float(item.total) if item.total else 0.0,
            'start_time': item.start_time if item.start_time else None,
            # Per-line membership discount (₹) and the derived percentage. 0 / 0
            # for lines not covered by an active membership at checkout time.
            'membership_discount': round(membership_discount_amt, 2),
            'membership_discount_pct': membership_discount_pct,
        })

    return items


def _resolve_bill_metadata(bill):
    """Resolve customer and branch data for a bill. Returns (customer_data, branch_data)."""
    customer_data = {'id': None, 'name': 'Walk-in', 'mobile': None, 'wallet_balance': 0}
    if bill.customer:
        try:
            bill.customer.reload()
            customer_data = {
                'id': str(bill.customer.id),
                'name': f"{bill.customer.first_name or ''} {bill.customer.last_name or ''}".strip() or 'Walk-in',
                'mobile': bill.customer.mobile,
                'wallet_balance': float(bill.customer.wallet_balance) if hasattr(bill.customer, 'wallet_balance') and bill.customer.wallet_balance else 0
            }
        except Exception:
            pass

    branch_data = {'name': 'Saloon', 'address': '', 'city': '', 'phone': '', 'gstin': ''}
    if bill.branch:
        try:
            bill.branch.reload()
            branch_data = {
                'name': bill.branch.name or 'Saloon',
                'address': bill.branch.address or '',
                'city': bill.branch.city or '',
                'phone': bill.branch.phone or '',
                'gstin': bill.branch.gstin or ''
            }
        except Exception:
            pass

    return customer_data, branch_data


def _staff_display_name(staff):
    """Staff has first_name/last_name, no single 'name' field."""
    if not staff:
        return None
    try:
        return f"{staff.first_name or ''} {staff.last_name or ''}".strip() or None
    except Exception:
        return None


_IST_OFFSET = timedelta(hours=5, minutes=30)


def _format_dt_display(dt):
    """Human-readable IST timestamp matching the invoice's existing booking-date/
    time style (e.g. '01 Sep 2026, 10:55 am') — not a raw isoformat() dump.

    `dt` is stored as naive UTC (datetime.utcnow()). A server-rendered PDF/HTML
    caption has no concept of "the viewer's timezone", so — matching this
    codebase's existing IST assumption in create_bill()'s date parsing — this
    shifts +5:30 before formatting rather than printing raw UTC.
    """
    if not dt:
        return None
    ist_dt = dt + _IST_OFFSET
    return f"{ist_dt.strftime('%d %b %Y')}, {ist_dt.strftime('%I:%M %p').lower()}"


def _to_utc_iso(dt):
    """ISO string explicitly marked UTC ('Z' suffix) so browser-side
    `new Date(...)` parses it as UTC and correctly converts to the viewer's
    own local time — a bare isoformat() with no offset gets misread by JS as
    already-local, which was the root cause of the wrong time shown here."""
    if not dt:
        return None
    return dt.isoformat() + 'Z'


def _signature_block(invoice):
    """Build the client-facing 'signature' dict for an invoice's current state.

    Both a UTC-marked ISO string (`signed_at`/`finalized_at` — parsed by the
    React on-screen preview via `new Date(...)`, which then converts to the
    viewer's own local timezone automatically) and a pre-formatted IST display
    string (`signed_at_display`/`finalized_at_display` — used verbatim by the
    PDF and the public HTML view, which can't know the future viewer's
    timezone at render time) are included.
    """
    if invoice.signature_status == 'signed' and invoice.signature_image:
        finalized_by_name = _staff_display_name(invoice.finalized_by)
        return {
            'status': 'signed',
            'image': invoice.signature_image,
            'signed_at': _to_utc_iso(invoice.signed_at),
            'signed_at_display': _format_dt_display(invoice.signed_at),
            'signed_by_customer_name': invoice.signed_by_customer_name,
            'finalized_by_name': finalized_by_name,
        }
    if invoice.signature_status == 'skipped':
        finalized_by_name = _staff_display_name(invoice.finalized_by)
        return {
            'status': 'skipped',
            'skip_reason': invoice.skip_reason,
            'finalized_by_name': finalized_by_name,
            'finalized_at': _to_utc_iso(invoice.finalized_at),
            'finalized_at_display': _format_dt_display(invoice.finalized_at),
        }
    if invoice.signature_status == 'not_required':
        return {'status': 'not_required'}
    return None


def _build_invoice_data(bill):
    """Build complete invoice data dict for a bill. Used by all invoice endpoints.

    Customer Signature feature: once the linked Invoice is finalized, this
    returns the FROZEN snapshot captured at checkout (Invoice.invoice_data),
    never rebuilding from the (possibly since-changed) live Bill — the customer
    signed the exact snapshot they were shown. Pre-finalization, it still
    live-builds from Bill so staff see up-to-date totals while editing.
    """
    invoice = Invoice.objects(bill=bill.id).first()

    if invoice and invoice.invoice_status == 'finalized' and invoice.invoice_data:
        data = dict(invoice.invoice_data)
    else:
        data = _build_invoice_data_live(bill)

    if invoice:
        data['invoice_status'] = invoice.invoice_status
        data['signature_status'] = invoice.signature_status
        data['pdf_status'] = invoice.pdf_status
        data['invoice_version'] = invoice.invoice_version
        data['snapshot_hash'] = invoice.snapshot_hash
        data['signature'] = _signature_block(invoice)
        data['acknowledgment_statement'] = ACK_STATEMENT_TEXT.get(SIGNATURE_ACK_VERSION)
        data['acknowledgment_version'] = SIGNATURE_ACK_VERSION
        if invoice.invoice_status == 'finalized':
            whatsapp_result = get_invoice_notification_result(invoice)
            if whatsapp_result is not None:
                data['whatsapp_invoice'] = whatsapp_result
    else:
        data['signature'] = None

    return data


def _build_invoice_data_live(bill):
    """The original live-from-Bill invoice builder (unchanged logic)."""
    customer_data, branch_data = _resolve_bill_metadata(bill)
    items = _resolve_bill_items(bill)

    # Generate invoice number. Cache it on the bill the first time so subsequent
    # fetches skip the collection scan entirely — this was the main bottleneck in
    # the post-checkout invoice modal.
    invoice_number = getattr(bill, 'invoice_number', None)
    if not invoice_number:
        try:
            # Find the highest existing invoice number to avoid duplicates.
            # The unique index on Invoice.invoice_number makes this an index scan (fast).
            last_invoice = Invoice.objects.only('invoice_number').order_by('-invoice_number').first()
            if last_invoice and last_invoice.invoice_number:
                try:
                    last_num = int(last_invoice.invoice_number.replace('INV-', '').lstrip('0') or '0')
                    invoice_num = last_num + 1
                except (ValueError, AttributeError):
                    invoice_num = Invoice.objects.count() + 1
            else:
                invoice_num = 1

            invoice_number = f"INV-{invoice_num:06d}"
        except Exception:
            invoice_number = f"INV-{bill.bill_number[-6:]}" if bill.bill_number else generate_invoice_number()

        # Persist the generated number directly onto the Bill document (strict=False
        # on the Bill model allows this dynamic field). Next fetch hits the cached
        # value and skips the Invoice lookup entirely. Use update_one to avoid a
        # full bill.save() which would rewrite the items array too.
        try:
            Bill.objects(id=bill.id).update_one(set__invoice_number=invoice_number)
            bill.invoice_number = invoice_number
        except Exception:
            pass

    # Format dates
    bill_date = bill.bill_date
    booking_date_str = 'N/A'
    booking_time_str = 'N/A'

    if bill_date:
        booking_date_str = bill_date.strftime('%a, %d %b, %Y')
        if items and items[0].get('start_time'):
            try:
                time_parts = items[0]['start_time'].split(':')
                if len(time_parts) >= 2:
                    hour = int(time_parts[0])
                    minute = int(time_parts[1])
                    from datetime import time as dt_time
                    time_obj = dt_time(hour, minute)
                    booking_time_str = time_obj.strftime('%I:%M %p').lower()
            except Exception:
                booking_time_str = bill_date.strftime('%I:%M %p').lower()
        else:
            booking_time_str = bill_date.strftime('%I:%M %p').lower()

    gross_subtotal = sum(
        float(i.price or 0) * float(i.quantity or 1) for i in (bill.items or [])
    )
    item_discount_total = sum(
        float(i.price or 0) * float(i.quantity or 1) * float(i.discount or 0) / 100.0
        for i in (bill.items or [])
    )
    total_discount = item_discount_total + float(bill.discount_amount or 0)
    referral = float(bill.referral_discount or 0)

    # Offer snapshot recorded on the bill (if any). Stored as a plain dict on the
    # Bill document; surfaces on the invoice so customers see the applied offer.
    applied_offer_data = None
    raw_applied_offer = getattr(bill, 'applied_offer', None) or {}
    if raw_applied_offer and raw_applied_offer.get('id'):
        applied_offer_data = {
            'id': str(raw_applied_offer.get('id')),
            'name': raw_applied_offer.get('name', 'Offer'),
            'type': raw_applied_offer.get('type', 'general'),
            'percentage': float(raw_applied_offer.get('percentage', 0) or 0),
            'amount': float(raw_applied_offer.get('amount', 0) or 0),
        }

    return {
        'invoice_number': invoice_number,
        'bill_number': bill.bill_number,
        'bill_date': bill.bill_date.isoformat() if bill.bill_date else None,
        'booking_date': booking_date_str,
        'booking_time': booking_time_str,
        'customer': customer_data,
        'branch': branch_data,
        'items': items,
        'applied_offer': applied_offer_data,
        'summary': {
            'subtotal': round(gross_subtotal, 2),
            'discount': round(total_discount, 2),
            'discount_type': bill.discount_type or 'fix',
            'offer': applied_offer_data,
            'referral_discount': referral,
            'net': round(gross_subtotal - total_discount - referral, 2),
            'tax': float(bill.tax_amount) if bill.tax_amount else 0.0,
            'tax_rate': float(bill.tax_rate) if bill.tax_rate else 0.0,
            'card_fee_percent': float(getattr(bill, 'card_fee_percent', 0) or 0),
            'card_fee_amount': float(getattr(bill, 'card_fee_amount', 0) or 0),
            'total': float(bill.final_amount) if bill.final_amount else 0.0
        },
        'payment': {
            'status': 'paid' if (bill.booking_status == 'service-completed'
                                and bill.payment_mode
                                and bill.final_amount and bill.final_amount > 0) else 'pending',
            'mode': bill.payment_mode or 'cash',
            'amount': float(bill.final_amount) if bill.final_amount else 0,
            'source': f"{bill.payment_mode or 'Cash'}: \u20b9{bill.final_amount or 0}" if (bill.payment_mode and bill.final_amount and bill.final_amount > 0) else 'Not paid'
        }
    }


def resolve_bill_branch(current_user=None, appointment=None, customer=None):
    """Best-effort branch resolution for bills.
    
    Priority:
    1. User's explicitly selected branch (from X-Branch-Id header or get_selected_branch)
    2. Appointment branch (if no explicit branch selected)
    3. Customer branch (if no explicit branch selected)
    4. None (should not happen for authenticated users)
    """
    # PRIORITY 1: User's explicitly selected branch (from headers or user assignment)
    branch = None
    if current_user:
        branch = get_selected_branch(request, current_user)
    
    # If no explicit branch selected, try appointment branch
    if not branch and appointment and getattr(appointment, 'branch', None):
        branch = appointment.branch
    
    # If still no branch, try customer branch
    if not branch and customer and getattr(customer, 'branch', None):
        branch = customer.branch
    
    return branch

@bill_bp.route('/bills', methods=['GET'])
@require_auth
def get_bills(current_user=None):
    """Get bills with optional filters - OPTIMIZED with pagination"""
    try:
        # Query parameters
        customer_id = request.args.get('customer_id')
        appointment_id = request.args.get('appointment_id')
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')
        payment_mode = request.args.get('payment_mode')
        booking_status = request.args.get('booking_status')
        include_deleted = request.args.get('include_deleted', type=bool, default=False)

        # OPTIMIZED: Add pagination parameters with sensible defaults
        page = request.args.get('page', 1, type=int)
        per_page = min(request.args.get('per_page', 50, type=int), 100)  # Max 100 per page

        # Get branch for filtering
        branch = get_selected_branch(request, current_user)
        query = Bill.objects
        query = apply_branch_scope(query, branch, current_user)

        # Staff can only see bills where they attended at least one item, and only
        # within the last 48 hours. Manager/owner see all bills for the branch.
        user_role = (current_user or {}).get('role')
        user_id = (current_user or {}).get('user_id')
        if user_role == 'staff' and user_id and ObjectId.is_valid(user_id):
            try:
                staff_obj = Staff.objects(id=user_id).first()
            except Exception:
                staff_obj = None
            if staff_obj:
                # Use a raw query on the embedded array — sends plain ObjectId and matches
                # regardless of whether the stored reference is a raw ObjectId or DBRef.
                query = query.filter(__raw__={'items.staff': ObjectId(user_id)})
                # Enforce the 48-hour visibility cap server-side so a staff user can't
                # widen the range by crafting query params. This runs alongside any
                # start_date/end_date the frontend sends; whichever is tighter wins.
                cutoff_48h = datetime.utcnow() - timedelta(hours=48)
                query = query.filter(bill_date__gte=cutoff_48h)
            else:
                # No matching staff record → return nothing rather than all bills
                return jsonify({
                    'bills': [], 'total': 0, 'page': page, 'pages': 0, 'per_page': per_page
                })

        # Apply filters
        if not include_deleted:
            query = query.filter(is_deleted=False)
        if customer_id:
            try:
                customer = Customer.objects.get(id=customer_id)
                query = query.filter(customer=customer)
            except Customer.DoesNotExist:
                pass
        if appointment_id:
            from models import Appointment
            try:
                appointment = Appointment.objects.get(id=appointment_id)
                query = query.filter(appointment=appointment)
            except Appointment.DoesNotExist:
                pass
        if start_date or end_date:
            start, end = get_ist_date_range(start_date, end_date)
            if start:
                query = query.filter(bill_date__gte=start)
            if end:
                query = query.filter(bill_date__lte=end)
        if payment_mode:
            query = query.filter(payment_mode=payment_mode)
        if booking_status:
            query = query.filter(booking_status=booking_status)

        # OPTIMIZED: Get count first, then paginate
        total = query.count()
        # Sort by bill_date desc, then created_at desc as a tiebreaker. Bills
        # entered the same day from QuickSale share an identical bill_date
        # (noon-IST), so without created_at the within-day order is unstable —
        # the most recently created bill could appear below older ones.
        bills = list(query.order_by('-bill_date', '-created_at').skip((page - 1) * per_page).limit(per_page))

        # Batch-fetch attending staff names (Staff has first_name+last_name, not `name`)
        staff_ids = set()
        customer_ids = set()
        for b in bills:
            cust_id = _get_raw_ref_id(b, 'customer')
            if cust_id:
                customer_ids.add(str(cust_id))
            for item in (b.items or []):
                ref_id = _get_raw_ref_id(item, 'staff')
                if ref_id:
                    staff_ids.add(str(ref_id))

        staff_name_map = {}
        if staff_ids:
            try:
                for s in Staff.objects(id__in=list(staff_ids)).only('id', 'first_name', 'last_name'):
                    staff_name_map[str(s.id)] = f"{s.first_name or ''} {s.last_name or ''}".strip() or 'Staff'
            except Exception:
                staff_name_map = {}

        # Batch-fetch customer info — was N sequential .reload() calls, now a single query
        customer_info_map = {}
        if customer_ids:
            try:
                for c in Customer.objects(id__in=list(customer_ids)).only('id', 'first_name', 'last_name', 'mobile'):
                    customer_info_map[str(c.id)] = {
                        'id': str(c.id),
                        'name': f"{c.first_name or ''} {c.last_name or ''}".strip() or 'Walk-in',
                        'mobile': c.mobile
                    }
            except Exception:
                customer_info_map = {}

        result = []
        for b in bills:
            try:
                cust_id = _get_raw_ref_id(b, 'customer')
                customer_info = customer_info_map.get(str(cust_id)) if cust_id else None
                if not customer_info:
                    customer_info = {'name': 'Walk-in', 'mobile': None, 'id': None}
                customer_name = customer_info['name']
                customer_mobile = customer_info['mobile']
                customer_obj_id = customer_info['id']

                # Collect unique attending staff for this bill (for display in list view)
                attending_staff = []
                seen_staff_ids = set()
                first_item_start_time = None
                for item in (b.items or []):
                    if first_item_start_time is None and getattr(item, 'start_time', None):
                        first_item_start_time = item.start_time
                    ref_id = _get_raw_ref_id(item, 'staff')
                    if not ref_id:
                        continue
                    sid = str(ref_id)
                    if sid in seen_staff_ids:
                        continue
                    seen_staff_ids.add(sid)
                    attending_staff.append({
                        'id': sid,
                        'name': staff_name_map.get(sid, 'Staff')
                    })

                bill_data = {
                    'id': str(b.id),
                    'bill_number': b.bill_number,
                    'customer_id': customer_obj_id,
                    'customer_name': customer_name,
                    'customer_mobile': customer_mobile,
                    'bill_date': b.bill_date.isoformat() if b.bill_date else None,
                    # The actual service start time the user picked at booking,
                    # taken from the first bill item. Bill display should prefer
                    # this over bill_date (which is normalized to noon-IST and
                    # therefore unhelpful as a "time the bill was for").
                    'start_time': first_item_start_time,
                    'subtotal': b.subtotal,
                    'discount_amount': b.discount_amount,
                    'discount_type': b.discount_type,
                    'tax_amount': b.tax_amount,
                    'tax_rate': b.tax_rate,
                    'card_fee_percent': getattr(b, 'card_fee_percent', 0) or 0,
                    'card_fee_amount': getattr(b, 'card_fee_amount', 0) or 0,
                    'final_amount': b.final_amount,
                    'payment_mode': b.payment_mode,
                    'booking_status': b.booking_status,
                    'booking_note': b.booking_note,
                    'is_deleted': b.is_deleted,
                    'created_at': b.created_at.isoformat() if b.created_at else None,
                    'attending_staff': attending_staff,
                    'attending_staff_names': ', '.join(s['name'] for s in attending_staff) if attending_staff else ''
                }

                # Include items when filtering by appointment_id (for edit functionality)
                if appointment_id and b.items:
                    bill_data['items'] = []
                    for item in b.items:
                        item_data = {
                            'item_type': item.item_type,
                            'name': item.name or '',
                            'price': item.price,
                            'discount': item.discount,
                            'quantity': item.quantity,
                            'total': item.total,
                            'start_time': item.start_time,
                        }
                        # Add reference IDs based on item type
                        if item.service:
                            item_data['service_id'] = str(item.service.id)
                            if item.service.name:
                                item_data['name'] = item.service.name
                        if item.package:
                            item_data['package_id'] = str(item.package.id)
                            if item.package.name:
                                item_data['name'] = item.package.name
                        if item.product:
                            item_data['product_id'] = str(item.product.id)
                            if item.product.name:
                                item_data['name'] = item.product.name
                        if item.membership:
                            item_data['membership_id'] = str(item.membership.id)
                            if item.membership.name:
                                item_data['name'] = item.membership.name
                        elif item.item_type == 'membership' and item.name:
                            # Before checkout, membership ref is None; look up plan by name
                            try:
                                plan = MembershipPlan.objects(name=item.name).first()
                                if plan:
                                    item_data['membership_id'] = str(plan.id)
                            except:
                                pass
                        if item.staff:
                            item_data['staff_id'] = str(item.staff.id)
                        # Fallback for membership items with missing names (legacy data)
                        if item.item_type == 'membership' and not item_data.get('name'):
                            try:
                                from models import MembershipPlan
                                plan = MembershipPlan.objects(price=item.price).first()
                                if plan:
                                    item_data['name'] = plan.name
                                    item_data['membership_id'] = str(plan.id)
                            except:
                                pass
                        bill_data['items'].append(item_data)

                result.append(bill_data)
            except Exception as e:
                print(f"Error processing bill {b.id}: {e}")
                continue

        # Return with pagination metadata
        return jsonify({
            'bills': result,
            'total': total,
            'page': page,
            'per_page': per_page,
            'pages': (total + per_page - 1) // per_page if per_page > 0 else 0
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@bill_bp.route('/bills/<id>', methods=['GET'])
@require_auth
def get_bill(id, current_user=None):
    """Get a single bill with items"""
    try:
        bill = Bill.objects.get(id=id)

        # Staff can only view bills where they attended at least one item
        user_role = (current_user or {}).get('role')
        user_id = (current_user or {}).get('user_id')
        if user_role == 'staff' and user_id:
            staff_item_ids = {
                str(_get_raw_ref_id(item, 'staff'))
                for item in (bill.items or [])
                if _get_raw_ref_id(item, 'staff')
            }
            if str(user_id) not in staff_item_ids:
                return jsonify({'error': 'Not authorized to view this bill'}), 403
        
        customer_info = get_safe_customer_info(bill.customer)
        customer_name = customer_info['name']
        customer_mobile = customer_info['mobile']
        customer_obj_id = customer_info['id']

        items = []
        for idx, item in enumerate(bill.items or []):
            # Safely get service info
            service_id = None
            service_name = None
            try:
                service_ref = getattr(item, 'service', None)
                if service_ref:
                    if hasattr(service_ref, 'reload'):
                        service_ref.reload()
                    service_id = str(service_ref.id) if hasattr(service_ref, 'id') else None
                    service_name = getattr(service_ref, 'name', None)
            except Exception as e:
                print(f"Error loading service for bill item {idx}: {e}")

            # Safely get package info
            package_id = None
            package_name = None
            try:
                package_ref = getattr(item, 'package', None)
                if package_ref:
                    if hasattr(package_ref, 'reload'):
                        package_ref.reload()
                    package_id = str(package_ref.id) if hasattr(package_ref, 'id') else None
                    package_name = getattr(package_ref, 'name', None)
            except Exception as e:
                print(f"Error loading package for bill item {idx}: {e}")

            # Safely get product info
            product_id = None
            product_name = None
            try:
                product_ref = getattr(item, 'product', None)
                if product_ref:
                    if hasattr(product_ref, 'reload'):
                        product_ref.reload()
                    product_id = str(product_ref.id) if hasattr(product_ref, 'id') else None
                    product_name = getattr(product_ref, 'name', None)
            except Exception as e:
                print(f"Error loading product for bill item {idx}: {e}")

            # Safely get staff info
            staff_id = None
            staff_name = None
            try:
                staff_ref = getattr(item, 'staff', None)
                if staff_ref:
                    if hasattr(staff_ref, 'reload'):
                        staff_ref.reload()
                    staff_id = str(staff_ref.id) if hasattr(staff_ref, 'id') else None
                    first_name = getattr(staff_ref, 'first_name', '') or ''
                    last_name = getattr(staff_ref, 'last_name', '') or ''
                    staff_name = f"{first_name} {last_name}".strip() or None
            except Exception as e:
                print(f"Error loading staff for bill item {idx}: {e}")

            membership_discount_amt = float(getattr(item, 'membership_discount', 0) or 0)
            item_total_for_pct = float(getattr(item, 'total', 0) or 0)
            membership_discount_pct = (
                round(membership_discount_amt / item_total_for_pct * 100, 1)
                if item_total_for_pct > 0 and membership_discount_amt > 0
                else 0
            )

            item_data = {
                'id': idx,  # Index as ID for embedded documents
                'item_type': getattr(item, 'item_type', None),
                'service_id': service_id,
                'service_name': service_name,
                'package_id': package_id,
                'package_name': package_name,
                'product_id': product_id,
                'product_name': product_name,
                'staff_id': staff_id,
                'staff_name': staff_name,
                'start_time': getattr(item, 'start_time', None),
                'price': getattr(item, 'price', 0),
                'discount': getattr(item, 'discount', 0),
                'quantity': getattr(item, 'quantity', 1),
                'total': getattr(item, 'total', 0),
                'membership_discount': round(membership_discount_amt, 2),
                'membership_discount_pct': membership_discount_pct,
            }
            items.append(item_data)

        return jsonify({
            'id': str(bill.id),
            'bill_number': bill.bill_number,
            'customer_id': customer_obj_id,
            'customer_name': customer_name,
            'customer_mobile': customer_mobile,
            'bill_date': bill.bill_date.isoformat() if bill.bill_date else None,
            'subtotal': bill.subtotal,
            'discount_amount': bill.discount_amount,
            'discount_type': bill.discount_type,
            'tax_amount': bill.tax_amount,
            'tax_rate': bill.tax_rate,
            'card_fee_percent': getattr(bill, 'card_fee_percent', 0) or 0,
            'card_fee_amount': getattr(bill, 'card_fee_amount', 0) or 0,
            'final_amount': bill.final_amount,
            'payment_mode': bill.payment_mode,
            'booking_status': bill.booking_status,
            'booking_note': bill.booking_note,
            'is_deleted': bill.is_deleted,
            'deleted_at': bill.deleted_at.isoformat() if bill.deleted_at else None,
            'deletion_reason': bill.deletion_reason,
            'items': items,
            'created_at': bill.created_at.isoformat() if bill.created_at else None,
            'updated_at': bill.updated_at.isoformat() if bill.updated_at else None
        })
    except Bill.DoesNotExist:
        return jsonify({'error': 'Bill not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@bill_bp.route('/bills', methods=['POST'])
def create_bill():
    """Create a new bill (draft) or return existing unchecked-out bill for appointment"""
    try:
        data = request.get_json()
        current_user = get_current_user()

        # Check if appointment_id is provided and if existing unchecked-out bill exists
        appointment_id = data.get('appointment_id')
        appointment = None
        existing_bill = None
        
        if appointment_id:
            from models import Appointment
            try:
                appointment = Appointment.objects.get(id=appointment_id)
                # Find existing unchecked-out bill for this appointment
                # Unchecked-out means: booking_status != 'service-completed' OR payment_mode is None
                existing_bills = Bill.objects(
                    appointment=appointment,
                    is_deleted=False
                ).order_by('-created_at')
                
                for bill in existing_bills:
                    # Check if bill is unchecked-out
                    is_checked_out = (bill.booking_status == 'service-completed' and bill.payment_mode)
                    if not is_checked_out:
                        existing_bill = bill
                        break
            except Appointment.DoesNotExist:
                pass
            except Exception as e:
                # Log error but continue to create new bill
                print(f"Error checking for existing bill: {e}")
        
        # If existing unchecked-out bill found, clear old items and return it
        if existing_bill:
            # Clear previous items so only current selections are added
            existing_bill.items = []
            if not existing_bill.branch:
                branch = resolve_bill_branch(
                    current_user=current_user,
                    appointment=appointment,
                    customer=existing_bill.customer
                )
                if branch:
                    existing_bill.branch = branch
            existing_bill.save()
            return jsonify({
                'id': str(existing_bill.id),
                'message': 'Using existing bill for appointment',
                'data': {
                    'id': str(existing_bill.id),
                    'bill_number': existing_bill.bill_number,
                    'existing': True
                }
            }), 200

        # Recent-duplicate guard: if the same customer just had a bill created
        # within the last few seconds and it isn't checked out yet, return that
        # bill instead of creating a new one. Prevents the double-bill race
        # that occurs when the Checkout request fires twice in quick succession.
        if data.get('customer_id'):
            try:
                threshold = datetime.utcnow() - timedelta(seconds=8)
                recent_qs = Bill.objects(
                    customer=data['customer_id'],
                    appointment=appointment,
                    is_deleted=False,
                    created_at__gte=threshold,
                ).order_by('-created_at')
                for recent in recent_qs:
                    already_checked_out = (
                        recent.booking_status == 'service-completed' and recent.payment_mode
                    )
                    if not already_checked_out:
                        # items_count tells the frontend whether the existing bill
                        # already has items — if so, it skips the follow-up
                        # bulk-add call so we don't duplicate items.
                        return jsonify({
                            'id': str(recent.id),
                            'message': 'Using existing recent bill (duplicate request)',
                            'data': {
                                'id': str(recent.id),
                                'bill_number': recent.bill_number,
                                'existing': True,
                                'items_count': len(recent.items or [])
                            }
                        }), 200
            except Exception as e:
                # Non-fatal: log and fall through to normal create
                print(f"[CREATE BILL] dedup lookup failed (non-fatal): {e}")

        customer = None
        if data.get('customer_id'):
            try:
                customer = Customer.objects.get(id=data['customer_id'])
            except Customer.DoesNotExist:
                response = jsonify({'error': 'Customer not found. Please re-select the customer.'})
                response.headers.add('Access-Control-Allow-Origin', '*')
                return response, 400

        # Handle bill_date - use provided date or current UTC time
        bill_date = datetime.utcnow()
        if data.get('bill_date'):
            # If bill_date is provided as a date string (YYYY-MM-DD), convert to UTC datetime
            try:
                date_str = data.get('bill_date')
                if isinstance(date_str, str) and len(date_str) == 10:  # YYYY-MM-DD format
                    # Parse as local date and convert to UTC
                    # Assuming IST (UTC+5:30), local date "2026-01-06" means UTC range
                    local_date = datetime.strptime(date_str, '%Y-%m-%d')
                    # Use noon local time (to avoid timezone edge cases) and convert to UTC
                    bill_date = local_date.replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(hours=5, minutes=30)
                else:
                    # Try parsing as ISO datetime string
                    bill_date = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
                    if bill_date.tzinfo:
                        bill_date = bill_date.astimezone(timezone.utc).replace(tzinfo=None)
            except (ValueError, AttributeError):
                # If parsing fails, use current UTC time
                bill_date = datetime.utcnow()

        if appointment_id and not appointment:
            from models import Appointment
            try:
                appointment = Appointment.objects.get(id=appointment_id)
            except Appointment.DoesNotExist:
                pass

        branch = resolve_bill_branch(
            current_user=current_user,
            appointment=appointment,
            customer=customer
        )

        # Optionally accept items at creation time so the frontend can create a bill
        # WITH items in a single HTTP round-trip instead of create → bulk-add (2 RTs).
        initial_items_payload = data.get('items') or []
        embedded_items = []
        if initial_items_payload:
            embedded_items, err = _build_embedded_items_from_payload(initial_items_payload, branch)
            if err:
                response, status = err
                return response, status

        bill = Bill(
            bill_number=generate_bill_number(),
            customer=customer,
            appointment=appointment,
            branch=branch,
            bill_date=bill_date,
            subtotal=0,
            discount_amount=0,
            tax_amount=0,
            final_amount=0,
            booking_status=data.get('booking_status', 'pending'),
            booking_note=data.get('booking_note'),
            items=embedded_items
        )
        bill.save()

        return jsonify({
            'id': str(bill.id),
            'message': 'Bill created successfully',
            'data': {
                'id': str(bill.id),
                'bill_number': bill.bill_number,
                'existing': False,
                'items_count': len(embedded_items)
            }
        }), 201
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@bill_bp.route('/bills/<id>/items', methods=['POST'])
def add_bill_item(id):
    """Add item to bill"""
    try:
        # Validate bill ID format
        if not id or len(id) < 10:
            return jsonify({'error': f'Invalid bill ID format: {id}'}), 400
        
        bill = Bill.objects.get(id=id)
        guard = reject_if_finalized(bill)
        if guard:
            return guard
        data = request.get_json()

        # Get start time as string (model expects StringField)
        start_time = None
        if 'start_time' in data and data['start_time']:
            start_time = data['start_time']  # Keep as string in HH:MM:SS format

        # Get references
        service = None
        package = None
        product = None
        membership = None
        staff = None
        item_name = None

        from models import Service, Package, Membership, MembershipPlan, Staff as StaffModel
        
        # Ensure bill has a branch assigned
        if not bill.branch:
            current_user = get_current_user()
            appointment = None
            if bill.appointment:
                try:
                    bill.appointment.reload()
                    appointment = bill.appointment
                except Exception:
                    appointment = bill.appointment
            branch = resolve_bill_branch(
                current_user=current_user,
                appointment=appointment,
                customer=bill.customer
            )
            if branch:
                bill.branch = branch
                bill.save()
            else:
                return jsonify({'error': 'Bill must have a branch assigned before adding items'}), 400
        
        if data.get('service_id'):
            try:
                service = Service.objects.get(id=data['service_id'])
                # Validate: reject if service belongs to a DIFFERENT branch (allow legacy items with no branch)
                if bill.branch and service.branch and str(service.branch.id) != str(bill.branch.id):
                    return jsonify({'error': 'Service does not belong to this branch'}), 400
            except Service.DoesNotExist:
                return jsonify({'error': 'Service not found'}), 404
        if data.get('package_id'):
            try:
                package = Package.objects.get(id=data['package_id'])
                # Validate: reject if package belongs to a DIFFERENT branch (allow legacy items with no branch)
                if bill.branch and package.branch and str(package.branch.id) != str(bill.branch.id):
                    return jsonify({'error': 'Package does not belong to this branch'}), 400
            except Package.DoesNotExist:
                return jsonify({'error': 'Package not found'}), 404
        if data.get('product_id'):
            try:
                product = Product.objects.get(id=data['product_id'])
                # Validate: reject if product belongs to a DIFFERENT branch (allow legacy items with no branch)
                if bill.branch and product.branch and str(product.branch.id) != str(bill.branch.id):
                    return jsonify({'error': 'Product does not belong to this branch'}), 400
            except Product.DoesNotExist:
                return jsonify({'error': 'Product not found'}), 404
        if data.get('membership_id'):
            try:
                membership_plan = MembershipPlan.objects.get(id=data['membership_id'])
                item_name = membership_plan.name
            except MembershipPlan.DoesNotExist:
                # Try to find by name if ID lookup fails
                if data.get('name'):
                    membership_plan = MembershipPlan.objects(name=data['name'], status='active').first()
                    if membership_plan:
                        item_name = membership_plan.name
                    else:
                        return jsonify({'error': f'Membership plan not found: {data.get("name", "unknown")}'}), 404
                else:
                    return jsonify({'error': 'Membership plan not found'}), 404
            except Exception as e:
                # If ID lookup fails with other error, try name fallback
                if data.get('name'):
                    membership_plan = MembershipPlan.objects(name=data['name'], status='active').first()
                    if membership_plan:
                        item_name = membership_plan.name
                    else:
                        return jsonify({'error': f'Membership plan not found: {data.get("name", "unknown")}'}), 404
                else:
                    return jsonify({'error': f'Membership plan lookup error: {str(e)}'}), 500
        elif data.get('item_type') == 'membership' and data.get('name') and not data.get('membership_id'):
            # Handle case where only name is provided (no membership_id)
            membership_plan = MembershipPlan.objects(name=data['name'], status='active').first()
            if membership_plan:
                item_name = membership_plan.name
            else:
                return jsonify({'error': f'Membership plan not found: {data.get("name", "unknown")}'}), 404
        if data.get('staff_id'):
            try:
                staff = StaffModel.objects.get(id=data['staff_id'])
            except:
                pass

        # Determine item name based on item type (for denormalized storage)
        # Note: item_name may already be set from MembershipPlan lookup above
        if service:
            item_name = service.name
        elif package:
            item_name = package.name
        elif product:
            item_name = product.name

        # Final fallback: use name from request data (frontend sends it for memberships)
        if not item_name:
            item_name = data.get('name')

        item = BillItemEmbedded(
            item_type=data['item_type'],
            name=item_name,
            service=service,
            package=package,
            product=product,
            membership=membership,
            staff=staff,
            start_time=start_time,
            price=data['price'],
            cost_price=float(product.cost or 0) if product else None,
            discount=data.get('discount', 0),
            quantity=data.get('quantity', 1),
            total=data['total']
        )

        # Validate product stock availability (but don't reduce stock yet - will be reduced on checkout)
        if product and data.get('quantity'):
            quantity_requested = int(data.get('quantity', 1))
            if product.stock_quantity is not None:
                if product.stock_quantity < quantity_requested:
                    return jsonify({
                        'error': f'Insufficient stock. Only {product.stock_quantity} units available'
                    }), 400

        # Use atomic $push to avoid race condition when adding items in parallel
        result = Bill.objects(id=id).update_one(push__items=item)
        print(f"[ADD_ITEM] Bill {id}: $push result={result}, item_type={data['item_type']}, name={item_name}")
        bill.reload()
        print(f"[ADD_ITEM] Bill {id}: after reload, items count={len(bill.items)}, items={[i.name for i in bill.items]}")
        refresh_pending_snapshot(bill)

        return jsonify({
            'id': len(bill.items) - 1,  # Return index
            'message': 'Item added to bill successfully',
            'product_stock_validated': product is not None
        }), 201
    except Bill.DoesNotExist:
        return jsonify({'error': f'Bill not found with ID: {id}'}), 404
    except Exception as e:
        import traceback
        print(f"[ADD_ITEM] Error adding item to bill {id}: {str(e)}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500

def _build_embedded_items_from_payload(items_payload, bill_branch):
    """Validate and build BillItemEmbedded list from a raw items payload.

    Returns (embedded_items, error_response) where one is None.
    Shared by POST /bills (when items are included) and POST /bills/<id>/items/bulk.
    """
    from models import Service, Package, MembershipPlan, Staff as StaffModel

    if not items_payload:
        return [], None

    def _valid_ids(key):
        ids = set()
        for it in items_payload:
            v = it.get(key)
            if v and ObjectId.is_valid(str(v)):
                ids.add(str(v))
        return list(ids)

    service_ids = _valid_ids('service_id')
    package_ids = _valid_ids('package_id')
    product_ids = _valid_ids('product_id')
    staff_ids = _valid_ids('staff_id')
    membership_ids = _valid_ids('membership_id')

    service_map = {str(s.id): s for s in Service.objects(id__in=service_ids)} if service_ids else {}
    package_map = {str(p.id): p for p in Package.objects(id__in=package_ids)} if package_ids else {}
    product_map = {str(p.id): p for p in Product.objects(id__in=product_ids)} if product_ids else {}
    staff_map = {str(s.id): s for s in StaffModel.objects(id__in=staff_ids)} if staff_ids else {}
    membership_plan_map = {str(p.id): p for p in MembershipPlan.objects(id__in=membership_ids)} if membership_ids else {}

    name_only_membership_names = [
        (it.get('name') or '').strip()
        for it in items_payload
        if it.get('item_type') == 'membership' and not it.get('membership_id') and it.get('name')
    ]
    if name_only_membership_names:
        for p in MembershipPlan.objects(name__in=name_only_membership_names, status='active'):
            membership_plan_map[p.name.lower()] = p

    embedded_items = []
    product_qty_in_batch = {}

    for data_item in items_payload:
        service = service_map.get(str(data_item.get('service_id'))) if data_item.get('service_id') else None
        if data_item.get('service_id') and not service:
            return None, (jsonify({'error': f'Service not found: {data_item.get("service_id")}'}), 404)
        if service and bill_branch and service.branch and str(service.branch.id) != str(bill_branch.id):
            return None, (jsonify({'error': f'Service {service.name} does not belong to this branch'}), 400)

        package = package_map.get(str(data_item.get('package_id'))) if data_item.get('package_id') else None
        if data_item.get('package_id') and not package:
            return None, (jsonify({'error': f'Package not found: {data_item.get("package_id")}'}), 404)
        if package and bill_branch and package.branch and str(package.branch.id) != str(bill_branch.id):
            return None, (jsonify({'error': f'Package {package.name} does not belong to this branch'}), 400)

        product = product_map.get(str(data_item.get('product_id'))) if data_item.get('product_id') else None
        if data_item.get('product_id') and not product:
            return None, (jsonify({'error': f'Product not found: {data_item.get("product_id")}'}), 404)
        if product and bill_branch and product.branch and str(product.branch.id) != str(bill_branch.id):
            return None, (jsonify({'error': f'Product {product.name} does not belong to this branch'}), 400)

        staff = staff_map.get(str(data_item.get('staff_id'))) if data_item.get('staff_id') else None

        item_name = None
        if data_item.get('membership_id'):
            mp = membership_plan_map.get(str(data_item['membership_id']))
            if not mp and data_item.get('name'):
                mp = membership_plan_map.get(data_item['name'].lower())
            if not mp:
                return None, (jsonify({'error': f'Membership plan not found: {data_item.get("name", data_item.get("membership_id"))}'}), 404)
            item_name = mp.name
        elif data_item.get('item_type') == 'membership' and data_item.get('name'):
            mp = membership_plan_map.get(data_item['name'].lower())
            if not mp:
                return None, (jsonify({'error': f'Membership plan not found: {data_item.get("name")}'}), 404)
            item_name = mp.name

        if service:
            item_name = service.name
        elif package:
            item_name = package.name
        elif product:
            item_name = product.name
        if not item_name:
            item_name = data_item.get('name')

        if product and data_item.get('quantity'):
            qty = int(data_item.get('quantity', 1) or 1)
            pid = str(product.id)
            product_qty_in_batch[pid] = product_qty_in_batch.get(pid, 0) + qty
            if product.stock_quantity is not None and product.stock_quantity < product_qty_in_batch[pid]:
                return None, (jsonify({
                    'error': f'Insufficient stock for {product.name}. Only {product.stock_quantity} units available'
                }), 400)

        embedded_items.append(BillItemEmbedded(
            item_type=data_item['item_type'],
            name=item_name,
            service=service,
            package=package,
            product=product,
            membership=None,
            staff=staff,
            start_time=data_item.get('start_time') or None,
            price=data_item['price'],
            cost_price=float(product.cost or 0) if product else None,
            discount=data_item.get('discount', 0),
            quantity=data_item.get('quantity', 1),
            total=data_item['total']
        ))

    return embedded_items, None


@bill_bp.route('/bills/<id>/items/bulk', methods=['POST'])
def add_bill_items_bulk(id):
    """Add multiple items to a bill in a single request.

    Body: { "items": [ { item_type, service_id?, package_id?, product_id?, membership_id?,
                         staff_id?, start_time?, price, discount?, quantity?, total, name? } , ... ] }

    This avoids the N+1 HTTP round-trip cost of adding items one at a time during checkout.
    All referenced Services/Packages/Products/Staff/MembershipPlans are batch-fetched in bulk.
    """
    try:
        if not id or len(id) < 10:
            return jsonify({'error': f'Invalid bill ID format: {id}'}), 400

        bill = Bill.objects.get(id=id)
        guard = reject_if_finalized(bill)
        if guard:
            return guard
        data = request.get_json() or {}
        items_payload = data.get('items') or []
        if not isinstance(items_payload, list) or not items_payload:
            return jsonify({'error': 'items array is required'}), 400

        from models import Service, Package, Membership as MembershipModel, MembershipPlan, Staff as StaffModel

        # Ensure bill has a branch assigned
        if not bill.branch:
            current_user = get_current_user()
            appointment = None
            if bill.appointment:
                try:
                    bill.appointment.reload()
                    appointment = bill.appointment
                except Exception:
                    appointment = bill.appointment
            branch = resolve_bill_branch(
                current_user=current_user,
                appointment=appointment,
                customer=bill.customer
            )
            if branch:
                bill.branch = branch
                bill.save()
            else:
                return jsonify({'error': 'Bill must have a branch assigned before adding items'}), 400

        # Delegate validation + embedded item construction to the shared helper
        embedded_items, err = _build_embedded_items_from_payload(items_payload, bill.branch)
        if err:
            response, status = err
            return response, status

        # Single atomic $push with $each for the whole batch — one DB round-trip.
        # MongoEngine 0.27 misparses `push__items__each=...` as a path
        # ($push: {"items.each": [...]}), which MongoDB rejects with
        # "Cannot create field 'each' in element {items: []}". The correct
        # MongoEngine syntax that emits $push: {items: {$each: [...]}} is
        # push_all__items=list.
        if embedded_items:
            Bill.objects(id=id).update_one(push_all__items=embedded_items)
            refresh_pending_snapshot(bill)

        return jsonify({
            'message': f'Added {len(embedded_items)} item(s) to bill',
            'count': len(embedded_items)
        }), 201
    except Bill.DoesNotExist:
        return jsonify({'error': f'Bill not found with ID: {id}'}), 404
    except Exception as e:
        import traceback
        print(f"[ADD_ITEMS_BULK] Error: {str(e)}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500

@bill_bp.route('/bills/<bill_id>/items/<int:item_id>', methods=['DELETE'])
def remove_bill_item(bill_id, item_id):
    """Remove item from bill"""
    try:
        bill = Bill.objects.get(id=bill_id)
        guard = reject_if_finalized(bill)
        if guard:
            return guard

        if item_id < 0 or item_id >= len(bill.items):
            return jsonify({'error': 'Item not found'}), 404

        bill.items.pop(item_id)
        bill.save()
        refresh_pending_snapshot(bill)

        return jsonify({'message': 'Item removed from bill successfully'})
    except Bill.DoesNotExist:
        return jsonify({'error': 'Bill not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@bill_bp.route('/bills/<id>/checkout', methods=['POST'])
@require_auth
def checkout_bill(id, current_user=None):
    """Complete checkout process for a bill"""
    try:
        bill = Bill.objects.get(id=id)
        data = request.get_json()
        
        # Validate required fields
        if not data:
            print(f"[CHECKOUT] Error: Request body is missing for bill {id}")
            return jsonify({'error': 'Request body is required'}), 400
        
        if 'payment_mode' not in data or not data.get('payment_mode'):
            print(f"[CHECKOUT] Error: payment_mode is missing for bill {id}. Data: {data}")
            return jsonify({'error': 'payment_mode is required'}), 400

        print(f"[CHECKOUT] Processing checkout for bill {id}, payment_mode: {data.get('payment_mode')}")

        # Check if bill is already checked out to prevent double stock reduction
        is_already_checked_out = (bill.booking_status == 'service-completed' and bill.payment_mode)

        # Get current user and check permissions
        current_user = get_current_user()
        user_role = current_user.get('role') if current_user else 'staff'
        
        # Validate bill has items
        if not bill.items or len(bill.items) == 0:
            print(f"[CHECKOUT] Error: Bill {id} has no items")
            return jsonify({'error': 'Bill must have at least one item before checkout'}), 400

        # Calculate subtotal from items (post item-level discount)
        subtotal = sum([float(item.total) if item.total else 0.0 for item in bill.items])
        subtotal = float(subtotal) if subtotal else 0.0
        # Gross total before any item-level discounts (for correct percentage calculations)
        gross_total = sum(
            float(item.price or 0) * float(item.quantity or 1) for item in bill.items
        )
        
        print(f"[CHECKOUT] Bill {id} subtotal: {subtotal}, gross: {gross_total}, items count: {len(bill.items)}")

        # Resolve bill branch early — must happen before any approval request is created
        # so that DiscountApprovalRequest.branch is set correctly and owners can find it
        # via the branch filter in the Discount Approvals page.
        if not bill.branch:
            _appointment = None
            if bill.appointment:
                try:
                    bill.appointment.reload()
                    _appointment = bill.appointment
                except Exception:
                    _appointment = bill.appointment
            _resolved_branch = resolve_bill_branch(
                current_user=current_user,
                appointment=_appointment,
                customer=bill.customer
            )
            if _resolved_branch:
                bill.branch = _resolved_branch
                print(f"[CHECKOUT] Resolved bill branch early: {_resolved_branch.name} (ID: {_resolved_branch.id})")

        # Membership discount is OPT-IN — applied only when the frontend explicitly
        # sends discount_type='membership'. Staff can choose to apply it, use a manual
        # discount instead, or skip discounts entirely.
        # The discount applies only to services/packages/products — NOT to the membership
        # plan purchase itself (a customer should not discount the plan they're buying).
        membership_discount_applied = False
        offer_applied = False
        applied_offer_snapshot = None
        discount_amount = 0.0
        discount_type = 'fix'

        requested_discount_type = (data.get('discount_type') or '').lower()

        # === Offer handling (single-offer rule) ===
        # If the frontend specifies applied_offer_id, validate the offer and apply it
        # as the bill discount. An applied offer overrides the membership auto-discount
        # so a membership customer never gets two discounts stacked.
        applied_offer_id = data.get('applied_offer_id')
        if applied_offer_id:
            try:
                offer = Offer.objects(id=applied_offer_id).first()
            except Exception:
                offer = None
            if not offer:
                response = jsonify({'error': 'Selected offer not found'})
                response.headers.add('Access-Control-Allow-Origin', '*')
                return response, 400
            if not offer.is_currently_valid():
                response = jsonify({'error': f"Offer '{offer.name}' is not currently active"})
                response.headers.add('Access-Control-Allow-Origin', '*')
                return response, 400

            eligible_subtotal_for_offer = sum(
                float(item.total) if item.total else 0.0
                for item in bill.items
                if (item.item_type or '') != 'membership'
            )

            # Membership-type offers require the customer to have an active membership
            if offer.offer_type == 'membership':
                has_active_membership = False
                if bill.customer:
                    try:
                        bill.customer.reload()
                        active_membership = Membership.objects(
                            customer=bill.customer,
                            status='active',
                            expiry_date__gte=datetime.utcnow()
                        ).first()
                        has_active_membership = bool(active_membership)
                    except Exception:
                        has_active_membership = False
                if not has_active_membership:
                    response = jsonify({'error': f"Offer '{offer.name}' is for membership customers only"})
                    response.headers.add('Access-Control-Allow-Origin', '*')
                    return response, 400

            offer_discount_amount = float(eligible_subtotal_for_offer) * (float(offer.discount_percentage or 0) / 100.0)
            discount_amount = offer_discount_amount
            discount_type = 'offer'
            offer_applied = True
            applied_offer_snapshot = {
                'id': str(offer.id),
                'name': offer.name,
                'type': offer.offer_type,
                'percentage': float(offer.discount_percentage or 0),
                'amount': round(offer_discount_amount, 2),
            }
            print(f"[CHECKOUT] Offer applied: {offer.name} ({offer.discount_percentage}%) -> ₹{offer_discount_amount:.2f}")

        if not offer_applied and requested_discount_type == 'membership':
            # Membership discount applies ONLY to customers who already have an
            # active membership at the time of this bill. A plan being purchased
            # in this same bill does NOT activate retroactively — it kicks in
            # from the customer's next visit.
            candidate_plans = []

            if bill.customer:
                bill.customer.reload()
                active_membership = Membership.objects(
                    customer=bill.customer,
                    status='active',
                    expiry_date__gte=datetime.utcnow()
                ).first()
                if active_membership and active_membership.plan:
                    active_membership.plan.reload()
                    candidate_plans.append(active_membership.plan)

            # Pre-compute each plan's eligibility info: percentage + whitelist of service ids
            # (empty whitelist = applies to all non-membership items).
            plan_specs = []
            for plan in candidate_plans:
                pct = float(plan.allocated_discount or 0)
                if pct <= 0:
                    continue
                raw_refs = plan._data.get('applicable_services') or []
                service_ids = set()
                for ref in raw_refs:
                    try:
                        sid = ref.id if hasattr(ref, 'id') else ref
                        service_ids.add(str(sid))
                    except Exception:
                        continue
                # Strict mapping: only plans with explicitly ticked services
                # contribute a discount. A plan with no services in its
                # applicable_services list is "configured but inert" — owner
                # must pick services in the Membership editor before it
                # discounts anything.
                if not service_ids:
                    continue
                plan_specs.append({
                    'percent': pct,
                    'service_ids': service_ids,
                })

            # Per-item: pick the best applicable plan and apply that plan's percentage.
            # Also write the rupee amount back onto each item's `membership_discount`
            # field so the invoice / bill history can show a per-line breakdown.
            membership_discount_total = 0.0
            for item in bill.items:
                # Reset every line up-front in case this bill is being checked
                # out again (e.g., discount approval cycle) — stale per-line
                # values from a prior pass would otherwise linger.
                item.membership_discount = 0.0

                if (item.item_type or '') == 'membership':
                    continue  # never discount the membership plan purchase itself
                item_total = float(item.total or 0)
                if item_total <= 0:
                    continue

                item_service_id = _get_raw_ref_id(item, 'service') if item.item_type == 'service' else None
                item_service_id_str = str(item_service_id) if item_service_id else None

                best_pct_for_item = 0.0
                for spec in plan_specs:
                    # Strict mapping: only services whose id is in the plan's
                    # applicable_services list get the discount. Packages and
                    # products are never discounted by membership.
                    if item_service_id_str and item_service_id_str in spec['service_ids']:
                        if spec['percent'] > best_pct_for_item:
                            best_pct_for_item = spec['percent']

                if best_pct_for_item > 0:
                    line_discount = round(item_total * (best_pct_for_item / 100.0), 2)
                    item.membership_discount = line_discount
                    membership_discount_total += line_discount

            if membership_discount_total > 0:
                discount_amount = membership_discount_total
                discount_type = 'membership'
                membership_discount_applied = True
                print(f"[CHECKOUT] Membership discount (per-item): ₹{membership_discount_total:.2f} across {len(plan_specs)} eligible plan(s)")
        
        # Always calculate item-level discounts regardless of membership
        # (membership covers bill-level discount; item discounts are always manual)
        item_level_discount = 0
        for item in (bill.items or []):
            item_disc = float(item.discount or 0)
            item_price = float(item.price or 0)
            if item_disc > 0 and item_price > 0:
                item_level_discount += item_price * item_disc / 100.0

        # If no membership and no offer discount, also handle manual bill-level discount
        if not membership_discount_applied and not offer_applied:
            # Get discount from request
            discount_amount = float(data.get('discount_amount', 0) or 0)
            discount_type = data.get('discount_type', 'fix')

            # Calculate discount percentage for manual discounts
            discount_percent = 0
            if discount_type == 'percentage':
                discount_percent = float(discount_amount)
                discount_amount = float(subtotal) * (float(discount_amount) / 100.0)
            elif discount_amount > 0 and gross_total > 0:
                discount_percent = (discount_amount / gross_total) * 100
        else:
            # Membership or offer discount already set; no bill-level manual discount
            discount_percent = 0

        # Total discount subject to approval = bill-level manual + item-level manual
        # (membership/offer discounts are automatic and never need staff approval)
        skip_bill_discount_for_approval = membership_discount_applied or offer_applied
        total_discount_for_approval = (0 if skip_bill_discount_for_approval else discount_amount) + item_level_discount

        # Compute overall percent for the approval record
        if total_discount_for_approval > 0 and gross_total > 0:
            discount_percent = (total_discount_for_approval / gross_total) * 100

        # Non-owner applying ANY manual discount → needs approval
        if total_discount_for_approval > 0 and user_role != 'owner':
            approval_code_input = (data.get('approval_code') or '').strip()

            # Validate approval code first if one was provided
            matched_code = None
            if approval_code_input:
                code_hash = hash_approval_code(approval_code_input)
                matched_code = ApprovalCode.objects(code_hash=code_hash, is_active=True).first()

                code_error = None
                if not matched_code:
                    code_error = 'Invalid approval code'
                elif is_code_expired(matched_code.expires_at):
                    code_error = 'Approval code has expired'
                elif not can_use_code(matched_code.usage_count, matched_code.max_uses):
                    code_error = 'Approval code has reached its usage limit'

                if code_error:
                    print(f"[CHECKOUT] Approval code rejected for bill {id}: {code_error}")
                    response = jsonify({
                        'error': code_error,
                        'code_invalid': True,
                        'requires_approval': True,
                        'message': code_error
                    })
                    response.headers.add('Access-Control-Allow-Origin', '*')
                    return response, 400

            # Check if an approved approval already exists for THIS bill
            approved = DiscountApprovalRequest.objects(
                bill=bill, approval_status='approved'
            ).first()

            if not approved:
                if approval_code_input and matched_code:
                    # Code is valid — create or update approval as approved
                    staff_ref = None
                    if current_user.get('user_type') == 'staff':
                        try:
                            staff_ref = Staff.objects(id=current_user['user_id']).first()
                        except Exception:
                            pass

                    approval_req = DiscountApprovalRequest.objects(
                        bill=bill, approval_status='pending'
                    ).first()

                    if approval_req:
                        approval_req.approval_status = 'approved'
                        approval_req.approval_method = 'code'
                        approval_req.approval_code_used = matched_code.code_hash
                        approval_req.approved_at = datetime.utcnow()
                        approval_req.updated_at = datetime.utcnow()
                        approval_req.save()
                    else:
                        approval_req = DiscountApprovalRequest(
                            bill=bill,
                            requested_by=staff_ref,
                            requested_by_name=current_user.get('name', 'Unknown'),
                            requested_by_role=user_role,
                            branch=bill.branch,
                            requested_discount_percent=discount_percent,
                            requested_discount_amount=total_discount_for_approval,
                            reason=data.get('discount_reason', 'Discount requested'),
                            approval_status='approved',
                            approval_method='code',
                            approval_code_used=matched_code.code_hash,
                            approved_at=datetime.utcnow(),
                        )
                        approval_req.save()

                    matched_code.usage_count += 1
                    matched_code.save()

                    bill.discount_approval_status = 'approved'
                    bill.discount_approval_request = approval_req
                    bill.save()
                    print(f"[CHECKOUT] Discount approved via code for bill {id}")
                    # Fall through to normal checkout below

                elif not approval_code_input:
                    # No code provided — create/reuse pending approval request
                    pending = DiscountApprovalRequest.objects(
                        bill=bill, approval_status='pending'
                    ).first()

                    if not pending:
                        staff_ref = None
                        if current_user.get('user_type') == 'staff':
                            try:
                                staff_ref = Staff.objects(id=current_user['user_id']).first()
                            except Exception:
                                pass

                        pending = DiscountApprovalRequest(
                            bill=bill,
                            requested_by=staff_ref,
                            requested_by_name=current_user.get('name', 'Unknown'),
                            requested_by_role=user_role,
                            branch=bill.branch,
                            requested_discount_percent=discount_percent,
                            requested_discount_amount=total_discount_for_approval,
                            reason=data.get('discount_reason', 'Discount requested'),
                        )
                        pending.save()

                        bill.discount_approval_status = 'pending'
                        bill.discount_approval_request = pending
                        bill.save()
                        print(f"[CHECKOUT] Created discount approval request {pending.id} for bill {id}")

                        try:
                            Notification(
                                type='discount_approval',
                                title='Discount Approval Request',
                                message=f"{current_user.get('name', 'Staff')} requested {discount_percent:.0f}% discount on bill {bill.bill_number}",
                                for_roles=['manager', 'owner'],
                                branch=bill.branch,
                                reference_id=str(pending.id),
                            ).save()
                        except Exception as notif_err:
                            print(f"[CHECKOUT] Warning: Failed to create notification: {notif_err}")

                    response = jsonify({
                        'error': 'Discount requires owner approval',
                        'requires_approval': True,
                        'approval_id': str(pending.id),
                        'message': 'Discount approval request submitted. Owner must approve before checkout.'
                    })
                    response.headers.add('Access-Control-Allow-Origin', '*')
                    return response, 403

        # Calculate tax on amount after membership discount
        tax_rate = float(data.get('tax_rate', 0) or 0)
        amount_after_all_discounts = float(subtotal) - float(discount_amount)
        if amount_after_all_discounts < 0:
            amount_after_all_discounts = 0.0

        # Use pre-calculated tax values from frontend if provided (handles inclusive/exclusive pricing)
        if data.get('tax_amount') is not None:
            tax_amount = float(data.get('tax_amount', 0) or 0)
        else:
            tax_amount = float(amount_after_all_discounts) * (float(tax_rate) / 100.0)

        # Calculate final amount — use frontend value if provided (inclusive pricing differs)
        if data.get('final_amount') is not None:
            final_amount = float(data.get('final_amount', 0) or 0)
        else:
            final_amount = amount_after_all_discounts + tax_amount

        card_fee_percent = 0.0
        card_fee_amount = 0.0
        if data.get('payment_mode') == 'card':
            card_fee_percent = float(data.get('card_fee_percent', 0) or 0)
            if card_fee_percent < 0 or card_fee_percent > 25:
                return jsonify({'error': 'Card fee percentage must be between 0 and 25'}), 400
            if card_fee_percent > 0:
                card_fee_amount = round(float(final_amount) * (card_fee_percent / 100.0), 2)
                final_amount = round(float(final_amount) + card_fee_amount, 2)

        # Update bill_date if provided in checkout data (for selected date from frontend)
        if data.get('bill_date'):
            try:
                date_str = data.get('bill_date')
                if isinstance(date_str, str) and len(date_str) == 10:  # YYYY-MM-DD format
                    # Parse as local date and convert to UTC
                    # Assuming IST (UTC+5:30), use noon local time to avoid edge cases
                    local_date = datetime.strptime(date_str, '%Y-%m-%d')
                    # Use noon local time (to avoid timezone edge cases) and convert to UTC
                    bill.bill_date = local_date.replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(hours=5, minutes=30)
            except (ValueError, AttributeError):
                # If parsing fails, keep existing bill_date
                pass

        # Store referral discount if provided by frontend
        referral_discount = float(data.get('referral_discount', 0) or 0)

        # Get card bank if payment mode is card
        card_bank = data.get('card_bank') if data.get('payment_mode') == 'card' else None

        # Customer Signature feature: if this bill was already checked out (an Invoice
        # already exists), do NOT re-run the financial-field overwrite below — this was
        # a pre-existing latent bug (checkout could silently rewrite subtotal/discount/
        # tax/final_amount/payment_mode on a second call with no guard). Now that a
        # signed invoice's frozen snapshot must never drift, a repeat checkout call
        # just returns the existing invoice instead of mutating anything.
        _existing_invoice_for_bill = Invoice.objects(bill=bill.id).first()
        if _existing_invoice_for_bill:
            existing_invoice_data = _build_invoice_data(bill)
            return jsonify({
                'message': 'Bill was already checked out',
                'bill_number': bill.bill_number,
                'final_amount': bill.final_amount,
                'invoice': existing_invoice_data,
            })

        # Update bill
        bill.subtotal = subtotal
        bill.discount_amount = discount_amount
        bill.discount_type = discount_type
        # Persist or clear the offer snapshot. Single-offer rule means at most one
        # offer is recorded on the bill at any time.
        bill.applied_offer = applied_offer_snapshot if offer_applied else {}
        bill.referral_discount = referral_discount
        bill.tax_amount = tax_amount
        bill.tax_rate = tax_rate
        bill.card_fee_percent = card_fee_percent
        bill.card_fee_amount = card_fee_amount
        bill.final_amount = final_amount
        bill.payment_mode = data['payment_mode']
        bill.card_bank = card_bank
        # Always set to 'service-completed' when checkout happens to mark as paid
        bill.booking_status = 'service-completed'
        # Customer Signature feature: staff who processed this checkout, for the
        # invoice's audit trail (no bill-level equivalent existed before this).
        if current_user and current_user.get('user_id'):
            try:
                bill.checked_out_by = Staff.objects(id=current_user['user_id']).first()
            except Exception:
                pass
        # Only reset approval status if owner is checking out without prior approval flow
        if bill.discount_approval_status not in ('approved',):
            bill.discount_approval_status = 'none'
        bill.updated_at = datetime.utcnow()

        # Update product stock — batch validate + bulk atomic decrement.
        # OLD: per product → .reload() + .save() (2 DB round-trips each, sequential).
        # NEW: 1 query to fetch all stock + 1 bulk_write to decrement all. O(1) round-trips.
        if not is_already_checked_out:
            # Aggregate required quantity per product ID (handles duplicate product rows)
            product_qty_needed = {}
            product_item_refs = {}
            for item in bill.items:
                if item.item_type != 'product':
                    continue
                ref_id = _get_raw_ref_id(item, 'product')
                if not ref_id:
                    continue
                pid = str(ref_id)
                qty = int(item.quantity) if item.quantity else 1
                product_qty_needed[pid] = product_qty_needed.get(pid, 0) + qty
                product_item_refs[pid] = item

            if product_qty_needed:
                # Single query: pull current stock + branch for all products in this bill
                current_products = {
                    str(p.id): p
                    for p in Product.objects(id__in=list(product_qty_needed.keys())).only(
                        'id', 'name', 'stock_quantity', 'branch', 'stock_unit'
                    )
                }

                # Validate all products before we touch any of them (all-or-nothing)
                for pid, qty_needed in product_qty_needed.items():
                    product = current_products.get(pid)
                    if not product:
                        return jsonify({'error': f'Product not found: {pid}'}), 400

                    # Branch check (legacy items with no branch are allowed)
                    product_branch_id = _get_raw_ref_id(product, 'branch')
                    if bill.branch and product_branch_id and str(product_branch_id) != str(bill.branch.id):
                        return jsonify({'error': f'Product {product.name} does not belong to this branch'}), 400

                    if product.stock_quantity is not None and product.stock_quantity < qty_needed:
                        return jsonify({
                            'error': f'Insufficient stock for product: {product.name}. '
                                     f'Available: {product.stock_quantity}, Required: {qty_needed}'
                        }), 400

                # All validations passed — single bulk_write decrements all stocks atomically
                try:
                    from pymongo import UpdateOne
                    from mongoengine.connection import get_db
                    operations = [
                        UpdateOne(
                            {'_id': ObjectId(pid)},
                            {'$inc': {'stock_quantity': -qty},
                             '$set': {'updated_at': datetime.utcnow()}}
                        )
                        for pid, qty in product_qty_needed.items()
                    ]
                    if operations:
                        get_db()['products'].bulk_write(operations, ordered=False)
                except Exception as stock_err:
                    print(f"[CHECKOUT] Stock decrement failed: {stock_err}")
                    return jsonify({'error': 'Failed to update product stock'}), 500

                # Keep an audit trail of product stock movement caused by billing.
                try:
                    from datetime import date as date_type
                    for pid, qty in product_qty_needed.items():
                        item = product_item_refs.get(pid)
                        product = current_products.get(pid)
                        if not product:
                            continue
                        ProductConsumptionLog(
                            product=product,
                            branch=bill.branch,
                            quantity=qty,
                            unit=getattr(product, 'stock_unit', None) or 'units',
                            consumption_date=date_type.today(),
                            service_name='Product sale',
                            period_label='Bill checkout',
                            reason=f'Bill #{bill.bill_number}',
                            consumption_type='sale',
                            bill=bill,
                            created_by_name=current_user.get('name') if isinstance(current_user, dict) else None
                        ).save()
                except Exception as log_err:
                    print(f"[CHECKOUT] Product consumption log failed for bill {bill.id}: {log_err}")

        bill.save()

        # Create Membership records for membership items (only for new checkouts).
        # If the customer already has an active membership, expire it — a new plan
        # purchase is treated as an upgrade/replacement, not a second concurrent plan.
        if not is_already_checked_out and bill.customer:
            membership_items_updated = False
            for item in bill.items:
                if item.item_type == 'membership' and item.name:
                    try:
                        # Look up the MembershipPlan by name
                        plan = MembershipPlan.objects(name=item.name, status='active').first()
                        if not plan:
                            # Fallback: try case-insensitive match
                            plan = MembershipPlan.objects(name__iexact=item.name).first()

                        if plan:
                            now = datetime.utcnow()

                            # Expire any existing active membership(s) for this customer.
                            # Atomic update_one avoids a read-modify-save race if the
                            # customer had somehow ended up with multiple active plans.
                            expired_count = Membership.objects(
                                customer=bill.customer,
                                status='active'
                            ).update(
                                set__status='replaced',
                                set__expiry_date=now,
                                set__updated_at=now
                            )
                            if expired_count:
                                print(f"[CHECKOUT] Replaced {expired_count} prior active membership(s) for customer {bill.customer.id}")

                            # Create the new Membership record
                            new_membership = Membership(
                                name=plan.name,
                                customer=bill.customer,
                                plan=plan,
                                branch=bill.branch,
                                price=float(item.price) if item.price else float(plan.price),
                                purchase_date=now,
                                expiry_date=now + timedelta(days=plan.validity_days),
                                status='active'
                            )
                            new_membership.save()

                            # Link the bill item to the new Membership record
                            item.membership = new_membership
                            membership_items_updated = True

                            print(f"[CHECKOUT] Created Membership '{plan.name}' for customer {bill.customer.id}, expires {new_membership.expiry_date}")
                        else:
                            print(f"[CHECKOUT] Warning: MembershipPlan not found for name '{item.name}'")
                    except Exception as e:
                        print(f"[CHECKOUT] Warning: Failed to create Membership for item '{item.name}': {e}")

            if membership_items_updated:
                bill.save()

        # Record payment transaction in cash register (all payment modes, only for new checkouts)
        cash_txn_warning = None
        if not is_already_checked_out and final_amount > 0:
            try:
                from datetime import date as date_type
                payment_mode = data['payment_mode']
                cash_txn = CashTransaction(
                    transaction_type='in',
                    branch=bill.branch,
                    amount=final_amount,
                    payment_method=payment_mode,
                    card_bank=card_bank,
                    source='bill',
                    bill_ref=bill,
                    reason=f'Bill #{bill.bill_number}',
                    notes=f'{payment_mode.upper()} payment for bill {bill.bill_number}',
                    transaction_date=date_type.today(),
                    transaction_time=datetime.now().strftime('%H:%M:%S')
                )
                cash_txn.save()
            except Exception as e:
                cash_txn_warning = f'Payment recorded but cash register entry failed: {e}'
                print(f"[CHECKOUT] Warning: Failed to record cash transaction: {e}")

        # Process referral rewards (only for new checkouts)
        referral_info = None
        if not is_already_checked_out and bill.customer:
            try:
                customer = bill.customer
                customer.reload()
                # Check if customer was referred and hasn't used referral reward yet
                if customer.referred_by and not customer.referral_reward_used:
                    referral_settings = ReferralProgramSettings.get_settings()
                    if referral_settings.enabled:
                        # Calculate referee discount (already applied via frontend) and referrer reward
                        if referral_settings.reward_type == 'percentage':
                            referrer_reward_amount = float(subtotal) * (referral_settings.referrer_reward_percentage / 100.0)
                            referee_discount_amount = float(subtotal) * (referral_settings.referee_reward_percentage / 100.0)
                        else:
                            referrer_reward_amount = referral_settings.referrer_reward_percentage
                            referee_discount_amount = referral_settings.referee_reward_percentage

                        # Update the Referral record with bill and reward amounts
                        referral_record = Referral.objects(referee=customer).first()
                        if referral_record:
                            referral_record.bill = bill
                            referral_record.referee_discount = referee_discount_amount
                            referral_record.referrer_reward = referrer_reward_amount
                            referral_record.save()

                        # Mark customer as having used referral reward
                        customer.referral_reward_used = True
                        customer.save()

                        referral_info = {
                            'referrerReward': referrer_reward_amount,
                            'refereeDiscount': referee_discount_amount
                        }
                        print(f"[CHECKOUT] Referral reward processed: referee discount ₹{referee_discount_amount:.2f}, referrer reward ₹{referrer_reward_amount:.2f}")
            except Exception as e:
                print(f"[CHECKOUT] Warning: Failed to process referral reward: {e}")

        # Create the Invoice record at checkout (fast insert), but DEFER PDF generation.
        # The HTML invoice modal doesn't need a PDF; download/share endpoints already fall
        # back to on-demand PDF generation when pdf_file_id is missing. Moving the reportlab
        # render + GridFS upload out of the request path removes ~3-6s from checkout.
        invoice_data = None
        if not is_already_checked_out:
            try:
                # Customer Signature feature: freeze the exact snapshot the customer
                # will be shown/signs against, once, here. Not the wrapped
                # _build_invoice_data (which merges live status fields) — this is
                # the pure material-content snapshot that becomes permanent at
                # finalization.
                material_invoice_data = _build_invoice_data_live(bill)
                snapshot_hash = compute_snapshot_hash(material_invoice_data)
                invoice = Invoice(
                    bill=bill,
                    invoice_number=material_invoice_data.get('invoice_number', bill.bill_number),
                    customer=bill.customer,
                    branch=bill.branch,
                    pdf_file_id=None,  # Generated lazily on first download/share
                    invoice_data=material_invoice_data,
                    generated_at=datetime.utcnow(),
                    status='generated',
                    invoice_status='awaiting_customer_confirmation',
                    signature_status='pending',
                    pdf_status='not_generated',
                    invoice_version=1,
                    snapshot_hash=snapshot_hash,
                )
                invoice.save()
                bill.invoice = invoice
                print(f"[CHECKOUT] Invoice document created (PDF deferred): invoice_id={invoice.id}, invoice_number={invoice.invoice_number}")
                invoice_data = _build_invoice_data(bill)  # wrapped, for the checkout response
            except Exception as e:
                print(f"[CHECKOUT] Warning: Failed to create Invoice document: {e}")
                import traceback
                traceback.print_exc()

        print(f"[CHECKOUT] Success: Bill {id} checked out successfully. Final amount: {bill.final_amount}")
        checkout_result = {
            'message': 'Checkout completed successfully',
            'bill_number': bill.bill_number,
            'final_amount': bill.final_amount
        }
        if referral_info:
            checkout_result['referral'] = referral_info
        if cash_txn_warning:
            checkout_result['cash_register_warning'] = cash_txn_warning

        # Bundle the invoice data directly in the response so the frontend doesn't
        # need a separate GET /invoice round-trip. Reuse the dict built during Invoice
        # creation to avoid computing it twice.
        try:
            checkout_result['invoice'] = invoice_data if invoice_data is not None else _build_invoice_data(bill)
        except Exception as inv_err:
            print(f"[CHECKOUT] Warning: inline invoice data build failed: {inv_err}")
            # Non-fatal — frontend will fall back to GET /invoice

        return jsonify(checkout_result)
    except Bill.DoesNotExist:
        print(f"[CHECKOUT] Error: Bill {id} not found")
        return jsonify({'error': 'Bill not found'}), 404
    except Exception as e:
        error_msg = str(e)
        print(f"[CHECKOUT] Error: Exception during checkout for bill {id}: {error_msg}")
        import traceback
        traceback.print_exc()
        return jsonify({'error': error_msg}), 500

@bill_bp.route('/bills/<id>/signature', methods=['GET'])
@require_auth
def get_bill_signature(id, current_user=None):
    """Fetch current signature/finalization state for a bill's invoice, without
    mutating anything. Used when reopening a bill — renders read-only instead
    of a blank pad if already finalized."""
    try:
        bill = _get_scoped_invoice_bill(id, current_user)
        invoice = Invoice.objects(bill=bill.id).first()
        if not invoice:
            return jsonify({'error': 'Invoice not found for this bill'}), 404

        checked_out_by_name = _staff_display_name(bill.checked_out_by)

        result = {
            'invoice_status': invoice.invoice_status,
            'signature_status': invoice.signature_status,
            'pdf_status': invoice.pdf_status,
            'invoice_version': invoice.invoice_version,
            'snapshot_hash': invoice.snapshot_hash,
            'signature': _signature_block(invoice),
            'checked_out_by': checked_out_by_name,
            'acknowledgment_statement': ACK_STATEMENT_TEXT.get(SIGNATURE_ACK_VERSION),
            'acknowledgment_version': SIGNATURE_ACK_VERSION,
        }
        whatsapp_result = get_invoice_notification_result(invoice)
        if whatsapp_result is not None:
            result['whatsapp_invoice'] = whatsapp_result
        return jsonify(result)
    except Bill.DoesNotExist:
        return jsonify({'error': 'Bill not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bill_bp.route('/bills/<id>/signature', methods=['POST'])
@require_auth
def submit_bill_signature(id, current_user=None):
    """Confirm (sign) or explicitly skip the customer signature for a bill,
    atomically finalizing the invoice. See the design plan for the full
    rationale — this mirrors the atomic-conditional-update pattern already
    used in discount_approval_routes.py's approve_with_code."""
    try:
        bill = _get_scoped_invoice_bill(id, current_user)
        data = request.get_json() or {}

        action = data.get('action')
        if action not in ('sign', 'skip'):
            return jsonify({'error': 'action must be "sign" or "skip"'}), 400

        idempotency_key = data.get('idempotency_key')
        if not idempotency_key:
            return jsonify({'error': 'idempotency_key is required'}), 400

        submitted_version = data.get('invoice_version')
        submitted_hash = data.get('snapshot_hash')
        if submitted_version is None or not submitted_hash:
            return jsonify({'error': 'invoice_version and snapshot_hash are required'}), 400

        invoice = Invoice.objects(bill=bill.id).first()
        if not invoice:
            return jsonify({'error': 'Invoice not found for this bill'}), 404

        # 1. Validate + normalize BEFORE touching the DB (so a bad signature never
        #    partially commits anything).
        signature_image = None
        signature_hash = None
        skip_reason = None
        if action == 'sign':
            try:
                signature_image, signature_hash = validate_and_normalize_signature(data.get('signature_image'))
            except ValueError as ve:
                return jsonify({'error': str(ve)}), 400
        else:
            skip_reason = (data.get('skip_reason') or '').strip()
            if not skip_reason:
                return jsonify({'error': 'skip_reason is required when action is "skip"'}), 400

        request_hash = compute_request_hash(
            action=action,
            invoice_version=submitted_version,
            snapshot_hash=submitted_hash,
            signature_hash=signature_hash,
            skip_reason=skip_reason,
            acknowledgment_version=SIGNATURE_ACK_VERSION,
        )

        # 2. Idempotency: reused key on an already-finalized invoice.
        if invoice.invoice_status == 'finalized':
            if invoice.finalize_idempotency_key == idempotency_key:
                if invoice.finalize_request_hash == request_hash:
                    return jsonify(_finalize_result_with_whatsapp(invoice, bill))
                return jsonify({'error': 'idempotency_key_reused_with_different_payload'}), 409
            return jsonify({
                'error': 'already_finalized',
                **_finalize_result(invoice),
            }), 409

        # 3. Version/snapshot binding — reject if the bill changed since the
        #    customer was shown this snapshot.
        if invoice.invoice_version != submitted_version or invoice.snapshot_hash != submitted_hash:
            return jsonify({
                'error': 'invoice_changed',
                'current_version': invoice.invoice_version,
            }), 409

        # 4. THE atomic write. Filtered on current state + version, so only one
        #    concurrent request can ever match — every other request (double
        #    tap, two tabs, two devices) falls through to the branches above.
        update_kwargs = {
            'set__invoice_status': 'finalized',
            'set__signature_status': 'signed' if action == 'sign' else 'skipped',
            'set__finalized_by': None,
            'set__finalized_at': datetime.utcnow(),
            'set__acknowledgment_version': SIGNATURE_ACK_VERSION,
            'set__finalize_idempotency_key': idempotency_key,
            'set__finalize_request_hash': request_hash,
            'unset__pdf_file_id': True,
            'set__pdf_status': 'not_generated',
            'set__pdf_error': None,
        }
        if current_user and current_user.get('user_id'):
            try:
                finalized_by_staff = Staff.objects(id=current_user['user_id']).first()
                if finalized_by_staff:
                    update_kwargs['set__finalized_by'] = finalized_by_staff
            except Exception:
                pass
        if action == 'sign':
            update_kwargs['set__signature_image'] = signature_image
            update_kwargs['set__signature_hash'] = signature_hash
            update_kwargs['set__signed_at'] = datetime.utcnow()
            update_kwargs['set__signed_by_customer_name'] = data.get('signed_by_customer_name')
        else:
            update_kwargs['set__skip_reason'] = skip_reason

        matched = Invoice.objects(
            id=invoice.id,
            invoice_status='awaiting_customer_confirmation',
            invoice_version=submitted_version,
        ).update_one(**update_kwargs)

        if matched == 0:
            invoice.reload()
            if invoice.invoice_status == 'finalized' and invoice.finalize_idempotency_key == idempotency_key:
                return jsonify(_finalize_result_with_whatsapp(invoice, bill))
            return jsonify({
                'error': 'already_finalized',
                **_finalize_result(invoice),
            }), 409

        invoice.reload()

        # 5. Durable-from-the-client's-perspective audit write. If this fails,
        #    do not report success — the client's retry (same idempotency key)
        #    replays through step 2 above and re-attempts this write before
        #    returning 200, without re-touching the already-finalized Invoice.
        try:
            InvoiceLifecycleEvent(
                event_type='invoice_finalized_signed' if action == 'sign' else 'invoice_finalized_skipped',
                bill=bill,
                invoice=invoice,
                invoice_version=invoice.invoice_version,
                snapshot_hash=invoice.snapshot_hash,
                signature_hash=signature_hash,
                actor=update_kwargs.get('set__finalized_by'),
                customer=bill.customer,
                reason=skip_reason,
                acknowledgment_version=SIGNATURE_ACK_VERSION,
            ).save()
        except Exception as audit_err:
            print(f"[SIGNATURE] Audit write failed for invoice {invoice.id}: {audit_err}")
            return jsonify({'error': 'Finalization saved but confirmation is still processing — please retry.'}), 500

        # Return conversion is independent bookkeeping. A failure here must
        # never roll back or fail a successfully finalized invoice.
        try:
            mark_return_for_finalized_invoice(invoice, bill)
        except Exception as followup_err:
            print(f"[CUSTOMER FOLLOW-UP] Return linkage deferred: {followup_err}")

        return jsonify(_finalize_result_with_whatsapp(invoice, bill))
    except Bill.DoesNotExist:
        return jsonify({'error': 'Bill not found'}), 404
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


def _finalize_result(invoice):
    """Response payload shared by the happy path and every idempotent-replay branch."""
    finalized_by_name = _staff_display_name(invoice.finalized_by)
    return {
        'success': True,
        'invoice_status': invoice.invoice_status,
        'signature_status': invoice.signature_status,
        'pdf_status': invoice.pdf_status,
        'signature': _signature_block(invoice),
        'finalized_by': finalized_by_name,
        'finalized_at': _to_utc_iso(invoice.finalized_at),
        'bill_locked': invoice.invoice_status == 'finalized',
    }


def _finalize_result_with_whatsapp(invoice, bill):
    """Durably queue the notification without delaying invoice finalization."""
    result = _finalize_result(invoice)
    try:
        whatsapp_result = queue_paid_invoice_whatsapp(invoice, bill)
    except Exception:
        whatsapp_result = {'status': 'failed', 'error_code': 'internal_error'}
    if whatsapp_result is not None:
        result['whatsapp_invoice'] = whatsapp_result
    return result


@bill_bp.route('/bills/<bill_id>/whatsapp-invoice/process', methods=['POST'])
@require_auth
def process_invoice_whatsapp(bill_id, current_user=None):
    """Process one branch-scoped durable invoice job after finalization."""
    try:
        bill = _get_scoped_invoice_bill(bill_id, current_user)
        invoice = Invoice.objects(bill=bill.id).first()
        if not invoice:
            return jsonify({'error': 'Invoice not found for this bill'}), 404
        if invoice.invoice_status != 'finalized':
            return jsonify({'error': 'invoice_not_finalized'}), 409

        result = process_queued_invoice_whatsapp(invoice, bill)
        if result is None:
            return jsonify({'error': 'invoice_whatsapp_notifications_disabled'}), 403
        return jsonify({'whatsapp_invoice': result}), (
            202 if result.get('status') in ('pending', 'processing') else 200
        )
    except Bill.DoesNotExist:
        return jsonify({'error': 'Bill not found'}), 404
    except Exception:
        return jsonify({'error': 'invoice_whatsapp_processing_failed'}), 500


def _get_scoped_invoice_bill(bill_id, current_user):
    """Load an authenticated invoice bill within the selected branch scope."""
    branch = get_selected_branch(request, current_user)
    bill = apply_branch_scope(
        Bill.objects(id=bill_id), branch, current_user
    ).first()
    if not bill:
        raise Bill.DoesNotExist
    return bill


@bill_bp.route('/bills/<id>', methods=['PUT'])
def update_bill(id):
    """Update bill details"""
    try:
        bill = Bill.objects.get(id=id)
        data = request.get_json()

        if ('customer_id' in data or 'payment_mode' in data):
            guard = reject_if_finalized(bill)
            if guard:
                return guard

        if 'customer_id' in data:
            if data['customer_id']:
                try:
                    bill.customer = Customer.objects.get(id=data['customer_id'])
                except Customer.DoesNotExist:
                    pass
            else:
                bill.customer = None
        if 'booking_status' in data:
            bill.booking_status = data['booking_status']
        if 'booking_note' in data:
            bill.booking_note = data['booking_note']
        if 'payment_mode' in data:
            bill.payment_mode = data['payment_mode']
        bill.updated_at = datetime.utcnow()
        bill.save()
        if ('customer_id' in data or 'payment_mode' in data):
            refresh_pending_snapshot(bill)

        return jsonify({
            'id': str(bill.id),
            'message': 'Bill updated successfully'
        })
    except Bill.DoesNotExist:
        return jsonify({'error': 'Bill not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@bill_bp.route('/bills/<id>', methods=['DELETE'])
def delete_bill(id):
    """Soft delete a bill"""
    try:
        bill = Bill.objects.get(id=id)
        guard = reject_if_finalized(bill)
        if guard:
            return guard
        data = request.get_json() or {}

        bill.is_deleted = True
        bill.deleted_at = datetime.utcnow()
        bill.deletion_reason = data.get('deletion_reason', '')
        bill.updated_at = datetime.utcnow()

        # Restore product stock - only for products from bill's branch
        if bill.branch:
            for item in bill.items:
                if item.item_type == 'product' and item.product:
                    try:
                        item.product.reload()
                        # Verify product belongs to bill's branch before restoring stock
                        if item.product.branch and str(item.product.branch.id) == str(bill.branch.id):
                            item.product.stock_quantity += item.quantity
                            item.product.save()
                    except Exception as e:
                        # Skip products that can't be restored (deleted, etc.)
                        print(f"Warning: Could not restore stock for product {getattr(item.product, 'id', 'unknown')}: {e}")
                        continue

        bill.save()

        # Remove associated cash register entry when bill is deleted
        try:
            CashTransaction.objects(bill_ref=bill).delete()
        except Exception as e:
            print(f"Warning: Could not remove cash transaction for bill {getattr(bill, 'bill_number', 'unknown')}: {e}")

        return jsonify({'message': 'Bill deleted successfully'})
    except Bill.DoesNotExist:
        return jsonify({'error': 'Bill not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@bill_bp.route('/bills/deleted', methods=['GET'])
def get_deleted_bills():
    """Get all deleted bills"""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        query = Bill.objects.filter(is_deleted=True)
        query = apply_branch_scope(query, None, None)

        if start_date:
            start = datetime.strptime(start_date, '%Y-%m-%d')
            query = query.filter(deleted_at__gte=start)
        if end_date:
            end = datetime.strptime(end_date, '%Y-%m-%d')
            # Set end to end of day to include all data from the end date
            end = end.replace(hour=23, minute=59, second=59, microsecond=999999)
            query = query.filter(deleted_at__lte=end)

        # Force evaluation by converting to list
        bills = list(query.order_by('-deleted_at'))

        result = []
        for b in bills:
            customer_name = 'Walk-in'
            if b.customer:
                b.customer.reload()
                customer_name = f"{b.customer.first_name} {b.customer.last_name}"
            
            result.append({
                'id': str(b.id),
                'bill_number': b.bill_number,
                'customer_name': customer_name,
                'final_amount': b.final_amount,
                'deleted_at': b.deleted_at.isoformat() if b.deleted_at else None,
                'deletion_reason': b.deletion_reason
            })

        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@bill_bp.route('/bills/stats', methods=['GET'])
def get_bill_stats():
    """Get bill statistics"""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        query = Bill.objects.filter(is_deleted=False)
        query = apply_branch_scope(query, None, None)

        if start_date:
            start = datetime.strptime(start_date, '%Y-%m-%d')
            query = query.filter(bill_date__gte=start)
        if end_date:
            end = datetime.strptime(end_date, '%Y-%m-%d')
            # Set end to end of day to include all data from the end date
            end = end.replace(hour=23, minute=59, second=59, microsecond=999999)
            query = query.filter(bill_date__lte=end)

        # Force evaluation by converting to list
        bills = list(query)

        total_bills = len(bills)
        total_revenue = sum([b.final_amount for b in bills])
        avg_bill_value = total_revenue / total_bills if total_bills > 0 else 0

        # Payment mode breakdown
        payment_modes = {}
        for bill in bills:
            mode = bill.payment_mode or 'unknown'
            if mode not in payment_modes:
                payment_modes[mode] = {'count': 0, 'amount': 0}
            payment_modes[mode]['count'] += 1
            payment_modes[mode]['amount'] += bill.final_amount

        return jsonify({
            'total_bills': total_bills,
            'total_revenue': total_revenue,
            'average_bill_value': round(avg_bill_value, 2),
            'payment_mode_breakdown': payment_modes
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@bill_bp.route('/bills/<bill_id>/invoice', methods=['GET'])
@require_auth
def get_invoice_data(bill_id, current_user=None):
    """Get complete invoice data for a bill - OPTIMIZED with batch fetching"""
    try:
        bill = _get_scoped_invoice_bill(bill_id, current_user)
        invoice_data = _build_invoice_data(bill)
        return jsonify(invoice_data)
    except Bill.DoesNotExist:
        return jsonify({'error': 'Bill not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bill_bp.route('/bills/<bill_id>/invoice/html', methods=['GET'])
@require_auth
def get_invoice_html(bill_id, current_user=None):
    """Get invoice as rendered HTML for viewing - OPTIMIZED with batch fetching"""
    try:
        from services.invoice_pdf_service import render_invoice_html
        bill = _get_scoped_invoice_bill(bill_id, current_user)
        invoice_data = _build_invoice_data(bill)
        html_content = render_invoice_html(
            invoice_data,
            show_actions=True,
            show_download_action=False,
        )
        return html_content, 200, {'Content-Type': 'text/html; charset=utf-8'}
    except Bill.DoesNotExist:
        return '<h1>Bill not found</h1>', 404, {'Content-Type': 'text/html'}
    except Exception as e:
        return f'<h1>Error: {str(e)}</h1>', 500, {'Content-Type': 'text/html'}


@bill_bp.route('/bills/<bill_id>/invoice/pdf', methods=['GET'])
@require_auth
def download_invoice_pdf(bill_id, current_user=None):
    """Generate and download invoice as PDF - always from fresh bill data"""
    try:
        from services.invoice_pdf_service import generate_invoice_pdf

        bill = _get_scoped_invoice_bill(bill_id, current_user)
        invoice = Invoice.objects(bill=bill.id).first()
        if reject_if_not_finalized(invoice):
            return jsonify({'error': 'invoice_not_finalized'}), 409

        # Always generate from current bill data so the PDF matches the popup
        # (once finalized, this is the frozen snapshot — see _build_invoice_data)
        invoice_data = _build_invoice_data(bill)
        try:
            if invoice:
                Invoice.objects(id=invoice.id).update_one(set__pdf_status='generating')
            pdf_bytes = generate_invoice_pdf(invoice_data)
        except Exception as pdf_err:
            if invoice:
                Invoice.objects(id=invoice.id).update_one(set__pdf_status='failed', set__pdf_error=str(pdf_err))
            return jsonify({'error': f'Failed to generate PDF: {pdf_err}'}), 500
        invoice_number = invoice_data.get('invoice_number', bill.bill_number)
        print(f"[DOWNLOAD PDF] Generated fresh PDF for bill {bill_id}, size={len(pdf_bytes)} bytes")

        # Update Invoice download status if it exists
        try:
            if invoice and invoice.status in ['generated', 'viewed', 'shared']:
                invoice.status = 'downloaded'
                invoice.downloaded_at = datetime.utcnow()
            if invoice:
                invoice.pdf_status = 'ready'
                invoice.pdf_error = None
                invoice.save()
                InvoiceLifecycleEvent(event_type='invoice_downloaded', bill=bill, invoice=invoice,
                                       customer=bill.customer).save()
        except Exception:
            pass

        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'attachment; filename=invoice_{invoice_number}.pdf'
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        return response
    except Bill.DoesNotExist:
        return jsonify({'error': 'Bill not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bill_bp.route('/bills/<bill_id>/share-link', methods=['POST'])
@require_auth
def generate_share_link(bill_id, current_user=None):
    """Generate a short shareable link for an invoice"""
    try:
        bill = _get_scoped_invoice_bill(bill_id, current_user)

        # Find invoice for this bill
        invoice = Invoice.objects(bill=bill).first()
        if not invoice:
            response = jsonify({'error': 'Invoice not found for this bill'})
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 404

        if reject_if_not_finalized(invoice):
            response = jsonify({'error': 'invoice_not_finalized'})
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 409

        code = ensure_invoice_share_code(invoice)
        mark_invoice_shared(invoice)
        response = jsonify({'share_code': code})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response
    except Bill.DoesNotExist:
        response = jsonify({'error': 'Bill not found'})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 404
    except Exception as e:
        response = jsonify({'error': str(e)})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 500


@bill_bp.route('/bills/<bill_id>/whatsapp-invoice/resend', methods=['POST'])
@require_role('manager', 'owner')
def resend_invoice_whatsapp(bill_id, current_user=None):
    """Disabled-by-default foundation for an explicit audited resend attempt."""
    if os.environ.get('WHATSAPP_INVOICE_RESEND_ENABLED', '').strip().lower() != 'true':
        return jsonify({'error': 'invoice_whatsapp_resend_disabled'}), 403

    data = request.get_json(silent=True) or {}
    idempotency_key = str(
        request.headers.get('Idempotency-Key') or data.get('idempotency_key') or ''
    ).strip()
    if not re.fullmatch(r'[A-Za-z0-9._:-]{8,96}', idempotency_key):
        return jsonify({'error': 'A valid idempotency key is required.'}), 400
    try:
        bill = _get_scoped_invoice_bill(bill_id, current_user)
        invoice = Invoice.objects(bill=bill).first()
        if not invoice:
            return jsonify({'error': 'Invoice not found for this bill'}), 404
        if invoice.invoice_status != 'finalized':
            return jsonify({'error': 'invoice_not_finalized'}), 409
        if WhatsAppInvoiceNotification.objects(
            invoice=invoice,
            notification_type=INVOICE_NOTIFICATION_TYPE,
            status__in=['delivered', 'read'],
        ).first():
            return jsonify({'error': 'invoice_whatsapp_already_delivered'}), 409

        result = try_send_paid_invoice_whatsapp(
            invoice,
            bill,
            attempt_kind='resend',
            idempotency_key=f'resend:{idempotency_key}',
        )
        if result is None:
            return jsonify({'error': 'invoice_whatsapp_notifications_disabled'}), 403
        if result['status'] == 'skipped':
            return jsonify({'whatsapp_invoice': result}), 422
        if result['status'] == 'failed':
            return jsonify({'whatsapp_invoice': result}), 502
        return jsonify({'whatsapp_invoice': result}), (200 if result.get('duplicate') else 201)
    except Bill.DoesNotExist:
        return jsonify({'error': 'Bill not found'}), 404
    except Exception:
        return jsonify({'error': 'invoice_whatsapp_resend_failed'}), 500


# Public invoice routes - registered directly on app (not via blueprint) to avoid /api prefix
def public_invoice_view(token):
    """Public invoice view via signed token — no auth required. OPTIMIZED with batch fetching."""
    try:
        import jwt as pyjwt
        from services.invoice_pdf_service import render_invoice_html
        from flask import request

        payload = pyjwt.decode(token, JWT_SECRET, algorithms=['HS256'])
        bill_id = payload['bill_id']
        bill = Bill.objects.get(id=bill_id)
        invoice = Invoice.objects(bill=bill.id).first()
        if reject_if_not_finalized(invoice):
            return '<h1>Invoice not finalized</h1><p>This invoice is still awaiting customer confirmation.</p>', 409, {'Content-Type': 'text/html'}
        invoice_data = _build_invoice_data(bill)

        # Generate download URL for the PDF
        base_url = request.url_root.rstrip('/')
        download_url = f"{base_url}/invoice/pdf/{token}"
        
        # Show actions (including download button) for public view
        html_content = render_invoice_html(invoice_data, show_actions=True, download_url=download_url)
        return html_content, 200, {'Content-Type': 'text/html; charset=utf-8'}

    except Exception as e:
        import jwt as pyjwt
        if isinstance(e, pyjwt.ExpiredSignatureError):
            return '<h1>This invoice link has expired</h1><p>Please request a new link from the salon.</p>', 410, {'Content-Type': 'text/html'}
        if isinstance(e, pyjwt.InvalidTokenError):
            return '<h1>Invalid invoice link</h1><p>This link is not valid.</p>', 400, {'Content-Type': 'text/html'}
        if isinstance(e, Bill.DoesNotExist):
            return '<h1>Invoice not found</h1>', 404, {'Content-Type': 'text/html'}
        return f'<h1>Error loading invoice</h1>', 500, {'Content-Type': 'text/html'}


# Public invoice routes - registered directly on app (not via blueprint) to avoid /api prefix
def public_invoice_pdf(token):
    """Public invoice PDF download via signed token — no auth required. Uses stored PDF from GridFS if available."""
    try:
        import jwt as pyjwt
        from services.invoice_pdf_service import generate_invoice_pdf
        from services.pdf_storage_service import get_pdf_from_gridfs

        payload = pyjwt.decode(token, JWT_SECRET, algorithms=['HS256'])
        bill_id = payload['bill_id']
        bill = Bill.objects.get(id=bill_id)
        _invoice_for_guard = Invoice.objects(bill=bill.id).first()
        if reject_if_not_finalized(_invoice_for_guard):
            return '<h1>Invoice not finalized</h1><p>This invoice is still awaiting customer confirmation.</p>', 409, {'Content-Type': 'text/html'}

        # Try to retrieve PDF from GridFS - check Invoice first (most reliable), then Bill
        pdf_bytes = None
        pdf_file_id = None
        pdf_source = None
        invoice_number = bill.bill_number

        # First, try Invoice's pdf_file_id (most reliable - stored during checkout)
        try:
            invoice = Invoice.objects(bill=bill).first()
            if invoice and invoice.pdf_file_id:
                try:
                    pdf_bytes = get_pdf_from_gridfs(invoice.pdf_file_id)
                    if pdf_bytes:
                        pdf_file_id = invoice.pdf_file_id
                        invoice_number = invoice.invoice_number
                        pdf_source = 'Invoice GridFS'
                        print(f"[PUBLIC PDF] Retrieved PDF from Invoice GridFS: file_id={invoice.pdf_file_id}, size={len(pdf_bytes)} bytes")
                        
                        # Update invoice status to viewed if not already
                        if invoice.status == 'generated':
                            invoice.status = 'viewed'
                            invoice.viewed_at = datetime.utcnow()
                            invoice.save()
                except Exception as e:
                    print(f"[PUBLIC PDF] Warning: Failed to retrieve PDF from Invoice GridFS (file_id={invoice.pdf_file_id}): {e}")
        except Exception as e:
            print(f"[PUBLIC PDF] Warning: Failed to query Invoice collection: {e}")
        
        # Fallback to Bill's pdf_file_id
        if not pdf_bytes and bill.pdf_file_id:
            try:
                pdf_bytes = get_pdf_from_gridfs(bill.pdf_file_id)
                if pdf_bytes:
                    pdf_file_id = bill.pdf_file_id
                    pdf_source = 'Bill GridFS'
                    print(f"[PUBLIC PDF] Retrieved PDF from Bill GridFS: file_id={bill.pdf_file_id}, size={len(pdf_bytes)} bytes")
            except Exception as e:
                print(f"[PUBLIC PDF] Warning: Failed to retrieve PDF from Bill GridFS (file_id={bill.pdf_file_id}): {e}")
        
        # Fallback to on-demand generation if PDF not in GridFS
        if not pdf_bytes:
            print(f"[PUBLIC PDF] PDF not in GridFS, generating on-demand for bill {bill_id}")
            invoice_data = _build_invoice_data(bill)
            pdf_bytes = generate_invoice_pdf(invoice_data)
            invoice_number = invoice_data.get('invoice_number', bill.bill_number)
            pdf_source = 'On-demand generation'
            print(f"[PUBLIC PDF] Generated PDF on-demand, size={len(pdf_bytes)} bytes")

        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        
        # Use 'attachment' for mobile devices (better download behavior), 'inline' for desktop (better UX)
        disposition = 'attachment' if is_mobile_device() else 'inline'
        response.headers['Content-Disposition'] = f'{disposition}; filename=invoice_{invoice_number}.pdf'
        
        # Add caching headers for better performance
        if pdf_source and 'GridFS' in pdf_source:
            # Cache PDFs from GridFS for 1 hour (they don't change)
            response.headers['Cache-Control'] = 'public, max-age=3600'
        else:
            # Don't cache on-demand generated PDFs
            response.headers['Cache-Control'] = 'no-cache'
        
        print(f"[PUBLIC PDF] Serving PDF: source={pdf_source}, invoice={invoice_number}, disposition={disposition}")
        return response

    except Exception as e:
        import jwt as pyjwt
        if isinstance(e, pyjwt.ExpiredSignatureError):
            return '<h1>This invoice link has expired</h1><p>Please request a new link from the salon.</p>', 410, {'Content-Type': 'text/html'}
        if isinstance(e, pyjwt.InvalidTokenError):
            return '<h1>Invalid invoice link</h1><p>This link is not valid.</p>', 400, {'Content-Type': 'text/html'}
        if isinstance(e, Bill.DoesNotExist):
            return '<h1>Invoice not found</h1>', 404, {'Content-Type': 'text/html'}
        return f'<h1>Error generating PDF</h1>', 500, {'Content-Type': 'text/html'}


# Public invoice routes - registered directly on app (not via blueprint) to avoid /api prefix
def short_invoice_view(share_code):
    """Public invoice view via short share code — no auth required."""
    try:
        from services.invoice_pdf_service import render_invoice_html
        from flask import request

        invoice = Invoice.objects(share_code=share_code).first()
        if not invoice:
            return '<h1>Invoice not found</h1><p>This link is not valid.</p>', 404, {'Content-Type': 'text/html'}
        if reject_if_not_finalized(invoice):
            return '<h1>Invoice not finalized</h1><p>This invoice is still awaiting customer confirmation.</p>', 409, {'Content-Type': 'text/html'}

        # Invoice links remain accessible permanently unless manually deleted
        bill = invoice.bill
        invoice_data = _build_invoice_data(bill)

        # Generate download URL for the PDF
        base_url = request.url_root.rstrip('/')
        download_url = f"{base_url}/i/{share_code}/pdf"
        
        # Show actions (including download button) for public view
        html_content = render_invoice_html(invoice_data, show_actions=True, download_url=download_url)

        # Track view
        if invoice.status in ('generated', 'shared'):
            invoice.status = 'viewed'
            invoice.viewed_at = datetime.utcnow()
            invoice.save()

        return html_content, 200, {'Content-Type': 'text/html; charset=utf-8'}
    except Exception as e:
        print(f"[SHORT LINK] Error viewing invoice: {e}")
        return '<h1>Error loading invoice</h1>', 500, {'Content-Type': 'text/html'}


# Public invoice routes - registered directly on app (not via blueprint) to avoid /api prefix
def short_invoice_pdf(share_code):
    """Public invoice PDF download via short share code — no auth required."""
    try:
        from services.invoice_pdf_service import generate_invoice_pdf
        from services.pdf_storage_service import get_pdf_from_gridfs

        invoice = Invoice.objects(share_code=share_code).first()
        if not invoice:
            return '<h1>Invoice not found</h1><p>This link is not valid.</p>', 404, {'Content-Type': 'text/html'}
        if reject_if_not_finalized(invoice):
            return '<h1>Invoice not finalized</h1><p>This invoice is still awaiting customer confirmation.</p>', 409, {'Content-Type': 'text/html'}

        # Invoice links remain accessible permanently unless manually deleted
        bill = invoice.bill
        invoice_number = invoice.invoice_number

        # Try to retrieve stored PDF from GridFS with better error handling
        pdf_bytes = None
        pdf_source = None
        
        # First, try Invoice's pdf_file_id (most reliable - stored during checkout)
        if invoice.pdf_file_id:
            try:
                pdf_bytes = get_pdf_from_gridfs(invoice.pdf_file_id)
                if pdf_bytes:
                    pdf_source = 'Invoice GridFS'
                    print(f"[SHORT PDF] Retrieved PDF from Invoice GridFS: file_id={invoice.pdf_file_id}, size={len(pdf_bytes)} bytes")
            except Exception as e:
                print(f"[SHORT PDF] Warning: Failed to retrieve PDF from Invoice GridFS (file_id={invoice.pdf_file_id}): {e}")
        
        # Fallback to Bill's pdf_file_id
        if not pdf_bytes and bill.pdf_file_id:
            try:
                pdf_bytes = get_pdf_from_gridfs(bill.pdf_file_id)
                if pdf_bytes:
                    pdf_source = 'Bill GridFS'
                    print(f"[SHORT PDF] Retrieved PDF from Bill GridFS: file_id={bill.pdf_file_id}, size={len(pdf_bytes)} bytes")
            except Exception as e:
                print(f"[SHORT PDF] Warning: Failed to retrieve PDF from Bill GridFS (file_id={bill.pdf_file_id}): {e}")

        # Fallback to on-demand generation (slow but works)
        if not pdf_bytes:
            print(f"[SHORT PDF] PDF not in GridFS, generating on-demand for invoice {invoice.invoice_number}")
            invoice_data = _build_invoice_data(bill)
            pdf_bytes = generate_invoice_pdf(invoice_data)
            invoice_number = invoice_data.get('invoice_number', bill.bill_number)
            pdf_source = 'On-demand generation'
            print(f"[SHORT PDF] Generated PDF on-demand, size={len(pdf_bytes)} bytes")

        # Track download
        if invoice.status in ('generated', 'shared', 'viewed'):
            invoice.status = 'downloaded'
            invoice.downloaded_at = datetime.utcnow()
            invoice.save()

        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        
        # Use 'attachment' for mobile devices (better download behavior), 'inline' for desktop (better UX)
        disposition = 'attachment' if is_mobile_device() else 'inline'
        response.headers['Content-Disposition'] = f'{disposition}; filename=invoice_{invoice_number}.pdf'
        
        # Add caching headers for better performance
        if pdf_source and 'GridFS' in pdf_source:
            # Cache PDFs from GridFS for 1 hour (they don't change)
            response.headers['Cache-Control'] = 'public, max-age=3600'
        else:
            # Don't cache on-demand generated PDFs
            response.headers['Cache-Control'] = 'no-cache'
        
        print(f"[SHORT PDF] Serving PDF: source={pdf_source}, invoice={invoice_number}, disposition={disposition}")
        return response
    except Exception as e:
        print(f"[SHORT LINK] Error serving PDF: {e}")
        import traceback
        traceback.print_exc()
        return '<h1>Error generating PDF</h1>', 500, {'Content-Type': 'text/html'}


@bill_bp.route('/invoices', methods=['GET'])
@require_auth
def get_invoices(current_user=None):
    """Get all invoices with optional filters"""
    try:
        # Query parameters
        customer_id = request.args.get('customer_id')
        branch_id = request.args.get('branch_id')
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')
        status = request.args.get('status')
        
        # Pagination
        page = request.args.get('page', 1, type=int)
        per_page = min(request.args.get('per_page', 50, type=int), 100)
        
        # Build query
        query = Invoice.objects
        
        # Apply filters
        if customer_id:
            try:
                customer = Customer.objects.get(id=customer_id)
                query = query.filter(customer=customer)
            except Customer.DoesNotExist:
                pass
        
        if branch_id:
            try:
                branch = Branch.objects.get(id=branch_id)
                query = query.filter(branch=branch)
            except Branch.DoesNotExist:
                pass
        else:
            # Filter by user's selected branch if no branch_id provided
            branch = get_selected_branch(request, current_user)
            query = apply_branch_scope(query, branch, current_user)
        
        if start_date or end_date:
            start, end = get_ist_date_range(start_date, end_date)
            if start:
                query = query.filter(generated_at__gte=start)
            if end:
                query = query.filter(generated_at__lte=end)
        
        if status:
            query = query.filter(status=status)
        
        # Get count and paginate
        total = query.count()
        invoices = list(query.order_by('-generated_at').skip((page - 1) * per_page).limit(per_page))
        
        result = []
        for inv in invoices:
            result.append({
                'id': str(inv.id),
                'invoice_number': inv.invoice_number,
                'bill_id': str(inv.bill.id) if inv.bill else None,
                'bill_number': inv.bill.bill_number if inv.bill else None,
                'customer_id': str(inv.customer.id) if inv.customer else None,
                'customer_name': f"{inv.customer.first_name or ''} {inv.customer.last_name or ''}".strip() if inv.customer else 'Walk-in',
                'branch_id': str(inv.branch.id) if inv.branch else None,
                'branch_name': inv.branch.name if inv.branch else None,
                'pdf_file_id': str(inv.pdf_file_id) if inv.pdf_file_id else None,
                'status': inv.status,
                'generated_at': inv.generated_at.isoformat() if inv.generated_at else None,
                'shared_at': inv.shared_at.isoformat() if inv.shared_at else None,
                'viewed_at': inv.viewed_at.isoformat() if inv.viewed_at else None,
                'downloaded_at': inv.downloaded_at.isoformat() if inv.downloaded_at else None,
                'total': inv.invoice_data.get('summary', {}).get('total', 0) if inv.invoice_data else 0
            })
        
        return jsonify({
            'invoices': result,
            'total': total,
            'page': page,
            'per_page': per_page,
            'pages': (total + per_page - 1) // per_page if per_page > 0 else 0
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bill_bp.route('/invoices/<id>', methods=['GET'])
@require_auth
def get_invoice(id, current_user=None):
    """Get a specific invoice by ID"""
    try:
        invoice = Invoice.objects.get(id=id)
        
        return jsonify({
            'id': str(invoice.id),
            'invoice_number': invoice.invoice_number,
            'bill_id': str(invoice.bill.id) if invoice.bill else None,
            'bill_number': invoice.bill.bill_number if invoice.bill else None,
            'customer_id': str(invoice.customer.id) if invoice.customer else None,
            'customer_name': f"{invoice.customer.first_name or ''} {invoice.customer.last_name or ''}".strip() if invoice.customer else 'Walk-in',
            'branch_id': str(invoice.branch.id) if invoice.branch else None,
            'branch_name': invoice.branch.name if invoice.branch else None,
            'pdf_file_id': str(invoice.pdf_file_id) if invoice.pdf_file_id else None,
            'invoice_data': invoice.invoice_data,
            'status': invoice.status,
            'generated_at': invoice.generated_at.isoformat() if invoice.generated_at else None,
            'shared_at': invoice.shared_at.isoformat() if invoice.shared_at else None,
            'viewed_at': invoice.viewed_at.isoformat() if invoice.viewed_at else None,
            'downloaded_at': invoice.downloaded_at.isoformat() if invoice.downloaded_at else None,
            'created_at': invoice.created_at.isoformat() if invoice.created_at else None,
            'updated_at': invoice.updated_at.isoformat() if invoice.updated_at else None
        })
    except Invoice.DoesNotExist:
        return jsonify({'error': 'Invoice not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bill_bp.route('/invoices/bill/<bill_id>', methods=['GET'])
@require_auth
def get_invoice_by_bill(bill_id, current_user=None):
    """Get invoice by bill ID"""
    try:
        bill = Bill.objects.get(id=bill_id)
        invoice = Invoice.objects(bill=bill).first()
        
        if not invoice:
            return jsonify({'error': 'Invoice not found for this bill'}), 404
        
        return jsonify({
            'id': str(invoice.id),
            'invoice_number': invoice.invoice_number,
            'bill_id': str(invoice.bill.id) if invoice.bill else None,
            'bill_number': invoice.bill.bill_number if invoice.bill else None,
            'customer_id': str(invoice.customer.id) if invoice.customer else None,
            'customer_name': f"{invoice.customer.first_name or ''} {invoice.customer.last_name or ''}".strip() if invoice.customer else 'Walk-in',
            'branch_id': str(invoice.branch.id) if invoice.branch else None,
            'branch_name': invoice.branch.name if invoice.branch else None,
            'pdf_file_id': str(invoice.pdf_file_id) if invoice.pdf_file_id else None,
            'invoice_data': invoice.invoice_data,
            'status': invoice.status,
            'generated_at': invoice.generated_at.isoformat() if invoice.generated_at else None,
            'shared_at': invoice.shared_at.isoformat() if invoice.shared_at else None,
            'viewed_at': invoice.viewed_at.isoformat() if invoice.viewed_at else None,
            'downloaded_at': invoice.downloaded_at.isoformat() if invoice.downloaded_at else None
        })
    except Bill.DoesNotExist:
        return jsonify({'error': 'Bill not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bill_bp.route('/invoices/customer/<customer_id>', methods=['GET'])
@require_auth
def get_customer_invoices(customer_id, current_user=None):
    """Get all invoices for a specific customer"""
    try:
        customer = Customer.objects.get(id=customer_id)
        
        # Pagination
        page = request.args.get('page', 1, type=int)
        per_page = min(request.args.get('per_page', 50, type=int), 100)
        
        query = Invoice.objects.filter(customer=customer)
        
        # Get count and paginate
        total = query.count()
        invoices = list(query.order_by('-generated_at').skip((page - 1) * per_page).limit(per_page))
        
        result = []
        for inv in invoices:
            result.append({
                'id': str(inv.id),
                'invoice_number': inv.invoice_number,
                'bill_id': str(inv.bill.id) if inv.bill else None,
                'bill_number': inv.bill.bill_number if inv.bill else None,
                'branch_id': str(inv.branch.id) if inv.branch else None,
                'branch_name': inv.branch.name if inv.branch else None,
                'pdf_file_id': str(inv.pdf_file_id) if inv.pdf_file_id else None,
                'status': inv.status,
                'generated_at': inv.generated_at.isoformat() if inv.generated_at else None,
                'total': inv.invoice_data.get('summary', {}).get('total', 0) if inv.invoice_data else 0
            })
        
        return jsonify({
            'invoices': result,
            'total': total,
            'page': page,
            'per_page': per_page,
            'pages': (total + per_page - 1) // per_page if per_page > 0 else 0
        })
    except Customer.DoesNotExist:
        return jsonify({'error': 'Customer not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500
