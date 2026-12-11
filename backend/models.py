from mongoengine import connect, Document, ReferenceField, StringField, IntField, FloatField, DateTimeField, BooleanField, DateField, ListField, EmbeddedDocument, EmbeddedDocumentField, DictField, ObjectIdField
from datetime import datetime
from bson import ObjectId
import os

# MongoDB connection will be initialized in app.py
# This is just a placeholder for compatibility
class DummyDB:
    """Dummy class for compatibility with existing code"""
    pass

db = DummyDB()

# Helper to convert ObjectId to string for JSON serialization
def to_dict(doc):
    """Convert MongoEngine document to dict with string IDs"""
    data = doc.to_mongo().to_dict()
    data['id'] = str(data['_id'])
    del data['_id']
    # Convert datetime objects to ISO format strings
    for key, value in data.items():
        if isinstance(value, datetime):
            data[key] = value.isoformat()
        elif isinstance(value, ObjectId):
            data[key] = str(value)
    return data

# Branch Model
class Branch(Document):
    meta = {'collection': 'branches'}

    name = StringField(required=True, max_length=100)  # e.g., "T. Nagar", "Anna Nagar"
    address = StringField(max_length=200)
    city = StringField(max_length=50, default='Chennai')
    phone = StringField(max_length=15)
    email = StringField(max_length=100)
    gstin = StringField(max_length=20)  # GST Identification Number for invoices
    # Optional shared Staff-login password for this branch. The stored value is
    # a bcrypt hash and is never returned by branch APIs.
    staff_login_password_hash = StringField(max_length=255)
    is_active = BooleanField(default=True)
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Customer Model
class Customer(Document):
    meta = {
        'collection': 'customers',
        'indexes': [
            {'fields': ['mobile', 'branch'], 'unique': True},
            {'fields': ['branch', 'created_at']},  # New customers dashboard query
        ]
    }

    mobile = StringField(required=True, max_length=15)
    first_name = StringField(max_length=100)
    last_name = StringField(max_length=100)
    email = StringField(max_length=100)
    source = StringField(max_length=50)  # Facebook, Instagram, Walk-in, Referral, etc.
    gender = StringField(max_length=10)
    dob = DateField()
    dob_range = StringField(max_length=20)  # Young, Mid, Old
    referral_code = StringField(max_length=50)
    referred_by = ReferenceField('self', default=None)  # Customer who referred this customer
    referral_reward_used = BooleanField(default=False)  # Whether referee discount was applied on first bill
    whatsapp_consent = BooleanField(default=False)  # Phase 4: WhatsApp consent
    whatsapp_consent_at = DateTimeField()
    whatsapp_consent_source = StringField(max_length=50)
    whatsapp_consent_revoked_at = DateTimeField()
    last_visit_date = DateField()  # Phase 4: Computed from bills
    total_visits = IntField(default=0)  # Phase 4: Computed
    total_spent = FloatField(default=0.0)  # Phase 4: Computed
    branch = ReferenceField('Branch')  # Multi-branch: Customer's branch
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)
    # Merge support
    merged_into = ReferenceField('Customer', default=None)
    secondary_mobiles = ListField(StringField(max_length=15), default=list)
    merged_at = DateTimeField()


class CustomerWhatsAppConsentAudit(Document):
    """Append-only record of an explicit WhatsApp consent state change."""
    meta = {
        'collection': 'customer_whatsapp_consent_audits',
        'indexes': [
            {'fields': ['customer', '-created_at']},
            {'fields': ['branch', '-created_at']},
            {'fields': ['changed_by_user_id', '-created_at']},
        ],
    }

    customer = ReferenceField('Customer', required=True)
    customer_id = StringField(required=True, max_length=24)
    branch = ReferenceField('Branch', required=True)
    previous_consent = BooleanField(required=True)
    new_consent = BooleanField(required=True)
    source = StringField(required=True, max_length=50)
    changed_by_user_id = StringField(required=True, max_length=64)
    changed_by_name = StringField(max_length=200)
    changed_by_role = StringField(required=True, max_length=20)
    note = StringField(max_length=500)
    created_at = DateTimeField(default=datetime.utcnow)


class CustomerMergeLog(Document):
    meta = {'collection': 'customer_merge_logs'}
    primary_customer = ReferenceField('Customer', required=True)
    secondary_customer = ReferenceField('Customer', required=True)
    branch = ReferenceField('Branch', required=True)
    merged_by_name = StringField()
    secondary_mobile = StringField(max_length=15)
    secondary_name = StringField(max_length=200)
    primary_name = StringField(max_length=200)
    records_moved = DictField()
    created_at = DateTimeField(default=datetime.utcnow)


# Staff Model
class Staff(Document):
    meta = {
        'collection': 'staffs',
        'indexes': [
            {'fields': ['branch', 'status']},  # Staff listing by branch
            {'fields': ['mobile']},  # Lookup by mobile for login
        ]
    }

    # Uniqueness is enforced at the application layer against active staff only,
    # so a soft-deleted (status='inactive') mobile can be reused.
    mobile = StringField(required=True, max_length=15)
    first_name = StringField(required=True, max_length=100)
    last_name = StringField(max_length=100)
    email = StringField(max_length=100)
    salary = FloatField()
    commission_rate = FloatField(default=0.0)  # Percentage
    incentive_threshold = FloatField(default=50000.0)
    incentive_rate = FloatField(default=0.0)  # Percentage applied after threshold eligibility
    status = StringField(max_length=20, default='active')  # active, inactive
    role = StringField(max_length=20, default='staff')  # staff, manager, owner
    password_hash = StringField(max_length=255)  # Optional for manager/owner roles
    is_active = BooleanField(default=True)  # For login access control
    branch = ReferenceField('Branch')  # Multi-branch: Staff's assigned branch
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Service Group Model
class ServiceGroup(Document):
    meta = {'collection': 'service_groups'}
    
    name = StringField(required=True, max_length=100)
    display_order = IntField(default=0)
    created_at = DateTimeField(default=datetime.utcnow)

# Service Model
class Service(Document):
    meta = {
        'collection': 'services',
        'indexes': [
            {'fields': ['status', 'branch']},
        ]
    }

    name = StringField(required=True, max_length=100)
    group = ReferenceField('ServiceGroup', required=True)
    price = FloatField(required=True)
    duration = IntField()  # Duration in minutes
    description = StringField()
    branch = ReferenceField('Branch')  # Multi-branch: Service's branch
    status = StringField(max_length=20, default='active')
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Product Category Model
class ProductCategory(Document):
    meta = {'collection': 'product_categories'}
    
    name = StringField(required=True, max_length=100)
    display_order = IntField(default=0)
    created_at = DateTimeField(default=datetime.utcnow)

# Product Model
class Product(Document):
    meta = {
        'collection': 'products',
        'indexes': [
            {'fields': ['branch', 'status']},  # Product listing by branch
            {'fields': ['inventory_key'], 'unique': True, 'sparse': True},
        ]
    }

    name = StringField(required=True, max_length=100)
    category = ReferenceField('ProductCategory', required=True)
    price = FloatField(required=True)
    cost = FloatField()  # Cost price
    size = StringField(max_length=30)  # Retail variant, e.g. 250 ml or 100 g
    inventory_key = StringField(max_length=180)
    stock_quantity = FloatField(default=0)
    min_stock_level = FloatField(default=0)
    stock_unit = StringField(max_length=20, default='units')
    sku = StringField(max_length=50)
    description = StringField()
    branch = ReferenceField('Branch')  # Multi-branch: Product's branch
    status = StringField(max_length=20, default='active')
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)


class ProductPriceHistory(Document):
    meta = {
        'collection': 'product_price_history',
        'indexes': [
            {'fields': ['product', '-effective_date']},
            {'fields': ['branch', '-changed_at']},
        ]
    }

    product = ReferenceField('Product', required=True)
    branch = ReferenceField('Branch')
    old_price = FloatField(required=True)
    new_price = FloatField(required=True)
    effective_date = DateField()
    reason = StringField(max_length=500)
    changed_by_name = StringField(max_length=100)
    changed_at = DateTimeField(default=datetime.utcnow)


class ProductConsumptionLog(Document):
    meta = {
        'collection': 'product_consumption_logs',
        'indexes': [
            {'fields': ['branch', '-consumption_date']},
            {'fields': ['product', '-consumption_date']},
            {'fields': ['service_name']},
            {'fields': ['movement_key'], 'unique': True, 'sparse': True},
        ]
    }

    product = ReferenceField('Product', required=True)
    branch = ReferenceField('Branch')
    quantity = FloatField(required=True)
    unit = StringField(max_length=20, default='units')
    consumption_date = DateField(required=True)
    service_name = StringField(max_length=150)
    period_label = StringField(max_length=50)
    reason = StringField(max_length=500)
    consumption_type = StringField(max_length=20, default='manual')  # manual, sale, service
    bill = ReferenceField('Bill')
    quantity_change = FloatField()  # Signed movement: receipt/restoration +, usage/sale -
    stock_before = FloatField()
    stock_after = FloatField()
    movement_key = StringField(max_length=180)
    reference_type = StringField(max_length=30)
    created_by_name = StringField(max_length=100)
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Package Model
class Package(Document):
    meta = {
        'collection': 'packages',
        'indexes': [
            {'fields': ['branch', 'status']},  # Package listing by branch
        ]
    }

    name = StringField(required=True, max_length=100)
    price = FloatField(required=True)
    description = StringField()
    services = StringField()  # JSON string of service IDs
    branch = ReferenceField('Branch')  # Multi-branch: Package's branch
    status = StringField(max_length=20, default='active')
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Membership Plan Model (Template for membership plans)
class MembershipPlan(Document):
    meta = {'collection': 'membership_plans'}

    name = StringField(required=True, max_length=100)
    validity_days = IntField(required=True)  # Validity in days
    price = FloatField(required=True)
    allocated_discount = FloatField(default=0.0)  # Discount percentage
    status = StringField(max_length=20, default='active')  # active, inactive
    description = StringField()
    branch = ReferenceField('Branch')  # None = available to all branches
    # Empty list = applies to ALL non-membership items (legacy behavior).
    # Non-empty = applies ONLY to bill items where item_type='service' and the service id is in the list.
    applicable_services = ListField(ReferenceField('Service'), default=list)
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Membership Model (Customer purchases)
class Membership(Document):
    meta = {'collection': 'memberships'}
    
    name = StringField(required=True, max_length=100)
    customer = ReferenceField('Customer', required=True)
    plan = ReferenceField('MembershipPlan')  # Reference to plan template
    branch = ReferenceField('Branch')  # Multi-branch: Membership's branch
    price = FloatField(required=True)
    purchase_date = DateTimeField(required=True)
    expiry_date = DateTimeField(required=True)
    benefits = StringField()  # JSON string of benefits
    status = StringField(max_length=20, default='active')  # active, expired
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Offer Model (promotional discounts with validity windows)
class Offer(Document):
    meta = {
        'collection': 'offers',
        'indexes': [
            {'fields': ['branch', 'status', 'end_date']},
            {'fields': ['status', 'start_date', 'end_date']},
        ]
    }

    name = StringField(required=True, max_length=120)
    description = StringField()
    # 'general' applies to any customer; 'membership' applies only when customer has an active membership
    offer_type = StringField(required=True, max_length=20, choices=['general', 'membership'], default='general')
    discount_percentage = FloatField(required=True, min_value=0, max_value=100)
    start_date = DateTimeField(required=True)
    end_date = DateTimeField(required=True)
    status = StringField(max_length=20, default='active', choices=['active', 'inactive'])
    branch = ReferenceField('Branch')  # None = available to all branches
    created_by_name = StringField(max_length=100)
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

    def is_currently_valid(self):
        if self.status != 'active':
            return False
        now = datetime.utcnow()
        if self.start_date and now < self.start_date:
            return False
        if self.end_date and now > self.end_date:
            return False
        return True


# Bill Item Embedded Document (for embedding in Bill)
class BillItemEmbedded(EmbeddedDocument):
    item_type = StringField(required=True, max_length=20)  # service, package, product, membership
    name = StringField(max_length=200)  # Denormalized name for display (avoids lookup issues with deleted items)
    service = ReferenceField('Service')
    package = ReferenceField('Package')
    product = ReferenceField('Product')
    membership = ReferenceField('Membership')
    staff = ReferenceField('Staff')
    start_time = StringField()  # Store as string in HH:MM:SS format
    price = FloatField(required=True)
    cost_price = FloatField()  # Product cost snapshot at billing time for accurate historical P&L
    discount = FloatField(default=0.0)
    quantity = IntField(default=1)
    total = FloatField(required=True)
    # ₹ amount of membership discount applied to this specific line at checkout.
    # Defaults to 0 — old bills (pre-feature) and lines not covered by an active
    # membership remain at 0 and render as "—" in the invoice / bill history.
    membership_discount = FloatField(default=0.0)
    created_at = DateTimeField(default=datetime.utcnow)

# Bill Model
class Bill(Document):
    meta = {
        'collection': 'bills',
        'strict': False,  # Allow legacy/unknown fields in existing documents
        'indexes': [
            {'fields': ['branch', 'bill_date', 'is_deleted']},   # Dashboard stats, revenue queries
            {'fields': ['branch', 'is_deleted', '-bill_date']},   # Bill listing sorted by date desc
            {'fields': ['customer', 'is_deleted']},               # Customer bill history
        ]
    }
    
    bill_number = StringField(required=True, unique=True, max_length=50)
    customer = ReferenceField('Customer')
    branch = ReferenceField('Branch')  # Multi-branch: Bill's branch
    appointment = ReferenceField('Appointment')  # Link bill to appointment for consolidation
    bill_date = DateTimeField(required=True, default=datetime.utcnow)
    subtotal = FloatField(default=0.0)
    discount_amount = FloatField(default=0.0)
    discount_type = StringField(max_length=10)  # fix, percentage
    referral_discount = FloatField(default=0.0)  # Referral program discount applied to referee's first bill
    tax_amount = FloatField(default=0.0)
    tax_rate = FloatField(default=0.0)
    card_fee_percent = FloatField(default=0.0)
    card_fee_amount = FloatField(default=0.0)
    final_amount = FloatField(required=True)
    payment_mode = StringField(max_length=20)  # cash, upi, card
    card_bank = StringField(max_length=50)  # Bank name for card payments
    booking_status = StringField(max_length=20, default='service-completed')  # service-completed, confirmed, pending, cancelled
    booking_note = StringField()
    is_deleted = BooleanField(default=False)
    deleted_at = DateTimeField()
    deletion_reason = StringField()
    discount_requested_by = ReferenceField('Staff')  # Phase 5: Who requested discount
    discount_approval_status = StringField(max_length=20, choices=['none', 'pending', 'approved', 'rejected'], default='none')  # Phase 5
    discount_approval_request = ReferenceField('DiscountApprovalRequest')  # Phase 5
    # Offer snapshot when an Offer is applied: {id, name, type, percentage, amount}
    applied_offer = DictField()
    items = ListField(EmbeddedDocumentField(BillItemEmbedded), default=list)
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)
    # PDF storage fields
    pdf_file_id = ObjectIdField()  # GridFS file ID reference
    pdf_generated_at = DateTimeField()  # When PDF was generated
    pdf_file_size = IntField()  # PDF file size in bytes
    invoice = ReferenceField('Invoice')  # Reference to Invoice document
    checked_out_by = ReferenceField('Staff')  # Staff who processed checkout (customer signature feature)
    # Durable inventory lifecycle markers make checkout and cancellation idempotent.
    inventory_transaction_id = StringField(max_length=100)
    inventory_deducted_at = DateTimeField()
    inventory_restore_transaction_id = StringField(max_length=100)
    inventory_restored_at = DateTimeField()

# Customer Signature feature: set on the ORIGINAL Invoice when a manager/owner
# voids it via an administrative correction. The original is never mutated further.
class InvoiceCorrection(EmbeddedDocument):
    voided_by = ReferenceField('Staff', required=True)
    voided_at = DateTimeField(default=datetime.utcnow, required=True)
    void_reason = StringField(required=True)
    corrected_invoice = ReferenceField('Invoice')

# Invoice Model
class Invoice(Document):
    meta = {
        'collection': 'invoices',
        'indexes': [
            {'fields': ['invoice_number'], 'unique': True},  # Unique invoice number
            {'fields': ['bill']},  # Find invoice by bill
            {'fields': ['customer', 'generated_at']},  # Customer invoice history
            {'fields': ['branch', 'generated_at']},  # Branch invoice queries
            {'fields': ['status', 'generated_at']},  # Status-based queries
            {'fields': ['share_code'], 'unique': True, 'sparse': True},  # Short URL lookup
        ]
    }

    bill = ReferenceField('Bill', required=True)  # Reference to the bill
    invoice_number = StringField(required=True, unique=True, max_length=50)  # Unique invoice number (e.g., INV-000400)
    customer = ReferenceField('Customer')  # Customer reference for easy querying
    branch = ReferenceField('Branch')  # Branch reference for easy querying
    pdf_file_id = ObjectIdField()  # GridFS file ID reference. Not required: absent until first generated.
    invoice_data = DictField(required=True)  # Full invoice data snapshot for historical reference
    generated_at = DateTimeField(required=True, default=datetime.utcnow)  # When invoice was generated
    status = StringField(max_length=20, default='generated', choices=['generated', 'shared', 'viewed', 'downloaded'])  # Invoice status
    share_code = StringField(max_length=10)  # Short code for public sharing URLs
    shared_at = DateTimeField()  # When invoice was shared via WhatsApp
    viewed_at = DateTimeField()  # When invoice was first viewed by customer
    downloaded_at = DateTimeField()  # When invoice was downloaded
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

    # --- Customer Signature feature ---
    # Confirmation lifecycle, independent of `status` above (which tracks distribution:
    # generated/shared/viewed/downloaded, not whether the customer has confirmed the bill).
    invoice_status = StringField(max_length=30, default='awaiting_customer_confirmation',
        choices=['awaiting_customer_confirmation', 'finalized', 'voided'])
    signature_status = StringField(max_length=20, default='pending',
        choices=['pending', 'signed', 'skipped', 'not_required'])
    pdf_status = StringField(max_length=20, default='not_generated',
        choices=['not_generated', 'generating', 'ready', 'failed'])
    pdf_error = StringField()

    # Frozen snapshot binding — the customer signs against this exact version/hash.
    invoice_version = IntField(default=1)
    snapshot_hash = StringField()  # sha256 of material fields inside invoice_data

    # Signature payload + metadata
    signature_image = StringField()  # base64 PNG data-URL, normalized server-side
    signature_hash = StringField()  # sha256 of the NORMALIZED bytes — never the raw upload
    signed_at = DateTimeField()
    signed_by_customer_name = StringField(max_length=150)
    skip_reason = StringField()
    finalized_by = ReferenceField('Staff')
    finalized_at = DateTimeField()
    acknowledgment_version = StringField()

    # Idempotency
    finalize_idempotency_key = StringField()
    finalize_request_hash = StringField()

    # Correction / revision chain
    correction = EmbeddedDocumentField(InvoiceCorrection)  # set on the OLD invoice when voided
    revision_of = ReferenceField('Invoice')  # set on the NEW invoice


# Customer Signature feature: append-only audit trail for the invoice confirmation
# lifecycle. Never logs stroke-level drawing data or raw signature bytes — only
# discrete lifecycle events and, where relevant, signature_hash.
class InvoiceLifecycleEvent(Document):
    meta = {
        'collection': 'invoice_lifecycle_events',
        'indexes': [
            'invoice', 'bill', 'created_at',
            {'fields': ['event_key'], 'unique': True, 'sparse': True},
        ]
    }
    event_type = StringField(required=True, choices=[
        'invoice_generated', 'invoice_finalized_signed', 'invoice_finalized_skipped',
        'pdf_generated', 'pdf_generation_failed',
        'invoice_downloaded', 'whatsapp_share_initiated',
        'invoice_whatsapp_accepted', 'invoice_whatsapp_failed',
        'invoice_whatsapp_delivered', 'invoice_whatsapp_read',
    ])
    event_key = StringField(max_length=160)
    bill = ReferenceField('Bill')
    invoice = ReferenceField('Invoice')
    notification = ReferenceField('WhatsAppInvoiceNotification')
    invoice_version = IntField()
    snapshot_hash = StringField()
    signature_hash = StringField()
    actor = ReferenceField('Staff')
    customer = ReferenceField('Customer')
    server_timestamp = DateTimeField(default=datetime.utcnow, required=True)
    reason = StringField()
    acknowledgment_version = StringField()
    created_at = DateTimeField(default=datetime.utcnow)


# Appointment Model
class Appointment(Document):
    meta = {
        'collection': 'appointments',
        'indexes': [
            {'fields': ['branch', 'appointment_date', 'status']},  # Dashboard, calendar views
            {'fields': ['staff', 'appointment_date', 'status']},   # Staff performance queries
        ]
    }
    
    customer = ReferenceField('Customer', required=True)
    staff = ReferenceField('Staff', required=True)
    branch = ReferenceField('Branch')  # Multi-branch: Appointment's branch
    service = ReferenceField('Service')
    appointment_date = DateField(required=True)
    start_time = StringField(required=True)  # Store as string in HH:MM:SS format
    end_time = StringField()  # Store as string in HH:MM:SS format
    status = StringField(max_length=20, default='confirmed')  # confirmed, completed, cancelled, no-show
    notes = StringField()
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Expense Category Model
class ExpenseCategory(Document):
    meta = {'collection': 'expense_categories'}
    
    name = StringField(required=True, max_length=100)
    description = StringField()
    created_at = DateTimeField(default=datetime.utcnow)

# Expense Model
class Expense(Document):
    meta = {
        'collection': 'expenses',
        'indexes': [
            {'fields': ['branch', 'expense_date']},  # Dashboard expense queries
        ]
    }
    
    category = ReferenceField('ExpenseCategory', required=True)
    branch = ReferenceField('Branch')  # Multi-branch: Expense's branch
    name = StringField(required=True, max_length=100)
    amount = FloatField(required=True)
    payment_mode = StringField(max_length=20)  # cash, card, upi
    expense_date = DateField(required=True)
    description = StringField()
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Supplier Model
class Supplier(Document):
    meta = {'collection': 'suppliers'}
    
    name = StringField(required=True, max_length=100)
    contact_no = StringField(max_length=15)
    email = StringField(max_length=100)
    address = StringField()
    status = StringField(max_length=20, default='active')
    branch = ReferenceField('Branch')  # Multi-branch: Supplier's assigned branch
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Order Item Embedded Document
class OrderItemEmbedded(EmbeddedDocument):
    product = ReferenceField('Product', required=True)
    quantity = IntField(required=True)
    unit_price = FloatField(required=True)
    total = FloatField(required=True)

# Order Model
class Order(Document):
    meta = {'collection': 'orders'}
    
    supplier = ReferenceField('Supplier', required=True)
    branch = ReferenceField('Branch')  # Multi-branch: Order's branch
    order_date = DateField(required=True)
    total_amount = FloatField(required=True)
    status = StringField(max_length=20, default='pending')  # pending, received, cancelled
    notes = StringField()
    order_items = ListField(EmbeddedDocumentField(OrderItemEmbedded), default=list)
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Lead Model
class Lead(Document):
    meta = {'collection': 'leads'}
    
    name = StringField(required=True, max_length=100)
    mobile = StringField(max_length=15)
    branch = ReferenceField('Branch')  # Multi-branch: Lead's branch
    email = StringField(max_length=100)
    source = StringField(max_length=50)
    status = StringField(max_length=20, default='new')  # new, contacted, follow-up, completed, lost
    notes = StringField()
    follow_up_date = DateTimeField()
    converted_to_customer = BooleanField(default=False)
    customer = ReferenceField('Customer')
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Feedback Model
class Feedback(Document):
    meta = {
        'collection': 'feedbacks',
        'indexes': [
            {'fields': ['staff', 'created_at']},  # Staff feedback aggregation
        ]
    }
    
    customer = ReferenceField('Customer')
    bill = ReferenceField('Bill')
    staff = ReferenceField('Staff')  # Link feedback to staff member
    branch = ReferenceField('Branch')  # Multi-branch: Feedback's branch
    rating = IntField()  # 1-5
    comment = StringField()
    source = StringField(max_length=20)  # e.g. 'public', 'staff', etc.
    google_review_eligible = BooleanField(default=False)  # Phase 3: Rating >= 4
    google_review_link_clicked = BooleanField(default=False)  # Phase 3
    google_review_link_clicked_at = DateTimeField()  # Phase 3
    service_recovery_required = BooleanField(default=False)  # Phase 3: Rating <= 3
    created_at = DateTimeField(default=datetime.utcnow)

# Staff Attendance Model
class StaffAttendance(Document):
    meta = {'collection': 'staff_attendance'}
    
    staff = ReferenceField('Staff', required=True)
    branch = ReferenceField('Branch')  # Multi-branch: Attendance's branch
    attendance_date = DateField(required=True)
    check_in_time = StringField()  # Store as string in HH:MM:SS format
    check_out_time = StringField()  # Store as string in HH:MM:SS format
    status = StringField(max_length=20, default='present')  # present, absent, late, half-day
    notes = StringField()
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Asset Model
class Asset(Document):
    meta = {'collection': 'assets'}
    
    name = StringField(required=True, max_length=100)
    category = StringField(max_length=50)
    branch = ReferenceField('Branch')  # Multi-branch: Asset's branch
    purchase_date = DateField()
    purchase_price = FloatField()
    current_value = FloatField()
    depreciation_rate = FloatField()
    status = StringField(max_length=20, default='active')  # active, disposed, maintenance
    location = StringField(max_length=100)
    description = StringField()
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Cash Transaction Model
class CashTransaction(Document):
    meta = {
        'collection': 'cash_transactions',
        'indexes': [
            {'fields': ['branch', 'transaction_date']},
            {'fields': ['bill_ref']},
        ]
    }

    transaction_type = StringField(required=True, max_length=20)  # in, out
    branch = ReferenceField('Branch')  # Multi-branch: Transaction's branch
    amount = FloatField(required=True)
    payment_method = StringField(max_length=20, default='cash')  # cash, upi, card
    card_bank = StringField(max_length=50)  # Bank name for card payments
    source = StringField(max_length=20, default='manual')  # manual, bill
    bill_ref = ReferenceField('Bill')  # Link to bill (null for manual entries)
    reason = StringField(max_length=200)
    notes = StringField()
    transaction_date = DateField(required=True)
    transaction_time = StringField(required=True)  # Store as string in HH:MM:SS format
    created_at = DateTimeField(default=datetime.utcnow)

# Referral Program Settings Model
class ReferralProgramSettings(Document):
    meta = {'collection': 'referral_program_settings'}
    
    enabled = BooleanField(default=False)
    reward_type = StringField(max_length=20, default='percentage')  # percentage, fixed
    referrer_reward_percentage = FloatField(default=5.0)  # Bonus credited to existing customer
    referee_reward_percentage = FloatField(default=5.0)  # Discount applied to new customer's first bill
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)
    
    @classmethod
    def get_settings(cls):
        """Get or create default settings"""
        settings = cls.objects.first()
        if not settings:
            settings = cls(
                enabled=False,
                reward_type='percentage',
                referrer_reward_percentage=5.0,
                referee_reward_percentage=5.0
            )
            settings.save()
        return settings

# Referral Tracking Model
class Referral(Document):
    meta = {
        'collection': 'referrals',
        'indexes': [
            {'fields': ['branch', '-created_at']},
            {'fields': ['referrer']},
            {'fields': ['referee'], 'unique': True},  # One referral per referee
        ]
    }

    referrer = ReferenceField('Customer', required=True)  # Existing customer who referred
    referee = ReferenceField('Customer', required=True)  # New customer who was referred
    bill = ReferenceField('Bill', default=None)  # The bill that triggered the reward
    referee_discount = FloatField(default=0.0)  # Discount applied to referee's first bill
    referrer_reward = FloatField(default=0.0)  # Reward earned by referrer
    referrer_reward_redeemed = BooleanField(default=False)  # Whether referrer has used their reward
    branch = ReferenceField('Branch')
    created_at = DateTimeField(default=datetime.utcnow)

# Tax Settings Model
class TaxSettings(Document):
    meta = {'collection': 'tax_settings'}
    
    gst_number = StringField(max_length=50)
    service_pricing_type = StringField(max_length=20, default='inclusive')  # inclusive, exclusive
    product_pricing_type = StringField(max_length=20, default='exclusive')  # inclusive, exclusive
    prepaid_pricing_type = StringField(max_length=20, default='inclusive')  # inclusive, exclusive
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)
    
    @classmethod
    def get_settings(cls):
        """Get or create default settings"""
        settings = cls.objects.first()
        if not settings:
            settings = cls(
                gst_number='',
                service_pricing_type='inclusive',
                product_pricing_type='exclusive',
            )
            settings.save()
        return settings

# Tax Slab Model
class TaxSlab(Document):
    meta = {'collection': 'tax_slabs'}
    
    name = StringField(required=True, max_length=100)
    rate = FloatField(required=True)  # Tax rate percentage
    apply_to_services = BooleanField(default=False)
    apply_to_products = BooleanField(default=False)
    status = StringField(max_length=20, default='active')  # active, inactive
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Manager Model
class Manager(Document):
    meta = {'collection': 'managers'}

    first_name = StringField(required=True, max_length=100)
    last_name = StringField(max_length=100)
    email = StringField(required=True, unique=True, max_length=100)
    mobile = StringField(required=True, unique=True, max_length=15)
    salon = StringField(max_length=200)  # Saloon name or account
    password_hash = StringField(max_length=255)  # Hashed password using bcrypt
    role = StringField(max_length=20, default='manager')  # manager only (owners are in separate collection)
    permissions = ListField(StringField())  # Optional custom permissions
    is_active = BooleanField(default=True)  # For login access control
    status = StringField(max_length=20, default='active')  # active, inactive
    branch = ReferenceField('Branch')  # Multi-branch: Manager's assigned branch
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Owner Model - Separate collection for owners
class Owner(Document):
    meta = {'collection': 'owners'}

    first_name = StringField(required=True, max_length=100)
    last_name = StringField(max_length=100)
    email = StringField(required=True, unique=True, max_length=100)
    mobile = StringField(required=True, unique=True, max_length=15)
    salon = StringField(max_length=200)  # Saloon name or account
    password_hash = StringField(max_length=255)  # Hashed password using bcrypt
    permissions = ListField(StringField())  # Optional custom permissions
    is_active = BooleanField(default=True)  # For login access control
    status = StringField(max_length=20, default='active')  # active, inactive
    # Owner doesn't belong to a specific branch - has access to all branches
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Login History Model - Track all login/signup events
class LoginHistory(Document):
    meta = {'collection': 'login_history'}
    
    user_id = StringField(required=True)  # Staff or Manager ID
    user_type = StringField(required=True, max_length=20)  # staff, manager
    role = StringField(required=True, max_length=20)  # staff, manager, owner
    login_method = StringField(max_length=20, default='password')  # password, role_selection
    ip_address = StringField(max_length=50)
    user_agent = StringField(max_length=500)
    login_status = StringField(max_length=20, default='success')  # success, failed
    failure_reason = StringField()  # If login failed
    created_at = DateTimeField(default=datetime.utcnow)

# Missed Enquiry Model (Phase 2)
class MissedEnquiry(Document):
    meta = {'collection': 'missed_enquiries'}
    
    customer_name = StringField(required=True, max_length=100)
    customer_phone = StringField(required=True, max_length=15)
    branch = ReferenceField('Branch')  # Multi-branch: Missed enquiry's branch
    enquiry_type = StringField(max_length=20, choices=['walk-in', 'call', 'whatsapp', 'other'], default='walk-in')
    requested_service = StringField(max_length=200)
    requested_product = StringField(max_length=200)
    reason_not_delivered = StringField(max_length=500)
    follow_up_date = DateField()
    status = StringField(max_length=20, choices=['open', 'converted', 'lost'], default='open')
    converted_to_appointment = ReferenceField('Appointment')
    notes = StringField()
    created_by = ReferenceField('Staff')  # Can be staff or manager
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Service Recovery Case Model (Phase 3)
class ServiceRecoveryCase(Document):
    meta = {'collection': 'service_recovery_cases'}
    
    feedback = ReferenceField('Feedback', required=True)
    customer = ReferenceField('Customer', required=True)
    branch = ReferenceField('Branch')  # Multi-branch: Service recovery case's branch
    bill = ReferenceField('Bill')
    issue_type = StringField(max_length=50, choices=['service_quality', 'staff_behavior', 'pricing', 'other'], default='other')
    description = StringField(max_length=1000)
    assigned_manager = ReferenceField('Manager')
    resolution_notes = StringField(max_length=1000)
    status = StringField(max_length=20, choices=['open', 'in_progress', 'resolved', 'closed'], default='open')
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)
    resolved_at = DateTimeField()

# WhatsApp Template Model (Phase 4)
class WhatsAppTemplate(Document):
    meta = {'collection': 'whatsapp_templates'}
    
    name = StringField(required=True, max_length=100)
    message_text = StringField(required=True, max_length=1000)
    category = StringField(max_length=50, choices=['promotional', 'transactional', 'service_reminder'], default='promotional')
    status = StringField(max_length=20, choices=['active', 'inactive'], default='inactive')
    approved_by = ReferenceField('Manager')
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# WhatsApp Message Model (Phase 4)
class WhatsAppMessage(Document):
    meta = {'collection': 'whatsapp_messages'}
    
    customer = ReferenceField('Customer', required=True)
    template = ReferenceField('WhatsAppTemplate')
    branch = ReferenceField('Branch')  # Multi-branch: WhatsApp message's branch
    message_text = StringField(required=True, max_length=1000)
    segment = StringField(max_length=50, choices=['new', 'regular', 'loyal', 'inactive', 'high_spending', 'custom'])
    delivery_status = StringField(max_length=20, choices=['sent', 'delivered', 'failed', 'pending'], default='pending')
    sent_by = ReferenceField('Staff')  # Can be staff or manager
    sent_at = DateTimeField(default=datetime.utcnow)
    delivery_timestamp = DateTimeField()


class WhatsAppMediaAsset(Document):
    """Private R2 image metadata scoped to the production WhatsApp account."""
    meta = {
        'collection': 'whatsapp_media_assets',
        'indexes': [
            {'fields': ['object_key'], 'unique': True},
            {'fields': ['tenant_id', 'branch', '-created_at']},
            {'fields': ['tenant_id', 'uploaded_by_owner_id', '-created_at']},
            {'fields': ['tenant_id', 'sha256']},
        ],
    }

    tenant_id = StringField(required=True, max_length=100)
    branch = ReferenceField('Branch')
    uploaded_by_owner_id = StringField(required=True, max_length=64)
    object_key = StringField(required=True, max_length=500)
    display_filename = StringField(required=True, max_length=160)
    content_type = StringField(
        required=True,
        max_length=50,
        choices=['image/jpeg', 'image/png'],
    )
    byte_size = IntField(required=True, min_value=1)
    width = IntField(required=True, min_value=1)
    height = IntField(required=True, min_value=1)
    sha256 = StringField(required=True, min_length=64, max_length=64)
    storage_etag = StringField(max_length=200)
    status = StringField(
        required=True,
        max_length=20,
        choices=['ready', 'archived'],
        default='ready',
    )
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)


class WhatsAppTestMessage(Document):
    """Audit record for controlled Cloud API sends."""
    meta = {
        'collection': 'whatsapp_test_messages',
        'indexes': [
            {'fields': ['client_request_id'], 'unique': True},
            {'fields': ['meta_message_id'], 'unique': True, 'sparse': True},
            {'fields': ['-created_at']},
            {'fields': ['created_at'], 'expireAfterSeconds': 60 * 60 * 24 * 90},
        ],
    }

    client_request_id = StringField(required=True, max_length=64)
    recipient_id = StringField(required=True, max_length=64)
    recipient_label = StringField(max_length=100)
    recipient_last4 = StringField(max_length=4)
    template_name = StringField(required=True, max_length=100)
    language_code = StringField(required=True, max_length=20)
    waba_id = StringField(max_length=32)
    phone_number_id = StringField(max_length=32)
    media_asset_id = StringField(max_length=24)
    send_kind = StringField(choices=['controlled_test', 'customer'])
    meta_message_id = StringField(max_length=200)
    status = StringField(
        required=True,
        max_length=20,
        choices=['pending', 'accepted', 'sent', 'delivered', 'read', 'failed', 'unknown'],
        default='pending',
    )
    error_code = StringField(max_length=100)
    error_subcode = StringField(max_length=100)
    error_message = StringField(max_length=500)
    error_details = StringField(max_length=500)
    meta_http_status = IntField(min_value=100, max_value=599)
    fbtrace_id = StringField(max_length=200)
    sent_by_owner_id = StringField(required=True, max_length=64)
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)
    status_updated_at = DateTimeField(default=datetime.utcnow)


class WhatsAppInvoiceNotification(Document):
    """Durable, idempotent audit state for paid-invoice template sends."""
    meta = {
        'collection': 'whatsapp_invoice_notifications',
        'indexes': [
            {
                'fields': ['invoice', 'notification_type', 'idempotency_key'],
                'unique': True,
            },
            {'fields': ['meta_message_id'], 'unique': True, 'sparse': True},
            {'fields': ['bill', '-created_at']},
            {'fields': ['customer', '-created_at']},
            {'fields': ['status', '-updated_at']},
        ],
    }

    invoice = ReferenceField('Invoice', required=True)
    bill = ReferenceField('Bill', required=True)
    customer = ReferenceField('Customer', required=True)
    branch = ReferenceField('Branch')
    notification_type = StringField(
        required=True,
        choices=['invoice_paid'],
        default='invoice_paid',
    )
    attempt_kind = StringField(
        required=True,
        choices=['automatic', 'resend'],
        default='automatic',
    )
    idempotency_key = StringField(required=True, max_length=128)
    template_name = StringField(required=True, max_length=100)
    language = StringField(required=True, max_length=20)
    # Exact dynamic URL suffix supplied to Meta for this notification.
    # Keeping the short code (not the public URL) makes delivery audits possible.
    share_code = StringField(max_length=10)
    waba_id = StringField(max_length=32)
    phone_number_id = StringField(max_length=32)
    status = StringField(
        required=True,
        max_length=20,
        choices=[
            'pending', 'processing', 'accepted', 'sent', 'delivered', 'read',
            'failed', 'unknown',
        ],
        default='pending',
    )
    meta_message_id = StringField(max_length=200)
    attempt_count = IntField(default=1, min_value=1)
    worker_attempt_count = IntField(default=0, min_value=0)
    worker_lease_id = StringField(max_length=64)
    worker_lease_expires_at = DateTimeField()
    processing_started_at = DateTimeField()
    last_error_code = StringField(max_length=100)
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)
    accepted_at = DateTimeField()
    sent_at = DateTimeField()
    delivered_at = DateTimeField()
    read_at = DateTimeField()


class WhatsAppWebhookEvent(Document):
    """Idempotency record for signed Meta webhook events."""
    meta = {
        'collection': 'whatsapp_webhook_events',
        'indexes': [
            {'fields': ['event_key'], 'unique': True},
            {'fields': ['meta_message_id']},
            {'fields': ['created_at'], 'expireAfterSeconds': 60 * 60 * 24 * 30},
        ],
    }

    event_key = StringField(required=True, max_length=128)
    event_type = StringField(required=True, max_length=40)
    payload_hash = StringField(required=True, max_length=64)
    meta_message_id = StringField(max_length=200)
    status = StringField(max_length=40)
    waba_id = StringField(max_length=32)
    phone_number_id = StringField(max_length=32)
    created_at = DateTimeField(default=datetime.utcnow)


class WhatsAppRateLimit(Document):
    """Mongo-backed fixed-window counter shared by serverless instances."""
    meta = {
        'collection': 'whatsapp_rate_limits',
        'indexes': [
            {'fields': ['bucket_key'], 'unique': True},
            {'fields': ['expires_at'], 'expireAfterSeconds': 0},
        ],
    }

    bucket_key = StringField(required=True, max_length=180)
    count = IntField(default=0)
    expires_at = DateTimeField(required=True)
    created_at = DateTimeField(default=datetime.utcnow)

# Discount Approval Request Model (Phase 5)
class DiscountApprovalRequest(Document):
    meta = {'collection': 'discount_approval_requests'}

    bill = ReferenceField('Bill', required=True)
    requested_by = ReferenceField('Staff')  # Staff reference (if requester is staff)
    requested_by_name = StringField(max_length=100)  # Name of requester (any role)
    requested_by_role = StringField(max_length=20)  # staff, manager
    branch = ReferenceField('Branch')  # Multi-branch: Discount approval's branch
    requested_discount_percent = FloatField(required=True)
    requested_discount_amount = FloatField(required=True)
    reason = StringField(required=True, max_length=500)
    approval_status = StringField(max_length=20, choices=['pending', 'approved', 'rejected'], default='pending')
    approved_by = ReferenceField('Manager')
    approval_code_used = StringField(max_length=255)  # Hashed approval code
    approval_method = StringField(max_length=20, choices=['in_app', 'code'], default='in_app')
    approved_at = DateTimeField()
    notes = StringField(max_length=500)
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Customer Follow-Up Models
class CustomerFollowUp(Document):
    """Durable customer re-engagement audit linked to the shared WhatsApp queue."""
    meta = {
        'collection': 'customer_followups',
        'indexes': [
            {'fields': ['branch', '-created_at']},
            {'fields': ['customer', '-created_at']},
            {'fields': ['followup_status', '-created_at']},
            {'fields': ['meta_message_id'], 'unique': True, 'sparse': True},
            {
                'fields': ['client_request_id', 'customer'],
                'unique': True,
            },
            {'fields': ['returned_at', 'followup_sent_at']},
        ],
    }

    customer = ReferenceField('Customer', required=True)
    branch = ReferenceField('Branch', required=True)
    campaign = ReferenceField('OfferCampaign')
    campaign_recipient = ReferenceField('CampaignWhatsAppRecipient')
    client_request_id = StringField(required=True, max_length=36)

    reference_last_visit_at = DateTimeField(required=True)
    reference_last_invoice = ReferenceField('Invoice')

    reason = StringField(max_length=40, choices=[
        'changed_location', 'not_satisfied', 'pricing_concern',
        'busy_schedule', 'another_salon', 'other',
    ])
    reason_notes = StringField(max_length=1000)
    reason_recorded_by = StringField(max_length=64)
    reason_recorded_by_name = StringField(max_length=200)
    reason_recorded_at = DateTimeField()

    channel = StringField(
        required=True,
        max_length=20,
        choices=['whatsapp', 'sms'],
        default='whatsapp',
    )
    followup_status = StringField(
        required=True,
        max_length=20,
        choices=[
            'not_contacted', 'queued', 'processing', 'accepted', 'sent',
            'delivered', 'read', 'failed', 'unknown',
        ],
        default='not_contacted',
    )
    followup_sent_at = DateTimeField()
    template_name = StringField(max_length=100)
    language_code = StringField(max_length=20)
    meta_message_id = StringField(max_length=200)
    delivered_at = DateTimeField()
    read_at = DateTimeField()
    failed_at = DateTimeField()
    failure_code = StringField(max_length=100)
    failure_message = StringField(max_length=500)

    returned_at = DateTimeField()
    return_invoice = ReferenceField('Invoice')

    created_by = StringField(max_length=64)
    created_by_name = StringField(max_length=200)
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)


class CustomerFollowUpReasonAudit(Document):
    """Append-only audit of follow-up reason changes."""
    meta = {
        'collection': 'customer_followup_reason_audits',
        'indexes': [
            {'fields': ['follow_up', '-created_at']},
            {'fields': ['customer', '-created_at']},
            {'fields': ['branch', '-created_at']},
        ],
    }

    follow_up = ReferenceField('CustomerFollowUp', required=True)
    customer = ReferenceField('Customer', required=True)
    branch = ReferenceField('Branch', required=True)
    previous_reason = StringField(max_length=40)
    previous_notes = StringField(max_length=1000)
    reason = StringField(required=True, max_length=40)
    reason_notes = StringField(max_length=1000)
    recorded_by = StringField(required=True, max_length=64)
    recorded_by_name = StringField(max_length=200)
    recorded_by_role = StringField(max_length=20)
    created_at = DateTimeField(default=datetime.utcnow)


# Offer Campaign Model
class OfferCampaign(Document):
    meta = {
        'collection': 'offer_campaigns',
        'indexes': [
            {'fields': ['client_request_id'], 'unique': True, 'sparse': True},
            {'fields': ['branch', '-created_at']},
            {'fields': ['status', 'worker_lease_expires_at', 'created_at']},
        ],
    }
    
    name = StringField(max_length=100)
    message_text = StringField(required=True)
    image_data = StringField()  # base64 encoded image
    image_mime_type = StringField()  # e.g. 'image/jpeg'
    filter_type = StringField()  # 'all', 'top10_revenue', 'top10_visits', 'gender_female', 'gender_male', 'inactive'
    campaign_type = StringField(
        max_length=20,
        choices=['general', 'birthday', 'followup'],
        default='general',
    )
    branch = ReferenceField('Branch')
    client_request_id = StringField(max_length=36)
    request_hash = StringField(max_length=64)
    template_name = StringField(max_length=100)
    language_code = StringField(max_length=20)
    media_asset = ReferenceField('WhatsAppMediaAsset')
    requested_count = IntField(default=0)
    eligible_count = IntField(default=0)
    excluded_count = IntField(default=0)
    excluded_no_consent = IntField(default=0)
    excluded_invalid_phone = IntField(default=0)
    excluded_not_found = IntField(default=0)
    queued_count = IntField(default=0)
    processing_count = IntField(default=0)
    accepted_count = IntField(default=0)
    sent_count = IntField(default=0)
    delivered_count = IntField(default=0)
    read_count = IntField(default=0)
    failed_count = IntField(default=0)
    unknown_count = IntField(default=0)
    duplicate_count = IntField(default=0)
    meta_media_id = StringField(max_length=40)
    media_uploaded_at = DateTimeField()
    pause_code = StringField(max_length=100)
    pause_reason = StringField(max_length=500)
    paused_at = DateTimeField()
    worker_lease_id = StringField(max_length=36)
    worker_lease_expires_at = DateTimeField()
    # completed means every eligible recipient has a resolved Meta send attempt;
    # delivery/read webhooks may still advance the campaign afterward.
    status = StringField(default='pending')  # pending, queued, processing, paused, in_progress, completed, attention_required, delivered, read, failed
    created_by_id = StringField(max_length=64)
    created_by_name = StringField()
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)


class CampaignWhatsAppRecipient(Document):
    """Per-customer delivery state and durable campaign-send reservation."""
    meta = {
        'collection': 'campaign_whatsapp_recipients',
        'indexes': [
            {
                'fields': ['campaign', 'customer', 'template_name'],
                'unique': True,
            },
            {'fields': ['meta_message_id'], 'unique': True, 'sparse': True},
            {'fields': ['campaign', 'status']},
            {'fields': ['status', 'lease_expires_at']},
            {'fields': ['customer', '-created_at']},
            {'fields': ['follow_up'], 'unique': True, 'sparse': True},
        ],
    }

    campaign = ReferenceField('OfferCampaign', required=True)
    customer = ReferenceField('Customer', required=True)
    branch = ReferenceField('Branch')
    waba_id = StringField(required=True, max_length=32)
    phone_number_id = StringField(required=True, max_length=32)
    template_name = StringField(required=True, max_length=100)
    language_code = StringField(required=True, max_length=20)
    media_asset = ReferenceField('WhatsAppMediaAsset')
    follow_up = ReferenceField('CustomerFollowUp')
    normalized_recipient = StringField(required=True, max_length=15)
    status = StringField(
        required=True,
        max_length=20,
        choices=['queued', 'processing', 'accepted', 'sent', 'delivered', 'read', 'failed', 'unknown'],
        default='queued',
    )
    meta_message_id = StringField(max_length=200)
    error_code = StringField(max_length=100)
    error_message = StringField(max_length=500)
    attempt_count = IntField(default=0)
    worker_lease_id = StringField(max_length=36)
    lease_expires_at = DateTimeField()
    claimed_at = DateTimeField()
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)
    status_updated_at = DateTimeField(default=datetime.utcnow)

# Approval Code Model (Phase 5)
class ApprovalCode(Document):
    meta = {'collection': 'approval_codes'}
    
    code_hash = StringField(required=True, max_length=255)  # Hashed approval code
    role = StringField(required=True, max_length=20, choices=['manager', 'owner'])
    created_by = ReferenceField('Manager')  # Optional — owners don't have a Manager record
    is_active = BooleanField(default=True)
    usage_count = IntField(default=0)
    max_uses = IntField()  # Optional limit
    expires_at = DateTimeField()  # Optional expiration
    created_at = DateTimeField(default=datetime.utcnow)

# Notification Model
class Notification(Document):
    meta = {'collection': 'notifications', 'indexes': ['for_roles', 'branch', 'is_resolved']}

    type = StringField(required=True, max_length=30)
    title = StringField(required=True, max_length=200)
    message = StringField(max_length=500)
    for_roles = ListField(StringField(max_length=20))
    branch = ReferenceField('Branch')
    reference_id = StringField(max_length=50)
    read_by = ListField(StringField(max_length=50))
    is_resolved = BooleanField(default=False)
    created_at = DateTimeField(default=datetime.utcnow)

# Staff Leave Model
class StaffLeave(Document):
    """Tracks staff leave/absence requests"""
    meta = {
        'collection': 'staff_leaves',
        'strict': False,  # Tolerate legacy `covered_by` field on existing records
    }

    staff = ReferenceField('Staff', required=True)
    branch = ReferenceField('Branch', required=True)
    start_date = DateField(required=True)
    end_date = DateField(required=True)
    leave_type = StringField(max_length=30, default='casual', choices=['casual', 'sick', 'vacation', 'emergency', 'other'])
    reason = StringField(max_length=500)
    status = StringField(max_length=20, default='pending', choices=['pending', 'approved', 'rejected', 'cancelled'])
    coverage_required = BooleanField(default=True)
    approved_by = ReferenceField('Staff')
    rejection_reason = StringField(max_length=500)
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

# Business Settings Singleton
class BusinessSettings(Document):
    """Singleton document holding business-wide display settings (name, logo)."""
    meta = {'collection': 'business_settings'}

    name = StringField(required=True, max_length=120, default='Priyanka Nature Cure')
    logo_url = StringField(max_length=500)
    updated_at = DateTimeField(default=datetime.utcnow)

    @classmethod
    def get_instance(cls):
        """Return the singleton, creating it from BUSINESS_NAME env var if missing."""
        instance = cls.objects.first()
        if instance is None:
            instance = cls(name=os.environ.get('BUSINESS_NAME', 'Priyanka Nature Cure'))
            instance.save()
        return instance

# Backward compatibility aliases for routes not yet converted
# These allow old route imports to work but routes need conversion to use embedded documents
BillItem = BillItemEmbedded  # Temporary alias - routes should use Bill.items instead
OrderItem = OrderItemEmbedded  # Temporary alias - routes should use Order.order_items instead
