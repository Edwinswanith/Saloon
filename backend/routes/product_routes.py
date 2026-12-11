from flask import Blueprint, request, jsonify
from models import Product, ProductCategory, ProductConsumptionLog, ProductPriceHistory
from datetime import datetime
from mongoengine import Q
from mongoengine.errors import DoesNotExist, NotUniqueError, ValidationError
from bson import ObjectId
from utils.auth import require_auth, require_role
from utils.branch_filter import apply_branch_scope, get_selected_branch
from utils.redis_cache import cache_response
import uuid

product_bp = Blueprint('product', __name__)


def _current_user_name(current_user):
    if not current_user:
        return None
    if isinstance(current_user, dict):
        return current_user.get('name') or current_user.get('email') or current_user.get('mobile')
    return getattr(current_user, 'name', None) or getattr(current_user, 'email', None) or getattr(current_user, 'mobile', None)


def _parse_effective_date(value):
    if not value:
        return datetime.utcnow().date()
    if hasattr(value, 'date'):
        return value.date()
    return datetime.strptime(str(value), '%Y-%m-%d').date()


def _parse_stock_number(value, default=0):
    if value in (None, ''):
        return default
    return float(value)


def _normalize_stock_unit(value):
    unit = str(value or 'units').strip()
    return unit[:20] if unit else 'units'


def _normalize_variant(value):
    return ' '.join(str(value or '').strip().lower().split())


def _normalize_size(value):
    size = ' '.join(str(value or '').strip().split())
    return size[:30] if size else None


def _inventory_key(branch, name, size):
    return '|'.join((
        str(branch.id),
        _normalize_variant(name),
        _normalize_variant(size),
    ))


def _find_duplicate_product(branch, name, size, exclude_id=None):
    query = Product.objects(branch=branch, name__iexact=str(name or '').strip())
    if exclude_id:
        query = query.filter(id__ne=exclude_id)
    normalized_size = _normalize_variant(size)
    return next(
        (product for product in query if _normalize_variant(product.size) == normalized_size),
        None,
    )

def verify_branch_access(item, branch, item_type='item'):
    """Verify that an item belongs to the specified branch"""
    if not branch:
        return False, 'Branch is required'
    if not item:
        return False, f'{item_type} not found'
    if not item.branch:
        return False, f'{item_type} has no branch assigned (legacy data)'
    if str(item.branch.id) != str(branch.id):
        return False, f'{item_type} belongs to a different branch'
    return True, None

@product_bp.before_request
def handle_preflight():
    """Handle CORS preflight requests"""
    if request.method == "OPTIONS":
        response = jsonify({})
        response.headers.add("Access-Control-Allow-Origin", "*")
        response.headers.add('Access-Control-Allow-Headers', "*")
        response.headers.add('Access-Control-Allow-Methods', "*")
        return response

# Product Category Routes

@product_bp.route('/categories', methods=['GET'])
@require_auth
def get_product_categories(current_user=None):
    """Get all product categories with product counts"""
    try:
        # Get branch for filtering product counts
        branch = get_selected_branch(request, current_user)

        # Force evaluation by converting to list
        categories = list(ProductCategory.objects.order_by('display_order'))

        # Build response with product counts for each category
        result = []
        for cat in categories:
            # Count active products in this category, filtered by branch
            query = Product.objects(category=cat, status='active')
            query = apply_branch_scope(query, branch, current_user)
            count = query.count()

            result.append({
                'id': str(cat.id),
                'name': cat.name,
                'display_order': cat.display_order,
                'count': count,
                'created_at': cat.created_at.isoformat() if cat.created_at else None
            })

        response = jsonify(result)
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response
    except Exception as e:
        response = jsonify({'error': str(e)})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 500

@product_bp.route('/categories', methods=['POST'])
@require_role('manager', 'owner')
def create_product_category(current_user=None):
    """Create a new product category (Manager and Owner only)"""
    try:
        data = request.get_json()

        category = ProductCategory(
            name=data['name'],
            display_order=data.get('display_order', 0)
        )
        category.save()

        response = jsonify({
            'id': str(category.id),
            'message': 'Product category created successfully',
            'data': {
                'id': str(category.id),
                'name': category.name,
                'display_order': category.display_order
            }
        })
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 201
    except Exception as e:
        response = jsonify({'error': str(e)})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 500

@product_bp.route('/categories/<id>', methods=['PUT'])
@require_role('manager', 'owner')
def update_product_category(id, current_user=None):
    """Update a product category (Manager and Owner only)"""
    try:
        if not ObjectId.is_valid(id):
            return jsonify({'error': 'Invalid category ID format'}), 400
        
        category = ProductCategory.objects.get(id=id)
        data = request.get_json()

        category.name = data.get('name', category.name)
        category.display_order = data.get('display_order', category.display_order)
        category.save()

        response = jsonify({
            'id': str(category.id),
            'message': 'Product category updated successfully'
        })
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response
    except DoesNotExist:
        return jsonify({'error': 'Category not found'}), 404
    except Exception as e:
        response = jsonify({'error': str(e)})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 500

@product_bp.route('/categories/<id>', methods=['DELETE'])
@require_role('manager', 'owner')
def delete_product_category(id, current_user=None):
    """Delete a product category (Manager and Owner only)"""
    try:
        if not ObjectId.is_valid(id):
            return jsonify({'error': 'Invalid category ID format'}), 400
        
        category = ProductCategory.objects.get(id=id)

        # Check if category has products
        product_count = Product.objects(category=category).count()
        if product_count > 0:
            response = jsonify({'error': 'Cannot delete category with associated products'})
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 400

        category.delete()

        response = jsonify({'message': 'Product category deleted successfully'})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response
    except DoesNotExist:
        return jsonify({'error': 'Category not found'}), 404
    except Exception as e:
        response = jsonify({'error': str(e)})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 500

# Product Routes

@product_bp.route('/', methods=['GET'])
@require_auth
@cache_response(ttl=300)  # Cache for 5 minutes
def get_products(current_user=None):
    """Get all products with optional filters, filtered by branch"""
    try:
        # Query parameters
        category_id = request.args.get('category_id', type=str)
        status = request.args.get('status')
        search = request.args.get('search')
        low_stock = request.args.get('low_stock', type=bool)

        # Filter by status='active' by default - only show active products
        query = Product.objects(status='active')

        # Filter by branch - strict filtering, only show products belonging to selected branch
        branch = get_selected_branch(request, current_user)
        query = apply_branch_scope(query, branch, current_user)

        # Apply filters
        if category_id and ObjectId.is_valid(category_id):
            try:
                category = ProductCategory.objects.get(id=category_id)
                query = query.filter(category=category)
            except DoesNotExist:
                pass
        # Allow status override if explicitly requested (e.g., for admin views)
        if status:
            query = query.filter(status=status)
        if search:
            query = query.filter(Q(name__icontains=search) | Q(size__icontains=search))

        # Get pagination parameters
        page = request.args.get('page', 1, type=int)
        per_page = min(request.args.get('per_page', 20, type=int), 100)
        sort_by = request.args.get('sort_by', 'name')
        sort_order = request.args.get('sort_order', 'asc')
        
        # Apply sorting
        order_field = f"-{sort_by}" if sort_order == 'desc' else sort_by
        query = query.order_by(order_field)
        
        # Get total count before pagination (for low_stock, we'll filter after)
        total = query.count()
        
        # Apply pagination
        products = list(query.skip((page - 1) * per_page).limit(per_page))
        
        # OPTIMIZE: Batch fetch categories to avoid N+1 queries
        category_ids = set()
        for p in products:
            if p.category:
                # Get raw ObjectId from _data to avoid lazy loading
                cat_ref = p._data.get('category')
                if cat_ref:
                    cat_id = cat_ref.id if hasattr(cat_ref, 'id') else cat_ref
                    category_ids.add(cat_id)
        
        category_map = {}
        if category_ids:
            categories = ProductCategory.objects(id__in=list(category_ids))
            for cat in categories:
                category_map[str(cat.id)] = cat.name
        
        # Apply low_stock filter in Python (complex logic requires checking each product)
        if low_stock:
            products = [p for p in products if p.stock_quantity and p.min_stock_level and p.stock_quantity <= p.min_stock_level]
            # Update total for low_stock filter
            total = len(products)

        return jsonify({
            'data': [{
                'id': str(p.id),
                'name': p.name,
                'category_id': str(p.category.id) if p.category else None,
                'category_name': category_map.get(str(p.category.id), None) if p.category else None,
                'price': p.price,
                'cost': p.cost,
                'size': p.size,
                'stock_quantity': p.stock_quantity,
                'min_stock_level': p.min_stock_level,
                'stock_unit': p.stock_unit or 'units',
                'sku': p.sku,
                'description': p.description,
                'status': p.status,
                'low_stock': (p.stock_quantity or 0) <= (p.min_stock_level or 0) if p.min_stock_level else False,
                'created_at': p.created_at.isoformat() if p.created_at else None,
                'branch_id': str(p.branch.id) if p.branch else None
            } for p in products],
            'pagination': {
                'total': total,
                'page': page,
                'per_page': per_page,
                'pages': (total + per_page - 1) // per_page if per_page > 0 else 0
            }
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@product_bp.route('/<id>', methods=['GET'])
@require_auth
def get_product(id, current_user=None):
    """Get a single product by ID"""
    try:
        if not ObjectId.is_valid(id):
            return jsonify({'error': 'Invalid product ID format'}), 400
        
        product = Product.objects.get(id=id)
        branch = get_selected_branch(request, current_user)
        if not branch:
            return jsonify({'error': 'Branch is required'}), 400
        is_valid, error_msg = verify_branch_access(product, branch, 'Product')
        if not is_valid:
            return jsonify({'error': error_msg}), 403
        return jsonify({
            'id': str(product.id),
            'name': product.name,
            'category_id': str(product.category.id) if product.category else None,
            'category_name': product.category.name if product.category else None,
            'price': product.price,
            'cost': product.cost,
            'size': product.size,
            'stock_quantity': product.stock_quantity,
            'min_stock_level': product.min_stock_level,
            'stock_unit': product.stock_unit or 'units',
            'sku': product.sku,
            'description': product.description,
            'status': product.status,
            'created_at': product.created_at.isoformat() if product.created_at else None,
            'updated_at': product.updated_at.isoformat() if product.updated_at else None
        })
    except DoesNotExist:
        return jsonify({'error': 'Product not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@product_bp.route('/', methods=['POST'])
@require_role('staff', 'manager', 'owner')
def create_product(current_user=None):
    """Create a new product (Staff, Manager and Owner)"""
    try:
        data = request.get_json()

        # Get branch for the product
        branch = get_selected_branch(request, current_user)
        if not branch:
            return jsonify({'error': 'Branch is required to create a product'}), 400

        name = str(data.get('name') or '').strip()
        if not name:
            return jsonify({'error': 'Product name is required'}), 400
        size = _normalize_size(data.get('size'))
        if _find_duplicate_product(branch, name, size):
            return jsonify({
                'error': 'A product with this name and size already exists in this branch',
                'code': 'DUPLICATE_PRODUCT_VARIANT',
            }), 409

        # Get category reference
        category = None
        if data.get('category_id'):
            if not ObjectId.is_valid(data['category_id']):
                return jsonify({'error': 'Invalid category ID format'}), 400
            try:
                category = ProductCategory.objects.get(id=data['category_id'])
            except DoesNotExist:
                return jsonify({'error': 'Category not found'}), 400

        product = Product(
            name=name,
            category=category,
            price=data['price'],
            cost=data.get('cost', 0),
            size=size,
            inventory_key=_inventory_key(branch, name, size),
            stock_quantity=_parse_stock_number(data.get('stock_quantity'), 0),
            min_stock_level=_parse_stock_number(data.get('min_stock_level'), 0),
            stock_unit=_normalize_stock_unit(data.get('stock_unit')),
            sku=data.get('sku'),
            description=data.get('description'),
            branch=branch,
            status=data.get('status', 'active')
        )
        product.save()

        if (product.stock_quantity or 0) > 0:
            try:
                ProductConsumptionLog(
                    product=product,
                    branch=branch,
                    quantity=product.stock_quantity,
                    unit=product.stock_unit or 'units',
                    consumption_date=datetime.utcnow().date(),
                    service_name='Opening stock',
                    period_label='Product creation',
                    reason='Opening stock recorded when product was created',
                    consumption_type='opening',
                    quantity_change=product.stock_quantity,
                    stock_before=0,
                    stock_after=product.stock_quantity,
                    movement_key=f'product-opening:{product.id}',
                    reference_type='product',
                    created_by_name=_current_user_name(current_user),
                ).save()
            except Exception:
                product.delete()
                raise

        return jsonify({
            'id': str(product.id),
            'message': 'Product created successfully',
            'data': {
                'id': str(product.id),
                'name': product.name,
                'price': product.price,
                'size': product.size,
            }
        }), 201
    except NotUniqueError:
        return jsonify({
            'error': 'A product with this name and size already exists in this branch',
            'code': 'DUPLICATE_PRODUCT_VARIANT',
        }), 409
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@product_bp.route('/<id>', methods=['PUT'])
@require_role('staff', 'manager', 'owner')
def update_product(id, current_user=None):
    """Update a product (Manager and Owner only)"""
    try:
        if not ObjectId.is_valid(id):
            return jsonify({'error': 'Invalid product ID format'}), 400
        
        product = Product.objects.get(id=id)
        
        # Verify branch access
        branch = get_selected_branch(request, current_user)
        if not branch:
            return jsonify({'error': 'Branch is required'}), 400
        
        is_valid, error_msg = verify_branch_access(product, branch, 'Product')
        if not is_valid:
            return jsonify({'error': error_msg}), 403
        
        data = request.get_json()

        updated_name = str(data.get('name', product.name) or '').strip()
        updated_size = _normalize_size(data.get('size', product.size))
        if not updated_name:
            return jsonify({'error': 'Product name is required'}), 400
        if _find_duplicate_product(branch, updated_name, updated_size, exclude_id=product.id):
            return jsonify({
                'error': 'A product with this name and size already exists in this branch',
                'code': 'DUPLICATE_PRODUCT_VARIANT',
            }), 409
        product.name = updated_name
        product.size = updated_size
        product.inventory_key = _inventory_key(branch, updated_name, updated_size)
        
        # Update category if provided
        if 'category_id' in data:
            if data['category_id']:
                if not ObjectId.is_valid(data['category_id']):
                    return jsonify({'error': 'Invalid category ID format'}), 400
                try:
                    product.category = ProductCategory.objects.get(id=data['category_id'])
                except DoesNotExist:
                    return jsonify({'error': 'Category not found'}), 400
            else:
                product.category = None
        
        old_price = float(product.price or 0)
        old_stock = float(product.stock_quantity or 0)
        new_price = float(data.get('price', product.price))
        product.price = new_price
        product.cost = data.get('cost', product.cost)
        product.stock_quantity = _parse_stock_number(data.get('stock_quantity'), product.stock_quantity or 0)
        product.min_stock_level = _parse_stock_number(data.get('min_stock_level'), product.min_stock_level or 0)
        product.stock_unit = _normalize_stock_unit(data.get('stock_unit', product.stock_unit))
        product.sku = data.get('sku', product.sku)
        product.description = data.get('description', product.description)
        product.status = data.get('status', product.status)
        product.updated_at = datetime.utcnow()
        product.save()

        new_stock = float(product.stock_quantity or 0)
        if old_stock != new_stock:
            try:
                ProductConsumptionLog(
                    product=product,
                    branch=branch,
                    quantity=abs(new_stock - old_stock),
                    unit=product.stock_unit or 'units',
                    consumption_date=datetime.utcnow().date(),
                    service_name='Stock adjustment',
                    period_label='Product edit',
                    reason=data.get('stock_adjustment_reason') or 'Stock adjusted from product management',
                    consumption_type='adjustment',
                    quantity_change=new_stock - old_stock,
                    stock_before=old_stock,
                    stock_after=new_stock,
                    movement_key=f'product-adjustment:{product.id}:{uuid.uuid4().hex}',
                    reference_type='product',
                    created_by_name=_current_user_name(current_user),
                ).save()
            except Exception:
                product.stock_quantity = old_stock
                product.save()
                raise

        if old_price != new_price:
            try:
                ProductPriceHistory(
                    product=product,
                    branch=product.branch,
                    old_price=old_price,
                    new_price=new_price,
                    effective_date=_parse_effective_date(data.get('price_effective_date')),
                    reason=data.get('price_change_reason') or data.get('reason') or '',
                    changed_by_name=_current_user_name(current_user)
                ).save()
            except Exception as history_err:
                print(f"[PRODUCT] Failed to save price history for {product.id}: {history_err}")

        return jsonify({
            'id': str(product.id),
            'message': 'Product updated successfully'
        })
    except DoesNotExist:
        return jsonify({'error': 'Product not found'}), 404
    except NotUniqueError:
        return jsonify({
            'error': 'A product with this name and size already exists in this branch',
            'code': 'DUPLICATE_PRODUCT_VARIANT',
        }), 409
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@product_bp.route('/<id>', methods=['DELETE'])
@require_role('manager', 'owner')
def delete_product(id, current_user=None):
    """Soft delete a product (Manager and Owner only)"""
    try:
        if not ObjectId.is_valid(id):
            return jsonify({'error': 'Invalid product ID format'}), 400
        
        product = Product.objects.get(id=id)
        
        # Verify branch access
        branch = get_selected_branch(request, current_user)
        if not branch:
            return jsonify({'error': 'Branch is required'}), 400
        
        is_valid, error_msg = verify_branch_access(product, branch, 'Product')
        if not is_valid:
            return jsonify({'error': error_msg}), 403
        
        product.status = 'deleted'
        product.updated_at = datetime.utcnow()
        product.save()

        return jsonify({'message': 'Product deleted successfully'})
    except DoesNotExist:
        return jsonify({'error': 'Product not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@product_bp.route('/<id>/price-history', methods=['GET'])
@require_auth
def get_product_price_history(id, current_user=None):
    """Get product price history for audit/review."""
    try:
        if not ObjectId.is_valid(id):
            return jsonify({'error': 'Invalid product ID format'}), 400

        product = Product.objects.get(id=id)
        branch = get_selected_branch(request, current_user)
        is_valid, error_msg = verify_branch_access(product, branch, 'Product') if branch else (True, None)
        if not is_valid:
            return jsonify({'error': error_msg}), 403

        history_query = ProductPriceHistory.objects(product=product)
        history_query = apply_branch_scope(history_query, branch, current_user)
        rows = list(history_query.order_by('-effective_date', '-changed_at').limit(50))

        return jsonify({
            'product': {
                'id': str(product.id),
                'name': product.name,
                'current_price': product.price,
            },
            'history': [{
                'id': str(row.id),
                'old_price': row.old_price,
                'new_price': row.new_price,
                'effective_date': row.effective_date.isoformat() if row.effective_date else None,
                'reason': row.reason,
                'changed_by_name': row.changed_by_name,
                'changed_at': row.changed_at.isoformat() if row.changed_at else None,
            } for row in rows]
        })
    except DoesNotExist:
        return jsonify({'error': 'Product not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@product_bp.route('/low-stock', methods=['GET'])
@require_auth
def get_low_stock_products(current_user=None):
    """Get products with stock below minimum level, filtered by branch"""
    try:
        query = Product.objects(status='active')

        # Filter by branch - strict filtering, only show products belonging to selected branch
        branch = get_selected_branch(request, current_user)
        query = apply_branch_scope(query, branch, current_user)

        # Force evaluation by converting to list
        products = list(query.order_by('stock_quantity'))

        # Filter for low stock in Python (MongoEngine doesn't support field comparison)
        low_stock_products = [
            p for p in products
            if p.stock_quantity is not None and p.min_stock_level is not None
            and p.stock_quantity <= p.min_stock_level
        ]

        return jsonify([{
            'id': str(p.id),
            'name': p.name,
            'size': p.size,
            'category_name': p.category.name if p.category else None,
            'stock_quantity': p.stock_quantity,
            'min_stock_level': p.min_stock_level,
            'deficit': p.min_stock_level - p.stock_quantity
        } for p in low_stock_products])
    except Exception as e:
        return jsonify({'error': str(e)}), 500
