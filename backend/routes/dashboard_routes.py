from flask import Blueprint, request, jsonify
from models import Bill, Customer, Staff, Expense, Product, Appointment, Lead, Feedback, Service, Package
from datetime import datetime, timedelta, date
from mongoengine import Q
from mongoengine.errors import DoesNotExist
from bson import ObjectId
import traceback
from utils.auth import require_auth, require_role
from utils.branch_filter import (
    apply_branch_scope,
    apply_branch_scope_to_match,
    filter_by_branch,
    get_selected_branch,
)
from utils.date_utils import get_ist_date_range, ist_to_utc_start, ist_to_utc_end, get_ist_today
from utils.redis_cache import cache_response
from utils.performance import log_performance
from utils.staff_revenue import attributed_revenue_pipeline

dashboard_bp = Blueprint('dashboard', __name__)

def _safe_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _summarize_top_services(service_items, limit=3):
    """Rank denormalized service lines by quantity, then attributed revenue."""
    grouped = {}
    for item in service_items or []:
        if not item:
            continue
        name = str(item.get('name') or 'Service').strip() or 'Service'
        key = name.casefold()
        if key not in grouped:
            grouped[key] = {'name': name, 'count': 0, 'revenue': 0.0}
        quantity = _safe_int(item.get('quantity'), 1)
        grouped[key]['count'] += max(quantity, 1)
        grouped[key]['revenue'] += _safe_float(item.get('revenue'))

    ranked = sorted(
        grouped.values(),
        key=lambda row: (-row['count'], -row['revenue'], row['name'].casefold()),
    )
    return [
        {
            'name': row['name'],
            'count': row['count'],
            'revenue': round(row['revenue'], 2),
        }
        for row in ranked[:limit]
    ]

def get_safe_customer_info(customer_ref):
    """Safely extract customer info, handling deleted references"""
    if not customer_ref:
        return {'name': 'Walk-in', 'mobile': None, 'id': None, 'source': None, 'email': None}
    
    try:
        # Try to reload if it's a DBRef
        if hasattr(customer_ref, 'reload'):
            try:
                customer_ref.reload()
            except:
                # Customer deleted, return default
                return {'name': 'Walk-in', 'mobile': None, 'id': None, 'source': None, 'email': None}
        
        # Check if customer has required attributes
        if hasattr(customer_ref, 'first_name'):
            return {
                'name': f"{customer_ref.first_name or ''} {customer_ref.last_name or ''}".strip() or 'Walk-in',
                'mobile': getattr(customer_ref, 'mobile', None),
                'id': str(customer_ref.id) if hasattr(customer_ref, 'id') else None,
                'source': getattr(customer_ref, 'source', None),
                'email': getattr(customer_ref, 'email', None)
            }
    except Exception:
        pass
    
    return {'name': 'Walk-in', 'mobile': None, 'id': None, 'source': None, 'email': None}

@dashboard_bp.route('/stats', methods=['GET'])
@require_role('manager', 'owner')
@cache_response(ttl=300)  # Cache for 5 minutes
@log_performance
def get_dashboard_stats(current_user=None):
    """Get overall dashboard statistics - OPTIMIZED with MongoDB aggregation"""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        # Default to last 30 days if no date range provided (using IST)
        if not start_date:
            today_ist = get_ist_today()
            start_date_obj = datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=30)
            start_date = start_date_obj.strftime('%Y-%m-%d')
        if not end_date:
            end_date = get_ist_today()

        # Convert IST dates to UTC for filtering
        start, end = get_ist_date_range(start_date, end_date)

        # Get branch for filtering
        branch = get_selected_branch(request, current_user)

        # OPTIMIZED: Use MongoDB aggregation for bills stats instead of loading all into memory
        try:
            date_match = {
                "bill_date": {"$gte": start, "$lte": end}
            }
            apply_branch_scope_to_match(date_match, branch, current_user)

            bills_pipeline = [
                {"$match": date_match},
                {"$facet": {
                    "active": [
                        {"$match": {"is_deleted": False}},
                        {"$group": {
                            "_id": None,
                            "total_revenue": {"$sum": "$final_amount"},
                            "total_transactions": {"$sum": 1},
                            "total_tax": {"$sum": {"$ifNull": ["$tax_amount", 0]}},
                            "total_card_fee": {"$sum": {"$ifNull": ["$card_fee_amount", 0]}},
                        }},
                    ],
                    "deleted": [
                        {"$match": {"is_deleted": True}},
                        {"$group": {
                            "_id": None,
                            "deleted_count": {"$sum": 1},
                            "deleted_amount": {"$sum": {"$ifNull": ["$final_amount", 0]}},
                        }},
                    ],
                }}
            ]

            bills_result = list(Bill.objects.aggregate(bills_pipeline))
            facets = bills_result[0] if bills_result else {}
            active_stats = (facets.get('active') or [{}])[0]
            deleted_stats = (facets.get('deleted') or [{}])[0]
            total_revenue = active_stats.get('total_revenue', 0) or 0
            total_transactions = active_stats.get('total_transactions', 0) or 0
            total_tax = active_stats.get('total_tax', 0) or 0
            total_card_fee = active_stats.get('total_card_fee', 0) or 0
            deleted_bills_count = deleted_stats.get('deleted_count', 0) or 0
            deleted_bills_amount = deleted_stats.get('deleted_amount', 0) or 0
        except Exception as e:
            print(f"[DASHBOARD STATS] Error in bills aggregation: {str(e)}")
            print(f"[DASHBOARD STATS] Traceback: {traceback.format_exc()}")
            # Set defaults on error
            total_revenue = 0
            total_transactions = 0
            total_tax = 0
            total_card_fee = 0
            deleted_bills_count = 0
            deleted_bills_amount = 0

        avg_bill_value = float(total_revenue) / int(total_transactions) if total_transactions > 0 else 0.0

        # Convert dates for use in queries (date objects for MongoEngine queries, datetime for aggregation)
        ist_start_date = datetime.strptime(start_date, '%Y-%m-%d').date()
        ist_end_date = datetime.strptime(end_date, '%Y-%m-%d').date()

        # OPTIMIZED: Use aggregation for expenses
        try:
            # Convert to datetime for MongoDB aggregation (BSON requires datetime, not date)
            ist_start_datetime = datetime.strptime(start_date, '%Y-%m-%d')
            ist_end_datetime = datetime.strptime(end_date, '%Y-%m-%d').replace(hour=23, minute=59, second=59)
            
            expenses_match = {
                "expense_date": {"$gte": ist_start_datetime, "$lte": ist_end_datetime}
            }
            apply_branch_scope_to_match(expenses_match, branch, current_user)

            expenses_pipeline = [
                {"$match": expenses_match},
                {"$group": {
                    "_id": None,
                    "total_expenses": {"$sum": "$amount"}
                }}
            ]

            expenses_result = list(Expense.objects.aggregate(expenses_pipeline))
            total_expenses = expenses_result[0].get('total_expenses', 0) if expenses_result else 0
        except Exception as e:
            print(f"[DASHBOARD STATS] Error in expenses aggregation: {str(e)}")
            print(f"[DASHBOARD STATS] Traceback: {traceback.format_exc()}")
            total_expenses = 0

        # Net profit
        net_profit = float(total_revenue) - float(total_expenses)

        # Compute total and new customer counts in one database operation.
        customer_match = {'merged_into': None}
        apply_branch_scope_to_match(customer_match, branch, current_user)
        customer_pipeline = [
            {'$match': customer_match},
            {'$group': {
                '_id': None,
                'total': {'$sum': 1},
                'new': {'$sum': {'$cond': [
                    {'$and': [
                        {'$gte': ['$created_at', start]},
                        {'$lte': ['$created_at', end]},
                    ]},
                    1,
                    0,
                ]}},
            }},
        ]
        customer_result = list(Customer.objects.aggregate(customer_pipeline))
        customer_stats = customer_result[0] if customer_result else {}
        total_customers = customer_stats.get('total', 0) or 0
        new_customers = customer_stats.get('new', 0) or 0

        staff_query = Staff.objects(status='active')
        staff_query = apply_branch_scope(staff_query, branch, current_user)
        active_staff = staff_query.count()

        # Compute total and completed appointments in one database operation.
        appointment_match = {
            'appointment_date': {
                '$gte': datetime.combine(ist_start_date, datetime.min.time()),
                '$lte': datetime.combine(ist_end_date, datetime.max.time()),
            }
        }
        apply_branch_scope_to_match(appointment_match, branch, current_user)
        appointment_pipeline = [
            {'$match': appointment_match},
            {'$group': {
                '_id': None,
                'total': {'$sum': 1},
                'completed': {'$sum': {'$cond': [
                    {'$eq': ['$status', 'completed']},
                    1,
                    0,
                ]}},
            }},
        ]
        appointment_result = list(
            Appointment.objects.aggregate(appointment_pipeline)
        )
        appointment_stats = appointment_result[0] if appointment_result else {}
        total_appointments = appointment_stats.get('total', 0) or 0
        completed_appointments = appointment_stats.get('completed', 0) or 0

        return jsonify({
            'date_range': {
                'start_date': start_date,
                'end_date': end_date
            },
            'revenue': {
                'total': round(total_revenue, 2),
                'average_per_transaction': round(avg_bill_value, 2)
            },
            'transactions': {
                'total': total_transactions
            },
            'tax': {
                'total': round(total_tax, 2)
            },
            'card_fee': {
                'total': round(total_card_fee, 2)
            },
            'deleted_bills': {
                'count': deleted_bills_count,
                'amount': round(deleted_bills_amount, 2)
            },
            'expenses': {
                'total': round(total_expenses, 2)
            },
            'profit': {
                'net': round(net_profit, 2),
                'margin': round((float(net_profit) / float(total_revenue) * 100) if total_revenue > 0 else 0, 2)
            },
            'customers': {
                'total': total_customers,
                'new': new_customers
            },
            'staff': {
                'active': active_staff
            },
            'appointments': {
                'total': total_appointments,
                'completed': completed_appointments,
                'completion_rate': round((completed_appointments / total_appointments * 100) if total_appointments > 0 else 0, 2)
            }
        })
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD STATS] Error in get_dashboard_stats: {str(e)}")
        print(f"[DASHBOARD STATS] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500

@dashboard_bp.route('/staff-performance', methods=['GET'])
@require_role('manager', 'owner')
@cache_response(ttl=300)  # Cache for 5 minutes
@log_performance
def get_staff_performance(current_user=None):
    """Get staff performance metrics - OPTIMIZED with single aggregation"""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        if not start_date:
            today_ist = get_ist_today()
            start_date_obj = datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=30)
            start_date = start_date_obj.strftime('%Y-%m-%d')
        if not end_date:
            end_date = get_ist_today()

        start = datetime.strptime(start_date, '%Y-%m-%d')
        end = datetime.strptime(end_date, '%Y-%m-%d')
        end = end.replace(hour=23, minute=59, second=59, microsecond=999999)

        branch = get_selected_branch(request, current_user)

        # Revenue is allocated proportionally from each bill's final_amount
        # (the cash actually collected) — see utils/staff_revenue.py. This makes
        # Σ(per-staff revenue) == Σ(bill.final_amount) == Cash Register's
        # bill-sourced total_in, so the dashboard reconciles with Cash Register.
        match_stage = {
            "is_deleted": False,
            "bill_date": {"$gte": start, "$lte": end}
        }
        apply_branch_scope_to_match(match_stage, branch, current_user)

        pipeline = attributed_revenue_pipeline(match_stage) + [
            {"$group": {
                "_id": "$items.staff",
                "total_revenue": {"$sum": "$_attributed_revenue"},
                "total_services": {"$sum": {"$ifNull": ["$items.quantity", 1]}},
                "bill_ids": {"$addToSet": "$_id"},
                "customer_ids": {"$addToSet": "$customer"},
                "service_count": {
                    "$sum": {"$cond": [
                        {"$eq": [{"$ifNull": ["$items.item_type", "service"]}, "service"]},
                        {"$ifNull": ["$items.quantity", 1]}, 0
                    ]}
                },
                "package_count": {
                    "$sum": {"$cond": [
                        {"$eq": ["$items.item_type", "package"]},
                        {"$ifNull": ["$items.quantity", 1]}, 0
                    ]}
                },
                "product_count": {
                    "$sum": {"$cond": [
                        {"$eq": ["$items.item_type", "product"]},
                        {"$ifNull": ["$items.quantity", 1]}, 0
                    ]}
                },
                "membership_count": {
                    "$sum": {"$cond": [
                        {"$eq": ["$items.item_type", "membership"]},
                        {"$ifNull": ["$items.quantity", 1]}, 0
                    ]}
                },
                "service_items": {
                    "$push": {"$cond": [
                        {"$eq": [{"$ifNull": ["$items.item_type", "service"]}, "service"]},
                        {
                            "name": {"$ifNull": ["$items.name", "Service"]},
                            "quantity": {"$ifNull": ["$items.quantity", 1]},
                            "revenue": "$_attributed_revenue",
                        },
                        None,
                    ]}
                },
            }},
            {"$lookup": {
                "from": "staffs",
                "localField": "_id",
                "foreignField": "_id",
                "as": "staff_doc"
            }},
            {"$unwind": {"path": "$staff_doc", "preserveNullAndEmptyArrays": True}},
            # Note: no longer filter by staff_doc.status — inactive staff with
            # historical revenue must still appear (frontend renders an
            # "Inactive" badge). Items with staff=None pass through as the
            # synthetic "Unassigned" row (handled in Python below).
            {"$project": {
                "staff_id": {"$toString": "$_id"},
                "staff_name": {
                    "$concat": [
                        {"$ifNull": ["$staff_doc.first_name", ""]},
                        " ",
                        {"$ifNull": ["$staff_doc.last_name", ""]}
                    ]
                },
                "staff_status": {"$ifNull": ["$staff_doc.status", None]},
                "total_revenue": {"$round": ["$total_revenue", 2]},
                "total_services": 1,
                "bill_ids": 1,
                "customer_ids": 1,
                "service_count": 1,
                "package_count": 1,
                "product_count": 1,
                "membership_count": 1,
                "service_items": 1,
                "commission_rate": {"$ifNull": ["$staff_doc.commission_rate", 0]}
            }},
            {"$addFields": {
                "commission_earned": {
                    "$round": [{"$multiply": ["$total_revenue", {"$divide": ["$commission_rate", 100]}]}, 2]
                }
            }},
            {"$sort": {"total_revenue": -1}},
        ]

        performance_results = list(Bill.objects.aggregate(pipeline))

        # Get real staff IDs from aggregation results (skip null = Unassigned bucket)
        staff_ids = [r.get('_id') for r in performance_results if r.get('_id')]

        # Batch fetch appointment counts for all staff
        appt_counts = {}
        if staff_ids:
            # Convert to datetime for MongoDB aggregation (even though appointment_date is a DateField)
            # MongoDB aggregation cannot encode Python date objects
            appt_start_datetime = start.replace(hour=0, minute=0, second=0, microsecond=0)
            appt_end_datetime = end.replace(hour=23, minute=59, second=59, microsecond=999999)
            appt_match = {
                "staff": {"$in": staff_ids},
                "appointment_date": {"$gte": appt_start_datetime, "$lte": appt_end_datetime},
                "status": "completed"
            }
            apply_branch_scope_to_match(appt_match, branch, current_user)
            appt_pipeline = [
                {"$match": appt_match},
                {"$group": {
                    "_id": "$staff",
                    "count": {"$sum": 1}
                }}
            ]
            appt_results = list(Appointment.objects.aggregate(appt_pipeline))
            appt_counts = {str(r['_id']): r['count'] for r in appt_results}

        # Format final response. Items whose `staff` was null collapse into a
        # synthetic "Unassigned" row so Σ(total_revenue) still equals
        # Σ(bill.final_amount) and the gap is visible to the user.
        performance = []
        unassigned_row = None
        for r in performance_results:
            raw_id = r.get('_id')
            if raw_id is None:
                bill_ids = {str(value) for value in r.get('bill_ids', []) if value}
                customer_ids = {str(value) for value in r.get('customer_ids', []) if value}
                unassigned_row = {
                    'staff_id': 'unassigned',
                    'staff_name': 'Unassigned',
                    'staff_status': None,
                    'total_revenue': r.get('total_revenue', 0),
                    'total_services': r.get('total_services', 0),
                    'bill_count': len(bill_ids),
                    'customer_count': len(customer_ids),
                    'service_count': r.get('service_count', 0),
                    'package_count': r.get('package_count', 0),
                    'product_count': r.get('product_count', 0),
                    'membership_count': r.get('membership_count', 0),
                    'commission_earned': 0,
                    'completed_appointments': 0,
                    'top_services': _summarize_top_services(r.get('service_items', [])),
                }
                continue

            staff_id = r.get('staff_id', '')
            bill_ids = {str(value) for value in r.get('bill_ids', []) if value}
            customer_ids = {str(value) for value in r.get('customer_ids', []) if value}
            performance.append({
                'staff_id': staff_id,
                'staff_name': r.get('staff_name', '').strip() or 'Unknown',
                'staff_status': r.get('staff_status'),
                'total_revenue': r.get('total_revenue', 0),
                'total_services': r.get('total_services', 0),
                'bill_count': len(bill_ids),
                'customer_count': len(customer_ids),
                'service_count': r.get('service_count', 0),
                'package_count': r.get('package_count', 0),
                'product_count': r.get('product_count', 0),
                'membership_count': r.get('membership_count', 0),
                'commission_earned': r.get('commission_earned', 0),
                'completed_appointments': appt_counts.get(staff_id, 0),
                'top_services': _summarize_top_services(r.get('service_items', [])),
            })

        # Include active staff with zero activity so the daily board is complete.
        existing_staff_ids = {row['staff_id'] for row in performance}
        active_staff_query = apply_branch_scope(
            Staff.objects(status='active'), branch, current_user
        )
        for staff in active_staff_query:
            staff_id = str(staff.id)
            if staff_id in existing_staff_ids:
                continue
            performance.append({
                'staff_id': staff_id,
                'staff_name': f"{staff.first_name or ''} {staff.last_name or ''}".strip() or 'Unknown',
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
            })

        performance.sort(key=lambda row: (-row['total_revenue'], row['staff_name'].casefold()))
        if unassigned_row and unassigned_row['total_revenue'] > 0:
            performance.append(unassigned_row)

        return jsonify(performance)
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD STATS] Error in get_staff_performance: {str(e)}")
        print(f"[DASHBOARD STATS] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500


@dashboard_bp.route('/staff-performance/<staff_id>/bills', methods=['GET'])
@require_role('manager', 'owner')
@log_performance
def get_staff_bill_details(staff_id, current_user=None):
    """Return the exact bills and assigned items behind one staff summary row."""
    try:
        if not ObjectId.is_valid(staff_id):
            return jsonify({'error': 'Invalid staff ID'}), 400

        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')
        if not start_date:
            today_ist = get_ist_today()
            start_date = (
                datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=30)
            ).strftime('%Y-%m-%d')
        if not end_date:
            end_date = get_ist_today()

        start = datetime.strptime(start_date, '%Y-%m-%d')
        end = datetime.strptime(end_date, '%Y-%m-%d').replace(
            hour=23, minute=59, second=59, microsecond=999999
        )
        branch = get_selected_branch(request, current_user)
        staff_object_id = ObjectId(staff_id)

        match_stage = {
            'is_deleted': False,
            'bill_date': {'$gte': start, '$lte': end},
            'items.staff': staff_object_id,
        }
        apply_branch_scope_to_match(match_stage, branch, current_user)

        pipeline = attributed_revenue_pipeline(match_stage) + [
            {'$match': {'items.staff': staff_object_id}},
            {'$group': {
                '_id': '$_id',
                'bill_number': {'$first': '$bill_number'},
                'bill_date': {'$first': '$bill_date'},
                'customer': {'$first': '$customer'},
                'final_amount': {'$first': {'$ifNull': ['$final_amount', 0]}},
                'payment_mode': {'$first': {'$ifNull': ['$payment_mode', 'unknown']}},
                'staff_revenue': {'$sum': '$_attributed_revenue'},
                'service_count': {
                    '$sum': {'$cond': [
                        {'$eq': [{'$ifNull': ['$items.item_type', 'service']}, 'service']},
                        {'$ifNull': ['$items.quantity', 1]},
                        0,
                    ]}
                },
                'items': {'$push': {
                    'name': {'$ifNull': ['$items.name', 'Item']},
                    'type': {'$ifNull': ['$items.item_type', 'service']},
                    'quantity': {'$ifNull': ['$items.quantity', 1]},
                    'revenue': '$_attributed_revenue',
                }},
            }},
            {'$lookup': {
                'from': 'customers',
                'localField': 'customer',
                'foreignField': '_id',
                'as': 'customer_doc',
            }},
            {'$unwind': {'path': '$customer_doc', 'preserveNullAndEmptyArrays': True}},
            {'$project': {
                '_id': 1,
                'bill_number': 1,
                'bill_date': 1,
                'customer_first_name': {'$ifNull': ['$customer_doc.first_name', '']},
                'customer_last_name': {'$ifNull': ['$customer_doc.last_name', '']},
                'final_amount': {'$round': ['$final_amount', 2]},
                'payment_mode': 1,
                'staff_revenue': {'$round': ['$staff_revenue', 2]},
                'service_count': 1,
                'items': 1,
            }},
            {'$sort': {'bill_date': -1}},
        ]

        rows = list(Bill.objects.aggregate(pipeline))
        bills = []
        for row in rows:
            customer_name = (
                f"{row.get('customer_first_name', '')} "
                f"{row.get('customer_last_name', '')}"
            ).strip() or 'Walk-in'
            items = []
            for item in row.get('items', []):
                if not item:
                    continue
                items.append({
                    'name': str(item.get('name') or 'Item'),
                    'type': str(item.get('type') or 'service'),
                    'quantity': max(_safe_int(item.get('quantity'), 1), 1),
                    'attributed_revenue': round(_safe_float(item.get('revenue')), 2),
                })

            bill_date = row.get('bill_date')
            bills.append({
                'bill_id': str(row.get('_id')),
                'bill_number': row.get('bill_number') or 'N/A',
                'bill_date': bill_date.isoformat() if isinstance(bill_date, datetime) else str(bill_date or ''),
                'customer_name': customer_name,
                'payment_mode': str(row.get('payment_mode') or 'unknown'),
                'bill_total': round(_safe_float(row.get('final_amount')), 2),
                'staff_revenue': round(_safe_float(row.get('staff_revenue')), 2),
                'service_count': _safe_int(row.get('service_count')),
                'items': items,
            })

        return jsonify({
            'staff_id': staff_id,
            'start_date': start_date,
            'end_date': end_date,
            'bill_count': len(bills),
            'bills': bills,
        })
    except ValueError:
        return jsonify({'error': 'Invalid date. Use YYYY-MM-DD.'}), 400
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD STATS] Error in get_staff_bill_details: {str(e)}")
        print(f"[DASHBOARD STATS] Traceback: {error_trace}")
        return jsonify({'error': 'Unable to load staff bill details'}), 500


@dashboard_bp.route('/my-week-sales', methods=['GET'])
@require_auth
@log_performance
def get_my_week_sales(current_user=None):
    """Personal 'my sales this week' stat for the logged-in staff member.
    Mon-Sun of the current IST week, across ALL branches. current_user['user_id']
    is the only source of identity - never a client-supplied param, so no
    privilege-escalation surface.

    Deliberately no @cache_response: that decorator's cache key doesn't include
    caller identity, so every staff member would share one cached value.
    """
    try:
        user_id = (current_user or {}).get('user_id')
        if not user_id or not ObjectId.is_valid(user_id):
            return jsonify({'error': 'Invalid user'}), 400

        today_ist = datetime.strptime(get_ist_today(), '%Y-%m-%d').date()
        monday = today_ist - timedelta(days=today_ist.weekday())  # Monday=0
        sunday = monday + timedelta(days=6)
        start, end = get_ist_date_range(monday.strftime('%Y-%m-%d'), sunday.strftime('%Y-%m-%d'))

        staff_obj_id = ObjectId(user_id)
        match_stage = {
            "is_deleted": False,
            "bill_date": {"$gte": start, "$lte": end},
            "items.staff": staff_obj_id,  # bill-level prefilter, no `branch` key (all-branches scope)
        }

        pipeline = attributed_revenue_pipeline(match_stage) + [
            # Post-unwind re-match: attributed_revenue_pipeline's own $match is
            # bill-level only, so without this a bill shared with a coworker
            # (e.g. haircut by this staff + product upsell by another) would
            # also sum the COWORKER's attributed share into this total.
            {"$match": {"items.staff": staff_obj_id}},
            {"$group": {"_id": None, "total_revenue": {"$sum": "$_attributed_revenue"}}},
            {"$project": {"_id": 0, "total_revenue": {"$round": ["$total_revenue", 2]}}},
        ]
        result = list(Bill.objects.aggregate(pipeline))
        total_revenue = result[0]['total_revenue'] if result else 0.0

        return jsonify({
            'total_revenue': total_revenue,
            'week_start': monday.strftime('%Y-%m-%d'),
            'week_end': sunday.strftime('%Y-%m-%d'),
        })
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD STATS] Error in get_my_week_sales: {str(e)}")
        print(f"[DASHBOARD STATS] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500


@dashboard_bp.route('/branch-comparison', methods=['GET'])
@require_role('owner')
@cache_response(ttl=300)
@log_performance
def get_branch_comparison(current_user=None):
    """Per-branch revenue + transactions for the period.

    Owner-only. Powers the comparison strip shown on the Dashboard when the
    owner has selected "All Branches". Each row reports a branch's contribution
    so owners can see at a glance which branches lead/lag the combined total.
    """
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        if not start_date:
            today_ist = get_ist_today()
            start_date_obj = datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=30)
            start_date = start_date_obj.strftime('%Y-%m-%d')
        if not end_date:
            end_date = get_ist_today()

        start = datetime.strptime(start_date, '%Y-%m-%d')
        end = datetime.strptime(end_date, '%Y-%m-%d').replace(
            hour=23, minute=59, second=59, microsecond=999999
        )

        match_stage = {
            "is_deleted": False,
            "bill_date": {"$gte": start, "$lte": end},
        }
        apply_branch_scope_to_match(match_stage, None, current_user)

        pipeline = [
            {"$match": match_stage},
            {"$group": {
                "_id": "$branch",
                "total_revenue": {"$sum": {"$ifNull": ["$final_amount", 0]}},
                "total_transactions": {"$sum": 1},
            }},
            {"$lookup": {
                "from": "branches",
                "localField": "_id",
                "foreignField": "_id",
                "as": "branch_doc",
            }},
            {"$unwind": {"path": "$branch_doc", "preserveNullAndEmptyArrays": True}},
            {"$project": {
                "branch_id": {"$toString": "$_id"},
                "branch_name": {"$ifNull": ["$branch_doc.name", "Unknown"]},
                "branch_city": {"$ifNull": ["$branch_doc.city", None]},
                "total_revenue": {"$round": ["$total_revenue", 2]},
                "total_transactions": 1,
            }},
            {"$sort": {"total_revenue": -1}},
        ]

        rows = list(Bill.objects.aggregate(pipeline))
        grand_total = sum(r.get('total_revenue', 0) or 0 for r in rows)

        result = []
        for r in rows:
            revenue = r.get('total_revenue', 0) or 0
            result.append({
                'branch_id': r.get('branch_id') or None,
                'branch_name': r.get('branch_name', 'Unknown'),
                'branch_city': r.get('branch_city'),
                'total_revenue': revenue,
                'total_transactions': r.get('total_transactions', 0),
                'percent_of_total': (
                    round(revenue / grand_total * 100, 1) if grand_total > 0 else 0
                ),
            })

        return jsonify({
            'branches': result,
            'grand_total': round(grand_total, 2),
            'start_date': start_date,
            'end_date': end_date,
        })
    except Exception as e:
        print(f"[DASHBOARD] Error in get_branch_comparison: {str(e)}")
        print(f"[DASHBOARD] Traceback: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


@dashboard_bp.route('/top-customers', methods=['GET'])
@require_role('manager', 'owner')
@cache_response(ttl=60)  # Cache for 60 seconds
@log_performance
def get_top_customers(current_user=None):
    """Get top customers by revenue - OPTIMIZED with aggregation"""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')
        limit = request.args.get('limit', 10, type=int)

        branch = get_selected_branch(request, current_user)

        # Build match stage
        match_stage = {"is_deleted": False, "customer": {"$ne": None}}
        if start_date or end_date:
            start, end = get_ist_date_range(start_date, end_date)
            if start:
                match_stage["bill_date"] = {"$gte": start}
            if end:
                match_stage.setdefault("bill_date", {})["$lte"] = end
        apply_branch_scope_to_match(match_stage, branch, current_user)

        # OPTIMIZED: Single aggregation pipeline
        pipeline = [
            {"$match": match_stage},
            {"$group": {
                "_id": "$customer",
                "total_spent": {"$sum": {"$ifNull": ["$final_amount", 0]}},
                "visit_count": {"$sum": 1}
            }},
            {"$lookup": {
                "from": "customers",
                "localField": "_id",
                "foreignField": "_id",
                "as": "customer_doc"
            }},
            {"$unwind": "$customer_doc"},
            {"$project": {
                "customer_id": {"$toString": "$_id"},
                "customer_name": {
                    "$trim": {
                        "input": {
                            "$concat": [
                                {"$ifNull": ["$customer_doc.first_name", ""]},
                                " ",
                                {"$ifNull": ["$customer_doc.last_name", ""]}
                            ]
                        }
                    }
                },
                "mobile": "$customer_doc.mobile",
                "total_spent": {"$round": ["$total_spent", 2]},
                "visit_count": 1,
                "average_per_visit": {
                    "$round": [{"$divide": ["$total_spent", "$visit_count"]}, 2]
                }
            }},
            {"$sort": {"total_spent": -1}},
            {"$limit": limit}
        ]

        results = list(Bill.objects.aggregate(pipeline))

        # Format response
        formatted_results = []
        for r in results:
            formatted_results.append({
                'customer_id': r.get('customer_id', ''),
                'customer_name': r.get('customer_name', 'Walk-in').strip() or 'Walk-in',
                'mobile': r.get('mobile'),
                'total_spent': r.get('total_spent', 0),
                'visit_count': r.get('visit_count', 0),
                'average_per_visit': r.get('average_per_visit', 0)
            })

        return jsonify(formatted_results)
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD STATS] Error in get_top_customers: {str(e)}")
        print(f"[DASHBOARD STATS] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500

@dashboard_bp.route('/top-offerings', methods=['GET'])
@require_role('manager', 'owner')
@cache_response(ttl=60)  # Cache for 60 seconds
@log_performance
def get_top_offerings(current_user=None):
    """Get top services/products/packages by revenue - OPTIMIZED with aggregation"""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')
        limit = request.args.get('limit', 10, type=int)

        # Get branch for filtering
        branch = get_selected_branch(request, current_user)
        
        # Build match stage
        match_stage = {"is_deleted": False}
        if start_date or end_date:
            start, end = get_ist_date_range(start_date, end_date)
            if start:
                match_stage["bill_date"] = {"$gte": start}
            if end:
                match_stage.setdefault("bill_date", {})["$lte"] = end
        apply_branch_scope_to_match(match_stage, branch, current_user)
        
        # OPTIMIZED: Use aggregation pipeline instead of loading all bills
        pipeline = [
            {"$match": match_stage},
            {"$unwind": "$items"},
            {"$match": {
                "items.item_type": {"$in": ["service", "product", "package"]}
            }},
            {"$group": {
                "_id": {
                    "item_type": "$items.item_type",
                    "item_id": {
                        "$cond": [
                            {"$eq": ["$items.item_type", "service"]},
                            "$items.service",
                            {
                                "$cond": [
                                    {"$eq": ["$items.item_type", "product"]},
                                    "$items.product",
                                    "$items.package"
                                ]
                            }
                        ]
                    }
                },
                "revenue": {"$sum": {"$ifNull": ["$items.total", 0]}},
                "quantity": {"$sum": {"$ifNull": ["$items.quantity", 1]}}
            }},
            {"$lookup": {
                "from": "services",
                "localField": "_id.item_id",
                "foreignField": "_id",
                "as": "service_doc"
            }},
            {"$lookup": {
                "from": "products",
                "localField": "_id.item_id",
                "foreignField": "_id",
                "as": "product_doc"
            }},
            {"$lookup": {
                "from": "packages",
                "localField": "_id.item_id",
                "foreignField": "_id",
                "as": "package_doc"
            }},
            {"$project": {
                "item_type": "$_id.item_type",
                "name": {
                    "$cond": [
                        {"$eq": ["$_id.item_type", "service"]},
                        {"$arrayElemAt": ["$service_doc.name", 0]},
                        {
                            "$cond": [
                                {"$eq": ["$_id.item_type", "product"]},
                                {"$arrayElemAt": ["$product_doc.name", 0]},
                                {"$arrayElemAt": ["$package_doc.name", 0]}
                            ]
                        }
                    ]
                },
                "revenue": {"$round": ["$revenue", 2]},
                "quantity": 1
            }},
            {"$match": {"name": {"$ne": None}}},
            {"$sort": {"revenue": -1}},
            {"$limit": limit}
        ]
        
        results = list(Bill.objects.aggregate(pipeline))
        
        # Format results
        result = []
        for r in results:
            result.append({
                'name': r.get('name', 'Unknown'),
                'type': r.get('item_type', 'unknown'),
                'revenue': r.get('revenue', 0),
                'quantity': r.get('quantity', 0),
                'key': f"{r.get('item_type', 'unknown')}_{r.get('_id', {}).get('item_id', '')}"
            })
        
        return jsonify(result)
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD STATS] Error in get_top_offerings: {str(e)}")
        print(f"[DASHBOARD STATS] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500

@dashboard_bp.route('/offering-clients', methods=['GET'])
@require_role('manager', 'owner')
def get_offering_clients(current_user=None):
    """Get customers who purchased a specific offering"""
    try:
        offering_name = request.args.get('name')
        offering_type = request.args.get('type')  # service, product, or package
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        if not offering_name or not offering_type:
            return jsonify({'error': 'Offering name and type are required'}), 400

        # Get branch for filtering
        branch = get_selected_branch(request, current_user)
        
        # Get bills in date range
        bills_query = Bill.objects(is_deleted=False)
        if start_date or end_date:
            start, end = get_ist_date_range(start_date, end_date)
            if start:
                bills_query = bills_query.filter(bill_date__gte=start)
            if end:
                bills_query = bills_query.filter(bill_date__lte=end)
        
        # Apply branch filter
        bills_query = apply_branch_scope(bills_query, branch, current_user)
        
        bills = list(bills_query)
        
        from models import Service, Product, Package
        
        # Find the offering ID
        offering_id = None
        if offering_type == 'service':
            service = Service.objects(name=offering_name).first()
            if service:
                offering_id = str(service.id)
        elif offering_type == 'product':
            product = Product.objects(name=offering_name).first()
            if product:
                offering_id = str(product.id)
        elif offering_type == 'package':
            package = Package.objects(name=offering_name).first()
            if package:
                offering_id = str(package.id)
        
        if not offering_id:
            return jsonify({'error': 'Offering not found'}), 404
        
        # Collect customers who purchased this offering
        customer_purchases = {}
        
        for bill in bills:
            customer_info = get_safe_customer_info(bill.customer)
            if not customer_info['id']:
                continue
                
            customer_id = customer_info['id']
            customer_name = customer_info['name']
            
            for item in (bill.items or []):
                try:
                    item_type = getattr(item, 'item_type', None)
                    if item_type != offering_type:
                        continue
                    
                    item_offering_id = None
                    if item_type == 'service' and hasattr(item, 'service') and item.service:
                        item_offering_id = str(item.service.id) if hasattr(item.service, 'id') else None
                    elif item_type == 'product' and hasattr(item, 'product') and item.product:
                        item_offering_id = str(item.product.id) if hasattr(item.product, 'id') else None
                    elif item_type == 'package' and hasattr(item, 'package') and item.package:
                        item_offering_id = str(item.package.id) if hasattr(item.package, 'id') else None
                    
                    if item_offering_id == offering_id:
                        if customer_id not in customer_purchases:
                            customer_purchases[customer_id] = {
                                'customer_id': customer_id,
                                'customer_name': customer_name or 'Unknown',
                                'mobile': customer_info['mobile'] or '-',
                                'email': customer_info['email'] or '-',
                                'purchase_count': 0,
                                'total_spent': 0.0,
                                'last_purchase_date': None
                            }
                        
                        customer_purchases[customer_id]['purchase_count'] += _safe_int(item.quantity, default=1)
                        customer_purchases[customer_id]['total_spent'] += _safe_float(item.total)
                        
                        # Update last purchase date
                        bill_date = bill.bill_date
                        if bill_date:
                            if not customer_purchases[customer_id]['last_purchase_date'] or bill_date > customer_purchases[customer_id]['last_purchase_date']:
                                customer_purchases[customer_id]['last_purchase_date'] = bill_date
                except (AttributeError, TypeError, ValueError) as e:
                    continue
        
        # Convert to list and sort by total spent
        clients = sorted(
            customer_purchases.values(),
            key=lambda x: x['total_spent'],
            reverse=True
        )
        
        # Format dates
        for client in clients:
            if client['last_purchase_date']:
                if isinstance(client['last_purchase_date'], datetime):
                    client['last_purchase_date'] = client['last_purchase_date'].strftime('%Y-%m-%d')
        
        return jsonify({
            'offering': {
                'name': offering_name,
                'type': offering_type
            },
            'clients': clients,
            'total_clients': len(clients)
        })
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD STATS] Error in get_offering_clients: {str(e)}")
        print(f"[DASHBOARD STATS] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500

@dashboard_bp.route('/revenue-breakdown', methods=['GET'])
@require_role('manager', 'owner')
@cache_response(ttl=300)
@log_performance
def get_revenue_breakdown(current_user=None):
    """Get revenue breakdown by source - OPTIMIZED with aggregation"""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        if not start_date:
            today_ist = get_ist_today()
            start_date_obj = datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=30)
            start_date = start_date_obj.strftime('%Y-%m-%d')
        if not end_date:
            end_date = get_ist_today()

        branch = get_selected_branch(request, current_user)
        start, end = get_ist_date_range(start_date, end_date)

        match_stage = {
            "is_deleted": False,
            "bill_date": {"$gte": start, "$lte": end}
        }
        apply_branch_scope_to_match(match_stage, branch, current_user)

        pipeline = [
            {"$match": match_stage},
            {"$unwind": "$items"},
            {"$group": {
                "_id": "$items.item_type",
                "amount": {"$sum": {"$ifNull": ["$items.total", 0]}}
            }}
        ]

        results = list(Bill.objects.aggregate(pipeline))
        type_map = {r['_id']: r['amount'] for r in results if r['_id']}

        breakdown = {
            'service': round(float(type_map.get('service', 0)), 2),
            'product': round(float(type_map.get('product', 0)), 2),
            'package': round(float(type_map.get('package', 0)), 2),
            'membership': round(float(type_map.get('membership', 0)), 2)
        }
        total = sum(breakdown.values())

        return jsonify({
            'breakdown': {
                key: {
                    'amount': value,
                    'percentage': round((value / total * 100) if total > 0 else 0, 2)
                }
                for key, value in breakdown.items()
            },
            'total': round(total, 2)
        })
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD] Error in get_revenue_breakdown: {str(e)}")
        print(f"[DASHBOARD] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500

@dashboard_bp.route('/payment-distribution', methods=['GET'])
@require_role('manager', 'owner')
@cache_response(ttl=300)
@log_performance
def get_payment_distribution(current_user=None):
    """Get payment method breakdown - OPTIMIZED with aggregation"""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        if not start_date:
            today_ist = get_ist_today()
            start_date_obj = datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=30)
            start_date = start_date_obj.strftime('%Y-%m-%d')
        if not end_date:
            end_date = get_ist_today()

        branch = get_selected_branch(request, current_user)
        start, end = get_ist_date_range(start_date, end_date)

        match_stage = {
            "is_deleted": False,
            "bill_date": {"$gte": start, "$lte": end},
            "payment_mode": {"$ne": None}
        }
        apply_branch_scope_to_match(match_stage, branch, current_user)

        pipeline = [
            {"$match": match_stage},
            {"$group": {
                "_id": {"$ifNull": ["$payment_mode", "unknown"]},
                "total_amount": {"$sum": {"$ifNull": ["$final_amount", 0]}},
                "count": {"$sum": 1}
            }}
        ]

        results = list(Bill.objects.aggregate(pipeline))
        total = sum(float(r.get('total_amount', 0)) for r in results)

        distribution = []
        for r in results:
            amount = round(float(r.get('total_amount', 0)), 2)
            distribution.append({
                'payment_mode': r['_id'],
                'amount': amount,
                'count': r.get('count', 0),
                'percentage': round((amount / total * 100) if total > 0 else 0, 2)
            })

        return jsonify({
            'distribution': distribution,
            'total': round(total, 2)
        })
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD] Error in get_payment_distribution: {str(e)}")
        print(f"[DASHBOARD] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500

@dashboard_bp.route('/top-moving-items', methods=['GET'])
@require_role('manager', 'owner')
@cache_response(ttl=60)  # Cache for 60 seconds
@log_performance
def get_top_moving_items(current_user=None):
    """Get top moving items (services, packages, products) with trends and stock status - OPTIMIZED with aggregation"""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        # Get branch for filtering
        branch = get_selected_branch(request, current_user)
        
        # Convert IST dates to UTC for filtering
        if start_date or end_date:
            start, end = get_ist_date_range(start_date, end_date)
        else:
            # Default to last 30 days (using IST)
            today_ist = get_ist_today()
            default_start_date_obj = datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=30)
            default_start_date = default_start_date_obj.strftime('%Y-%m-%d')
            default_end_date = today_ist
            start, end = get_ist_date_range(default_start_date, default_end_date)
        
        # Calculate previous period for trend comparison
        if start_date and end_date:
            # Calculate period length
            period_start = datetime.strptime(start_date, '%Y-%m-%d')
            period_end = datetime.strptime(end_date, '%Y-%m-%d')
            period_days = (period_end - period_start).days + 1
            prev_start_date = (period_start - timedelta(days=period_days)).strftime('%Y-%m-%d')
            prev_end_date = (period_start - timedelta(days=1)).strftime('%Y-%m-%d')
            prev_start, prev_end = get_ist_date_range(prev_start_date, prev_end_date)
        else:
            # Default: compare with previous 30 days (using IST)
            today_ist = get_ist_today()
            prev_start_date_obj = datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=60)
            prev_start_date = prev_start_date_obj.strftime('%Y-%m-%d')
            prev_end_date_obj = datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=31)
            prev_end_date = prev_end_date_obj.strftime('%Y-%m-%d')
            prev_start, prev_end = get_ist_date_range(prev_start_date, prev_end_date)
        
        # Build match stage for current period
        current_match = {
            "is_deleted": False,
            "bill_date": {"$gte": start, "$lte": end}
        }
        apply_branch_scope_to_match(current_match, branch, current_user)
        
        # Build match stage for previous period
        prev_match = {
            "is_deleted": False,
            "bill_date": {"$gte": prev_start, "$lte": prev_end}
        }
        apply_branch_scope_to_match(prev_match, branch, current_user)
        
        # OPTIMIZED: Aggregation pipeline for services (current period)
        # Uses denormalized 'name' field from bill items when available, falls back to service lookup
        services_current_pipeline = [
            {"$match": current_match},
            {"$unwind": "$items"},
            {"$match": {
                "items.item_type": "service",
                "items.service": {"$ne": None}
            }},
            {"$group": {
                "_id": "$items.service",
                "revenue": {"$sum": {"$ifNull": ["$items.total", 0]}},
                "bills": {"$addToSet": "$_id"},
                # Get any non-null denormalized name from items ($max picks string over null)
                "item_name": {"$max": "$items.name"}
            }},
            # Handle DBRef: extract ObjectId from $id field if present
            {"$addFields": {
                "_id": {"$ifNull": ["$_id.$id", "$_id"]}
            }},
            {"$project": {
                "service_id": {"$toString": "$_id"},
                "raw_id": "$_id",
                "item_name": 1,
                "revenue": {"$round": ["$revenue", 2]},
                "bills_count": {"$size": "$bills"}
            }}
        ]

        # Aggregation pipeline for services (previous period)
        services_prev_pipeline = [
            {"$match": prev_match},
            {"$unwind": "$items"},
            {"$match": {
                "items.item_type": "service",
                "items.service": {"$ne": None}
            }},
            {"$group": {
                "_id": "$items.service",
                "revenue": {"$sum": {"$ifNull": ["$items.total", 0]}}
            }},
            # Handle DBRef: extract ObjectId from $id field if present
            {"$addFields": {
                "_id": {"$ifNull": ["$_id.$id", "$_id"]}
            }},
            {"$project": {
                "service_id": {"$toString": "$_id"},
                "revenue": {"$round": ["$revenue", 2]}
            }}
        ]

        # Execute both pipelines
        services_current = list(Bill.objects.aggregate(services_current_pipeline))
        services_prev = list(Bill.objects.aggregate(services_prev_pipeline))

        # Fetch all service names at once using Python (as fallback for items without denormalized name)
        # First, collect service IDs that don't have denormalized names
        service_ids_needing_lookup = [s.get('raw_id') for s in services_current if s.get('raw_id') and not s.get('item_name')]
        service_name_map = {}
        if service_ids_needing_lookup:
            try:
                existing_services = Service.objects(id__in=service_ids_needing_lookup)
                for svc in existing_services:
                    service_name_map[str(svc.id)] = svc.name
            except Exception as e:
                print(f"[WARNING] Error fetching services: {e}")

        # Create lookup for previous period revenue
        prev_revenue_map = {s['service_id']: s['revenue'] for s in services_prev}

        # Calculate trends and build services list
        services_list = []
        for s in services_current:
            service_id = s.get('service_id')
            current_revenue = s.get('revenue', 0.0)
            prev_revenue = prev_revenue_map.get(service_id, 0.0)

            if prev_revenue == 0:
                trend = 'trending_up' if current_revenue > 0 else 'minus'
            elif current_revenue > prev_revenue * 1.1:  # 10% increase
                trend = 'trending_up'
            elif current_revenue < prev_revenue * 0.9:  # 10% decrease
                trend = 'trending_down'
            else:
                trend = 'minus'

            # Priority: 1) denormalized item_name, 2) service lookup, 3) fallback to 'Service'
            service_name = s.get('item_name') or service_name_map.get(service_id) or 'Service'

            services_list.append({
                'name': service_name,
                'bills': s.get('bills_count', 0),
                'revenue': current_revenue,
                'trend': trend
            })

        # Sort by revenue and limit to top 10
        services_list = sorted(services_list, key=lambda x: x['revenue'], reverse=True)[:10]
        
        # OPTIMIZED: Aggregation pipeline for packages (current period)
        # Uses denormalized 'name' field from bill items when available
        packages_current_pipeline = [
            {"$match": current_match},
            {"$unwind": "$items"},
            {"$match": {
                "items.item_type": "package",
                "items.package": {"$ne": None}
            }},
            {"$group": {
                "_id": "$items.package",
                "revenue": {"$sum": {"$ifNull": ["$items.total", 0]}},
                "sold": {"$sum": {"$ifNull": ["$items.quantity", 1]}},
                # Get any non-null denormalized name from items ($max picks string over null)
                "item_name": {"$max": "$items.name"}
            }},
            # Handle DBRef: extract ObjectId from $id field if present
            {"$addFields": {
                "_id": {"$ifNull": ["$_id.$id", "$_id"]}
            }},
            {"$project": {
                "package_id": {"$toString": "$_id"},
                "raw_id": "$_id",
                "item_name": 1,
                "revenue": {"$round": ["$revenue", 2]},
                "sold": 1
            }}
        ]

        packages_current = list(Bill.objects.aggregate(packages_current_pipeline))

        # Fetch all package names at once using Python (as fallback for items without denormalized name)
        package_ids_needing_lookup = [p.get('raw_id') for p in packages_current if p.get('raw_id') and not p.get('item_name')]
        package_name_map = {}
        if package_ids_needing_lookup:
            try:
                existing_packages = Package.objects(id__in=package_ids_needing_lookup)
                for pkg in existing_packages:
                    package_name_map[str(pkg.id)] = pkg.name
            except Exception as e:
                print(f"[WARNING] Error fetching packages: {e}")

        # Calculate average sales for status
        if packages_current:
            avg_sales = sum(p.get('sold', 0) for p in packages_current) / len(packages_current)
        else:
            avg_sales = 0

        packages_list = []
        for p in packages_current:
            sold = p.get('sold', 0)
            if sold > avg_sales * 1.2:
                status = 'High Demand'
            elif sold < avg_sales * 0.8:
                status = 'Low Demand'
            else:
                status = 'Stable'

            # Priority: 1) denormalized item_name, 2) package lookup, 3) fallback to 'Package'
            package_name = p.get('item_name') or package_name_map.get(p.get('package_id')) or 'Package'

            packages_list.append({
                'name': package_name,
                'sold': sold,
                'revenue': p.get('revenue', 0.0),
                'status': status
            })

        # Sort by revenue and limit to top 10
        packages_list = sorted(packages_list, key=lambda x: x['revenue'], reverse=True)[:10]
        
        # OPTIMIZED: Aggregation pipeline for products (current period)
        # Uses denormalized 'name' field from bill items when available
        products_current_pipeline = [
            {"$match": current_match},
            {"$unwind": "$items"},
            {"$match": {
                "items.item_type": "product",
                "items.product": {"$ne": None}
            }},
            {"$group": {
                "_id": "$items.product",
                "revenue": {"$sum": {"$ifNull": ["$items.total", 0]}},
                "sold": {"$sum": {"$ifNull": ["$items.quantity", 1]}},
                # Get any non-null denormalized name from items ($max picks string over null)
                "item_name": {"$max": "$items.name"}
            }},
            # Handle DBRef: extract ObjectId from $id field if present
            {"$addFields": {
                "_id": {"$ifNull": ["$_id.$id", "$_id"]}
            }},
            {"$project": {
                "product_id": {"$toString": "$_id"},
                "raw_id": "$_id",
                "item_name": 1,
                "revenue": {"$round": ["$revenue", 2]},
                "sold": 1
            }}
        ]

        products_current = list(Bill.objects.aggregate(products_current_pipeline))

        # Fetch all product info at once using Python (for items without denormalized name, and for stock info)
        product_ids = [p.get('raw_id') for p in products_current if p.get('raw_id')]
        product_info_map = {}
        if product_ids:
            try:
                existing_products = Product.objects(id__in=product_ids)
                for prod in existing_products:
                    product_info_map[str(prod.id)] = {
                        'name': prod.name,
                        'stock_quantity': prod.stock_quantity or 0,
                        'min_stock_level': prod.min_stock_level or 0
                    }
            except Exception as e:
                print(f"[WARNING] Error fetching products: {e}")

        products_list = []
        for p in products_current:
            product_id = p.get('product_id')
            product_info = product_info_map.get(product_id, {})

            stock_quantity = product_info.get('stock_quantity', 0)
            min_stock_level = product_info.get('min_stock_level', 0)

            stock_status = 'OK'
            if stock_quantity is not None and min_stock_level is not None:
                if stock_quantity <= min_stock_level:
                    stock_status = 'Low'

            # Priority: 1) denormalized item_name, 2) product lookup, 3) fallback to 'Product'
            product_name = p.get('item_name') or product_info.get('name') or 'Product'

            products_list.append({
                'name': product_name,
                'sold': p.get('sold', 0),
                'revenue': p.get('revenue', 0.0),
                'stock': stock_status
            })

        # Sort by revenue and limit to top 10
        products_list = sorted(products_list, key=lambda x: x['revenue'], reverse=True)[:10]
        
        return jsonify({
            'services': services_list,
            'packages': packages_list,
            'products': products_list
        })
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD] Error in get_top_moving_items: {str(e)}")
        print(f"[DASHBOARD] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500

@dashboard_bp.route('/client-funnel', methods=['GET'])
@require_role('manager', 'owner')
@cache_response(ttl=300)
@log_performance
def get_client_funnel(current_user=None):
    """Get client acquisition funnel - OPTIMIZED with aggregation"""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        if start_date:
            start = ist_to_utc_start(start_date)
        else:
            today_ist = get_ist_today()
            default_start_date_obj = datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=30)
            default_start_date = default_start_date_obj.strftime('%Y-%m-%d')
            start = ist_to_utc_start(default_start_date)

        if end_date:
            end = ist_to_utc_end(end_date)
        else:
            end = ist_to_utc_end(get_ist_today())

        branch = get_selected_branch(request, current_user)

        # Total customers
        customers_query = Customer.objects.filter(merged_into=None)
        customers_query = apply_branch_scope(customers_query, branch, current_user)
        total_customers = customers_query.count()

        # New customers in period
        new_customers_query = Customer.objects(
            created_at__gte=start,
            created_at__lte=end
        ).filter(merged_into=None)
        new_customers_query = apply_branch_scope(new_customers_query, branch, current_user)
        new_customers = new_customers_query.count()

        # Returning customers: customers who had a bill in this period but were
        # already in the CRM before the period began. The previous implementation
        # counted only customers with 2+ bills inside the period, which undercounts
        # real returning clients who visit once this week/month.
        returning_match = {
            "is_deleted": False,
            "bill_date": {"$gte": start, "$lte": end},
            "customer": {"$ne": None}
        }
        apply_branch_scope_to_match(returning_match, branch, current_user)

        returning_pipeline = [
            {"$match": returning_match},
            {"$group": {"_id": "$customer"}},
            {
                "$lookup": {
                    "from": "customers",
                    "localField": "_id",
                    "foreignField": "_id",
                    "as": "customer_doc",
                }
            },
            {"$unwind": "$customer_doc"},
            {
                "$match": {
                    "customer_doc.merged_into": None,
                    "customer_doc.created_at": {"$lt": start},
                }
            },
            {"$count": "returning_customers"}
        ]
        returning_result = list(Bill.objects.aggregate(returning_pipeline))
        returning_customers = returning_result[0]['returning_customers'] if returning_result else 0

        # Leads - count by status
        leads_query = Lead.objects
        leads_query = apply_branch_scope(leads_query, branch, current_user)
        total_leads = leads_query.count()
        contacted_leads = leads_query.filter(status='contacted').count()
        followup_leads = leads_query.filter(status='follow-up').count()
        completed_leads = leads_query.filter(status='completed').count()
        lost_leads = leads_query.filter(status='lost').count()
        converted_leads = leads_query.filter(converted_to_customer=True).count()
        conversion_rate = (converted_leads / total_leads * 100) if total_leads > 0 else 0

        return jsonify({
            'customers': {
                'total': total_customers,
                'new': new_customers,
                'returning': returning_customers
            },
            'leads': {
                'total': total_leads,
                'contacted': contacted_leads,
                'followups': followup_leads,
                'completed': completed_leads,
                'lost': lost_leads,
                'converted': converted_leads,
                'conversion_rate': round(conversion_rate, 2)
            }
        })
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD] Error in get_client_funnel: {str(e)}")
        print(f"[DASHBOARD] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500

@dashboard_bp.route('/client-source', methods=['GET'])
@require_role('manager', 'owner')
def get_client_source(current_user=None):
    """Get client source distribution"""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        # Convert IST dates to UTC for filtering
        if start_date:
            start = ist_to_utc_start(start_date)
        else:
            # Default to 30 days ago in IST, convert to UTC
            today_ist = get_ist_today()
            default_start_date_obj = datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=30)
            default_start_date = default_start_date_obj.strftime('%Y-%m-%d')
            start = ist_to_utc_start(default_start_date)

        if end_date:
            end = ist_to_utc_end(end_date)
        else:
            # Default to today in IST, convert to UTC
            end = ist_to_utc_end(get_ist_today())

        # Get branch for filtering
        branch = get_selected_branch(request, current_user)

        # Get customers in date range - filter by branch
        customers_query = Customer.objects(
            created_at__gte=start,
            created_at__lte=end
        ).filter(merged_into=None)
        customers_query = apply_branch_scope(customers_query, branch, current_user)

        # Force evaluation by converting to list
        customers = list(customers_query)
        
        # Group by source
        source_stats = {}
        for customer in customers:
            source = customer.source or 'Unknown'
            if source not in source_stats:
                source_stats[source] = {
                    'count': 0,
                    'revenue': 0.0
                }
            source_stats[source]['count'] += 1
        
        # Calculate revenue per source from bills
        bills_query = Bill.objects(
            is_deleted=False,
            bill_date__gte=start,
            bill_date__lte=end
        )
        bills_query = apply_branch_scope(bills_query, branch, current_user)
        
        bills = list(bills_query)
        for bill in bills:
            try:
                customer_info = get_safe_customer_info(bill.customer)
            except DoesNotExist:
                # Customer was deleted, use default
                customer_info = {'name': 'Walk-in', 'mobile': None, 'id': None, 'source': None, 'email': None}
            
            if customer_info['source']:
                source = customer_info['source']
                if source in source_stats:
                    source_stats[source]['revenue'] += float(bill.final_amount) if bill.final_amount else 0.0
        
        # Convert to list format
        distribution = []
        total_customers = sum(s['count'] for s in source_stats.values())
        total_revenue = sum(s['revenue'] for s in source_stats.values())
        
        for source, stats in source_stats.items():
            distribution.append({
                'source': source,
                'count': stats['count'],
                'revenue': round(stats['revenue'], 2),
                'percentage': round((stats['count'] / total_customers * 100) if total_customers > 0 else 0, 2)
            })
        
        # Sort by count descending
        distribution.sort(key=lambda x: x['count'], reverse=True)
        
        return jsonify({
            'distribution': distribution,
            'total_customers': total_customers,
            'total_revenue': round(total_revenue, 2)
        })
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD STATS] Error in get_client_source: {str(e)}")
        print(f"[DASHBOARD STATS] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500

@dashboard_bp.route('/alerts', methods=['GET'])
@require_role('manager', 'owner')
def get_operational_alerts(current_user=None):
    """Get operational alerts"""
    try:
        alerts = []

        # Low stock products - compare stock_quantity with min_stock_level for each product
        low_stock_products = 0
        try:
            all_products = Product.objects(status='active')
            for product in all_products:
                if product.stock_quantity is not None and product.min_stock_level is not None:
                    if product.stock_quantity <= product.min_stock_level:
                        low_stock_products += 1
        except Exception:
            low_stock_products = 0

        if low_stock_products > 0:
            alerts.append({
                'type': 'low_stock',
                'severity': 'warning',
                'message': f'{low_stock_products} product(s) are running low on stock',
                'count': low_stock_products
            })

        # Cancelled bills today (using IST)
        today_ist_str = get_ist_today()
        today_start, today_end = get_ist_date_range(today_ist_str, today_ist_str)
        cancelled_bills = Bill.objects(
            is_deleted=True,
            deleted_at__gte=today_start,
            deleted_at__lte=today_end
        ).count()

        if cancelled_bills > 0:
            alerts.append({
                'type': 'cancelled_bills',
                'severity': 'info',
                'message': f'{cancelled_bills} bill(s) cancelled today',
                'count': cancelled_bills
            })

        # No-show appointments today (using IST)
        today_ist_date = datetime.strptime(today_ist_str, '%Y-%m-%d').date()
        no_shows = Appointment.objects(
            appointment_date=today_ist_date,
            status='no-show'
        ).count()

        if no_shows > 0:
            alerts.append({
                'type': 'no_shows',
                'severity': 'warning',
                'message': f'{no_shows} no-show appointment(s) today',
                'count': no_shows
            })

        # Upcoming appointments today (using IST)
        upcoming = Appointment.objects(
            appointment_date=today_ist_date,
            status='confirmed'
        ).count()

        if upcoming > 0:
            alerts.append({
                'type': 'upcoming_appointments',
                'severity': 'info',
                'message': f'{upcoming} upcoming appointment(s) today',
                'count': upcoming
            })

        return jsonify(alerts)
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD STATS] Error in get_operational_alerts: {str(e)}")
        print(f"[DASHBOARD STATS] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500

@dashboard_bp.route('/top-performer', methods=['GET'])
@require_role('manager', 'owner')
@cache_response(ttl=300)  # Cache for 5 minutes
@log_performance
def get_top_performer(current_user=None):
    """Calculate top performer based on weighted scoring system."""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        # Default to last 30 days if no date range provided (using IST)
        if not start_date:
            today_ist = get_ist_today()
            start_date_obj = datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=30)
            start_date = start_date_obj.strftime('%Y-%m-%d')
        if not end_date:
            end_date = get_ist_today()

        start = datetime.strptime(start_date, '%Y-%m-%d')
        end = datetime.strptime(end_date, '%Y-%m-%d')
        end = end.replace(hour=23, minute=59, second=59, microsecond=999999)
        branch = get_selected_branch(request, current_user)

        # Revenue is allocated proportionally from each bill's final_amount so
        # the leaderboard reconciles with the dashboard total and Cash Register.
        # Leaderboard filters to active staff (a ranking view), and skips items
        # with no staff assigned (those don't belong on a leaderboard).
        bill_match = {
            "is_deleted": False,
            "bill_date": {"$gte": start, "$lte": end}
        }
        apply_branch_scope_to_match(bill_match, branch, current_user)

        bills_pipeline = attributed_revenue_pipeline(bill_match) + [
            {"$match": {"items.staff": {"$ne": None}}},
            {"$group": {
                "_id": "$items.staff",
                "revenue": {"$sum": "$_attributed_revenue"},
                "service_count": {
                    "$sum": {
                        "$cond": [
                            {"$in": [{"$ifNull": ["$items.item_type", "service"]}, ["service"]]},
                            {"$ifNull": ["$items.quantity", 1]},
                            0
                        ]
                    }
                },
                "customers": {"$addToSet": "$customer"}
            }},
            {"$lookup": {
                "from": "staffs",
                "localField": "_id",
                "foreignField": "_id",
                "as": "staff_doc"
            }},
            {"$unwind": {"path": "$staff_doc", "preserveNullAndEmptyArrays": True}},
            {"$match": {"staff_doc.status": "active"}},
            {"$project": {
                "staff_id": {"$toString": "$_id"},
                "staff_name": {
                    "$concat": [
                        {"$ifNull": ["$staff_doc.first_name", ""]},
                        " ",
                        {"$ifNull": ["$staff_doc.last_name", ""]}
                    ]
                },
                "revenue": {"$round": ["$revenue", 2]},
                "service_count": 1,
                "customer_count": {"$size": "$customers"},
                "customer_ids": "$customers"
            }}
        ]

        # Execute bills aggregation
        bills_results = list(Bill.objects.aggregate(bills_pipeline))
        
        if not bills_results:
            return jsonify({
                'top_performer': None,
                'leaderboard': []
            })

        # Get all staff IDs from results
        staff_ids = [ObjectId(r['staff_id']) for r in bills_results if r.get('staff_id')]
        
        # OPTIMIZED: Single aggregation for all appointments
        appt_start_datetime = start.replace(hour=0, minute=0, second=0, microsecond=0)
        appt_end_datetime = end.replace(hour=23, minute=59, second=59, microsecond=999999)
        
        appt_match = {
            "staff": {"$in": staff_ids},
            "appointment_date": {"$gte": appt_start_datetime, "$lte": appt_end_datetime},
            "status": "completed"
        }
        apply_branch_scope_to_match(appt_match, branch, current_user)

        appt_pipeline = [
            {"$match": appt_match},
            {"$group": {
                "_id": "$staff",
                "count": {"$sum": 1}
            }}
        ]
        appt_results = list(Appointment.objects.aggregate(appt_pipeline))
        appt_counts = {str(r['_id']): r['count'] for r in appt_results}

        # OPTIMIZED: Single aggregation for all feedbacks
        feedback_match = {
            "staff": {"$in": staff_ids},
            "created_at": {"$gte": start, "$lte": end}
        }
        apply_branch_scope_to_match(feedback_match, branch, current_user)

        feedback_pipeline = [
            {"$match": feedback_match},
            {"$group": {
                "_id": "$staff",
                "avg_rating": {"$avg": "$rating"},
                "count": {"$sum": 1},
                "total_rating": {"$sum": "$rating"}
            }}
        ]
        feedback_results = list(Feedback.objects.aggregate(feedback_pipeline))
        feedback_data = {}
        for r in feedback_results:
            staff_id_str = str(r['_id'])
            count = r.get('count', 0)
            avg_rating = float(r.get('avg_rating', 0)) if count > 0 else 0.0
            feedback_data[staff_id_str] = {
                'count': count,
                'avg_rating': avg_rating
            }

        # OPTIMIZED: Single aggregation for customer retention (count visits per staff-customer pair)
        retention_match = {
            "is_deleted": False,
            "bill_date": {"$gte": start, "$lte": end},
            "customer": {"$ne": None}
        }
        apply_branch_scope_to_match(retention_match, branch, current_user)

        retention_pipeline = [
            {"$match": retention_match},
            {"$unwind": "$items"},
            {"$match": {
                "items.staff": {"$ne": None},
                "items.staff": {"$in": staff_ids}
            }},
            {"$group": {
                "_id": {
                    "staff": "$items.staff",
                    "customer": "$customer"
                },
                "visit_count": {"$sum": 1}
            }},
            {"$group": {
                "_id": "$_id.staff",
                "total_customers": {"$sum": 1},
                "repeat_customers": {
                    "$sum": {
                        "$cond": [{"$gte": ["$visit_count", 2]}, 1, 0]
                    }
                }
            }}
        ]
        retention_results = list(Bill.objects.aggregate(retention_pipeline))
        retention_data = {}
        for r in retention_results:
            staff_id_str = str(r['_id'])
            total = r.get('total_customers', 0)
            repeat = r.get('repeat_customers', 0)
            retention_rate = (repeat / total) if total > 0 else 0.0
            retention_data[staff_id_str] = {
                'total_customers': total,
                'repeat_customers': repeat,
                'retention_rate': retention_rate
            }

        # Calculate max values for normalization
        max_revenue = max((r.get('revenue', 0) for r in bills_results), default=1)
        max_services = max((r.get('service_count', 0) for r in bills_results), default=1)
        max_appts = max((appt_counts.get(r.get('staff_id', ''), 0) for r in bills_results), default=1)
        
        max_revenue = max_revenue if max_revenue > 0 else 1
        max_services = max_services if max_services > 0 else 1
        max_appts = max_appts if max_appts > 0 else 1

        # Calculate scores for each staff
        scores = []
        for r in bills_results:
            try:
                staff_id = r.get('staff_id', '')
                if not staff_id:
                    continue

                revenue = float(r.get('revenue', 0))
                service_count = int(r.get('service_count', 0))
                appointments = appt_counts.get(staff_id, 0)
                
                # Get feedback data
                feedback_info = feedback_data.get(staff_id, {'count': 0, 'avg_rating': 0.0})
                feedback_count = feedback_info['count']
                avg_rating = feedback_info['avg_rating']
                
                # Get retention data
                retention_info = retention_data.get(staff_id, {
                    'total_customers': 0,
                    'repeat_customers': 0,
                    'retention_rate': 0.0
                })
                retention_rate = retention_info['retention_rate']

                # Calculate weighted scores
                revenue_score = (revenue / max_revenue) * 40
                service_score = (service_count / max_services) * 20
                appt_score = (appointments / max_appts) * 15
                rating_score = (avg_rating / 5.0) * 15 if avg_rating > 0 else 0.0
                retention_score = retention_rate * 10

                total_score = revenue_score + service_score + appt_score + rating_score + retention_score

                scores.append({
                    'staff_id': staff_id,
                    'staff_name': r.get('staff_name', '').strip(),
                    'performance_score': round(float(total_score), 1),
                    'revenue': round(float(revenue), 2),
                    'service_count': int(service_count),
                    'completed_appointments': int(appointments),
                    'avg_rating': round(float(avg_rating), 2),
                    'feedback_count': int(feedback_count),
                    'retention_rate': round(float(retention_rate) * 100, 1)
                })
            except Exception as staff_error:
                print(f"Warning: Failed to compute score for staff {r.get('staff_id', 'unknown')}: {staff_error}")
                continue

        # Sort by performance score
        scores.sort(key=lambda x: x['performance_score'], reverse=True)
        
        return jsonify({
            'top_performer': scores[0] if scores else None,
            'leaderboard': scores
        })
    except Exception as e:
        import traceback
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD] Error in get_top_performer: {str(e)}")
        print(f"[DASHBOARD] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500

@dashboard_bp.route('/staff-leaderboard', methods=['GET'])
@require_role('manager', 'owner')
@cache_response(ttl=300)  # Cache for 5 minutes
@log_performance
def get_staff_leaderboard(current_user=None):
    """Get staff leaderboard (company-wide) - OPTIMIZED with aggregation pipelines"""
    try:
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')

        if not start_date:
            today_ist = get_ist_today()
            start_date_obj = datetime.strptime(today_ist, '%Y-%m-%d') - timedelta(days=30)
            start_date = start_date_obj.strftime('%Y-%m-%d')
        if not end_date:
            end_date = get_ist_today()

        start = datetime.strptime(start_date, '%Y-%m-%d')
        end = datetime.strptime(end_date, '%Y-%m-%d')
        end = end.replace(hour=23, minute=59, second=59, microsecond=999999)

        # OPTIMIZED: Single aggregation for all staff revenue and service metrics (company-wide)
        bills_pipeline = [
            {"$match": {
                "is_deleted": False,
                "bill_date": {"$gte": start, "$lte": end}
            }},
            {"$unwind": "$items"},
            {"$match": {"items.staff": {"$ne": None}}},
            {"$group": {
                "_id": "$items.staff",
                "revenue": {"$sum": {"$ifNull": ["$items.total", 0]}},
                "service_count": {
                    "$sum": {
                        "$cond": [
                            {"$in": [{"$ifNull": ["$items.item_type", "service"]}, ["service"]]},
                            {"$ifNull": ["$items.quantity", 1]},
                            0
                        ]
                    }
                },
                "total_services": {"$sum": {"$ifNull": ["$items.quantity", 1]}},
                "customers": {"$addToSet": "$customer"}
            }},
            {"$lookup": {
                "from": "staffs",
                "localField": "_id",
                "foreignField": "_id",
                "as": "staff_doc"
            }},
            {"$unwind": {"path": "$staff_doc", "preserveNullAndEmptyArrays": True}},
            {"$match": {"staff_doc.status": "active"}},
            {"$project": {
                "staff_id": {"$toString": "$_id"},
                "staff_name": {
                    "$concat": [
                        {"$ifNull": ["$staff_doc.first_name", ""]},
                        " ",
                        {"$ifNull": ["$staff_doc.last_name", ""]}
                    ]
                },
                "revenue": {"$round": ["$revenue", 2]},
                "service_count": 1,
                "total_services": 1,
                "customer_count": {"$size": "$customers"},
                "customer_ids": "$customers"
            }}
        ]

        bills_results = list(Bill.objects.aggregate(bills_pipeline))

        if not bills_results:
            return jsonify({'leaderboard': []})

        # Get all staff IDs from results
        staff_ids = [ObjectId(r['staff_id']) for r in bills_results if r.get('staff_id')]

        # OPTIMIZED: Batch appointment counts
        appt_start_datetime = start.replace(hour=0, minute=0, second=0, microsecond=0)
        appt_end_datetime = end.replace(hour=23, minute=59, second=59, microsecond=999999)

        appt_pipeline = [
            {"$match": {
                "staff": {"$in": staff_ids},
                "appointment_date": {"$gte": appt_start_datetime, "$lte": appt_end_datetime},
                "status": "completed"
            }},
            {"$group": {
                "_id": "$staff",
                "count": {"$sum": 1}
            }}
        ]
        appt_results = list(Appointment.objects.aggregate(appt_pipeline))
        appt_counts = {str(r['_id']): r['count'] for r in appt_results}

        # OPTIMIZED: Batch feedback aggregation
        feedback_pipeline = [
            {"$match": {
                "staff": {"$in": staff_ids},
                "created_at": {"$gte": start, "$lte": end}
            }},
            {"$group": {
                "_id": "$staff",
                "avg_rating": {"$avg": "$rating"},
                "count": {"$sum": 1}
            }}
        ]
        feedback_results = list(Feedback.objects.aggregate(feedback_pipeline))
        feedback_data = {}
        for r in feedback_results:
            staff_id_str = str(r['_id'])
            count = r.get('count', 0)
            avg_rating = float(r.get('avg_rating', 0)) if count > 0 else 0.0
            feedback_data[staff_id_str] = {'count': count, 'avg_rating': avg_rating}

        # OPTIMIZED: Batch retention aggregation
        retention_pipeline = [
            {"$match": {
                "is_deleted": False,
                "bill_date": {"$gte": start, "$lte": end},
                "customer": {"$ne": None}
            }},
            {"$unwind": "$items"},
            {"$match": {
                "items.staff": {"$ne": None},
                "items.staff": {"$in": staff_ids}
            }},
            {"$group": {
                "_id": {
                    "staff": "$items.staff",
                    "customer": "$customer"
                },
                "visit_count": {"$sum": 1}
            }},
            {"$group": {
                "_id": "$_id.staff",
                "total_customers": {"$sum": 1},
                "repeat_customers": {
                    "$sum": {
                        "$cond": [{"$gte": ["$visit_count", 2]}, 1, 0]
                    }
                }
            }}
        ]
        retention_results = list(Bill.objects.aggregate(retention_pipeline))
        retention_data = {}
        for r in retention_results:
            staff_id_str = str(r['_id'])
            total = r.get('total_customers', 0)
            repeat = r.get('repeat_customers', 0)
            retention_data[staff_id_str] = {
                'retention_rate': (repeat / total) if total > 0 else 0.0
            }

        # Calculate max values for normalization
        max_revenue = max((r.get('revenue', 0) for r in bills_results), default=1)
        max_services = max((r.get('service_count', 0) for r in bills_results), default=1)
        max_appts = max((appt_counts.get(r.get('staff_id', ''), 0) for r in bills_results), default=1)

        max_revenue = max_revenue if max_revenue > 0 else 1
        max_services = max_services if max_services > 0 else 1
        max_appts = max_appts if max_appts > 0 else 1

        # Calculate scores for each staff
        scores = []
        for r in bills_results:
            try:
                staff_id = r.get('staff_id', '')
                if not staff_id:
                    continue

                revenue = float(r.get('revenue', 0))
                service_count = int(r.get('service_count', 0))
                appointments = appt_counts.get(staff_id, 0)

                feedback_info = feedback_data.get(staff_id, {'count': 0, 'avg_rating': 0.0})
                feedback_count = feedback_info['count']
                avg_rating = feedback_info['avg_rating']

                retention_info = retention_data.get(staff_id, {'retention_rate': 0.0})
                retention_rate = retention_info['retention_rate']

                revenue_score = (revenue / max_revenue) * 40
                service_score = (service_count / max_services) * 20
                appt_score = (appointments / max_appts) * 15
                rating_score = (avg_rating / 5.0) * 15 if avg_rating > 0 else 0.0
                retention_score = retention_rate * 10

                total_score = revenue_score + service_score + appt_score + rating_score + retention_score

                scores.append({
                    'staff_id': staff_id,
                    'staff_name': r.get('staff_name', '').strip(),
                    'performance_score': round(float(total_score), 1),
                    'revenue': round(float(revenue), 2),
                    'service_count': int(service_count),
                    'completed_appointments': int(appointments),
                    'avg_rating': round(float(avg_rating), 2),
                    'feedback_count': int(feedback_count),
                    'retention_rate': round(float(retention_rate) * 100, 1)
                })
            except Exception as staff_error:
                print(f"Warning: Failed to compute score for staff {r.get('staff_id', 'unknown')}: {staff_error}")
                continue

        scores.sort(key=lambda x: x['performance_score'], reverse=True)

        return jsonify({
            'leaderboard': scores
        })
    except Exception as e:
        error_trace = traceback.format_exc()
        print(f"[DASHBOARD] Error in get_staff_leaderboard: {str(e)}")
        print(f"[DASHBOARD] Traceback: {error_trace}")
        return jsonify({'error': str(e), 'traceback': error_trace}), 500
