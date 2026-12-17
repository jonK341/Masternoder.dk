"""Tests for limb JSON store trailing-garbage recovery."""

from __future__ import annotations

import json
from pathlib import Path

from mn2_limb_daemon.limbs.json_store import read_json_object, write_json_object
from mn2_limb_daemon.limbs.place_store import PlaceStore


def test_read_json_object_recovers_trailing_brace(tmp_path: Path) -> None:
    path = tmp_path / "place_jobs.json"
    good = {"jobs": {"job_a": {"job_id": "job_a", "status": "open"}}}
    path.write_text(json.dumps(good, indent=2) + "\n\n}\n", encoding="utf-8")

    data = read_json_object(path)

    assert data == good
    assert json.loads(path.read_text(encoding="utf-8")) == good
    quarantines = list(tmp_path.glob("place_jobs.json.quarantine_extra_data_*"))
    assert len(quarantines) == 1


def test_read_json_object_recovers_concatenated_fragment(tmp_path: Path) -> None:
    path = tmp_path / "mesh_calls.json"
    good = {"calls": {"call_1": {"call_id": "call_1", "status": "open"}}}
    fragment = '\n    "call_id": "call_orphan",\n      "status": "open"\n    }\n  }\n}\n'
    path.write_text(json.dumps(good, indent=2) + "\n" + fragment, encoding="utf-8")

    data = read_json_object(path)

    assert data == good
    assert "call_orphan" not in data["calls"]
    assert json.loads(path.read_text(encoding="utf-8")) == good


def test_place_store_survives_extra_data(tmp_path: Path) -> None:
    path = tmp_path / "place_jobs.json"
    payload = {
        "jobs": {
            "job_keep": {
                "job_id": "job_keep",
                "title": "keep",
                "status": "settled",
                "created_at": 1,
            }
        }
    }
    path.write_text(json.dumps(payload, indent=2) + "\n\n}\n", encoding="utf-8")

    store = PlaceStore(path)
    jobs = store.list_jobs()

    assert len(jobs) == 1
    assert jobs[0]["job_id"] == "job_keep"


def test_write_json_object_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "roundtrip.json"
    payload = {"jobs": {"a": {"job_id": "a"}}}
    write_json_object(path, payload)
    assert read_json_object(path) == payload
