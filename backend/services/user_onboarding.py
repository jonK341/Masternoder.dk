"""
User Onboarding Service
Handles new user creation with information scraping and agent skill assignment
"""
import os
import json
import uuid
from typing import Dict, Optional, Any
from datetime import datetime
from sqlalchemy import text

from backend.services.user_identity_store import (
    atomic_write_json,
    creation_lock,
    normalize_user_id,
    read_json,
    safe_filename_id,
    stable_hash_id,
    validate_new_user_id,
)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

class UserOnboarding:
    """Service for user onboarding"""
    
    # Define onboarding steps
    ONBOARDING_STEPS = [
        {'id': 'welcome', 'name': 'Welcome', 'required': True, 'skipable': False, 'order': 1},
        {'id': 'profile_setup', 'name': 'Profile Setup', 'required': False, 'skipable': True, 'order': 2},
        {'id': 'skill_path', 'name': 'Skill Path Selection', 'required': True, 'skipable': False, 'order': 3},
        {'id': 'first_actions', 'name': 'First Actions', 'required': True, 'skipable': False, 'order': 4},
        {'id': 'dashboard_tour', 'name': 'Dashboard Tour', 'required': False, 'skipable': True, 'order': 5},
        {'id': 'complete', 'name': 'Complete', 'required': True, 'skipable': False, 'order': 6}
    ]
    
    def __init__(self, base_dir: Optional[str] = None):
        self.base_dir = base_dir or BASE_DIR
        self.progress_dir = os.path.join(self.base_dir, 'logs', 'onboarding_progress')
        os.makedirs(self.progress_dir, exist_ok=True)
        
        # Initialize dependencies
        try:
            from backend.services.user_info_scraper import user_info_scraper
            self.info_scraper = user_info_scraper
        except:
            self.info_scraper = None
        
        try:
            from backend.services.user_agent_skills import user_agent_skills
            self.agent_skills = user_agent_skills
        except:
            self.agent_skills = None

    def _run_with_db(self, fn):
        """Run a DB callback in the current app. Never boot a second app during a request."""
        from flask import has_app_context
        if has_app_context():
            return fn()
        from src.app import create_app
        app = create_app()
        with app.app_context():
            return fn()
    
    def create_new_user(self, request_data: Dict, user_id: Optional[str] = None) -> Dict:
        """Create a new user with full onboarding.

        Idempotent per user id: creation runs under a cross-process lock and re-checks
        existence inside it, so two parallel requests create one record and grant the
        welcome bonus once. The loser gets `existing: True`.
        """
        if not user_id:
            user_id = self._generate_user_id(request_data)
        ok, user_id, why = validate_new_user_id(user_id)
        if not ok:
            return {'success': False, 'error': why, 'code': 'invalid_user_id', 'user_id': user_id}

        with creation_lock(user_id, self.base_dir):
            return self._create_new_user_locked(request_data, user_id)

    def _create_new_user_locked(self, request_data: Dict, user_id: str) -> Dict:
        # Check if user already exists
        existing_user = self._check_user_exists(user_id)
        if existing_user:
            return {
                'success': False,
                'error': 'That user ID is taken. Use “Use this ID” or Login instead of Create.',
                'code': 'user_exists',
                'user_id': user_id,
                'existing': True,
                'hint': 'bind_or_login',
            }
        
        # Step 1: Scrape information
        scraped_info = {}
        if self.info_scraper:
            try:
                scraped_info = self.info_scraper.scrape_all_info(request_data)
                # Save scraped info
                for info_type, info_data in scraped_info.items():
                    if info_type not in ['scraped_at', 'scraping_version', 'confidence_score']:
                        self.info_scraper.save_scraped_info(user_id, info_type, info_data)
            except Exception as e:
                print(f"Error scraping info: {e}")
        
        # Step 2: Create user profile
        profile_data = {
            'id': str(uuid.uuid4()),
            'user_id': user_id,
            'username': self._generate_username(request_data),
            'preferences': json.dumps(scraped_info.get('preferences', {})),
            'scraped_info': json.dumps(scraped_info),
            'onboarding_complete': False,
            'onboarding_data': json.dumps({
                'created_at': datetime.now().isoformat(),
                'scraped_info': scraped_info
            }),
            'created_at': datetime.now().isoformat(),
            'updated_at': datetime.now().isoformat()
        }
        
        # Step 3: Assign agent skills
        assigned_skills = {}
        if self.agent_skills:
            try:
                assigned_skills = self.agent_skills.assign_initial_skills(user_id, scraped_info)
                profile_data['agent_skillset_id'] = assigned_skills.get('skill_path', 'balanced')
                profile_data['assigned_agent_ids'] = json.dumps(assigned_skills.get('assigned_agents', []))
            except Exception as e:
                print(f"Error assigning skills: {e}")

        # Step 3.5: Provision full premium agent package for this user account.
        provisioning = self.provision_user_features(user_id, profile_data)
        
        # Step 4: Save user profile (try database first, fallback to file).
        # UNIQUE / IntegrityError means another worker (or a prior request) already
        # created this id — return existing, never treat as a successful new mint
        # with a fresh Player_* payload.
        profile_saved = False
        try:
            from src.db.models import db, UserProfile
            from backend.services.user_db_service import ensure_user_account
            from sqlalchemy.exc import IntegrityError

            def _save():
                # user_profiles.user_id is a foreign key to user_accounts, so the account row
                # comes first. The integer primary key is left to the database: the old code
                # passed a uuid string as `id`, which the INTEGER column rejects.
                acct = ensure_user_account(user_id, username=profile_data['username'])
                if acct.get('error'):
                    raise RuntimeError(acct['error'])
                # created_at/updated_at stay as ISO strings in profile_data (files and the JSON
                # response use them), but the DateTime columns only accept datetime objects.
                fields = {k: v for k, v in profile_data.items() if k not in ('id', 'created_at', 'updated_at')}
                db.session.add(UserProfile(**fields))
                db.session.commit()
                return True

            try:
                profile_saved = bool(self._run_with_db(_save))
            except IntegrityError:
                try:
                    from src.db.models import db as _db
                    _db.session.rollback()
                except Exception:
                    pass
                existing = self.get_user_profile(user_id) or profile_data
                return {
                    'success': False,
                    'error': 'That user ID is taken. Use “Use this ID” or Login instead of Create.',
                    'code': 'user_exists',
                    'user_id': user_id,
                    'existing': True,
                    'hint': 'bind_or_login',
                    'profile': existing,
                }
        except Exception as e:
            try:
                from src.db.models import db as _db
                _db.session.rollback()
            except Exception:
                pass
            # If the id already exists, never file-fallback a second logical create.
            if self._check_user_exists(user_id):
                existing = self.get_user_profile(user_id) or {}
                return {
                    'success': False,
                    'error': 'That user ID is taken. Use “Use this ID” or Login instead of Create.',
                    'code': 'user_exists',
                    'user_id': user_id,
                    'existing': True,
                    'hint': 'bind_or_login',
                    'profile': existing,
                }
            print(f"Error saving to database: {e}")
            profile_saved = self._save_profile_to_file(user_id, profile_data)
        
        # Step 5: Initialize user points (if system available)
        points_initialized = False
        try:
            from backend.services.unified_points_database import unified_points_db
            if unified_points_db:
                # Initialize with welcome bonus
                unified_points_db.add_points(user_id, 'xp_points', 100, source='onboarding_welcome')
                # Start new accounts with 5.5 coins
                unified_points_db.add_points(
                    user_id, 'coins', 5.5, source='onboarding_welcome',
                    metadata={'reference': f'onboarding_welcome:{user_id}'},
                )
                points_initialized = True
        except:
            pass
        
        # Step 6: Mark onboarding as complete
        profile_data['onboarding_complete'] = True
        profile_data['updated_at'] = datetime.now().isoformat()
        
        if not profile_saved:
            self._save_profile_to_file(user_id, profile_data)
        try:
            from backend.services.unified_points_sync import unified_points_sync_device
            unified_points_sync_device.record_domain_sync('onboarding')
        except Exception:
            pass
        return {
            'success': True,
            'user_id': user_id,
            'profile': profile_data,
            'scraped_info': scraped_info,
            'assigned_skills': assigned_skills,
            'provisioning': provisioning,
            'points_initialized': points_initialized,
            'onboarding_complete': True
        }

    def provision_user_features(self, user_id: str, profile_data: Optional[Dict] = None) -> Dict:
        """
        Attach full system features to a user:
        - all agent skills (including unique + battle)
        - battle ecosystem enrollment defaults
        - premium feature flags in profile metadata
        """
        provisioning = {
            'success': True,
            'user_id': user_id,
            'full_agent_access': None,
            'battle_skill_sync': None,
            'battle_enrollment': {},
            'feature_flags_applied': False,
        }
        try:
            # Ensure battle skills are present system-wide.
            try:
                from backend.services.agent_skillset import agent_skillset
                provisioning['battle_skill_sync'] = agent_skillset.ensure_battle_skills_per_agent(count=30)
                provisioning['sales_skill_sync'] = agent_skillset.ensure_sales_skillsets_per_agent(count=50)
                provisioning['paypal_skill_sync'] = agent_skillset.ensure_paypal_skillsets_per_agent(count=15)
                provisioning['top25_skill_sync'] = agent_skillset.ensure_top25_skill_upgrades_per_agent(count=25)
                provisioning['shared_growth_sync'] = agent_skillset.ensure_shared_growth_skills(count=100)
                provisioning['progression_sync'] = agent_skillset.update_agent_progression_from_results()
            except Exception as e:
                provisioning['battle_skill_sync'] = {'success': False, 'error': str(e)}

            # Grant all agents + unique/battle skills to this user.
            if self.agent_skills:
                try:
                    provisioning['full_agent_access'] = self.agent_skills.grant_full_agent_access(
                        user_id=user_id,
                        include_unique_skills=True,
                        include_battle_skills=True,
                    )
                except Exception as e:
                    provisioning['full_agent_access'] = {'success': False, 'error': str(e)}

            # Auto-enroll user into first clan + tournament (best effort).
            try:
                from backend.routes.battle_routes import _BATTLE_CLANS, _BATTLE_TOURNAMENTS
                if _BATTLE_CLANS:
                    clan = _BATTLE_CLANS[0]
                    if user_id not in clan['members']:
                        clan['members'].append(user_id)
                    provisioning['battle_enrollment']['clan'] = clan.get('id')
                if _BATTLE_TOURNAMENTS:
                    tour = _BATTLE_TOURNAMENTS[0]
                    if user_id not in tour['participants']:
                        tour['participants'].append(user_id)
                    provisioning['battle_enrollment']['tournament'] = tour.get('id')
            except Exception as e:
                provisioning['battle_enrollment']['error'] = str(e)

            # Attach premium flags into profile metadata.
            if profile_data is None:
                profile_data = self.get_user_profile(user_id) or {}
            flags = {
                'full_agent_package': True,
                'ai_super_upgrade_enabled': True,
                'battle_mode_enabled': True,
                'clans_enabled': True,
                'tournaments_enabled': True,
                'provisioned_at': datetime.now().isoformat(),
            }
            try:
                prefs = profile_data.get('preferences', {})
                if isinstance(prefs, str):
                    prefs = json.loads(prefs or '{}')
                if not isinstance(prefs, dict):
                    prefs = {}
                prefs['feature_flags'] = {**prefs.get('feature_flags', {}), **flags}
                profile_data['preferences'] = json.dumps(prefs)
                provisioning['feature_flags_applied'] = True
            except Exception:
                pass

            # Persist profile update (best effort).
            try:
                self.update_user_profile(user_id, {'preferences': profile_data.get('preferences', '{}')})
            except Exception:
                pass

            return provisioning
        except Exception as e:
            provisioning['success'] = False
            provisioning['error'] = str(e)
            return provisioning
    
    def enrich_user_profile(self, user_id: str, additional_data: Dict) -> Dict:
        """Enrich existing user profile with additional information"""
        # Get existing profile
        profile = self.get_user_profile(user_id)
        
        if not profile:
            return {
                'success': False,
                'error': 'User not found'
            }
        
        # Scrape additional info
        if self.info_scraper:
            additional_scraped = self.info_scraper.scrape_all_info(additional_data)
            
            # Merge with existing scraped info
            existing_scraped = json.loads(profile.get('scraped_info', '{}'))
            for key, value in additional_scraped.items():
                if key not in ['scraped_at', 'scraping_version', 'confidence_score']:
                    existing_scraped[key] = value
            
            profile['scraped_info'] = json.dumps(existing_scraped)
            profile['updated_at'] = datetime.now().isoformat()
            
            # Save updated profile
            self._save_profile_to_file(user_id, profile)
        
        return {
            'success': True,
            'user_id': user_id,
            'profile': profile
        }
    
    def get_user_profile(self, user_id: str) -> Optional[Dict]:
        """Get user profile"""
        try:
            from src.db.models import UserProfile

            def _load():
                user = UserProfile.query.filter_by(user_id=user_id).first()
                if not user:
                    return None
                created = getattr(user, 'created_at', None)
                updated = getattr(user, 'updated_at', None)
                return {
                    'id': user.id,
                    'user_id': user.user_id,
                    'username': user.username,
                    'preferences': user.preferences,
                    'scraped_info': getattr(user, 'scraped_info', '{}'),
                    'agent_skillset_id': getattr(user, 'agent_skillset_id', None),
                    'assigned_agent_ids': getattr(user, 'assigned_agent_ids', '[]'),
                    'onboarding_complete': getattr(user, 'onboarding_complete', False),
                    'created_at': created.isoformat() if hasattr(created, 'isoformat') else created,
                    'updated_at': updated.isoformat() if hasattr(updated, 'isoformat') else updated,
                }

            found = self._run_with_db(_load)
            if found:
                return found
        except Exception:
            pass

        return self._load_profile_from_file(user_id)

    def update_user_profile(self, user_id: str, update_data: Dict) -> Dict:
        """Update an existing user profile (DB first, then file fallback)."""
        profile = self.get_user_profile(user_id)
        if not profile:
            return {'success': False, 'error': 'User not found'}

        # Normalize and merge fields
        merged = dict(profile)
        for key, value in (update_data or {}).items():
            if key in ('preferences', 'scraped_info', 'assigned_agent_ids', 'onboarding_data', 'obtained_agents'):
                # Store as JSON string in persisted profile
                merged[key] = json.dumps(value) if isinstance(value, (dict, list)) else (value or "[]" if key == 'obtained_agents' else "{}")
            else:
                merged[key] = value

        merged['updated_at'] = datetime.now().isoformat()

        # Try DB update against raw table `user_profiles` (works even if ORM model missing)
        try:
            from src.db.models import db

            def _update():
                fields = {}
                allowed = {
                    'username', 'preferences', 'scraped_info', 'agent_skillset_id',
                    'assigned_agent_ids', 'obtained_agents', 'onboarding_complete', 'onboarding_data', 'updated_at'
                }
                for k in allowed:
                    if k in merged:
                        fields[k] = merged[k]
                if not fields:
                    return 0
                set_clause = ", ".join([f"{k} = :{k}" for k in fields.keys()])
                fields['user_id'] = user_id
                sql = text(f"UPDATE user_profiles SET {set_clause} WHERE user_id = :user_id")
                result = db.session.execute(sql, fields)
                db.session.commit()
                return getattr(result, "rowcount", 0)

            if self._run_with_db(_update) > 0:
                return {'success': True, 'profile': merged, 'message': 'Profile updated in DB'}
        except Exception as e:
            # DB errors should not break file fallback
            try:
                print(f"Error updating profile in DB: {e}")
            except Exception:
                pass

        # File fallback
        if self._save_profile_to_file(user_id, merged):
            return {'success': True, 'profile': merged, 'message': 'Profile updated in file'}
        return {'success': False, 'error': 'Failed to update profile'}
    
    def _generate_user_id(self, request_data: Dict) -> str:
        """Generate unique user ID"""
        # Client-supplied hints are hashed: the raw value is attacker-controlled (it could be
        # a non-string, contain path characters, or be chosen to collide with someone's id).
        device_fingerprint = request_data.get('device_fingerprint')
        if isinstance(device_fingerprint, str) and device_fingerprint.strip():
            return stable_hash_id('user_', 'fp', device_fingerprint.strip())

        mac_address = request_data.get('mac_address')
        if isinstance(mac_address, str) and mac_address.strip():
            return stable_hash_id('user_', 'mac', mac_address.strip().lower())
        
        # Generate random ID
        return f"user_{uuid.uuid4().hex[:16]}"
    
    def _generate_username(self, request_data: Dict) -> str:
        """Generate username"""
        # Try to extract from preferences (username or display_name from UI)
        preferences = request_data.get('preferences', {})
        if isinstance(preferences, dict):
            for key in ('username', 'display_name'):
                val = preferences.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        
        # Generate default username
        return f"Player_{uuid.uuid4().hex[:8]}"
    
    def _check_user_exists(self, user_id: str) -> bool:
        """Check if user exists (account row, profile row or profile file).

        Prefer the shared user_id_policy lookup (raw SQL). Never fail-open: if
        existence is unknown, also check the onboarding profile file under base_dir.
        """
        try:
            from backend.services.user_id_policy import user_exists

            def _policy():
                return user_exists(user_id)

            found = self._run_with_db(_policy)
            if found is True:
                return True
            if found is False:
                # Still check this service's profile file path (tests redirect base_dir).
                pass
        except Exception:
            pass

        try:
            from src.db.models import UserProfile, UserAccount

            def _exists():
                return (
                    UserProfile.query.filter_by(user_id=user_id).first() is not None
                    or UserAccount.query.filter_by(user_id=user_id).first() is not None
                )

            if self._run_with_db(_exists):
                return True
        except Exception:
            pass

        safe = safe_filename_id(user_id)
        if not safe:
            return False
        profile_file = os.path.join(self.base_dir, 'logs', 'user_profiles', f"{safe}.json")
        return os.path.exists(profile_file)
    
    def _save_profile_to_file(self, user_id: str, profile_data: Dict) -> bool:
        """Save profile to file"""
        try:
            safe = safe_filename_id(user_id)
            if not safe:
                return False
            profiles_dir = os.path.join(self.base_dir, 'logs', 'user_profiles')
            file_path = os.path.join(profiles_dir, f"{safe}.json")
            atomic_write_json(file_path, profile_data)
            return True
        except Exception as e:
            print(f"Error saving profile to file: {e}")
            return False
    
    def _load_profile_from_file(self, user_id: str) -> Optional[Dict]:
        """Load profile from file"""
        try:
            safe = safe_filename_id(user_id)
            if not safe:
                return None
            file_path = os.path.join(self.base_dir, 'logs', 'user_profiles', f"{safe}.json")
            if os.path.exists(file_path):
                with open(file_path, 'r') as f:
                    return json.load(f)
        except:
            pass
        
        return None

# Global instance
user_onboarding = UserOnboarding()
