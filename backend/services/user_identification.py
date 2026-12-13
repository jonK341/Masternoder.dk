"""
User Identification Service
Creates proper user IDs based on IP, fingerprint, email, and other identifiers.

Rules (see backend/services/user_identity_store.py):
- one visitor -> one id. The id is derived from stable request traits only, so a
  GET and a JSON POST from the same browser no longer produce two different users.
- an id the client already holds in localStorage wins, if that user exists and is
  not password protected.
- crawlers, scripts and requests without a user agent never get an account.
- every identifier file is written under a cross-process lock with an atomic replace.
"""
import os
import json
import hashlib
import logging
import time
from typing import Dict, Optional
from datetime import datetime

from backend.services.mn2_onchain_wallet import provision_signup_deposit_address
from backend.services.user_identity_store import (
    atomic_write_json,
    creation_lock,
    is_bot_user_agent,
    locked_json_update,
    normalize_user_id,
    read_json,
    safe_filename_id,
    validate_new_user_id,
)

_log = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# New anonymous ids one IP may mint per hour. Real visitors need one.
_MAX_NEW_IDS_PER_IP_PER_HOUR = int(os.getenv("MN_ANON_CREATE_PER_IP_HOUR", "10") or 10)
_RATE_WINDOW_SEC = 3600


class UserIdentification:
    """Service for identifying and creating users based on various identifiers"""

    def __init__(self, base_dir: Optional[str] = None):
        self.base_dir = base_dir or BASE_DIR
        self.identifiers_dir = os.path.join(self.base_dir, 'logs', 'user_identifiers')
        os.makedirs(self.identifiers_dir, exist_ok=True)

    # ------------------------------------------------------------ public

    def identify_or_create_user(
        self,
        request_obj=None,
        localstorage_user_id: Optional[str] = None,
    ) -> Dict:
        """
        Identify user from request or create new one
        Priority: localStorage user_id (existing) > email > stable fingerprint > legacy fingerprint > new user

        ``localstorage_user_id`` lets callers that put the browser id in a different
        field (e.g. casino ``user_id``) seed the same localStorage preference without
        trusting an arbitrary id: ``_find_existing_user`` still requires the user to
        exist and not be password-protected.
        """
        if request_obj is None:
            from flask import request as flask_request
            request_obj = flask_request

        identifiers = self._extract_identifiers(request_obj)
        if localstorage_user_id is not None:
            seeded = normalize_user_id(localstorage_user_id) if isinstance(localstorage_user_id, str) else None
            if seeded:
                identifiers["localstorage_user_id"] = seeded

        existing_user_id = self._find_existing_user(identifiers)
        if existing_user_id:
            return {
                'success': True,
                'user_id': existing_user_id,
                'new_user': False,
                'identifiers': identifiers
            }

        # Not a known visitor. Only real browsers get a new id.
        if is_bot_user_agent(identifiers.get('user_agent')):
            return {'success': False, 'user_id': None, 'new_user': False, 'anonymous': True,
                    'reason': 'bot_or_missing_user_agent', 'identifiers': identifiers}

        new_user_id = self._generate_user_id(identifiers)
        ok, new_user_id, _why = validate_new_user_id(new_user_id)
        if not ok:
            return {'success': False, 'user_id': None, 'new_user': False, 'anonymous': True,
                    'reason': 'invalid_generated_id', 'identifiers': identifiers}

        with creation_lock(new_user_id, self.base_dir):
            # Another worker may have created this visitor while we waited.
            again = self._find_existing_user(identifiers)
            if again:
                return {'success': True, 'user_id': again, 'new_user': False, 'identifiers': identifiers}
            if not self._reserve_ip_slot(identifiers.get('ip_address')):
                return {'success': False, 'user_id': None, 'new_user': False, 'anonymous': True,
                        'reason': 'ip_rate_limited', 'identifiers': identifiers}
            self._save_identifier_mapping(new_user_id, identifiers)

        mn2_wallet = provision_signup_deposit_address(new_user_id, attempts=3)
        if not mn2_wallet.get("assigned"):
            _log.warning(
                "identify_or_create without deposit address user=%s code=%s err=%s",
                new_user_id,
                mn2_wallet.get("code"),
                mn2_wallet.get("error"),
            )

        return {
            'success': True,
            'user_id': new_user_id,
            'new_user': True,
            'identifiers': identifiers,
            'mn2_wallet': mn2_wallet,
            'mn2_deposit_address': mn2_wallet.get('deposit_address'),
            'mn2_wallet_warning': (
                None
                if mn2_wallet.get("assigned")
                else (
                    mn2_wallet.get("error")
                    or "Deposit address was not assigned; open the MN2 wallet to retry."
                )
            ),
        }

    # ------------------------------------------------------------ identifiers

    def _extract_identifiers(self, request_obj) -> Dict:
        """Extract all possible identifiers from request"""
        identifiers = {
            'ip_address': self._get_client_ip(request_obj),
            'user_agent': request_obj.headers.get('User-Agent', ''),
            'accept_language': request_obj.headers.get('Accept-Language', ''),
            'referer': request_obj.headers.get('Referer', ''),
            'timestamp': datetime.now().isoformat()
        }

        try:
            if request_obj.is_json:
                data = request_obj.get_json(silent=True) or {}
                if isinstance(data, dict):
                    email = data.get('email')
                    ls_id = data.get('localstorage_user_id')
                    identifiers.update({
                        'email': email.strip().lower() if isinstance(email, str) and email.strip() else None,
                        'device_fingerprint': self._clean_str(data.get('device_fingerprint')),
                        'browser_fingerprint': self._clean_str(data.get('browser_fingerprint')),
                        'localstorage_user_id': normalize_user_id(ls_id) if isinstance(ls_id, str) else None,
                        'screen_resolution': f"{data.get('screen_width')}x{data.get('screen_height')}",
                        'timezone': self._clean_str(data.get('timezone'))
                    })
        except Exception:
            pass

        # Stable fingerprint: only traits present on every request from a browser.
        # (The old one mixed in screen size and timezone, which only JSON POSTs carry,
        # so one visitor became two users.)
        identifiers['stable_fingerprint'] = hashlib.sha256(
            '|'.join([
                identifiers.get('ip_address', ''),
                identifiers.get('user_agent', ''),
                identifiers.get('accept_language', ''),
            ]).encode()
        ).hexdigest()[:16]

        # Legacy fingerprint, kept so visitors already in fingerprint_mappings.json are still found.
        fingerprint_parts = [
            identifiers.get('ip_address', ''),
            identifiers.get('user_agent', ''),
            identifiers.get('accept_language', ''),
            identifiers.get('screen_resolution', ''),
            identifiers.get('timezone', '')
        ]
        identifiers['composite_fingerprint'] = hashlib.md5(
            '|'.join(filter(None, fingerprint_parts)).encode()
        ).hexdigest()[:16]

        return identifiers

    @staticmethod
    def _clean_str(value) -> Optional[str]:
        return value.strip()[:256] if isinstance(value, str) and value.strip() else None

    def _get_client_ip(self, request_obj) -> str:
        """Client IP. ProxyFix (src/app) already resolves the real client from nginx's
        X-Forwarded-For, so use remote_addr. Reading the raw header's first value let a
        client pick its own 'IP' and mint unlimited accounts."""
        return request_obj.remote_addr or 'unknown'

    # ------------------------------------------------------------ lookups

    def _find_existing_user(self, identifiers: Dict) -> Optional[str]:
        """Find existing user by identifiers"""
        # An id the browser already holds wins over anything derived from the network.
        ls_id = identifiers.get('localstorage_user_id')
        if ls_id and safe_filename_id(ls_id) and self._user_exists(ls_id) and not self._password_protected(ls_id):
            return ls_id

        if identifiers.get('email'):
            user_id = self._find_by_email(identifiers['email'])
            if user_id:
                return user_id

        for key in ('stable_fingerprint', 'composite_fingerprint'):
            fp = identifiers.get(key)
            if fp:
                user_id = self._find_by_fingerprint(fp)
                if user_id:
                    return user_id
        return None

    @staticmethod
    def _password_protected(user_id: str) -> bool:
        try:
            from backend.services.login_security_service import login_requires_password
            return bool(login_requires_password(user_id))
        except Exception:
            return False

    def _find_by_email(self, email: str) -> Optional[str]:
        """Find user by email"""
        mappings = read_json(os.path.join(self.identifiers_dir, 'email_mappings.json'), {})
        return mappings.get(email.lower()) if isinstance(mappings, dict) else None

    def _find_by_fingerprint(self, fingerprint: str) -> Optional[str]:
        """Find user by fingerprint"""
        mappings = read_json(os.path.join(self.identifiers_dir, 'fingerprint_mappings.json'), {})
        return mappings.get(fingerprint) if isinstance(mappings, dict) else None

    def _user_exists(self, user_id: str) -> bool:
        """Check if user exists"""
        # Use current app context — avoids creating a new Flask app instance per request
        try:
            from src.db.models import db
            from sqlalchemy import text
            from flask import current_app
            with current_app.app_context():
                for table in ('user_accounts', 'user_profiles'):
                    result = db.session.execute(
                        text(f"SELECT 1 FROM {table} WHERE user_id = :user_id LIMIT 1"),
                        {'user_id': user_id}
                    ).fetchone()
                    if result:
                        return True
        except Exception:
            pass

        safe = safe_filename_id(user_id)
        if not safe:
            return False
        profile_file = os.path.join(self.base_dir, 'logs', 'user_profiles', f"{safe}.json")
        if os.path.exists(profile_file):
            return True
        return os.path.exists(os.path.join(self.base_dir, 'logs', 'user_identifiers', f"{safe}.json"))

    def get_identifiers_for_user(self, user_id: str) -> Optional[Dict]:
        """
        Return stored identifiers for a user (from logs/user_identifiers/{user_id}.json).
        Used by profile/account-control to show all user ID data. Does not create a user.
        """
        safe = safe_filename_id(user_id)
        if not safe:
            return None
        identifier_file = os.path.join(self.identifiers_dir, f"{safe}.json")
        if not os.path.isfile(identifier_file):
            return None
        try:
            with open(identifier_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data.get("identifiers") or data
        except Exception:
            return None

    # ------------------------------------------------------------ creation

    def _generate_user_id(self, identifiers: Dict) -> str:
        """Generate new user ID"""
        if identifiers.get('email'):
            email_hash = hashlib.md5(identifiers['email'].lower().encode()).hexdigest()[:12]
            return f"user_{email_hash}"

        if identifiers.get('stable_fingerprint'):
            return f"user_{identifiers['stable_fingerprint']}"

        ip_hash = hashlib.md5(identifiers.get('ip_address', '').encode()).hexdigest()[:8]
        timestamp = str(int(datetime.now().timestamp()))[-6:]
        return f"user_{ip_hash}_{timestamp}"

    def _reserve_ip_slot(self, ip: Optional[str]) -> bool:
        """Count a new anonymous id against this IP. False once the hourly cap is hit."""
        if _MAX_NEW_IDS_PER_IP_PER_HOUR <= 0:
            return True
        ip = ip or 'unknown'
        path = os.path.join(self.identifiers_dir, 'creation_rate.json')
        now = time.time()
        result = {'ok': True}

        def _mutate(data):
            if not isinstance(data, dict):
                data = {}
            cutoff = now - _RATE_WINDOW_SEC
            data = {k: [t for t in v if isinstance(t, (int, float)) and t > cutoff]
                    for k, v in data.items() if isinstance(v, list)}
            data = {k: v for k, v in data.items() if v}
            stamps = data.get(ip, [])
            if len(stamps) >= _MAX_NEW_IDS_PER_IP_PER_HOUR:
                result['ok'] = False
            else:
                stamps.append(now)
                data[ip] = stamps
            return data

        try:
            locked_json_update(path, _mutate, {})
        except Exception:
            return True  # never block a visitor because bookkeeping failed
        return result['ok']

    def _save_identifier_mapping(self, user_id: str, identifiers: Dict):
        """Save identifier mappings for future lookups (locked, atomic)."""
        safe = safe_filename_id(user_id)
        if not safe:
            return
        try:
            if identifiers.get('email'):
                email = identifiers['email'].lower()
                locked_json_update(
                    os.path.join(self.identifiers_dir, 'email_mappings.json'),
                    lambda m: m.__setitem__(email, user_id), {})

            fps = [identifiers.get(k) for k in ('stable_fingerprint', 'composite_fingerprint') if identifiers.get(k)]
            if fps:
                def _set_fps(m):
                    for fp in fps:
                        m.setdefault(fp, user_id)  # never re-point a fingerprint that already has an owner
                locked_json_update(os.path.join(self.identifiers_dir, 'fingerprint_mappings.json'), _set_fps, {})

            record = os.path.join(self.identifiers_dir, f"{safe}.json")
            if not os.path.exists(record):
                atomic_write_json(record, {
                    'user_id': user_id,
                    'identifiers': identifiers,
                    'created_at': datetime.now().isoformat()
                })
        except Exception as e:
            print(f"Error saving identifier mapping: {e}")

# Global instance
user_identification = UserIdentification()
