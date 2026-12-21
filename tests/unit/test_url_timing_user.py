"""URL timing must not probe placeholder user ids."""
import importlib.util
import os

from tests.unit.test_utils import ensure_project_root

ensure_project_root()


def _load_timing_module():
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    path = os.path.join(root, "scripts", "test_url_timing.py")
    spec = importlib.util.spec_from_file_location("test_url_timing", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_timing_user_replaces_placeholder_ids(monkeypatch):
    module = _load_timing_module()
    monkeypatch.delenv("USER_ID", raising=False)
    assert module._resolve_timing_user_id() == "url_timing_probe"

    monkeypatch.setenv("USER_ID", "default_user")
    assert module._resolve_timing_user_id() == "url_timing_probe"

    monkeypatch.setenv("USER_ID", "vault_browser_user")
    assert module._resolve_timing_user_id() == "vault_browser_user"
