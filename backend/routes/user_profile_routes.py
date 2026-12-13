"""
User Profile Routes
API endpoints for user profiles, onboarding, and agent skills
"""
import logging
import time

from flask import Blueprint, jsonify, request, session

from backend.services.user_id_policy import missing_user_response, rejection_for, user_exists
from backend.services.user_identity_store import (
    is_bot_user_agent,
    normalize_user_id,
    validate_new_user_id,
)

logger = logging.getLogger(__name__)


# Lazy proxy: defer importing the user_onboarding singleton until first use so a
# startup-time circular import (user_onboarding <-> user_profile) can't block this
# blueprint from registering. All `user_onboarding.<method>()` call sites work unchanged.
class _LazyUserOnboarding:
    def __getattr__(self, name):
        from backend.services.user_onboarding import user_onboarding as _uo
        return getattr(_uo, name)


user_onboarding = _LazyUserOnboarding()
from backend.services.account_resolution_service import set_session_user
from backend.services.mn2_onchain_wallet import (
    provision_signup_deposit_address,
    repair_missing_deposit_address,
)
from backend.services.user_agent_skills import user_agent_skills
from backend.services.user_info_scraper import user_info_scraper
from backend.services.user_profile import user_profile
from backend.services.user_location_service import user_location_service

user_profile_bp = Blueprint('user_profile', __name__)

_LEADERBOARD_CACHE = {"ts": 0.0, "rows": []}
_LEADERBOARD_TTL_SEC = 60.0


def _leaderboard_snippet_cached():
    now = time.time()
    if now - float(_LEADERBOARD_CACHE.get("ts") or 0) < _LEADERBOARD_TTL_SEC:
        return list(_LEADERBOARD_CACHE.get("rows") or [])
    from backend.services.unified_points_database import unified_points_db

    all_u = unified_points_db.get_all_users_points()
    ranked = sorted(
        ((uid, int(d.get("xp_total", 0) or 0)) for uid, d in all_u.items()),
        key=lambda x: -x[1],
    )[:10]
    rows = [{"user_id": u, "xp_total": x} for u, x in ranked]
    _LEADERBOARD_CACHE["ts"] = now
    _LEADERBOARD_CACHE["rows"] = rows
    return list(rows)


def _rejected_user_response(user_id):
    rejected = rejection_for(user_id)
    if not rejected:
        return None
    body, status = rejected
    return jsonify(body), status


def _gate_existing_user(user_id):
    """401 for placeholders. 404 only when the database confirms the id is absent."""
    rejected = _rejected_user_response(user_id)
    if rejected:
        return rejected
    found = user_exists(user_id)
    if found is False:
        body, status = missing_user_response(user_id)
        return jsonify(body), status
    return None


def _canonical_id_for_new_user():
    """Id the identity service already holds for this visitor, or None (then onboarding mints one).

    Skipped while signed_out: logout must stick until bind/login/create with an
    explicit user_id. Fingerprint lookup here used to silently rebind (or mint)
    a second weird profile on blank /api/user/create after logout.
    """
    try:
        from backend.services.account_resolution_service import is_signed_out
        if is_signed_out():
            return None
        if is_bot_user_agent(request.headers.get('User-Agent', '')):
            return None
        from backend.services.user_identification import user_identification
        res = user_identification.identify_or_create_user(request)
        if res.get('success') and res.get('user_id') and not res.get('new_user'):
            return str(res['user_id'])
    except Exception:
        pass
    return None


def _resolve_user_id_for_request():
    """Resolve user_id from session, body, or query (for location and similar endpoints)."""
    try:
        from backend.services.account_resolution_service import resolve_user_id
        return resolve_user_id(from_body=True, from_query=True)
    except Exception:
        data = request.get_json(silent=True) or {}
        return data.get('user_id') or request.args.get('user_id', 'default_user')

# ========== USER CREATION & ONBOARDING ==========

@user_profile_bp.route('/api/user/create', methods=['POST'])
def create_user():
    """Create new user with onboarding"""
    try:
        data = request.get_json() or {}
        
        # Extract request information
        request_data = {
            'user_agent': request.headers.get('User-Agent', ''),
            'ip_address': request.remote_addr,
            'language': request.headers.get('Accept-Language', ''),
            'device_fingerprint': data.get('device_fingerprint'),
            'mac_address': data.get('mac_address'),
            'screen_width': data.get('screen_width'),
            'screen_height': data.get('screen_height'),
            'timezone': data.get('timezone'),
            'referral_source': data.get('referral_source', 'direct'),
            'referral_url': data.get('referral_url', ''),
            'landing_page': data.get('landing_page', ''),
            'initial_actions': data.get('initial_actions', []),
            'pages_visited': data.get('pages_visited', []),
            'preferences': data.get('preferences', {})
        }
        
        # Optional user_id override
        user_id = data.get('user_id')
        if user_id is not None and not isinstance(user_id, str):
            return jsonify({'success': False, 'error': 'user_id must be a string',
                            'code': 'invalid_user_id'}), 400
        user_id = normalize_user_id(user_id) or None
        if user_id:
            ok, user_id, why = validate_new_user_id(user_id)
            if not ok:
                return jsonify({'success': False, 'error': why, 'code': 'invalid_user_id'}), 400
        else:
            known_id = _canonical_id_for_new_user()
            if known_id:
                # This visitor already has an identity. Return it instead of minting a second one.
                from backend.services.login_security_service import login_requires_password
                if not login_requires_password(known_id):
                    set_session_user(known_id)
                return jsonify({'success': True, 'user_id': known_id, 'created': False,
                                'existing': True}), 200

        # Creating an id this session already owns is a no-op, not an error (double click, retry).
        session_uid = normalize_user_id(session.get('user_id'))
        if user_id and session_uid and session_uid == user_id and user_exists(user_id):
            return jsonify({'success': True, 'user_id': user_id, 'created': False,
                            'existing': True}), 200

        # After logout the session is empty — still refuse reminting an existing id.
        if user_id and user_exists(user_id) is True:
            return jsonify({
                'success': False,
                'error': 'That user ID is taken. Use “Use this ID” or Login instead of Create.',
                'code': 'user_exists',
                'user_id': user_id,
                'existing': True,
                'hint': 'bind_or_login',
            }), 409

        result = user_onboarding.create_new_user(request_data, user_id)
        if not result.get('success') and result.get('existing'):
            result['code'] = 'user_exists'
            return jsonify(result), 409

        if result.get('success'):
            uid = result.get('user_id') or user_id
            if uid:
                set_session_user(uid)
                # Insert into user_accounts + user_profiles DB tables.
                # Prefer the onboarding profile username (Player_/prefs) — never fall
                # back to raw user_id when a profile username already exists (that
                # produced mis-matched / "weird" account labels after create).
                try:
                    from backend.services.user_db_service import ensure_user_account, ensure_user_profile
                    prefs = data.get('preferences') if isinstance(data.get('preferences'), dict) else {}
                    profile_uname = ((result.get('profile') or {}).get('username') or '').strip()
                    uname = (prefs.get('username') or profile_uname or '').strip()
                    db_result = ensure_user_account(
                        uid, username=uname or None,
                        ip_address=request.remote_addr,
                        device_fingerprint=data.get('device_fingerprint'),
                    )
                    ensure_user_profile(
                        uid,
                        username=uname or None,
                        preferences=prefs or None,
                    )
                    result['db_account'] = db_result
                except Exception:
                    pass
                try:
                    from backend.services.identity_referral_service import (
                        record_identity_link,
                        record_referral,
                    )
                    from backend.services.platform_events_service import emit_platform_event
                    fp = data.get('device_fingerprint')
                    if fp:
                        record_identity_link(uid, 'device_fingerprint', str(fp), metadata={
                            'ip_address': request.remote_addr,
                            'user_agent': request.headers.get('User-Agent', '')[:200],
                        })
                    record_referral(
                        uid,
                        referrer_user_id=data.get('referrer_user_id') or data.get('referred_by'),
                        referral_code=data.get('referral_code') or data.get('ref'),
                        referral_source=data.get('referral_source', 'direct'),
                        referral_url=data.get('referral_url', ''),
                        landing_page=data.get('landing_page', ''),
                        campaign=data.get('campaign') or data.get('utm_campaign'),
                    )
                    emit_platform_event(
                        'user.created',
                        user_id=uid,
                        source='user_profile_routes',
                        payload={'referral_source': data.get('referral_source', 'direct')},
                    )
                except Exception:
                    pass
                mn2_wallet = provision_signup_deposit_address(uid, attempts=3)
                result["mn2_wallet"] = mn2_wallet
                result["mn2_deposit_address"] = mn2_wallet.get("deposit_address")
                if not mn2_wallet.get("assigned"):
                    result["mn2_wallet_warning"] = (
                        mn2_wallet.get("error")
                        or "Deposit address was not assigned; open the MN2 wallet to retry."
                    )
                    logger.warning(
                        "user create without deposit address user=%s code=%s err=%s",
                        uid,
                        mn2_wallet.get("code"),
                        mn2_wallet.get("error"),
                    )
                # Default account name = wallet address until the user customizes it.
                try:
                    from backend.services.account_identity_service import apply_wallet_as_display_name
                    wallet_name = apply_wallet_as_display_name(uid)
                    result["wallet_display_name"] = wallet_name
                    if wallet_name.get("display_name"):
                        result["display_name"] = wallet_name.get("display_name")
                    # Refresh profile so response username matches DB (not stale Player_*).
                    refreshed = user_onboarding.get_user_profile(uid)
                    if refreshed:
                        result["profile"] = refreshed
                except Exception:
                    pass
                try:
                    from backend.services.ai_user_controller import on_user_created
                    ai_result = on_user_created(uid, data.get('preferences', {}).get('username', ''))
                    result['ai_onboarding'] = ai_result
                except Exception:
                    pass
            return jsonify(result), 201
        return jsonify(result), 400
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@user_profile_bp.route('/api/user/login', methods=['POST'])
def login_user():
    """Login with user_id in same window. Optional auto-create if missing."""
    try:
        from backend.services.login_security_service import (
            check_login_allowed,
            login_requires_password,
            record_login_failure,
            record_login_success,
        )
        from backend.services.password_protection_service import verify_password

        data = request.get_json(silent=True) or {}
        user_id = (data.get('user_id') or '').strip()
        auto_create = bool(data.get('auto_create', False))
        password = (data.get('password') or '').strip()
        ip = request.remote_addr or 'unknown'

        if not user_id:
            return jsonify({'success': False, 'error': 'user_id is required'}), 400

        allowed, lock_msg = check_login_allowed(ip, user_id)
        if not allowed:
            return jsonify({'success': False, 'error': lock_msg, 'locked': True}), 429

        profile = user_onboarding.get_user_profile(user_id)
        created = False
        if not profile and auto_create:
            create_result = user_onboarding.create_new_user({
                'user_agent': request.headers.get('User-Agent', ''),
                'ip_address': request.remote_addr,
                'language': request.headers.get('Accept-Language', ''),
                'referral_source': data.get('referral_source', 'login_auto_create'),
                'preferences': data.get('preferences', {}),
            }, user_id)
            if not create_result.get('success'):
                record_login_failure(ip, user_id)
                return jsonify(create_result), 400
            profile = create_result.get('profile')
            created = True

        # Account row alone used to 404 when profile ORM/file lookup failed.
        if not profile and user_exists(user_id) is True:
            try:
                from backend.services.user_db_service import ensure_user_account, ensure_user_profile
                ensure_user_account(user_id, username=user_id)
                ensure_user_profile(user_id, username=user_id)
                profile = user_onboarding.get_user_profile(user_id) or {
                    'user_id': user_id,
                    'username': user_id,
                    'preferences': {},
                }
            except Exception:
                profile = {'user_id': user_id, 'username': user_id, 'preferences': {}}

        if not profile:
            record_login_failure(ip, user_id)
            return jsonify({'success': False, 'error': 'User not found'}), 404

        if login_requires_password(user_id):
            if not password:
                return jsonify({
                    'success': False,
                    'error': 'Password required for this account',
                    'requires_password': True,
                }), 401
            verified = verify_password(user_id, password)
            if not verified.get('success'):
                record_login_failure(ip, user_id)
                return jsonify({
                    'success': False,
                    'error': verified.get('error') or 'Invalid password',
                    'requires_password': True,
                }), 401

        set_session_user(user_id)
        record_login_success(ip, user_id)

        # Ensure user exists in DB (creates on first login, updates last_login on return).
        # Do not force username=user_id on return visits — that overwrote wallet/Player
        # display names with the raw id and looked like a "weird" regenerated profile.
        db_result = {}
        try:
            from backend.services.user_db_service import ensure_user_account, ensure_user_profile
            prefs = data.get('preferences') if isinstance(data.get('preferences'), dict) else {}
            profile_uname = ((profile or {}).get('username') or '').strip()
            uname = (prefs.get('username') or profile_uname or '').strip() or None
            db_result = ensure_user_account(
                user_id, username=uname,
                ip_address=request.remote_addr,
                device_fingerprint=data.get('device_fingerprint'),
            )
            ensure_user_profile(user_id, username=uname, preferences=prefs or None)
        except Exception:
            pass

        try:
            from backend.services.identity_referral_service import record_identity_link
            from backend.services.platform_events_service import emit_platform_event
            fp = data.get('device_fingerprint')
            if fp:
                record_identity_link(user_id, 'device_fingerprint', str(fp), metadata={
                    'ip_address': ip,
                    'event': 'login',
                })
            emit_platform_event(
                'user.login',
                user_id=user_id,
                source='user_profile_routes',
                payload={'created': bool(created or db_result.get('created'))},
            )
        except Exception:
            pass

        ai_data = {}
        try:
            from backend.services.ai_user_controller import on_user_created, on_user_activity
            if created or db_result.get('created'):
                ai_data = on_user_created(user_id, data.get('preferences', {}).get('username', ''))
            else:
                on_user_activity(user_id, "login")
        except Exception:
            pass

        # New accounts: full provision. Returning users: repair if map entry missing.
        if created or db_result.get('created'):
            mn2_wallet = provision_signup_deposit_address(user_id, attempts=3)
        else:
            mn2_wallet = repair_missing_deposit_address(user_id)
        try:
            from backend.services.account_identity_service import apply_wallet_as_display_name
            if mn2_wallet.get("assigned"):
                apply_wallet_as_display_name(user_id)
        except Exception:
            pass

        return jsonify({
            'success': True,
            'user_id': user_id,
            'created': created or db_result.get('created', False),
            'profile': profile,
            'db_account': db_result.get('account'),
            'ai_onboarding': ai_data if (created or db_result.get('created')) else None,
            'mn2_wallet': mn2_wallet,
            'mn2_deposit_address': mn2_wallet.get('deposit_address'),
        }), 200
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@user_profile_bp.route('/api/user/logout', methods=['POST'])
def logout_user():
    """Clear server session and block fingerprint auto-rebind until bind/login.

    Logout = this browser becomes guest. Revoke (profile sessions UI) = end another
    device while remaining signed in here.
    """
    try:
        from backend.services.account_resolution_service import clear_session_user, is_signed_out
        from backend.services.account_session_service import mark_logout_current_session

        prior_uid = (session.get('user_id') or '').strip()
        device_note = None
        oauth_note = None
        if prior_uid:
            try:
                device_note = mark_logout_current_session(
                    prior_uid,
                    request.headers.get('User-Agent', ''),
                    request.remote_addr or '',
                )
            except Exception:
                device_note = None
            try:
                from backend.services.social_auth_service import logout_linked_providers
                oauth_note = logout_linked_providers(prior_uid)
            except Exception as oauth_err:
                oauth_note = {'success': False, 'error': str(oauth_err)}
        clear_session_user()
        return jsonify({
            'success': True,
            'signed_out': True,
            'auth_state': 'guest',
            'guest': is_signed_out(),
            'logout_scope': 'this_browser',
            'vs_revoke': 'revoke ends another device; logout signs out this browser only',
            'device': device_note,
            'oauth': oauth_note,
        }), 200
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@user_profile_bp.route('/api/user/bind-session', methods=['POST'])
def bind_session():
    """Bind user_id to server session (e.g. when user sets ID via 'Use ID')."""
    try:
        from backend.services.account_security_service import bind_session_requires_password
        from backend.services.login_security_service import login_requires_password
        from backend.services.password_protection_service import verify_password

        data = request.get_json() or {}
        user_id = (data.get('user_id') or '').strip()
        password = (data.get('password') or '').strip()
        if not user_id:
            return jsonify({'success': False, 'error': 'user_id required'}), 400
        if user_id.strip().lower() == 'default_user':
            return jsonify({
                'success': False,
                'error': 'Cannot bind the guest placeholder. Create an account or Use a real ID.',
                'code': 'guest_bind_forbidden',
            }), 400
        rejected = _rejected_user_response(user_id)
        if rejected:
            return rejected
        if user_exists(user_id) is False:
            ok, user_id, why = validate_new_user_id(user_id)
            if not ok:
                return jsonify({'success': False, 'error': why, 'code': 'invalid_user_id'}), 400

        # Gate on login password OR bind-session setting (main), using shared verify path.
        needs_password = login_requires_password(user_id) or bind_session_requires_password(user_id)
        if needs_password:
            if not password:
                return jsonify({
                    'success': False,
                    'error': 'Password required to bind this account',
                    'requires_password': True,
                    'hint': 'This account is password-protected. Enter the password to Use this ID.',
                }), 401
            verified = verify_password(user_id, password)
            if not verified.get('success'):
                return jsonify({
                    'success': False,
                    'error': verified.get('error') or 'Invalid password',
                    'requires_password': True,
                }), 401

        set_session_user(user_id)
        # Ensure user exists in DB on session bind
        db_result = {}
        try:
            from backend.services.user_db_service import ensure_user_account, ensure_user_profile
            db_result = ensure_user_account(user_id, username=user_id, ip_address=request.remote_addr)
            ensure_user_profile(user_id, username=user_id)
        except Exception:
            pass
        try:
            from backend.services.account_session_service import record_current_session
            record_current_session(
                user_id,
                'bind',
                request.headers.get('User-Agent', ''),
                request.remote_addr or '',
            )
        except Exception:
            pass
        return jsonify({
            'success': True,
            'user_id': user_id,
            'db_created': db_result.get('created', False),
            'auth_state': 'authenticated',
            'signed_out': False,
            'message': 'Session bound. You are signed in as this user on this browser.',
        }), 200
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@user_profile_bp.route('/api/user/profile/<user_id>', methods=['GET'])
def get_user_profile(user_id):
    """Get user profile"""
    rejected = _gate_existing_user(user_id)
    if rejected:
        return rejected
    try:
        profile = user_onboarding.get_user_profile(user_id)
        
        if profile:
            return jsonify({
                'success': True,
                'profile': profile
            }), 200
        logger.info("user profile not found user_id=%s", user_id)
        return jsonify({
            'success': False,
            'error': 'user not found',
            'code': 'user_not_found',
            'user_id': user_id,
        }), 404
            
    except Exception as e:
        logger.exception("user profile failed user_id=%s", user_id)
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/profile/<user_id>/display', methods=['GET'])
def get_profile_display(user_id):
    """Get profile data formatted for display"""
    rejected = _gate_existing_user(user_id)
    if rejected:
        return rejected
    try:
        result = user_profile.get_profile_display(user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            # If user not found, try to create a default profile
            if result.get('error') == 'User not found':
                try:
                    # Create a basic profile for the user
                    create_result = user_onboarding.create_new_user({
                        'user_agent': request.headers.get('User-Agent', ''),
                        'ip_address': request.remote_addr,
                        'language': request.headers.get('Accept-Language', ''),
                        'referral_source': 'direct'
                    }, user_id)
                    
                    if create_result.get('success'):
                        # Retry getting the profile
                        result = user_profile.get_profile_display(user_id)
                        if result.get('success'):
                            return jsonify(result), 200
                
                except Exception as create_error:
                    print(f"Error creating default profile: {create_error}")
            
            return jsonify(result), 404
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/profile/<user_id>/aggregated', methods=['GET'])
def get_profile_aggregated(user_id):
    """Single-call profile: display + activity + agents + achievements + trophies. One request, one loading state."""
    want_timing = str(request.args.get('debug_timing') or '').strip().lower() in ('1', 'true', 'yes')
    timings = []
    t0_all = time.perf_counter()

    def _mark(label, started):
        if want_timing:
            timings.append(f"{label}={int((time.perf_counter() - started) * 1000)}ms")

    rejected = _gate_existing_user(user_id)
    if rejected:
        return rejected
    try:
        t = time.perf_counter()
        result = user_profile.get_profile_display(user_id)
        _mark('display', t)
        if not result.get('success'):
            if result.get('error') == 'User not found':
                try:
                    create_result = user_onboarding.create_new_user({
                        'user_agent': request.headers.get('User-Agent', ''),
                        'ip_address': request.remote_addr,
                        'language': request.headers.get('Accept-Language', ''),
                        'referral_source': 'direct',
                    }, user_id)
                    if create_result.get('success'):
                        result = user_profile.get_profile_display(user_id)
                        if not result.get('success'):
                            return jsonify(result), 404
                    else:
                        return jsonify(result), 404
                except Exception:
                    return jsonify(result), 404
            return jsonify(result), 404

        # Add activity feed
        try:
            t = time.perf_counter()
            from backend.services.agent_db_service import agent_db_service
            activities = agent_db_service.get_activity_feed(user_id, limit=20)
            result['activity_feed'] = {'success': True, 'activities': activities}
            _mark('activity', t)
        except Exception:
            result['activity_feed'] = {'success': False, 'activities': []}

        # Add my agents
        try:
            t = time.perf_counter()
            from backend.services.agent_db_service import agent_db_service
            agents = agent_db_service.get_user_agents(user_id)
            result['my_agents'] = {'success': True, 'agents': agents}
            _mark('agents', t)
        except Exception:
            result['my_agents'] = {'success': False, 'agents': []}

        # Add achievements (profile service placeholder or user_engagement)
        try:
            t = time.perf_counter()
            result['achievements'] = user_profile.get_profile_achievements(user_id)
            _mark('achievements', t)
        except Exception:
            result['achievements'] = {'success': True, 'achievements': []}

        # Add trophies (list + definitions)
        try:
            t = time.perf_counter()
            from backend.services.trophies_db_service import get_trophy_definitions, get_user_trophies
            definitions_list = get_trophy_definitions()
            trophies = get_user_trophies(user_id)
            definitions = {d['id']: d for d in definitions_list} if definitions_list else {}
            result['trophies_list'] = {'success': True, 'trophies': trophies, 'definitions': definitions}
            _mark('trophies', t)
        except Exception:
            result['trophies_list'] = {'success': False, 'trophies': [], 'definitions': {}}

        # Add geo_ref (optional, avoid heavy imports)
        try:
            t = time.perf_counter()
            from backend.routes.hunters_game import _get_geo_ref
            result['geo_ref'] = _get_geo_ref(user_id)
            _mark('geo', t)
        except Exception:
            result['geo_ref'] = None

        # Unified points — reuse display payload when present (avoid a second DB merge).
        try:
            t = time.perf_counter()
            pts = result.get('points') if isinstance(result.get('points'), dict) else None
            if pts:
                result['unified_points'] = {'success': True, 'user_id': user_id, 'points': pts}
            else:
                from backend.services.unified_points_database import unified_points_db
                result['unified_points'] = unified_points_db.get_all_points_fast(user_id)
            try:
                from backend.services.unified_points_profile import get_profile_points_panel
                result['points_panel'] = get_profile_points_panel(user_id)
            except Exception:
                result['points_panel'] = {'success': False, 'core': [], 'useful': []}
            result['leaderboard_snippet'] = _leaderboard_snippet_cached()
            _mark('points_lb', t)
        except Exception:
            result['unified_points'] = {'success': False, 'points': {}}
            result['leaderboard_snippet'] = []

        # Lab logbook: research progress, project cooldowns, and latest lab events for Profile.
        try:
            t = time.perf_counter()
            from backend.routes.lab_routes import lab_profile_logbook
            result['lab_logbook'] = lab_profile_logbook(user_id)
            _mark('lab', t)
        except Exception:
            result['lab_logbook'] = {'success': False, 'summary': {}, 'events': [], 'projects': []}

        # Password protection status for profile setup checklist and account tab.
        try:
            t = time.perf_counter()
            from backend.services.password_protection_service import get_password_status
            result['password_status'] = {'success': True, **get_password_status(user_id)}
            _mark('password', t)
        except Exception:
            result['password_status'] = {'success': False, 'has_password': False, 'can_unlock': False}

        # Shop: purchases + inventory for profile tab (same APIs as /api/shop/*)
        try:
            t = time.perf_counter()
            from backend.services.shop_db_service import get_purchases, get_inventory
            result['shop_summary'] = {
                'purchases': get_purchases(user_id, limit=20),
                'inventory': get_inventory(user_id),
            }
            _mark('shop', t)
        except Exception:
            result['shop_summary'] = {'purchases': [], 'inventory': []}

        if want_timing:
            timings.append(f"total={int((time.perf_counter() - t0_all) * 1000)}ms")
            result['_timing'] = timings
        return jsonify(result), 200
    except Exception as e:
        logger.exception("aggregated profile failed user_id=%s", user_id)
        return jsonify({'success': False, 'error': str(e), 'code': 'profile_unavailable'}), 500


@user_profile_bp.route('/api/user/profile/<user_id>/stats', methods=['GET'])
def get_profile_stats(user_id):
    """Get profile statistics"""
    try:
        result = user_profile.calculate_profile_stats(user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/profile/<user_id>/activity', methods=['GET'])
def get_profile_activity(user_id):
    """Get profile activity"""
    try:
        limit = request.args.get('limit', 10, type=int)
        result = user_profile.get_profile_activity(user_id, limit)
        return jsonify(result), 200
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/profile/<user_id>/achievements', methods=['GET'])
def get_profile_achievements(user_id):
    """Get profile achievements"""
    try:
        result = user_profile.get_profile_achievements(user_id)
        return jsonify(result), 200
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/enrich-profile', methods=['POST'])
def enrich_profile():
    """Enrich user profile with additional information"""
    try:
        data = request.get_json() or {}
        user_id = data.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'user_id is required'
            }), 400
        
        # Prepare additional data
        additional_data = {
            'user_agent': request.headers.get('User-Agent', ''),
            'ip_address': request.remote_addr,
            'language': request.headers.get('Accept-Language', ''),
            **data.get('additional_data', {})
        }
        
        result = user_onboarding.enrich_user_profile(user_id, additional_data)
        
        return jsonify(result), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# ========== USER LOCATION (GPS) ==========

@user_profile_bp.route('/api/user/location', methods=['GET'])
def get_user_location():
    """Get current user's GPS location (new system: file-backed, optional DB sync)."""
    try:
        user_id = _resolve_user_id_for_request()
        location = user_location_service.get_location(user_id)
        return jsonify({
            'success': True,
            'user_id': user_id,
            'location': location,
        }), 200
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@user_profile_bp.route('/api/user/location', methods=['POST'])
def update_user_location():
    """Update current user's GPS location. Accepts latitude, longitude, geo_ref, accuracy, source (browser|manual|api)."""
    try:
        user_id = _resolve_user_id_for_request()
        data = request.get_json() or {}
        latitude = data.get('latitude')
        longitude = data.get('longitude')
        if latitude is not None:
            latitude = float(latitude)
        if longitude is not None:
            longitude = float(longitude)
        geo_ref = data.get('geo_ref', '')
        accuracy = data.get('accuracy')
        if accuracy is not None:
            accuracy = float(accuracy)
        source = data.get('source', 'manual')
        location = user_location_service.update_location(
            user_id,
            latitude=latitude,
            longitude=longitude,
            geo_ref=geo_ref or None,
            accuracy=accuracy,
            source=source,
        )
        return jsonify({
            'success': True,
            'user_id': user_id,
            'location': location,
        }), 200
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


# ========== PROFILE UPDATE ==========

@user_profile_bp.route('/api/user/profile/update', methods=['POST'])
def update_profile():
    """Update user profile (preferences, bio, avatar, etc.)"""
    try:
        data = request.get_json() or {}
        user_id = data.get('user_id')
        update_data = data.get('update_data') or {}

        if not user_id:
            return jsonify({'success': False, 'error': 'user_id is required'}), 400
        if not isinstance(update_data, dict) or not update_data:
            return jsonify({'success': False, 'error': 'update_data must be a non-empty object'}), 400

        # Explicit username/display_name change → customize + Name Claimed achievement.
        preferred_name = None
        if isinstance(update_data.get("username"), str) and update_data.get("username").strip():
            preferred_name = update_data.get("username").strip()
        prefs_in = update_data.get("preferences")
        if isinstance(prefs_in, dict):
            dn = prefs_in.get("display_name") or prefs_in.get("username")
            if isinstance(dn, str) and dn.strip():
                preferred_name = dn.strip()
        if preferred_name:
            try:
                from backend.services.account_identity_service import mark_username_customized
                name_result = mark_username_customized(user_id, preferred_name)
                result = {
                    "success": bool(name_result.get("success")),
                    "profile": (name_result.get("profile_result") or {}).get("profile"),
                    "display_name": preferred_name,
                    "achievement": name_result.get("achievement"),
                    "message": "Username updated",
                }
                if result.get("success"):
                    try:
                        from backend.services.generator_context_cache import invalidate_user
                        result["context_cache_invalidated"] = invalidate_user(str(user_id))
                    except Exception:
                        pass
                return jsonify(result), 200 if result.get("success") else 400
            except Exception:
                pass

        result = user_onboarding.update_user_profile(user_id, update_data)
        if result.get('success'):
            try:
                from backend.services.generator_context_cache import invalidate_user
                result['context_cache_invalidated'] = invalidate_user(str(user_id))
            except Exception:
                pass
        return jsonify(result), 200 if result.get('success') else 400
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@user_profile_bp.route('/api/user/provision/full-access', methods=['POST'])
def provision_full_access():
    """Apply full agent + battle + AI package to an existing user."""
    try:
        data = request.get_json() or {}
        user_id = data.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'user_id is required'}), 400

        profile = user_onboarding.get_user_profile(user_id)
        if not profile:
            # Create user first if missing, then provision.
            create_result = user_onboarding.create_new_user({
                'user_agent': request.headers.get('User-Agent', ''),
                'ip_address': request.remote_addr,
                'language': request.headers.get('Accept-Language', ''),
                'referral_source': data.get('referral_source', 'manual_provision'),
                'preferences': data.get('preferences', {}),
            }, user_id)
            if not create_result.get('success'):
                return jsonify(create_result), 400
            profile = create_result.get('profile', {})

        result = user_onboarding.provision_user_features(user_id, profile)
        return jsonify(result), 200 if result.get('success') else 500
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

# ========== ONBOARDING MANAGEMENT ==========

@user_profile_bp.route('/api/user/onboarding/start', methods=['POST'])
def start_onboarding():
    """Start onboarding process for a user"""
    try:
        data = request.get_json() or {}
        user_id = data.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'user_id is required'
            }), 400
        
        progress = user_onboarding.start_onboarding(user_id)
        
        return jsonify({
            'success': True,
            'progress': progress
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/onboarding/complete-step', methods=['POST'])
def complete_onboarding_step():
    """Complete an onboarding step"""
    try:
        data = request.get_json() or {}
        user_id = data.get('user_id')
        step_id = data.get('step_id')
        
        if not all([user_id, step_id]):
            return jsonify({
                'success': False,
                'error': 'user_id and step_id are required'
            }), 400
        
        progress = user_onboarding.complete_step(user_id, step_id)
        
        return jsonify({
            'success': True,
            'progress': progress
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/onboarding/skip', methods=['POST'])
def skip_onboarding_step():
    """Skip an onboarding step"""
    try:
        data = request.get_json() or {}
        user_id = data.get('user_id')
        step_id = data.get('step_id')
        
        if not all([user_id, step_id]):
            return jsonify({
                'success': False,
                'error': 'user_id and step_id are required'
            }), 400
        
        result = user_onboarding.skip_step(user_id, step_id)
        
        if result.get('success') is False:
            return jsonify(result), 400
        
        return jsonify({
            'success': True,
            'progress': result
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/onboarding/status', methods=['GET'])
@user_profile_bp.route('/api/user/onboarding/status/<user_id>', methods=['GET'])
def get_onboarding_status(user_id=None):
    """Get onboarding status for a user"""
    try:
        # Support both query parameter and path parameter
        if not user_id:
            user_id = request.args.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'user_id is required'
            }), 400
        
        status = user_onboarding.get_onboarding_status(user_id)
        
        if status:
            return jsonify({
                'success': True,
                'status': status
            }), 200
        else:
            return jsonify({
                'success': False,
                'error': 'Onboarding status not found'
            }), 404
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/onboarding/progress', methods=['GET'])
def get_onboarding_progress():
    """Get detailed onboarding progress"""
    try:
        user_id = request.args.get('user_id')
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'user_id is required'
            }), 400
        
        progress = user_onboarding.get_progress(user_id)
        
        if progress:
            return jsonify({
                'success': True,
                'progress': progress
            }), 200
        else:
            return jsonify({
                'success': False,
                'error': 'Onboarding not started for this user'
            }), 404
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

# ========== AGENT SKILLS MANAGEMENT ==========

@user_profile_bp.route('/api/user/agent-skills/<user_id>', methods=['GET'])
def get_user_agent_skills(user_id):
    """Get user's agent skills"""
    try:
        skills = user_agent_skills.get_user_skills(user_id)
        stats = user_agent_skills.get_skill_stats(user_id)
        
        return jsonify({
            'success': True,
            'skills': skills,
            'stats': stats
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/assign-skill', methods=['POST'])
def assign_skill():
    """Assign skill to user"""
    try:
        data = request.get_json() or {}
        user_id = data.get('user_id')
        agent_id = data.get('agent_id')
        skill_name = data.get('skill_name')
        level = data.get('level', 1)
        
        if not all([user_id, agent_id, skill_name]):
            return jsonify({
                'success': False,
                'error': 'user_id, agent_id, and skill_name are required'
            }), 400
        
        success = user_agent_skills.add_skill(user_id, agent_id, skill_name, level)
        
        if success:
            return jsonify({
                'success': True,
                'message': 'Skill assigned successfully'
            }), 200
        else:
            return jsonify({
                'success': False,
                'error': 'Failed to assign skill'
            }), 500
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/level-up-skill', methods=['POST'])
def level_up_skill():
    """Level up a skill"""
    try:
        data = request.get_json() or {}
        user_id = data.get('user_id')
        skill_name = data.get('skill_name')
        experience = data.get('experience', 100)
        
        if not all([user_id, skill_name]):
            return jsonify({
                'success': False,
                'error': 'user_id and skill_name are required'
            }), 400
        
        result = user_agent_skills.level_up_skill(user_id, skill_name, experience)
        
        return jsonify(result), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/skill-stats/<user_id>', methods=['GET'])
def get_skill_stats(user_id):
    """Get skill statistics for user"""
    try:
        stats = user_agent_skills.get_skill_stats(user_id)
        
        return jsonify({
            'success': True,
            'stats': stats
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/recommend-skills', methods=['POST'])
def recommend_skills():
    """Get skill recommendations based on behavior"""
    try:
        data = request.get_json() or {}
        user_id = data.get('user_id')
        user_behavior = data.get('user_behavior', {})
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'user_id is required'
            }), 400
        
        recommendations = user_agent_skills.recommend_skills(user_id, user_behavior)
        
        return jsonify({
            'success': True,
            'recommendations': recommendations
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

# ========== SCRAPED INFO ==========

@user_profile_bp.route('/api/user/scraped-info/<user_id>', methods=['GET'])
def get_scraped_info(user_id):
    """Get scraped information for user"""
    try:
        info_type = request.args.get('info_type')  # Optional filter
        
        scraped_info = user_info_scraper.get_scraped_info(user_id, info_type)
        
        return jsonify({
            'success': True,
            'scraped_info': scraped_info
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@user_profile_bp.route('/api/user/scrape-info', methods=['POST'])
def scrape_info():
    """Trigger additional info scraping"""
    try:
        data = request.get_json() or {}
        user_id = data.get('user_id')
        scrape_type = data.get('scrape_type', 'all')  # all, browser, device, location, behavior
        
        if not user_id:
            return jsonify({
                'success': False,
                'error': 'user_id is required'
            }), 400
        
        # Prepare request data
        request_data = {
            'user_agent': request.headers.get('User-Agent', ''),
            'ip_address': request.remote_addr,
            'language': request.headers.get('Accept-Language', ''),
            **data.get('additional_data', {})
        }
        
        # Scrape based on type
        if scrape_type == 'all':
            scraped_info = user_info_scraper.scrape_all_info(request_data)
            # Save all types
            for info_type, info_data in scraped_info.items():
                if info_type not in ['scraped_at', 'scraping_version', 'confidence_score']:
                    user_info_scraper.save_scraped_info(user_id, info_type, info_data)
        elif scrape_type == 'browser':
            info = user_info_scraper.scrape_browser_info(request_data)
            user_info_scraper.save_scraped_info(user_id, 'browser', info)
            scraped_info = {'browser': info}
        elif scrape_type == 'device':
            info = user_info_scraper.scrape_device_info(request_data)
            user_info_scraper.save_scraped_info(user_id, 'device', info)
            scraped_info = {'device': info}
        elif scrape_type == 'location':
            info = user_info_scraper.scrape_location_info(request_data)
            user_info_scraper.save_scraped_info(user_id, 'location', info)
            scraped_info = {'location': info}
        elif scrape_type == 'behavior':
            info = user_info_scraper.scrape_behavioral_info(request_data)
            user_info_scraper.save_scraped_info(user_id, 'behavior', info)
            scraped_info = {'behavior': info}
        else:
            return jsonify({
                'success': False,
                'error': f'Unknown scrape_type: {scrape_type}'
            }), 400
        
        return jsonify({
            'success': True,
            'scraped_info': scraped_info
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# ---------------------------------------------------------------------------
# AI Profile Analysis — Gemini 1M context for deep personalisation
# ---------------------------------------------------------------------------

@user_profile_bp.route('/api/user/ai-analysis', methods=['GET', 'POST'])
def ai_profile_analysis():
    """
    Deep AI analysis of a user's platform activity using Gemini's 1M context window.

    GET  ?user_id=X
    POST {"user_id": "X", "focus": "recommendations|personality|next_steps|full"}

    Returns personality_type, top_interests, ai_bio, power_moves, content_recommendations.
    """
    try:
        if request.method == 'POST':
            data = request.get_json(silent=True) or {}
        else:
            data = request.args.to_dict()

        user_id = (data.get('user_id') or '').strip()
        focus   = (data.get('focus') or 'full').strip()

        if not user_id:
            return jsonify({'success': False, 'error': 'user_id required'}), 200

        context_parts = []

        try:
            profile = user_profile.get_profile(user_id)
            if profile:
                context_parts.append("USER PROFILE: " + str(profile)[:3000])
        except Exception:
            pass

        try:
            scraped = user_info_scraper.get_scraped_info(user_id, 'all')
            if scraped:
                context_parts.append("SCRAPED SIGNALS: " + str(scraped)[:3000])
        except Exception:
            pass

        try:
            skills = user_agent_skills.get_skills(user_id)
            if skills:
                context_parts.append("AGENT SKILLS: " + str(skills)[:2000])
        except Exception:
            pass

        try:
            from backend.services.unified_points_database import unified_points_db
            pts = unified_points_db.get_user_points(user_id)
            if pts:
                context_parts.append("POINTS & ACTIVITY: " + str(pts)[:2000])
        except Exception:
            pass

        if not context_parts:
            context_parts.append("New user — no activity data yet.")

        user_context = "\n\n".join(context_parts)

        focus_instructions = {
            "recommendations": "Focus on what content, features, and video topics would excite this user most.",
            "personality":     "Focus on personality archetype, learning style, and engagement patterns.",
            "next_steps":      "Focus on the top 3 power moves this user should take right now.",
            "full":            "Provide a comprehensive analysis covering all dimensions.",
        }.get(focus, "Provide a comprehensive analysis.")

        system_prompt = (
            "You are an elite AI analyst for MasterNoder.dk — an AI video generation platform with game mechanics. "
            "Analyse the user data and return a JSON object with these exact keys:\n"
            "- personality_type: 2-3 word archetype (e.g. 'Creative Explorer')\n"
            "- engagement_score: integer 0-100\n"
            "- top_interests: list of 3-5 topic strings\n"
            "- ai_bio: 2 sentence personalised bio in second person\n"
            "- power_moves: list of exactly 3 objects each with {title, description, xp_reward}\n"
            "- content_recommendations: list of 3 video idea title strings\n"
            "- strengths: list of 2-3 strength strings\n"
            "- growth_opportunity: one sentence string\n"
            "Respond ONLY with valid JSON, no markdown."
        )

        from backend.services.llm_service import chat
        resp = chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user",   "content": focus_instructions + "\n\nUSER DATA:\n" + user_context},
            ],
            task_type="context",
            max_tokens=1200,
            temperature=0.7,
        )

        if not resp.success:
            return jsonify({'success': False, 'error': resp.error or 'LLM unavailable'}), 200

        import json as _json
        raw = resp.content.strip().lstrip("```json").lstrip("```").rstrip("```").strip()
        try:
            analysis = _json.loads(raw)
        except Exception:
            analysis = {"raw": resp.content, "personality_type": "Explorer", "power_moves": []}

        return jsonify({
            'success':  True,
            'user_id':  user_id,
            'analysis': analysis,
            'provider': resp.provider,
            'model':    resp.model,
        }), 200

    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
