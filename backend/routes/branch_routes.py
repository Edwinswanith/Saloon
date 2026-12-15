"""
Branch management routes
"""
from flask import Blueprint, request, jsonify
from datetime import datetime
from models import Branch, Owner
from utils.auth import (
    get_current_user,
    hash_password,
    require_auth,
    require_role,
    verify_password,
)
from utils.branch_filter import (
    demo_forbidden_response,
    get_demo_branch,
    get_demo_branch_for_user,
    get_selected_branch,
    is_demo_branch,
)
from mongoengine.errors import ValidationError, DoesNotExist
from bson import ObjectId

branch_bp = Blueprint('branch', __name__)


def _persist_branch_staff_password_change(branch, password_hash, current_user):
    """Atomically update the branch password hash and append a safe audit row."""
    changed_at = datetime.utcnow()
    database = Branch._get_db()
    branch_collection = Branch._get_collection()
    audit_collection = database['branch_staff_password_audits']
    changed_by_user_id = str(current_user.get('user_id') or '')
    changed_by_name = str(current_user.get('name') or '')[:200]
    changed_by_role = str(current_user.get('role') or '')[:20]

    with database.client.start_session() as session:
        with session.start_transaction():
            result = branch_collection.update_one(
                {'_id': branch.id},
                {'$set': {
                    'staff_login_password_hash': password_hash,
                    'updated_at': changed_at,
                }},
                session=session,
            )
            if result.matched_count != 1:
                raise DoesNotExist('Branch not found during password update')

            audit_collection.insert_one({
                '_id': ObjectId(),
                'branch': branch.id,
                'branch_name': branch.name,
                'changed_by_user_id': changed_by_user_id,
                'changed_by_name': changed_by_name,
                'changed_by_role': changed_by_role,
                'event': 'branch_staff_login_password_changed',
                'created_at': changed_at,
            }, session=session)

    return changed_at


@branch_bp.before_request
def handle_preflight():
    """Handle CORS preflight requests"""
    if request.method == "OPTIONS":
        response = jsonify({})
        response.headers.add("Access-Control-Allow-Origin", "*")
        response.headers.add('Access-Control-Allow-Headers', "*")
        response.headers.add('Access-Control-Allow-Methods', "*")
        return response


@branch_bp.route('/branches', methods=['GET'])
def list_branches():
    """Get all branches"""
    try:
        current_user = get_current_user()
        demo_branch = get_demo_branch_for_user(current_user)
        if demo_branch:
            branches = Branch.objects(id=demo_branch.id, is_active=True)
        elif request.args.get('demo') in ('1', 'true', 'yes'):
            demo_branch = get_demo_branch()
            branches = Branch.objects(id=demo_branch.id, is_active=True) if demo_branch else []
        else:
            branches = Branch.objects(is_active=True).order_by('name')
            demo_branch = get_demo_branch()
            if demo_branch:
                branches = branches.filter(id__ne=demo_branch.id)
        
        result = []
        for branch in branches:
            result.append({
                'id': str(branch.id),
                'name': branch.name,
                'address': branch.address,
                'city': branch.city,
                'phone': branch.phone,
                'email': branch.email,
                'is_active': branch.is_active,
                'created_at': branch.created_at.isoformat() if branch.created_at else None
            })
        
        response = jsonify(result)
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response
    except Exception as e:
        response = jsonify({'error': str(e)})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 500


@branch_bp.route('/branches/<branch_id>', methods=['GET'])
@require_auth
def get_branch(branch_id, current_user=None):
    """Get single branch by ID"""
    try:
        if not ObjectId.is_valid(branch_id):
            response = jsonify({'error': 'Invalid branch ID'})
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 400
        
        branch = Branch.objects(id=branch_id).first()
        if not branch:
            response = jsonify({'error': 'Branch not found'})
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 404

        demo_branch = get_demo_branch_for_user(current_user)
        if demo_branch and str(demo_branch.id) != str(branch.id):
            response = jsonify({'error': 'Demo account cannot access this branch'})
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 403
        
        result = {
            'id': str(branch.id),
            'name': branch.name,
            'address': branch.address,
            'city': branch.city,
            'phone': branch.phone,
            'email': branch.email,
            'is_active': branch.is_active,
            'created_at': branch.created_at.isoformat() if branch.created_at else None,
            'updated_at': branch.updated_at.isoformat() if branch.updated_at else None
        }
        
        response = jsonify(result)
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response
    except Exception as e:
        response = jsonify({'error': str(e)})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 500


@branch_bp.route('/branches', methods=['POST'])
@require_role('owner')
def create_branch(current_user=None):
    """Create new branch (Owner only)"""
    try:
        if get_demo_branch_for_user(current_user):
            response = jsonify(demo_forbidden_response('create branches'))
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 403

        data = request.get_json()
        if not data:
            response = jsonify({'error': 'No data provided'})
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 400
        
        # Validate required fields
        if not data.get('name'):
            response = jsonify({'error': 'Branch name is required'})
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 400
        
        branch = Branch(
            name=data.get('name'),
            address=data.get('address'),
            city=data.get('city', 'Chennai'),
            phone=data.get('phone'),
            email=data.get('email'),
            is_active=data.get('is_active', True)
        )
        branch.save()
        
        result = {
            'id': str(branch.id),
            'name': branch.name,
            'address': branch.address,
            'city': branch.city,
            'phone': branch.phone,
            'email': branch.email,
            'is_active': branch.is_active,
            'created_at': branch.created_at.isoformat() if branch.created_at else None
        }
        
        response = jsonify(result)
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 201
    except ValidationError as e:
        response = jsonify({'error': f'Validation error: {str(e)}'})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 400
    except Exception as e:
        response = jsonify({'error': str(e)})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 500


@branch_bp.route('/branches/<branch_id>', methods=['PUT'])
@require_role('owner')
def update_branch(branch_id, current_user=None):
    """Update branch (Owner only)"""
    try:
        if get_demo_branch_for_user(current_user):
            response = jsonify(demo_forbidden_response('update branch settings'))
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 403

        if not ObjectId.is_valid(branch_id):
            response = jsonify({'error': 'Invalid branch ID'})
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 400
        
        branch = Branch.objects(id=branch_id).first()
        if not branch:
            response = jsonify({'error': 'Branch not found'})
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 404
        
        data = request.get_json()
        if not data:
            response = jsonify({'error': 'No data provided'})
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response, 400
        
        # Update fields
        if 'name' in data:
            branch.name = data['name']
        if 'address' in data:
            branch.address = data['address']
        if 'city' in data:
            branch.city = data['city']
        if 'phone' in data:
            branch.phone = data['phone']
        if 'email' in data:
            branch.email = data['email']
        if 'is_active' in data:
            branch.is_active = data['is_active']
        
        branch.updated_at = datetime.utcnow()
        branch.save()
        
        result = {
            'id': str(branch.id),
            'name': branch.name,
            'address': branch.address,
            'city': branch.city,
            'phone': branch.phone,
            'email': branch.email,
            'is_active': branch.is_active,
            'updated_at': branch.updated_at.isoformat() if branch.updated_at else None
        }
        
        response = jsonify(result)
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response
    except ValidationError as e:
        response = jsonify({'error': f'Validation error: {str(e)}'})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 400
    except Exception as e:
        response = jsonify({'error': str(e)})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 500


@branch_bp.route('/branches/staff-login-password-status', methods=['GET'])
@require_role('owner')
def get_staff_login_password_status(current_user=None):
    """Return safe configuration status without exposing password hashes."""
    try:
        if get_demo_branch_for_user(current_user):
            return jsonify(demo_forbidden_response(
                'view branch Staff login password settings'
            )), 403

        branches = Branch.objects(is_active=True).only(
            'id', 'name', 'staff_login_password_hash'
        ).order_by('name')
        result = [{
            'id': str(branch.id),
            'name': branch.name,
            'password_configured': bool(branch.staff_login_password_hash),
        } for branch in branches if not is_demo_branch(branch)]

        return jsonify({'branches': result})
    except Exception:
        return jsonify({'error': 'Failed to load branch password settings'}), 500


@branch_bp.route('/branches/<branch_id>/staff-login-password', methods=['PUT'])
@require_role('owner')
def update_staff_login_password(branch_id, current_user=None):
    """Change one branch's shared Staff login password (Owner only)."""
    try:
        if get_demo_branch_for_user(current_user):
            return jsonify(demo_forbidden_response(
                'change branch Staff login passwords'
            )), 403

        if not ObjectId.is_valid(branch_id):
            return jsonify({'error': 'Invalid branch ID'}), 400

        branch = Branch.objects(id=branch_id, is_active=True).first()
        if not branch:
            return jsonify({'error': 'Branch not found'}), 404
        if is_demo_branch(branch):
            return jsonify(demo_forbidden_response(
                'change the demo branch Staff login password'
            )), 403

        data = request.get_json(silent=True) or {}
        owner_password = data.get('owner_password')
        password = data.get('password')
        confirm_password = data.get('confirm_password')
        if not all(isinstance(value, str) for value in (
            owner_password, password, confirm_password
        )):
            return jsonify({'error': 'All password fields are required'}), 400
        if not owner_password:
            return jsonify({'error': 'Current Owner password is required'}), 400
        if password != confirm_password:
            return jsonify({'error': 'New passwords do not match'}), 400
        if password != password.strip():
            return jsonify({
                'error': 'New password cannot begin or end with spaces'
            }), 400
        if len(password) < 8:
            return jsonify({
                'error': 'New password must be at least 8 characters long'
            }), 400
        if len(password) > 64 or len(password.encode('utf-8')) > 72:
            return jsonify({'error': 'New password is too long'}), 400

        owner_id = current_user.get('user_id')
        owner = Owner.objects(id=owner_id).only('password_hash').first()
        if not owner or not verify_password(owner_password, owner.password_hash):
            return jsonify({'error': 'Current Owner password is incorrect'}), 401

        password_hash = hash_password(password)
        changed_at = _persist_branch_staff_password_change(
            branch,
            password_hash,
            current_user,
        )

        return jsonify({
            'message': 'Branch Staff login password updated successfully',
            'branch': {
                'id': str(branch.id),
                'name': branch.name,
                'password_configured': True,
            },
            'changed_at': changed_at.isoformat(),
        })
    except Exception:
        return jsonify({'error': 'Failed to update branch Staff login password'}), 500


@branch_bp.route('/branches/current', methods=['GET'])
@require_auth
def get_current_branch(current_user=None):
    """Get current user's branch"""
    try:
        branch = get_selected_branch(request, current_user)
        if not branch:
            response = jsonify({'branch': None})
            response.headers.add('Access-Control-Allow-Origin', '*')
            return response
        
        result = {
            'id': str(branch.id),
            'name': branch.name,
            'address': branch.address,
            'city': branch.city,
            'phone': branch.phone,
            'email': branch.email,
            'is_active': branch.is_active
        }
        
        response = jsonify(result)
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response
    except Exception as e:
        response = jsonify({'error': str(e)})
        response.headers.add('Access-Control-Allow-Origin', '*')
        return response, 500


@branch_bp.route('/branches', methods=['OPTIONS'])
def handle_preflight():
    """Handle CORS preflight requests"""
    response = jsonify({})
    response.headers.add('Access-Control-Allow-Origin', '*')
    response.headers.add('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS')
    response.headers.add('Access-Control-Allow-Headers', 'Content-Type, Authorization, X-Branch-Id')
    return response

