"""Place store recovers when place_jobs.json has concatenated JSON dumps."""

from __future__ import annotations

import json

from mn2_limb_daemon.json_file import load_json_object
from mn2_limb_daemon.limbs.place_store import PlaceStore


def test_load_json_object_merges_concatenated_documents(tmp_path):
    path = tmp_path / "place_jobs.json"
    first = {
        "jobs": {
            "job_a": {"job_id": "job_a", "status": "open", "updated_at": 1.0},
            "job_b": {"job_id": "job_b", "status": "settled", "updated_at": 2.0},
        }
    }
    second = {
        "jobs": {
            "job_b": {"job_id": "job_b", "status": "open", "updated_at": 9.0},
            "job_c": {"job_id": "job_c", "status": "funded", "updated_at": 3.0},
        }
    }
    # Simulate the Windows failure mode: two full dumps back-to-back.
    path.write_text(json.dumps(first, indent=2) + "\n" + json.dumps(second, indent=2) + "\n", encoding="utf-8")

    data = load_json_object(path, default={"jobs": {}})
    assert data["_recovered_from_corrupt"] is True
    assert data["_recovered_doc_count"] == 2
    jobs = data["jobs"]
    assert set(jobs) == {"job_a", "job_b", "job_c"}
    assert jobs["job_b"]["status"] == "open"
    assert jobs["job_b"]["updated_at"] == 9.0

    # Healed file must be valid single-document JSON again.
    healed = json.loads(path.read_text(encoding="utf-8"))
    assert set(healed["jobs"]) == {"job_a", "job_b", "job_c"}
    assert list(tmp_path.glob("place_jobs.json.corrupt.*.bak"))


def test_place_store_boots_after_concatenated_dump(tmp_path):
    path = tmp_path / "place_jobs.json"
    blob = {"jobs": {"job_x": {"job_id": "job_x", "status": "open", "created_at": 1.0, "updated_at": 1.0}}}
    path.write_text(json.dumps(blob) + "\n" + json.dumps(blob) + "\n", encoding="utf-8")

    store = PlaceStore(path)
    assert store.open_count() == 1
    assert store.get("job_x")["status"] == "open"
    # Subsequent normal write stays single-document.
    store.update_fields("job_x", status="funded")
    raw = path.read_text(encoding="utf-8")
    json.loads(raw)  # must not raise Extra data
