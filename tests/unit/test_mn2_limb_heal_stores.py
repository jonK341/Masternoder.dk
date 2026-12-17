"""heal_stores recovers or quarantines corrupt limb JSON files."""

from __future__ import annotations

import json
from pathlib import Path

from mn2_limb_daemon.heal_stores import heal_all_stores, heal_store_file, place_store_is_outdated


def test_heal_store_file_merges_concatenated_place_jobs(tmp_path):
    path = tmp_path / "place_jobs.json"
    first = {"jobs": {"a": {"job_id": "a", "status": "open", "updated_at": 1}}}
    second = {"jobs": {"a": {"job_id": "a", "status": "funded", "updated_at": 9}}}
    path.write_text(json.dumps(first) + "\n" + json.dumps(second) + "\n", encoding="utf-8")

    result = heal_store_file(path, default={"jobs": {}})
    assert result["status"] == "healed"
    healed = json.loads(path.read_text(encoding="utf-8"))
    assert healed["jobs"]["a"]["status"] == "funded"
    assert list(tmp_path.glob("place_jobs.json.corrupt.*.bak"))


def test_heal_all_stores_under_daemon_data(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    blob = {"calls": {"c1": {"call_id": "c1", "status": "open", "updated_at": 1}}}
    (data / "mesh_calls.json").write_text(json.dumps(blob) + "\n" + json.dumps(blob), encoding="utf-8")
    (data / "place_jobs.json").write_text(json.dumps({"jobs": {}}), encoding="utf-8")

    results = {Path(r["path"]).name: r for r in heal_all_stores(tmp_path)}
    assert results["mesh_calls.json"]["status"] == "healed"
    assert results["place_jobs.json"]["status"] == "ok"
    json.loads((data / "mesh_calls.json").read_text(encoding="utf-8"))


def test_place_store_outdated_detector(tmp_path):
    limbs = tmp_path / "limbs"
    limbs.mkdir()
    (limbs / "place_store.py").write_text("def _read():\n    return json.load(fh)\n", encoding="utf-8")
    assert place_store_is_outdated(tmp_path)
    (limbs / "place_store.py").write_text(
        "from mn2_limb_daemon.json_file import load_json_object\n",
        encoding="utf-8",
    )
    assert not place_store_is_outdated(tmp_path)
