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
    finally:
        db.close_connection()
        DRLDatabaseManager.reset_instance()
