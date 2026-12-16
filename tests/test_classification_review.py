from __future__ import annotations

from unittest.mock import patch

from database.drl_db_manager import DRLDatabaseManager
from src.backend.admin_controller import admin_get_event_classification_review
from src.db_event_adapter import (
    compute_events_fingerprint,
    db_row_to_classification_event,
    write_classification_review_to_db,
)


def test_classification_review_roundtrip_and_staleness(tmp_path) -> None:
    DRLDatabaseManager.reset_instance()
    db = DRLDatabaseManager(db_path=tmp_path / "classification_review.db")
    try:
        db.initialize_schema()
        event_id = db.insert_record(
            "events",
            {
                "title": "Community event",
                "description": "Volunteer activities for students",
                "created_at": "2026-12-15T10:00:00+07:00",
                "updated_at": "2026-12-15T10:00:00+07:00",
            },
            raise_on_error=True,
        )
        row = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (event_id,), table="events")
        event = db_row_to_classification_event(row)
        review = {
            "status": "NEEDS_REVIEW",
            "suggested_candidates": [
                {"rank": 1, "criterion_ref": "3.2", "criterion_name": "Community activity", "fused_score": 0.81}
            ],
            "review_reasons": ["small_criterion_margin"],
        }

        assert write_classification_review_to_db(
            event_id,
            review,
            source_fingerprint=compute_events_fingerprint([event]),
            db=db,
        )

        with patch("database.get_drl_db", return_value=db):
            response = admin_get_event_classification_review(event_id)
        assert response["status"] == "NEEDS_REVIEW"
        assert response["suggested_candidates"][0]["criterion_ref"] == "3.2"
        assert response["stale"] is False
        assert db.fetch_one(
            "SELECT category FROM events WHERE event_id = ?;",
            (event_id,),
            table="events",
        )["category"] is None

        db.update_records("events", {"title": "Updated event title"}, {"event_id": event_id})
        with patch("database.get_drl_db", return_value=db):
            stale_response = admin_get_event_classification_review(event_id)
        assert stale_response["stale"] is True
        assert stale_response["suggested_candidates"] == []

        # Non-finite scores (NaN/Inf) are sanitized to None and SKIPPED_NOT_EVENT preserves skip_reason
        nan_review = {
            "status": "NEEDS_REVIEW",
            "suggested_candidates": [
                {"rank": 1, "criterion_ref": "3.2", "criterion_name": "Test", "fused_score": float("nan")},
                {"rank": 2, "criterion_ref": "1.6", "criterion_name": "Alt", "fused_score": float("inf")},
            ],
            "review_reasons": ["small_criterion_margin"],
        }
        assert write_classification_review_to_db(event_id, nan_review, source_fingerprint="fp-nan", db=db)
        with patch("database.get_drl_db", return_value=db):
            from src.db_event_adapter import db_row_to_classification_event as _conv
            cur_fp = compute_events_fingerprint([_conv(db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (event_id,), table="events"))])
            assert write_classification_review_to_db(event_id, nan_review, source_fingerprint=cur_fp, db=db)
            nan_resp = admin_get_event_classification_review(event_id)
        assert nan_resp["suggested_candidates"][0]["fused_score"] is None
        assert nan_resp["suggested_candidates"][1]["fused_score"] is None

        skipped_payload = {
            "status": "SKIPPED_NOT_EVENT",
            "skip_reason": "is_event=False",
            "suggested_candidates": [],
        }
        assert write_classification_review_to_db(event_id, skipped_payload, source_fingerprint=cur_fp, db=db)
        with patch("database.get_drl_db", return_value=db):
            skipped_resp = admin_get_event_classification_review(event_id)
        assert skipped_resp["status"] == "SKIPPED_NOT_EVENT"
        assert skipped_resp["review_reasons"] == ["is_event=False"]
    finally:
        db.close_connection()
        DRLDatabaseManager.reset_instance()


def test_admin_js_classification_review_score_guard_and_syntax() -> None:
    import shutil
    import subprocess
    from pathlib import Path
    from configs.model_config import PROJECT_ROOT

    admin_js_path = PROJECT_ROOT / "src" / "frontend" / "admin.js"
    admin_js = admin_js_path.read_text(encoding="utf-8")
    assert "rawScore !== null && rawScore !== undefined && String(rawScore).trim() !== ''" in admin_js

    jsc_bin = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
    jsc = str(jsc_bin) if jsc_bin.exists() else shutil.which("jsc")
    if jsc:
        proc = subprocess.run(
            [jsc, "-e", f'checkSyntax({str(admin_js_path)!r}); print("ADMIN_JS_OK");'],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr or proc.stdout
        assert "ADMIN_JS_OK" in proc.stdout
