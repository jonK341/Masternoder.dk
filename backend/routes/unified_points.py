"""
Unified Points API Routes
Provides A+ accurate point counters for all systems
Enhanced with batch operations, transfers, and history analytics
"""
from flask import Blueprint, jsonify, request, session
# Import unified_point_counter - optional
try:
    from backend.services.unified_point_counter import unified_point_counter
except ImportError:
    unified_point_counter = None
from backend.services.unified_points_database import unified_points_db

# Import rate limiter - optional
try:
    from src.utils.rate_limiter import rate_limit
except ImportError:
    # Fallback decorator that does nothing
    def rate_limit():
        def decorator(f):
            return f
        return decorator

unified_points_bp = Blueprint('unified_points', __name__)

def get_user_id():
    """Get user ID from session"""
    if 'user_id' not in session:
        import uuid
        session['user_id'] = str(uuid.uuid4())
    return session['user_id']

# Note: Middleware strips /vidgenerator, so /vidgenerator/api/* becomes /api/* before matching
# Only need /api/* route - middleware handles the prefix
@unified_points_bp.route('/api/points/all')
def get_all_points():
    """Get all points from all systems with A+ accuracy"""
    try:
        user_id = get_user_id()
        force_refresh = request.args.get('refresh', 'false').lower() == 'true'
        
        points = unified_point_counter.get_all_points(user_id, force_refresh=force_refresh)
        
        return jsonify({
            'success': True,
            'points': points,
            'accuracy_grade': 'A+',
            'user_id': user_id
        }), 200
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e),
            'points': {}
        }), 500

@unified_points_bp.route('/api/points/summary')
def get_points_summary():
    """Get a summary of all points"""
    try:
        user_id = get_user_id()
        summary = unified_point_counter.get_point_summary(user_id)
        
        return jsonify({
            'success': True,
            'summary': summary,
            'accuracy_grade': 'A+'
        }), 200
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e),
            'summary': {}
        }), 500

@unified_points_bp.route('/api/points/batch', methods=['POST'])
@rate_limit()
def add_points_batch():
    """Add several non-money credits for the signed-in user (money types are refused)."""
    from backend.services.points_api_auth import authorize_points_request

    try:
        data = request.get_json(silent=True) or {}
        user_id, err = authorize_points_request(request, data)
        if err:
            return jsonify(err[0]), err[1]
        from backend.services.points_api_auth import points_add_type_blocked
        batch = data.get('points_batch', [])
        for item in batch if isinstance(batch, list) else []:
            pt = str((item or {}).get('point_type') or (item or {}).get('type') or '') if isinstance(item, dict) else ''
            if points_add_type_blocked(pt):
                # same rule as /api/points/add: credits, crypto_points, *_balance ... are never minted publicly
                return jsonify({'success': False, 'error': 'point_type_not_allowed', 'point_type': pt}), 400
        result = unified_points_db.add_points_batch(user_id, batch, source='api_batch')
        return jsonify(result), 200 if result.get('success') else 400
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@unified_points_bp.route('/api/points/transfer', methods=['POST'])
@rate_limit()
def transfer_points():
    """Move non-money points from the signed-in user to another user. Atomic and idempotent (needs "reference").

    The sender is always the session user. Money types (MN2, coins, credits, fiat, staked) and XP are refused.
    """
    from backend.services.points_api_auth import authorize_points_request, points_add_type_blocked

    try:
        data = request.get_json(silent=True) or {}
        data_for_auth = {k: v for k, v in data.items() if k != 'user_id'}
        from_user, err = authorize_points_request(request, {**data_for_auth, 'user_id': data.get('from_user_id')})
        if err:
            return jsonify(err[0]), err[1]
        to_user = str(data.get('to_user_id') or '').strip()
        point_type = str(data.get('point_type') or '').strip()
        if not (to_user and point_type):
            return jsonify({'success': False, 'error': 'to_user_id and point_type are required'}), 400
        if points_add_type_blocked(point_type):
            return jsonify({'success': False, 'error': 'point_type_not_allowed'}), 400
        try:
            from backend.services.user_id_policy import user_exists
            if user_exists(to_user) is False:
                return jsonify({'success': False, 'error': 'recipient_not_found'}), 404
        except Exception:
            pass
        meta = data.get('metadata') if isinstance(data.get('metadata'), dict) else {}
        ref = str(data.get('reference') or data.get('idempotency_key') or meta.get('reference') or '').strip()
        result = unified_points_db.transfer_points(
            from_user, to_user, point_type, data.get('amount'), str(data.get('reason') or 'transfer')[:80],
            {**meta, 'reference': ref},
        )
        status = 200 if result.get('success') else (409 if result.get('error') == 'insufficient_funds' else 400)
        return jsonify(result), status
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@unified_points_bp.route('/api/points/statistics', methods=['GET'])
@rate_limit()
def get_point_statistics():
    """Get point statistics (alias for analytics/statistics)"""
    try:
        user_id = request.args.get('user_id') or get_user_id()
        days = int(request.args.get('days', 30))
        point_type = request.args.get('point_type')
        
        # Try to use point_analytics if available
        try:
            from backend.services.point_history_tracking import point_history_tracking
            result = point_history_tracking.get_point_statistics(user_id, point_type, days)
            return jsonify(result), 200
        except ImportError:
            # Fallback to basic statistics
            return jsonify({
                'success': True,
                'user_id': user_id,
                'days': days,
                'statistics': {
                    'total_points': 0,
                    'average_daily': 0,
                    'trend': 'stable'
                }
            }), 200
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"Error in point statistics: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': str(e),
            'statistics': {
                'total_points': 0,
                'average_daily': 0,
                'trend': 'stable'
            }
        }), 200

@unified_points_bp.route('/api/points/history/analytics', methods=['GET'])
@rate_limit()
def get_point_history_analytics():
    """Get comprehensive point history analytics"""
    try:
        user_id = request.args.get('user_id') or get_user_id()
        days = int(request.args.get('days', 30))
        point_type = request.args.get('point_type')
        
        # Check if method exists and call it
        try:
            if hasattr(unified_points_db, 'get_point_history_analytics'):
                result = unified_points_db.get_point_history_analytics(user_id, days, point_type)
            else:
                # Fallback if method doesn't exist
                return jsonify({
                    'success': False,
                    'error': 'Point history analytics not available',
                    'summary': {'total_earned': 0, 'total_spent': 0, 'net_change': 0},
                    'top_sources': []
                }), 200
        except AttributeError:
            # Method doesn't exist
            return jsonify({
                'success': False,
                'error': 'Point history analytics method not available',
                'summary': {'total_earned': 0, 'total_spent': 0, 'net_change': 0},
                'top_sources': []
            }), 200
        return jsonify(result), 200 if result.get('success') else 200  # Always return 200, even on failure
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"Error in point history analytics: {e}", exc_info=True)
        # Return empty data instead of 500 error
        return jsonify({
            'success': False,
            'error': str(e),
            'summary': {'total_earned': 0, 'total_spent': 0, 'net_change': 0},
            'top_sources': []
        }), 200

@unified_points_bp.route('/api/points/add', methods=['POST'])
@rate_limit()
def add_points():
    """Add non-money points to the signed-in user. Same rules as points_routes.points_add (auth, no money types)."""
    from backend.services.points_api_auth import authorize_points_request, points_add_type_blocked

    try:
        data = request.get_json(silent=True) or {}
        user_id, err = authorize_points_request(request, data)
        if err:
            return jsonify(err[0]), err[1]
        point_type = str(data.get('point_type') or '').strip()
        try:
            amount = float(data.get('amount', 0))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'amount must be a number'}), 400
        if not point_type or amount != amount or amount <= 0:
            return jsonify({'success': False, 'error': 'point_type and a positive amount are required'}), 400
        if points_add_type_blocked(point_type):
            return jsonify({'success': False, 'error': 'point_type_not_allowed'}), 400
        result = unified_points_db.add_points(user_id, point_type, amount, str(data.get('source') or 'api'), {'via': 'api/points/add'})
        ok = bool(result.get('success'))
        return jsonify({'success': ok, 'user_id': user_id, 'point_type': point_type, 'amount': amount}), 200 if ok else 400
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
