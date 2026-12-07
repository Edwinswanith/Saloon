"""
Redis-based response caching utility for Flask endpoints
Falls back to in-memory cache if Redis is not available

Usage:
    from utils.redis_cache import cache_response

    # Use decorator
    @cache_response(ttl=300)
    @app.route('/api/data')
    def get_data():
        return jsonify({'data': 'value'})
"""

from functools import wraps
from flask import request, jsonify
import hashlib
import time
import json
import os
import threading

# Try to import redis, but don't fail if not available
try:
    import redis
    REDIS_AVAILABLE = True
except ImportError:
    REDIS_AVAILABLE = False
    redis = None

# Fallback in-memory cache store
fallback_cache_store = {}
CACHE_TTL = 300  # Default: 5 minutes
CACHE_SCHEMA_VERSION = 'v2'
FALLBACK_CACHE_MAX_ENTRIES = 512
_fallback_cache_lock = threading.RLock()

# Redis client (initialized by init_redis)
redis_client = None
_redis_initialization_attempted = False


def init_redis(force=False):
    """
    Initialize Redis on the first cached request in this process.

    A failed or unavailable connection is attempted only once unless force=True.
    """
    global redis_client, _redis_initialization_attempted

    if _redis_initialization_attempted and not force:
        return redis_client is not None
    _redis_initialization_attempted = True
    
    if not REDIS_AVAILABLE:
        print("[CACHE] Redis not available (package not installed), using in-memory cache")
        return False
    
    redis_url = os.environ.get('REDIS_URL')
    if not redis_url:
        print("[CACHE] REDIS_URL not set, using in-memory cache")
        return False
    
    try:
        redis_client = redis.Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
            retry_on_timeout=True
        )
        # Test connection
        redis_client.ping()
        print("[CACHE] Redis connected successfully")
        return True
    except Exception:
        print("[CACHE] Redis connection unavailable, using in-memory cache")
        redis_client = None
        return False


def _runtime_namespace():
    """Return an isolated cache namespace, or None to fail closed."""
    runtime = os.environ.get('APP_RUNTIME', '').strip().lower()
    if runtime not in {'demo', 'production'}:
        return None
    database_name = (
        os.environ.get('MONGODB_DB_DEMO', '')
        if runtime == 'demo'
        else os.environ.get('MONGODB_DB', '')
    ).strip()
    if not database_name:
        return None
    database_hash = hashlib.sha256(database_name.encode('utf-8')).hexdigest()[:12]
    vercel_environment = os.environ.get('VERCEL_ENV', 'local').strip().lower() or 'local'
    return f'{runtime}:{vercel_environment}:{database_hash}'


def _current_user_cache_identity(kwargs):
    current_user = kwargs.get('current_user')
    if isinstance(current_user, dict):
        return {
            'id': str(current_user.get('user_id') or current_user.get('id') or ''),
            'role': str(current_user.get('role') or ''),
            'type': str(current_user.get('user_type') or ''),
        }
    if current_user is not None:
        return {
            'id': str(getattr(current_user, 'id', '') or ''),
            'role': str(getattr(current_user, 'role', '') or ''),
            'type': str(getattr(current_user, 'user_type', '') or ''),
        }
    return {'id': '', 'role': '', 'type': ''}


def build_cache_key(kwargs=None):
    """Build a canonical, tenant-safe cache key for the current request."""
    namespace = _runtime_namespace()
    if namespace is None or request.method.upper() != 'GET':
        return None

    normalized_path = request.path.rstrip('/') or '/'
    query_params = [
        (key, tuple(request.args.getlist(key)))
        for key in sorted(request.args.keys())
        if key != '_t'
    ]
    identity = {
        'namespace': namespace,
        'method': request.method.upper(),
        'path': normalized_path,
        'query': query_params,
        'branch': request.headers.get('x-branch-id', '').strip(),
        'user': _current_user_cache_identity(kwargs or {}),
    }
    digest = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(',', ':')).encode('utf-8')
    ).hexdigest()
    return f'cache:{CACHE_SCHEMA_VERSION}:{namespace}:{normalized_path}:{digest}'


def _cache_envelope(data, status_code=200):
    return {'payload': data, 'status': int(status_code)}


def _response_from_envelope(envelope):
    if not isinstance(envelope, dict) or 'payload' not in envelope:
        return None
    return jsonify(envelope['payload']), int(envelope.get('status') or 200)


def _store_fallback(cache_key, envelope, ttl):
    expires_at = time.time() + ttl
    with _fallback_cache_lock:
        now = time.time()
        expired = [
            key for key, (_value, expiry) in fallback_cache_store.items()
            if expiry <= now
        ]
        for key in expired:
            fallback_cache_store.pop(key, None)
        if len(fallback_cache_store) >= FALLBACK_CACHE_MAX_ENTRIES:
            oldest_key = min(
                fallback_cache_store,
                key=lambda key: fallback_cache_store[key][1],
            )
            fallback_cache_store.pop(oldest_key, None)
        fallback_cache_store[cache_key] = (envelope, expires_at)


def _load_fallback(cache_key):
    with _fallback_cache_lock:
        cached = fallback_cache_store.get(cache_key)
        if not cached:
            return None
        envelope, expires_at = cached
        if expires_at <= time.time():
            fallback_cache_store.pop(cache_key, None)
            return None
        return envelope


def cache_response(ttl=CACHE_TTL):
    """
    Decorator to cache Flask endpoint responses
    
    Uses Redis if available, otherwise falls back to in-memory cache.
    
    Args:
        ttl: Time to live in seconds (default: 300 = 5 minutes)
    
    Usage:
        @cache_response(ttl=300)
        @app.route('/api/data')
        def get_data():
            return jsonify({'data': 'value'})
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            cache_key = build_cache_key(kwargs)
            if cache_key is None:
                return f(*args, **kwargs)

            # Connect only when a safely namespaced cached endpoint is requested.
            init_redis()
            
            # Try Redis first
            if redis_client:
                try:
                    cached_data = redis_client.get(cache_key)
                    if cached_data:
                        cached_response = _response_from_envelope(json.loads(cached_data))
                        if cached_response is not None:
                            return cached_response
                except Exception:
                    print("[CACHE] Redis read unavailable, using in-memory cache")
            
            # Fallback to in-memory cache
            cached_response = _response_from_envelope(_load_fallback(cache_key))
            if cached_response is not None:
                return cached_response
            
            # Execute function
            try:
                result = f(*args, **kwargs)
                
                # Cache successful JSON responses only.
                if isinstance(result, tuple) and len(result) == 2:
                    response_obj, status_code = result
                    if status_code < 200 or status_code >= 300:
                        return result
                    if hasattr(response_obj, 'get_json'):
                        try:
                            data = response_obj.get_json()
                            envelope = _cache_envelope(data, status_code)
                            if redis_client:
                                try:
                                    redis_client.setex(cache_key, ttl, json.dumps(envelope))
                                except Exception:
                                    pass
                            _store_fallback(cache_key, envelope, ttl)
                        except Exception:
                            pass
                    return result
                
                # Cache result if it's a JSON response (success case)
                if hasattr(result, 'get_json'):
                    try:
                        status_code = int(getattr(result, 'status_code', 200) or 200)
                        cache_control = str(result.headers.get('Cache-Control', '')).lower()
                        if status_code < 200 or status_code >= 300 or 'no-store' in cache_control:
                            return result
                        data = result.get_json()
                        envelope = _cache_envelope(data, status_code)
                        if redis_client:
                            try:
                                redis_client.setex(cache_key, ttl, json.dumps(envelope))
                            except Exception:
                                pass
                        _store_fallback(cache_key, envelope, ttl)
                    except Exception:
                        pass
                
                return result
            except Exception:
                raise
        return decorated_function
    return decorator


def clear_cache(pattern=None):
    """
    Clear cache entries
    
    Args:
        pattern: Optional pattern to match cache keys
                 If None, clears all cache
    """
    namespace = _runtime_namespace()
    if namespace is None:
        return 0

    init_redis()
    normalized_pattern = (pattern or '').rstrip('/')
    key_pattern = f'cache:{CACHE_SCHEMA_VERSION}:{namespace}:'
    if normalized_pattern:
        key_pattern += f'{normalized_pattern}*'
    else:
        key_pattern += '*'

    removed = 0
    if redis_client:
        try:
            batch = []
            for key in redis_client.scan_iter(match=key_pattern, count=100):
                batch.append(key)
                if len(batch) >= 100:
                    removed += int(redis_client.delete(*batch) or 0)
                    batch = []
            if batch:
                removed += int(redis_client.delete(*batch) or 0)
        except Exception:
            print("[CACHE] Redis invalidation unavailable")
    
    # Clear fallback cache
    with _fallback_cache_lock:
        keys_to_delete = [
            key for key in fallback_cache_store
            if key.startswith(key_pattern.rstrip('*'))
        ]
        for key in keys_to_delete:
            fallback_cache_store.pop(key, None)
        removed += len(keys_to_delete)
    return removed


DASHBOARD_MUTATION_PREFIXES = (
    '/api/bills',
    '/api/appointments',
    '/api/assets',
    '/api/attendance',
    '/api/branches',
    '/api/cash',
    '/api/customers',
    '/api/discount-approvals',
    '/api/expenses',
    '/api/feedback',
    '/api/inventory',
    '/api/leads',
    '/api/offers',
    '/api/packages',
    '/api/products',
    '/api/services',
    '/api/staffs',
    '/api/tax',
    '/feedback',
)


def cache_namespaces_for_mutation(path):
    """Return only cache namespaces affected by a successful write."""
    normalized_path = (path or '').rstrip('/') or '/'
    namespaces = set()
    if any(normalized_path.startswith(prefix) for prefix in DASHBOARD_MUTATION_PREFIXES):
        namespaces.add('/api/dashboard')
    if normalized_path.startswith(('/api/products', '/api/inventory', '/api/bills')):
        namespaces.add('/api/products')
    if normalized_path.startswith('/api/services'):
        namespaces.add('/api/services')
    if normalized_path.startswith('/api/settings/business'):
        namespaces.add('/api/settings/business')
    return sorted(namespaces)


def invalidate_cache_after_mutation(response):
    """Flask after-request hook for successful state-changing requests."""
    if request.method.upper() not in {'POST', 'PUT', 'PATCH', 'DELETE'}:
        return response
    if int(getattr(response, 'status_code', 500) or 500) >= 400:
        return response
    try:
        for namespace in cache_namespaces_for_mutation(request.path):
            clear_cache(pattern=namespace)
    except Exception:
        print("[CACHE] Post-write invalidation unavailable")
    return response


def get_cache_stats():
    """
    Get cache statistics
    
    Returns:
        dict with cache statistics
    """
    stats = {
        'type': 'redis' if redis_client else 'in-memory',
        'size': 0,
        'entries': []
    }
    
    if redis_client:
        try:
            keys = list(redis_client.scan_iter(match=f'cache:{CACHE_SCHEMA_VERSION}:*', count=100))
            stats['size'] = len(keys)
            stats['entries'] = [
                hashlib.sha256(str(key).encode('utf-8')).hexdigest()[:12]
                for key in keys[:10]
            ]
        except Exception:
            pass
    else:
        with _fallback_cache_lock:
            keys = list(fallback_cache_store.keys())
        stats['size'] = len(keys)
        stats['entries'] = [
            hashlib.sha256(key.encode('utf-8')).hexdigest()[:12]
            for key in keys[:10]
        ]
    
    return stats

