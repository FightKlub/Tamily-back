"""Check the manifest.json written by the Kaggle music notebook (brief §7.1)."""

from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from tools.validate_config import DEFAULT_CONFIG


class MusicJobError(Exception):
    """The music job failed. `stage` = where, `report` = what the owner sees (problem card)."""

    def __init__(self, stage: str, report: str):
        self.stage = stage
        self.report = report
        super().__init__(f"[{stage}] {report}")

    def as_event(self) -> dict[str, str]:
        return {"group": "assets", "stage": self.stage, "status": "failed", "error": self.report}


def check_batch(out_dir: Path, run_id: str, track_ids: list[str]
                ) -> tuple[dict[str, Path], dict[str, MusicJobError]]:  # fmt: skip
    """Per-track result of a pool refill: (good music paths, failures). Raises only when the
    batch as a whole is unusable (no batch.json, or it belongs to another run)."""
    path = out_dir / "batch.json"
    if not path.is_file():
        raise MusicJobError("manifest", "Kaggle finished but wrote no batch.json")
    try:
        b = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise MusicJobError("manifest", f"batch.json is not valid JSON: {e}") from e
    if b.get("run_id") != run_id:
        raise MusicJobError("manifest", f"batch is for run {b.get('run_id')}, expected {run_id}")
    good: dict[str, Path] = {}
    bad: dict[str, MusicJobError] = {}
    for tid in track_ids:
        try:
            good[tid] = check_manifest(out_dir / tid, tid)
        except MusicJobError as e:
            bad[tid] = e
    return good, bad


def check_manifest(out_dir: Path, run_id: str) -> Path:
    """Return the processed music path if the manifest says OK; else raise MusicJobError."""
    path = out_dir / "manifest.json"
    if not path.is_file():
        raise MusicJobError("manifest", "Kaggle finished but wrote no manifest.json")
    try:
        m = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise MusicJobError("manifest", f"manifest.json is not valid JSON: {e}") from e
    schema = json.loads((DEFAULT_CONFIG / "schemas" / "manifest.schema.json").read_text("utf-8"))
    errors = [e.message for e in Draft202012Validator(schema).iter_errors(m)]
    if errors:
        raise MusicJobError("manifest", "manifest.json is malformed: " + "; ".join(errors[:3]))
    if m["run_id"] != run_id:
        raise MusicJobError("manifest", f"manifest is for run {m['run_id']}, expected {run_id}")
    if not m["ok"]:
        stage = m["failed_stage"] or "music_gen"
        raise MusicJobError(stage, (m["error"] or "failed without a message")[-2000:])
    music = out_dir / (m["output"] or "")
    if not m["output"] or not music.is_file():
        raise MusicJobError("manifest", "manifest says OK but music.wav is missing")
    return music
