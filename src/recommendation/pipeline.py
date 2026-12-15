"""End-to-end Demo Recommendation Orchestrator (P4 + Demo M4/M6 -> P5 -> P6 -> P7 MMR).

Consumes ONLY `PREDICTED` events from `outputs/classification_events.json` merged
with normalized event contracts (`data/processed/test_fixtures_events.json`) and
shared query vectors (`data/generated/events_query_embeddings.npy`), plus optional
synthetic mandatory event (`6.4` Tuần SHCD) for testing the Penalty branch.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

import numpy as np

from configs.model_config import PROJECT_ROOT
from src.credit_calculation.interface import CreditCalculatorProtocol
from src.db_event_adapter import (
    DB_CATEGORY_TO_GROUP_ID,
    compute_events_fingerprint,
    db_row_to_event_normalized,
    fetch_all_users_from_db,
    fetch_events_from_db,
    fetch_school_rubric_from_db,
    fetch_user_from_db,
    fetch_user_subscriptions_from_db,
)
from src.embedder import BaseEmbedder
from src.recommendation.config import load_recommendation_config
from src.recommendation.demo_module4 import DemoScheduleProvider
from src.recommendation.demo_module6 import DemoCreditProvider
from src.recommendation.demo_profile import (
    DEMO_PERSONAS,
    DemoUserProfile,
    build_demo_user_vector,
    create_mandatory_shcd_demo_event,
    resolve_demo_weights,
)
from src.recommendation.explainer import Explainer
from src.recommendation.filter import (
    HardConstraintFilter,
    RecommendationCandidateInput,
    parse_reference_now,
)
from src.recommendation.planner import (
    PlannerConfig,
    PlannerRequest,
    WeeklySchedulePlanner,
)
from src.recommendation.rec_embedder import (
    DEFAULT_REC_PASSAGE_PREFIX,
    REC_EMBEDDING_FIELDS,
    _can_reuse_rec_cache,
    build_recommendation_event_text,
    generate_or_load_recommendation_embeddings,
)
from src.recommendation.schedule_adapter import parse_ics_schedule
from src.recommendation.scoring import MultiCriteriaScorer
from src.recommendation.selector import MMRSelector
from src.schedule import (
    BusyInterval as Module4BusyInterval,
    ScheduleContext as Module4ScheduleContext,
    ScheduleEngine,
    WeeklyBusySlot as Module4WeeklyBusySlot,
)
from src.schedule.calendar import CalendarReadError, add_calendar_events, read_all_calendars
from src.schedule.routing import CarRouting
from src.recommendation.user_profile import (
    UserProfileManager,
    UserProfileState,
    resolve_format_chip_id,
    resolve_interest_chip_id,
)
from src.schemas import EventNormalized
from src.credit_calculation.credit_calculator import CreditCalculator
from src.vector_ops import l2_normalize

_DEFAULT_FETCH_USER_SUBSCRIPTIONS = fetch_user_subscriptions_from_db

DEFAULT_FIXTURES_PATH = PROJECT_ROOT / "data" / "processed" / "test_fixtures_events.json"
DEFAULT_CLASSIFICATION_PATH = PROJECT_ROOT / "outputs" / "classification_events.json"
DEFAULT_QUERY_EMB_PATH = PROJECT_ROOT / "data" / "generated" / "events_query_embeddings.npy"
DEFAULT_QUERY_META_PATH = PROJECT_ROOT / "data" / "generated" / "events_query_metadata.json"
DEFAULT_REC_EMB_PATH = PROJECT_ROOT / "data" / "generated" / "events_rec_embeddings.npy"
DEFAULT_REC_META_PATH = PROJECT_ROOT / "data" / "generated" / "events_rec_metadata.json"
DEFAULT_SAMPLE_EMB_PATH = PROJECT_ROOT / "data" / "processed" / "cls_index" / "sample_embeddings.npy"
DEFAULT_DB_PATH = PROJECT_ROOT / "drl_database.db"


def load_recommendation_candidate_pool_from_db(
    *,
    db: Any = None,
    db_path: Optional[Union[str, Path]] = None,
    embedder: Optional[BaseEmbedder] = None,
    classification_by_event_id: Optional[Dict[int, Dict[str, Any]]] = None,
    exclude_cancelled: bool = True,
    only_classified_in_db: bool = False,
    rec_embeddings_path: Optional[Path] = None,
    rec_metadata_path: Optional[Path] = None,
    reuse_existing_embeddings: bool = True,
) -> List[RecommendationCandidateInput]:
    """Load Recommendation candidates directly from `drl_database.db` (`events` table).

    Embeds each event from the 4 required fields (`title + description + topic + format`)
    using `passage: ` prefix for `Interest` matching against `user_vec`.
    Returns `[]` cleanly when the database is empty.
    """
    rows = fetch_events_from_db(
        db=db,
        db_path=db_path or DEFAULT_DB_PATH,
        only_classified=only_classified_in_db,
        exclude_cancelled=exclude_cancelled,
    )
    if not rows:
        return []

    normalized_events: List[EventNormalized] = [db_row_to_event_normalized(r) for r in rows]
    rec_vecs_by_id: Dict[str, List[float]] = {}
    eff_emb_path = rec_embeddings_path or DEFAULT_REC_EMB_PATH
    eff_meta_path = rec_metadata_path or DEFAULT_REC_META_PATH
    fp = compute_events_fingerprint(rows)
    if embedder is not None:
        rec_emb_set = generate_or_load_recommendation_embeddings(
            normalized_events,
            embedder=embedder,
            source_fingerprint=fp,
            embeddings_path=eff_emb_path,
            metadata_path=eff_meta_path,
            reuse_existing=reuse_existing_embeddings,
        )
        for ev in normalized_events:
            vec = rec_emb_set.get_vector(ev.event_id)
            if vec is not None:
                rec_vecs_by_id[ev.event_id] = vec
    elif reuse_existing_embeddings:
        reused = _can_reuse_rec_cache(
            eff_emb_path,
            eff_meta_path,
            fp,
            len(normalized_events),
            384,
            DEFAULT_REC_PASSAGE_PREFIX,
        )
        if reused is not None:
            arr, meta = reused
            for row_m in meta.get("records") or []:
                eid_str = str(row_m.get("event_id") or "")
                idx = int(row_m["embedding_row"])
                if eid_str and 0 <= idx < arr.shape[0]:
                    rec_vecs_by_id[eid_str] = [float(v) for v in arr[idx].tolist()]

    cls_lookup = classification_by_event_id or {}
    pool: List[RecommendationCandidateInput] = []
    for row, ev in zip(rows, normalized_events):
        db_eid = int(row["event_id"])
        cls_payload = cls_lookup.get(db_eid)
        if cls_payload is None:
            db_cat = row.get("category")
            if db_cat is not None and int(db_cat) in DB_CATEGORY_TO_GROUP_ID:
                grp = DB_CATEGORY_TO_GROUP_ID[int(db_cat)]
                cls_payload = {
                    "status": "PREDICTED",
                    "predicted_group_id": grp,
                    "predicted_criterion_ref": None,
                    "source": "db_category_column",
                }
            else:
                cls_payload = {
                    "status": "UNCLASSIFIED",
                    "predicted_group_id": None,
                    "predicted_criterion_ref": None,
                }

        ev.metadata["rec_embedding_text"] = build_recommendation_event_text(
            ev, include_prefix=True, passage_prefix=DEFAULT_REC_PASSAGE_PREFIX
        )
        pool.append(
            RecommendationCandidateInput(
                event=ev,
                classification=dict(cls_payload),
                event_vec=rec_vecs_by_id.get(ev.event_id),
            )
        )
    return pool


def map_db_preferences_to_chips(
    preferred_topics: Sequence[Any],
    preferred_formats: Sequence[Any],
    config: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[str], List[str], List[str], Optional[str]]:
    """Split DB `preferred_topics` / `preferred_formats` into `(faculty, interest_chips, format_chips, free_text)`."""
    cfg = config if config is not None else load_recommendation_config()
    faculty: Optional[str] = None
    interest_chips: List[str] = []
    format_chips: List[str] = []
    custom_topic_words: List[str] = []
    custom_format_words: List[str] = []

    for raw in preferred_topics or ():
        clean = str(raw or "").strip()
        if not clean:
            continue
        if faculty is None and clean.lower().startswith("khoa "):
            faculty = clean
            continue
        cid = resolve_interest_chip_id(clean, cfg)
        if cid is not None:
            if cid not in interest_chips:
                interest_chips.append(cid)
        else:
            custom_topic_words.append(clean)

    for raw in preferred_formats or ():
        clean = str(raw or "").strip()
        if not clean:
            continue
        fid = resolve_format_chip_id(clean, cfg)
        if fid is not None:
            if fid not in format_chips:
                format_chips.append(fid)
        else:
            custom_format_words.append(clean)

    free_parts: List[str] = []
    if custom_topic_words:
        free_parts.append(f"Chủ đề: {', '.join(custom_topic_words)}")
    if custom_format_words:
        free_parts.append(f"Hình thức: {', '.join(custom_format_words)}")
    clean_free = ". ".join(free_parts).strip() or None
    return faculty, interest_chips, format_chips, clean_free


def _serialize_db_user_record(
    user_row: Dict[str, Any],
    *,
    db: Any = None,
    db_path: Optional[Union[str, Path]] = None,
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Hydrate a single `users` + `rubric` + `event_subscription` record into a UI/pipeline persona dict."""
    uid = str(user_row["user_id"])
    username = str(user_row.get("username") or uid)
    subs = fetch_user_subscriptions_from_db(uid, db=db, db_path=db_path or DEFAULT_DB_PATH)
    participated = [f"db_{s['event_id']}" for s in subs if s.get("status") == "done"]

    credits_list = user_row.get("credits") or [0, 0, 0, 0, 0]
    current_by_group = {
        f"C{i + 1}": float(credits_list[i]) if i < len(credits_list) else 0.0
        for i in range(5)
    }

    school_name = "HCMUS"
    group_caps = {"C1": 30.0, "C2": 20.0, "C3": 25.0, "C4": 25.0, "C5": 30.0}
    if user_row.get("school_id") is not None:
        rubric_row = fetch_school_rubric_from_db(
            int(user_row["school_id"]), db=db, db_path=db_path or DEFAULT_DB_PATH
        )
        if rubric_row:
            if rubric_row.get("school_name"):
                school_name = str(rubric_row["school_name"])
            mc = rubric_row.get("max_credit")
            if isinstance(mc, list) and mc:
                group_caps = {
                    f"C{i + 1}": float(mc[i]) if i < len(mc) else 20.0
                    for i in range(5)
                }

    target_by_group = dict(group_caps)
    raw_target_score = user_row.get("target_score")
    if raw_target_score is not None:
        target_total = max(0.0, min(100.0, float(raw_target_score)))
    else:
        target_total = min(100.0, sum(group_caps.values()))

    pref_topics = [str(t) for t in (user_row.get("preferred_topics") or []) if str(t).strip()]
    pref_formats = [str(f) for f in (user_row.get("preferred_formats") or []) if str(f).strip()]
    faculty_val, mapped_chips, mapped_formats, clean_free = map_db_preferences_to_chips(
        pref_topics,
        pref_formats,
        config=config,
    )
    explicit_faculty = str(user_row.get("faculty") or "").strip() or None
    if explicit_faculty:
        faculty_val = explicit_faculty

    w_raw = user_row.get("weights") or [0.25, 0.25, 0.25, 0.25]
    # SYSTEM_ARCHITECTURE users.weights order is [w1_gain, w2_fit, w3_interested, w4_urgency]
    custom_w = {
        "w1_gain": float(w_raw[0]) if len(w_raw) > 0 else 0.25,
        "w2_interest": float(w_raw[2]) if len(w_raw) > 2 else 0.25,
        "w3_fit": float(w_raw[1]) if len(w_raw) > 1 else 0.25,
        "w4_urgency": float(w_raw[3]) if len(w_raw) > 3 else 0.25,
    }
    preset_name, resolved_w = resolve_demo_weights("custom", custom_w, config=config)

    start_year = user_row.get("start_year")
    cohort = f"K{str(start_year)[-2:]}" if start_year else ""
    default_coord = str(user_row.get("default_coordinate") or "").strip() or "cs1_nvc"

    return {
        "id": uid,
        "user_id": uid,
        "username": username,
        "email": user_row.get("email"),
        "school_id": user_row.get("school_id"),
        "school_name": school_name,
        "is_db_user": True,
        "label": f"DB User · {username} ({uid})",
        "subtitle": f"{cohort or 'SV'} · {school_name} · {sum(current_by_group.values()):g}/{target_total:g}đ",
        "cohort": cohort or None,
        "faculty": faculty_val,
        "interest_chips": mapped_chips,
        "format_chips": mapped_formats,
        "preferred_topics": pref_topics,
        "preferred_formats": pref_formats,
        "free_text": clean_free,
        "home_campus": default_coord,
        "default_coordinate": default_coord if "," in default_coord else None,
        "max_travel_min": 45,
        "strict_max_travel": True,
        "max_budget_vnd": None,
        "pref_hours": [8.0, 21.0],
        "participated_event_ids": participated,
        "credit_preset": "db_user",
        "current_by_group": current_by_group,
        "group_caps": group_caps,
        "target_by_group": target_by_group,
        "target_total": target_total,
        "schedule_preset": "empty",
        "weight_preset": preset_name,
        "weights": resolved_w.to_dict(),
        "db_weights_raw": list(w_raw),
        "reference_now": "2026-10-01T08:00:00+07:00",
        "include_mandatory_demo": False,
    }


def available_db_user_personas(
    *,
    db: Any = None,
    db_path: Optional[Union[str, Path]] = None,
    config: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Return all user records from `drl_database.db` (`users` table) formatted for Recommendation."""
    rows = fetch_all_users_from_db(db=db, db_path=db_path or DEFAULT_DB_PATH)
    return [_serialize_db_user_record(r, db=db, db_path=db_path, config=config) for r in rows]


def build_demo_profile_from_db_user(
    user_id: Optional[str] = None,
    *,
    db: Any = None,
    db_path: Optional[Union[str, Path]] = None,
    embedder: Optional[BaseEmbedder] = None,
    config: Optional[Dict[str, Any]] = None,
) -> Optional[DemoUserProfile]:
    """Hydrate a `DemoUserProfile` from `users` + `event_subscription` + `rubric` tables."""
    user_row = fetch_user_from_db(user_id, db=db, db_path=db_path or DEFAULT_DB_PATH)
    if user_row is None:
        return None

    serialized = _serialize_db_user_record(user_row, db=db, db_path=db_path, config=config)
    interest_chips = list(serialized.get("interest_chips") or [])
    format_chips = list(serialized.get("format_chips") or [])
    free_text = serialized["free_text"] or None
    user_vec = (
        build_demo_user_vector(
            interest_chips,
            free_text,
            embedder,
            config=config,
            format_chips=format_chips,
        )
        if embedder is not None
        else None
    )
    _, resolved_w = resolve_demo_weights("custom", serialized["weights"], config=config)

    return DemoUserProfile(
        user_id=serialized["user_id"],
        school=serialized.get("school_name"),
        cohort=serialized["cohort"],
        faculty=serialized.get("faculty"),
        interest_chips=interest_chips,
        format_chips=format_chips,
        free_text=free_text,
        user_vec=user_vec,
        home_campus=serialized["home_campus"],
        participated_event_ids=serialized["participated_event_ids"],
        current_by_group=serialized["current_by_group"],
        target_total=serialized["target_total"],
        target_by_group=serialized["target_by_group"],
        weight_preset="custom",
        weights=resolved_w,
    )


def load_recommendation_candidate_pool(
    *,
    fixtures_path: Path = DEFAULT_FIXTURES_PATH,
    classification_path: Path = DEFAULT_CLASSIFICATION_PATH,
    query_embeddings_path: Path = DEFAULT_QUERY_EMB_PATH,
    query_metadata_path: Path = DEFAULT_QUERY_META_PATH,
    embedder: Optional[BaseEmbedder] = None,
    use_rec_4field_embeddings: bool = False,
    rec_embeddings_path: Path = DEFAULT_REC_EMB_PATH,
    rec_metadata_path: Path = DEFAULT_REC_META_PATH,
) -> List[RecommendationCandidateInput]:
    """Load batch events from legacy JSON fixtures (or DB classification fallback when absent)."""
    if not classification_path.is_file() and DEFAULT_DB_PATH.is_file():
        cls_cfg_path = PROJECT_ROOT / "configs" / "classification_config.yaml"
        cls_by_eid: Dict[int, Dict[str, Any]] = {}
        if cls_cfg_path.is_file():
            from src.classification.pipeline.classification_pipeline import ClassificationPipeline

            db_res = ClassificationPipeline(cls_cfg_path, project_root=PROJECT_ROOT).run_from_database(
                db_path=DEFAULT_DB_PATH,
                write_back_db=False,
                write_output_files=False,
                embedder=embedder,
            )
            for rec in db_res.get("events") or []:
                if rec.get("event_id") is not None and isinstance(rec.get("classification"), dict):
                    cls_by_eid[int(rec["event_id"])] = dict(rec["classification"])
        return load_recommendation_candidate_pool_from_db(
            db_path=DEFAULT_DB_PATH,
            embedder=embedder if use_rec_4field_embeddings else None,
            classification_by_event_id=cls_by_eid or None,
            rec_embeddings_path=rec_embeddings_path,
            rec_metadata_path=rec_metadata_path,
            reuse_existing_embeddings=True,
        )

    fix_raw = json.loads(fixtures_path.read_text(encoding="utf-8"))
    fix_map: Dict[str, EventNormalized] = {
        str(rec["event_id"]): EventNormalized.from_dict(rec)
        for rec in (fix_raw.get("events") or [])
    }

    cls_records = json.loads(classification_path.read_text(encoding="utf-8"))

    # Hydrate `format` & `topic` into EventNormalized.metadata from raw classification records
    ordered_events: List[EventNormalized] = []
    ordered_cls: List[Dict[str, Any]] = []
    for rec in cls_records:
        pid = str(rec.get("post_id") or "").strip()
        if not pid:
            continue
        ev = fix_map.get(pid)
        if ev is None:
            ev = EventNormalized(
                event_id=pid,
                title=str(rec.get("title") or ""),
                description=str(rec.get("description") or ""),
                organizer=str(rec.get("organizer") or ""),
                start_datetime=rec.get("start_datetime"),
                end_datetime=rec.get("end_datetime"),
                reg_end_datetime=rec.get("reg_end_datetime"),
                online_mode=rec.get("online_mode"),
                is_online=rec.get("is_online"),
                location=rec.get("location"),
            )
        if "topic" not in ev.metadata:
            ev.metadata["topic"] = list(rec.get("topic") or rec.get("category") or ev.categories or [])
        if "format" not in ev.metadata:
            ev.metadata["format"] = list(rec.get("format") or [])
        ev.metadata["rec_embedding_text"] = build_recommendation_event_text(
            ev, include_prefix=True, passage_prefix=DEFAULT_REC_PASSAGE_PREFIX
        )
        ordered_events.append(ev)
        ordered_cls.append(dict(rec.get("classification") or {}))

    vecs_by_id: Dict[str, List[float]] = {}
    if use_rec_4field_embeddings and embedder is not None:
        fp = compute_events_fingerprint(cls_records)
        rec_set = generate_or_load_recommendation_embeddings(
            ordered_events,
            embedder=embedder,
            source_fingerprint=fp,
            embeddings_path=rec_embeddings_path,
            metadata_path=rec_metadata_path,
            reuse_existing=True,
        )
        for ev in ordered_events:
            v = rec_set.get_vector(ev.event_id)
            if v is not None:
                vecs_by_id[ev.event_id] = v
    elif query_embeddings_path.is_file() and query_metadata_path.is_file():
        q_arr = np.load(query_embeddings_path, mmap_mode="r")
        q_meta = json.loads(query_metadata_path.read_text(encoding="utf-8"))
        for row in q_meta.get("records") or []:
            pid = str(row.get("post_id") or "").strip()
            idx = int(row["embedding_row"])
            if pid and 0 <= idx < q_arr.shape[0]:
                vecs_by_id[pid] = [float(v) for v in q_arr[idx].tolist()]

    return [
        RecommendationCandidateInput(
            event=ev,
            classification=cls_obj,
            event_vec=vecs_by_id.get(ev.event_id),
        )
        for ev, cls_obj in zip(ordered_events, ordered_cls)
    ]


def _ordered_union(seq_a: Sequence[str], seq_b: Sequence[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for item in (*seq_a, *seq_b):
        s = str(item).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


_GLOBAL_ROUTE_MEMO: Dict[Tuple[str, str, str], Any] = {}
_GOOGLE_CAL_CACHE: Dict[Tuple[Any, ...], Tuple[float, Any]] = {}
_GOOGLE_CAL_TTL_SECONDS: float = 300.0


def _ensure_chip_vectors_cached(
    interest_chips: Sequence[str],
    embedder: BaseEmbedder,
    *,
    config: Dict[str, Any],
    chip_vec_cache: Dict[str, List[float]],
) -> None:
    chips_cfg = config.get("interest_chips") or {}
    pairs: List[Tuple[str, str]] = []
    for raw in dict.fromkeys(str(x).strip() for x in interest_chips if str(x).strip()):
        canon = resolve_interest_chip_id(raw, config)
        if canon and canon in chips_cfg:
            pairs.append((raw, canon))
    missing_canon = list(
        dict.fromkeys(canon for _, canon in pairs if canon not in chip_vec_cache)
    )
    if missing_canon:
        texts = [str(chips_cfg[cid]["text"]) for cid in missing_canon]
        encoded = embedder.encode_queries(texts)
        for cid, vec in zip(missing_canon, encoded):
            chip_vec_cache[cid] = l2_normalize(vec)
    for raw, canon in pairs:
        if raw != canon and raw not in chip_vec_cache:
            chip_vec_cache[raw] = list(chip_vec_cache[canon])


def _build_schedule_engine(
    payload: Dict[str, Any],
    *,
    profile: DemoUserProfile,
    candidates: Sequence[RecommendationCandidateInput],
    ref_now_dt: datetime,
    cfg: Dict[str, Any],
    db_user_dict: Optional[Dict[str, Any]] = None,
    calendar_token: Optional[Path] = None,
    required_window: Optional[Tuple[datetime, datetime]] = None,
) -> Tuple[ScheduleEngine, DemoScheduleProvider, Module4ScheduleContext, List[Module4WeeklyBusySlot], str]:
    """Construct Module 4 `ScheduleEngine` supporting presets, `.ics`, Google Calendar, and `CarRouting`."""
    sched_payload = payload.get("schedule")
    if isinstance(sched_payload, dict) and sched_payload:
        sched_provider = DemoScheduleProvider.from_demo_payload(sched_payload, config=cfg)
    else:
        sched_provider = DemoScheduleProvider.from_preset(profile.schedule_preset, config=cfg)

    base_ctx = sched_provider.get_schedule_context()
    m4_busy = [
        Module4BusyInterval(
            start_datetime=b.start_datetime,
            end_datetime=b.end_datetime,
            label=b.label,
            location=b.location,
            is_exam=b.is_exam,
        )
        for b in base_ctx.busy_intervals
    ]
    m4_weekly = [
        Module4WeeklyBusySlot(
            day_of_week=s.day_of_week,
            start_hour=s.start_hour,
            end_hour=s.end_hour,
            label=s.label,
            location=s.location,
            is_exam=s.is_exam,
            valid_from=s.valid_from,
            valid_until=s.valid_until,
        )
        for s in sched_provider.weekly_slots
    ]
    m4_flexible: List[Module4BusyInterval] = []
    if isinstance(sched_payload, dict):
        for raw_flex in sched_payload.get("flexible_intervals") or []:
            if raw_flex.get("start_datetime") and raw_flex.get("end_datetime"):
                m4_flexible.append(
                    Module4BusyInterval(
                        start_datetime=str(raw_flex["start_datetime"]),
                        end_datetime=str(raw_flex["end_datetime"]),
                        label=str(raw_flex.get("label") or ""),
                        location=raw_flex.get("location"),
                        is_exam=False,
                    )
                )
        ics_raw = sched_payload.get("ics_text")
        if isinstance(ics_raw, str) and ics_raw.strip():
            ics_ctx, ics_slots = parse_ics_schedule(ics_raw)
            for b in ics_ctx.busy_intervals:
                m4_busy.append(
                    Module4BusyInterval(
                        start_datetime=b.start_datetime,
                        end_datetime=b.end_datetime,
                        label=b.label,
                        location=b.location,
                        is_exam=b.is_exam,
                    )
                )
            for s in ics_slots:
                m4_weekly.append(
                    Module4WeeklyBusySlot(
                        day_of_week=s.day_of_week,
                        start_hour=s.start_hour,
                        end_hour=s.end_hour,
                        label=s.label,
                        location=s.location,
                        is_exam=s.is_exam,
                        valid_from=s.valid_from,
                        valid_until=s.valid_until,
                    )
                )

    schedule_context = Module4ScheduleContext(
        busy_intervals=m4_busy,
        exam_weeks=list(base_ctx.exam_weeks),
        default_travel_buffer_min=base_ctx.default_travel_buffer_min,
        weekly_slots=m4_weekly,
        flexible_intervals=m4_flexible,
    )
    if isinstance(sched_payload, dict) and sched_payload.get("calendar_items"):
        schedule_context = add_calendar_events(
            schedule_context,
            sched_payload["calendar_items"],
            exam_event_ids=sched_payload.get("calendar_exam_event_ids", ()),
            exclude_event_ids=sched_payload.get("calendar_excluded_event_ids", ()),
        )

    engine_cfg = dict(cfg)
    if isinstance(sched_payload, dict) and isinstance(sched_payload.get("travel_overrides"), dict):
        sched_sec = dict(engine_cfg.get("schedule") or {})
        campus_mins = dict(sched_sec.get("campus_travel_minutes") or {})
        for tk, tv in sched_payload["travel_overrides"].items():
            if tv is not None:
                campus_mins[str(tk)] = max(0, int(tv))
        sched_sec["campus_travel_minutes"] = campus_mins
        engine_cfg["schedule"] = sched_sec

    calendar_status = "local"
    if calendar_token is not None:
        schedule = ScheduleEngine(schedule_context, config=engine_cfg)
        windows = [
            window for item in candidates
            if (window := schedule._window(item.event)) and window[1] > ref_now_dt
        ]
        if required_window is not None:
            windows.append(required_window)
        if windows:
            options = sched_payload if isinstance(sched_payload, dict) else {}
            padding = timedelta(minutes=max(0, schedule_context.default_travel_buffer_min))
            first = (min(start for start, _ in windows) - padding).date()
            last = (max(end for _, end in windows) + padding).date()
            exam_ids = tuple(options.get("calendar_exam_event_ids", ()))
            excl_ids = tuple(options.get("calendar_excluded_event_ids", ()))
            cal_cache_key = None
            if isinstance(calendar_token, Mapping) and calendar_token.get("access_token"):
                cal_cache_key = (
                    str(calendar_token["access_token"])[-24:],
                    first.isoformat(),
                    last.isoformat(),
                    exam_ids,
                    excl_ids,
                )
            now_mono = time.monotonic()
            cached_cal = _GOOGLE_CAL_CACHE.get(cal_cache_key) if cal_cache_key is not None else None
            if cached_cal is not None and (now_mono - cached_cal[0]) < _GOOGLE_CAL_TTL_SECONDS:
                cached_busy, cached_flex = cached_cal[1]
                schedule_context = Module4ScheduleContext(
                    busy_intervals=[*schedule_context.busy_intervals, *cached_busy],
                    exam_weeks=list(schedule_context.exam_weeks),
                    default_travel_buffer_min=schedule_context.default_travel_buffer_min,
                    weekly_slots=list(schedule_context.weekly_slots),
                    flexible_intervals=[*schedule_context.flexible_intervals, *cached_flex],
                )
                calendar_status = "synced"
            else:
                try:
                    from src.schedule.oauth import load_calendar_service

                    before_busy_len = len(schedule_context.busy_intervals)
                    before_flex_len = len(schedule_context.flexible_intervals)
                    schedule_context = read_all_calendars(
                        load_calendar_service(calendar_token),
                        schedule_context,
                        time_min=datetime.combine(first, clock_time.min, schedule._tz),
                        time_max=datetime.combine(last + timedelta(days=1), clock_time.min, schedule._tz),
                        exam_event_ids=exam_ids,
                        exclude_event_ids=excl_ids,
                    )
                    if cal_cache_key is not None:
                        if len(_GOOGLE_CAL_CACHE) > 64:
                            _GOOGLE_CAL_CACHE.clear()
                        _GOOGLE_CAL_CACHE[cal_cache_key] = (
                            now_mono,
                            (
                                list(schedule_context.busy_intervals[before_busy_len:]),
                                list(schedule_context.flexible_intervals[before_flex_len:]),
                            ),
                        )
                    calendar_status = "synced"
                except (CalendarReadError, ImportError):
                    calendar_status = "unavailable"

    raw_router = CarRouting.from_environment()
    router_sig = str(getattr(raw_router, "cache_signature", "default"))

    def _memoized_route(origin: str, destination: str) -> Any:
        key = (router_sig, origin, destination)
        if key not in _GLOBAL_ROUTE_MEMO:
            if len(_GLOBAL_ROUTE_MEMO) > 2048:
                _GLOBAL_ROUTE_MEMO.clear()
            resolve = getattr(raw_router, "estimate", raw_router)
            _GLOBAL_ROUTE_MEMO[key] = resolve(origin, destination)
        return _GLOBAL_ROUTE_MEMO[key]

    home_address = (
        str(
            payload.get("home_address")
            or (sched_payload.get("home_address") if isinstance(sched_payload, dict) else "")
            or (db_user_dict.get("default_coordinate") if db_user_dict is not None else "")
            or ""
        ).strip()
        or None
    )
    schedule_engine = ScheduleEngine(
        schedule_context,
        weekly_slots=tuple(m4_weekly),
        config=engine_cfg,
        route_minutes=_memoized_route,
        home_address=home_address,
    )
    return schedule_engine, sched_provider, schedule_context, m4_weekly, calendar_status


def run_recommendation_demo(
    payload: Dict[str, Any],
    *,
    candidates: Sequence[RecommendationCandidateInput],
    sample_embeddings: np.ndarray,
    embedder: BaseEmbedder,
    credit_provider: Optional[CreditCalculatorProtocol] = None,
    db_path: Optional[Union[str, Path]] = None,
    config: Optional[Dict[str, Any]] = None,
    chip_vec_cache: Optional[Dict[str, List[float]]] = None,
    db: Any = None,
    calendar_token: Optional[Path] = None,
    profile_state: Optional[UserProfileState] = None,
    explainer: Optional[Explainer] = None,
) -> Dict[str, Any]:
    """Run full Recommendation pipeline (`SCH(U)` -> `CRD(U)` -> `RCM(U)` P5/P6/P7/P8 EXPLAIN) and return JSON dict."""
    t0 = time.perf_counter()
    cfg = config if config is not None else load_recommendation_config()
    pen_cfg = (cfg.get("scoring") or {}).get("penalty_mandatory") or {}
    resolved_db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH

    # 1. Resolve UserProfile: prefer real DB user record (`users` + `rubric`) when `db`/`db_path` is bound
    persona_id = str(payload.get("persona_id") or "").strip()
    req_user_id = str(payload.get("user_id") or "").strip()
    db_user_dict: Optional[Dict[str, Any]] = None
    has_db_binding = (db is not None) or (db_path is not None) or bool(payload.get("use_db_user", False))

    if persona_id in DEMO_PERSONAS:
        base = dict(DEMO_PERSONAS[persona_id])
    elif has_db_binding:
        lookup_uid = (
            req_user_id
            if req_user_id and req_user_id not in ("demo_user", "demo_sv_01") and req_user_id not in DEMO_PERSONAS
            else (persona_id if persona_id else None)
        )
        user_row = fetch_user_from_db(lookup_uid, db=db, db_path=resolved_db_path)
        if user_row is None and lookup_uid is not None:
            # Fallback to default first user in `users` table (e.g., 'U001')
            user_row = fetch_user_from_db(None, db=db, db_path=resolved_db_path)
        if user_row is not None:
            db_user_dict = _serialize_db_user_record(user_row, db=db, db_path=resolved_db_path, config=cfg)
            base = dict(db_user_dict)
        else:
            base = {}
    else:
        base = {}

    if credit_provider is None:
        credit_provider = CreditCalculator(
            db=db,
            db_path=resolved_db_path,
            enable_item_2_2_penalty_link=bool(pen_cfg.get("enable_item_2_2_penalty_link", False)),
        )

    def _pick(key: str, default: Any) -> Any:
        if key in payload and payload[key] is not None:
            return payload[key]
        if key in base:
            return base[key]
        return default

    default_chips = [] if db_user_dict is not None else ["ai_tech", "academic_nckh"]
    interest_chips = list(_pick("interest_chips", default_chips))
    format_chips = list(_pick("format_chips", []))
    free_text = _pick("free_text", "")
    default_preset = "custom" if db_user_dict is not None else "balanced"
    weight_preset_req = str(_pick("weight_preset", default_preset))
    custom_weights = payload.get("custom_weights") or payload.get("weights") or base.get("weights")
    resolved_preset, weights = resolve_demo_weights(
        weight_preset_req,
        custom_weights if weight_preset_req == "custom" else None,
        config=cfg,
    )
    clean_free_text = str(free_text or "").strip() or None

    resolved_chip_cache: Dict[str, List[float]] = (
        chip_vec_cache if chip_vec_cache is not None else {}
    )

    if profile_state is not None:
        if not interest_chips and profile_state.profile.interest_tags:
            interest_chips = list(profile_state.profile.interest_tags)
        if not format_chips and profile_state.format_chips:
            format_chips = list(profile_state.format_chips)
        if clean_free_text is None and profile_state.free_text:
            clean_free_text = profile_state.free_text

        resolved_preset = profile_state.weight_preset
        weights = profile_state.profile.weights
        declared_weights = profile_state.declared_weights
        weight_attribution = profile_state.weight_attribution
        u_learned = profile_state.u_learned
        u_declared = profile_state.u_declared
        u_free_text = profile_state.u_free_text
        blend_beta = UserProfileManager(embedder=embedder, config=cfg).compute_effective_blend_weight(
            profile_state.u_learned_accum
        )

        _ensure_chip_vectors_cached(
            interest_chips,
            embedder,
            config=cfg,
            chip_vec_cache=resolved_chip_cache,
        )
        if u_free_text is None and clean_free_text:
            ft_key = f"__free_text__:{clean_free_text}"
            if ft_key not in resolved_chip_cache:
                resolved_chip_cache[ft_key] = l2_normalize(embedder.encode_query(clean_free_text))
            u_free_text = resolved_chip_cache[ft_key]

        if profile_state.profile.user_vec is not None:
            user_vec: Optional[List[float]] = list(profile_state.profile.user_vec)
        else:
            user_vec = build_demo_user_vector(
                interest_chips,
                clean_free_text,
                embedder,
                config=cfg,
                chip_vec_cache=resolved_chip_cache,
                format_chips=format_chips,
            )

        hidden_event_ids = _ordered_union(
            profile_state.profile.hidden_event_ids,
            list(payload.get("hidden_event_ids") or []),
        )
        participated_event_ids = _ordered_union(
            profile_state.profile.participated_event_ids,
            list(payload.get("participated_event_ids") or []),
        )
        saved_event_ids = _ordered_union(
            profile_state.profile.saved_event_ids,
            list(payload.get("saved_event_ids") or []),
        )
        default_user_id = profile_state.profile.user_id
    else:
        declared_weights = weights
        weight_attribution = {}
        u_learned = None
        blend_beta = None
        if clean_free_text:
            ft_key = f"__free_text__:{clean_free_text}"
            if ft_key not in resolved_chip_cache:
                resolved_chip_cache[ft_key] = l2_normalize(embedder.encode_query(clean_free_text))
            u_free_text = resolved_chip_cache[ft_key]
        else:
            u_free_text = None
        user_vec = build_demo_user_vector(
            interest_chips,
            clean_free_text,
            embedder,
            config=cfg,
            chip_vec_cache=resolved_chip_cache,
            format_chips=format_chips,
        )
        u_declared = user_vec
        hidden_event_ids = list(payload.get("hidden_event_ids") or [])
        participated_event_ids = list(
            payload.get("participated_event_ids")
            if payload.get("participated_event_ids") is not None
            else (base.get("participated_event_ids") or [])
        )
        saved_event_ids = list(payload.get("saved_event_ids") or [])
        default_user_id = persona_id or "demo_sv_01"

    pref_raw = _pick("pref_hours", [8.0, 21.0])
    pref_hours = (float(pref_raw[0]), float(pref_raw[1])) if len(pref_raw) == 2 else (8.0, 21.0)

    max_budget_raw = _pick("max_budget_vnd", 30000)
    max_budget_vnd = None if max_budget_raw in ("", None) else max(0, int(max_budget_raw))

    max_travel_raw = _pick("max_travel_min", 45)
    max_travel_min = None if max_travel_raw in ("", None) else max(0, int(max_travel_raw))

    current_by_group_raw = _pick(
        "current_by_group",
        {"C1": 22.0, "C2": 15.0, "C3": 10.0, "C4": 10.0, "C5": 0.0},
    )
    current_by_group = {k: max(0.0, float(v)) for k, v in dict(current_by_group_raw).items()}
    target_total = float(_pick("target_total", 85.0))
    target_by_group_raw = _pick("target_by_group", {}) or {}
    target_by_group = {
        k: max(0.0, float(v)) for k, v in dict(target_by_group_raw).items() if v is not None
    }

    ref_now_str = str(_pick("reference_now", "2026-10-01T08:00:00+07:00"))
    ref_now_dt = parse_reference_now(ref_now_str)

    resolved_uid = (
        default_user_id
        if profile_state is not None
        else (
            db_user_dict["user_id"]
            if (db_user_dict is not None and req_user_id in ("", "demo_user", "demo_sv_01"))
            else str(_pick("user_id", default_user_id))
        )
    )

    profile = DemoUserProfile(
        user_id=resolved_uid,
        cohort=str(_pick("cohort", "")).strip() or None,
        faculty=str(_pick("faculty", "")).strip() or None,
        class_id=str(_pick("class_id", "")).strip() or None,
        interest_chips=interest_chips,
        format_chips=format_chips,
        free_text=clean_free_text,
        user_vec=user_vec,
        home_campus=str(_pick("home_campus", "cs1_nvc")).strip() or None,
        max_travel_min=max_travel_min,
        strict_max_travel=bool(_pick("strict_max_travel", True)),
        max_budget_vnd=max_budget_vnd,
        pref_hours=pref_hours,
        participated_event_ids=participated_event_ids,
        hidden_event_ids=hidden_event_ids,
        credit_preset=str(_pick("credit_preset", "mid_semester")),
        current_by_group=current_by_group,
        target_total=target_total,
        target_by_group=target_by_group,
        schedule_preset=str(_pick("schedule_preset", "light_schedule")),
        weight_preset=resolved_preset,
        weights=weights,
        reference_now=ref_now_dt.isoformat(),
    )

    # 2. Build Module 4 ScheduleEngine (supporting presets, custom slots, .ics, Google Calendar, & routing)
    schedule_engine, sched_provider, schedule_context, m4_weekly, calendar_status = (
        _build_schedule_engine(
            payload,
            profile=profile,
            candidates=candidates,
            ref_now_dt=ref_now_dt,
            cfg=cfg,
            db_user_dict=db_user_dict,
            calendar_token=calendar_token,
        )
    )

    # 3. Build Demo Module 6 ledger & shortfall
    ledger = credit_provider.build_ledger_from_group_totals(
        profile.current_by_group,
        target_total=profile.target_total,
        target_by_group=profile.target_by_group or None,
    )
    ledger_eval = credit_provider.evaluate_ledger(ledger)
    shortfall = credit_provider.compute_group_shortfall(ledger)

    # 4. Prepare candidate pool (+ optional synthetic 6.4 mandatory event for testing Penalty)
    active_candidates = list(candidates)
    include_mandatory = bool(_pick("include_mandatory_demo", False))
    if include_mandatory:
        shcd_ev, shcd_cls = create_mandatory_shcd_demo_event(ref_now_dt)
        shcd_ev.metadata["topic"] = ["Orientation", "Mandatory"]
        shcd_ev.metadata["format"] = ["Sinh hoạt công dân"]
        shcd_body = build_recommendation_event_text(shcd_ev, include_prefix=False)
        shcd_ev.metadata["rec_embedding_text"] = f"{DEFAULT_REC_PASSAGE_PREFIX}{shcd_body}"
        shcd_vec = l2_normalize(embedder.encode_passage(shcd_body))
        active_candidates.append(
            RecommendationCandidateInput(
                event=shcd_ev,
                classification=shcd_cls,
                event_vec=shcd_vec,
            )
        )

    # Build event_lookup across ALL active_candidates before P5 filter (§12 item 2)
    event_lookup: Dict[str, Tuple[str, Optional[List[float]]]] = {
        c.event.event_id: (c.event.title, c.event_vec)
        for c in active_candidates
    }

    # 5. Run P5 Hard Filter (PREDICTED-only + 8 rules)
    hard_filter = HardConstraintFilter(config=cfg)
    filter_report = hard_filter.filter_candidates(
        active_candidates,
        profile=profile,
        schedule_provider=schedule_engine,
        credit_provider=credit_provider,
        ledger=ledger,
        reference_now=ref_now_dt,
    )

    # 6. Run P6 Multi-Criteria Scoring (+ ScoreTrace with C4 multi-source Interest)
    interest_mode_override = payload.get("interest_calibration_mode")
    scorer = MultiCriteriaScorer(config=cfg)
    scored_candidates, cal_range = scorer.score_candidates(
        filter_report.eligible,
        profile=profile,
        schedule_provider=schedule_engine,
        credit_provider=credit_provider,
        shortfall=shortfall,
        sample_embeddings=sample_embeddings,
        reference_now=ref_now_dt,
        interest_mode_override=interest_mode_override,
        chip_vec_cache=resolved_chip_cache,
        u_learned=u_learned,
        u_free_text=u_free_text,
        u_declared=u_declared,
        blend_beta=blend_beta,
        saved_event_ids=saved_event_ids,
        participated_event_ids=profile.participated_event_ids,
        event_lookup=event_lookup,
    )

    # 7. Run P7 List Selection via MMR (+ 1 Exploration Slot; CP-SAT deferred)
    mmr_overrides: Dict[str, Any] = {}
    if isinstance(payload.get("mmr"), dict):
        mmr_overrides.update(payload["mmr"])
    flat_mmr_map = {
        "mmr_enabled": "enabled",
        "top_n": "top_n",
        "mmr_top_n": "top_n",
        "mmr_lambda": "lambda_param",
        "mmr_alpha_semantic": "alpha_semantic",
        "mmr_cosine_rescale_mode": "cosine_rescale_mode",
        "mmr_enable_exploration_slot": "enable_exploration_slot",
        "mmr_pin_mandatory": "pin_mandatory",
    }
    for flat_k, target_k in flat_mmr_map.items():
        if flat_k in payload and payload[flat_k] is not None:
            mmr_overrides[target_k] = payload[flat_k]

    selector = MMRSelector(config=cfg)
    mmr_result = selector.select(scored_candidates, overrides=mmr_overrides or None)

    ranked_dicts = []
    for idx, sc in enumerate(scored_candidates, start=1):
        d = sc.to_dict()
        d["rank"] = idx
        ranked_dicts.append(d)

    selected_dicts = [sc.to_dict() for sc in mmr_result.selected]
    dropped_dicts = [d.to_dict() for d in filter_report.dropped]

    # 8. Run P8 EXPLAIN v3.1 (Tier 1 Banner + Tier 2/3 on selected_events + P5 Why not?)
    explain_cfg = cfg.get("explain") or {}
    active_explainer = explainer
    if active_explainer is None and bool(explain_cfg.get("enabled", True)):
        active_explainer = Explainer(explain_config=explain_cfg)

    explanation_payload: Optional[Dict[str, Any]] = None
    why_not_summary: Optional[Dict[str, Any]] = None
    if active_explainer is not None:
        presets_cfg = cfg.get("weight_presets") or {}
        preset_meta = presets_cfg.get(resolved_preset)
        if isinstance(preset_meta, dict) and preset_meta.get("label"):
            preset_label = str(preset_meta["label"])
        elif resolved_preset == "custom":
            preset_label = "Tùy chỉnh"
        else:
            preset_label = str(resolved_preset)

        list_expl = active_explainer.explain_list(
            mmr_result.selected,
            current_weights=weights,
            declared_weights=declared_weights,
            weight_preset=resolved_preset,
            preset_label=preset_label,
            weight_attribution=weight_attribution,
        )
        explanation_payload = list_expl.to_dict()
        for sel_dict in selected_dicts:
            eid = str(sel_dict.get("event_id") or "")
            ev_expl = list_expl.events.get(eid)
            if ev_expl is not None:
                sel_dict["explanation"] = ev_expl.to_dict()

        why_not_map, why_not_summary = active_explainer.explain_why_not(
            filter_report.dropped,
            eligible_count=len(filter_report.eligible),
        )
        for drop_dict in dropped_dicts:
            eid = str(drop_dict.get("event_id") or "")
            wn = why_not_map.get(eid)
            if wn is not None:
                drop_dict["why_not"] = [item.to_dict() for item in wn.items]

    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    provider_name = type(credit_provider).__name__
    rule_ver = str(getattr(credit_provider, "rule_version", "drl2025-mvp-v1"))
    m6_state = {
        "provider": provider_name,
        "rule_version": rule_ver,
        "group_caps": credit_provider.group_caps,
        "current_by_group": ledger_eval.capped_by_group,
        "remaining_cap_by_group": ledger_eval.remaining_cap_by_group,
        "target_gap_by_group": shortfall.target_gap_by_group,
        "current_total": ledger_eval.total_score,
        "target_total": shortfall.target_total,
    }

    return {
        "elapsed_ms": round(elapsed_ms, 2),
        "module6_provider": provider_name,
        "module6_rule_version": rule_ver,
        "pipeline_summary": {
            "total_batch_events": filter_report.total_input,
            "predicted_events_entered_p5": filter_report.predicted_input,
            "excluded_not_predicted": filter_report.excluded_not_predicted,
            "excluded_status_counts": filter_report.excluded_status_counts,
            "eligible_after_p5": len(filter_report.eligible),
            "dropped_by_p5": len(filter_report.dropped),
            "selected_by_p7_mmr": len(selected_dicts),
            "drop_reason_counts": filter_report.reason_counts,
            "include_mandatory_demo": include_mandatory,
            "reference_now": ref_now_dt.isoformat(),
        },
        "profile_used": profile.to_dict(),
        "module6_state": m6_state,
        "demo_module6_state": dict(m6_state),
        "demo_module4_state": {
            "engine": "src.schedule.ScheduleEngine",
            "preset_id": sched_provider.preset_id,
            "weekly_slots_count": len(m4_weekly),
            "busy_intervals_count": len(schedule_context.busy_intervals),
            "calendar_status": calendar_status,
            "flexible_intervals_count": len(schedule_context.flexible_intervals),
            "exam_weeks": [list(p) for p in schedule_context.exam_weeks],
            "default_travel_buffer_min": schedule_context.default_travel_buffer_min,
        },
        "interest_calibration": {
            **cal_range.to_dict(),
            "event_embedding_fields": list(REC_EMBEDDING_FIELDS),
            "event_embedding_prefix": DEFAULT_REC_PASSAGE_PREFIX,
        },
        "mmr_selection": mmr_result.to_summary_dict(),
        "explanation": explanation_payload,
        "why_not_summary": why_not_summary,
        "selected_events": selected_dicts,
        "ranked_events": ranked_dicts,
        "dropped_events": dropped_dicts,
    }


_POSTGRES_URL_PREFIXES = (
    "postgresql://",
    "postgres://",
    "postgresql+psycopg://",
    "postgresql+psycopg2://",
)

_PLANNER_REQUEST_KEYS = frozenset(
    {
        "week_start",
        "weekly_target",
        "mode",
        "max_events_k",
        "max_optional_k",
        "max_budget_vnd",
        "reference_now",
    }
)
_PLANNER_IGNORED_PAYLOAD_KEYS = frozenset(
    {"pinned_event_ids", "confirmed_event_ids", "interested_event_ids"}
)


_RO_JSON_LIST_FIELDS: Dict[str, Tuple[str, ...]] = {
    "events": ("keywords", "target_audience", "topic", "format", "images_url"),
    "users": ("weights", "credits", "preferred_topics", "preferred_formats"),
    "rubric": ("max_credit",),
}


def _is_postgres_env() -> bool:
    return os.environ.get("DRL_DATABASE_URL", "").strip().lower().startswith(_POSTGRES_URL_PREFIXES)


class _ReadOnlySQLiteAdapter:
    """Minimal read-only sqlite3 adapter matching `DRLDatabaseManager.fetch_all` / `fetch_one`.

    Allows querying an explicit SQLite `db_path` (e.g. a temp database in tests)
    without mutating or colliding with the process-wide `DRLDatabaseManager` singleton.
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.is_postgres = False
        self.is_sqlite = True

    @staticmethod
    def _decode_row(row: sqlite3.Row, table: Optional[str]) -> Dict[str, Any]:
        out = dict(row)
        for field in _RO_JSON_LIST_FIELDS.get(table or "", ()):
            raw = out.get(field)
            if isinstance(raw, str):
                s = raw.strip()
                if s:
                    try:
                        parsed = json.loads(s)
                        if isinstance(parsed, list):
                            out[field] = parsed
                    except json.JSONDecodeError:
                        pass
                else:
                    out[field] = []
        return out

    def fetch_all(
        self,
        query: str,
        params: Sequence[Any] = (),
        *,
        table: Optional[str] = None,
        fallback: Any = None,
    ) -> List[Dict[str, Any]]:
        if not self.db_path.is_file():
            return list(fallback) if fallback is not None else []
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(query, params).fetchall()
            return [self._decode_row(r, table) for r in rows]
        except sqlite3.OperationalError:
            return list(fallback) if fallback is not None else []
        finally:
            conn.close()

    def fetch_one(
        self,
        query: str,
        params: Sequence[Any] = (),
        *,
        table: Optional[str] = None,
        fallback: Any = None,
    ) -> Optional[Dict[str, Any]]:
        rows = self.fetch_all(query, params, table=table, fallback=None)
        return rows[0] if rows else fallback


def _resolve_readonly_db_handle(
    *,
    db: Any = None,
    db_path: Optional[Union[str, Path]] = None,
) -> Any:
    """Resolve a DB manager or read-only SQLite adapter without mutating the singleton."""
    if db is not None:
        return db

    from database.drl_db_manager import DRLDatabaseManager, get_drl_db

    inst = DRLDatabaseManager._instance
    if db_path is None:
        if inst is not None:
            return inst
        if _is_postgres_env():
            return get_drl_db()
        return _ReadOnlySQLiteAdapter(DEFAULT_DB_PATH)

    if isinstance(db_path, str) and db_path.strip().lower().startswith(_POSTGRES_URL_PREFIXES):
        return get_drl_db(db_path=db_path)

    target_path = Path(db_path)
    if inst is not None and inst.is_sqlite:
        try:
            if inst.db_path.resolve() == target_path.resolve():
                return inst
        except OSError:
            pass
    return _ReadOnlySQLiteAdapter(target_path)


def _fetch_subscriptions_safe(
    user_id: str,
    *,
    db: Any = None,
    db_path: Optional[Union[str, Path]] = None,
) -> List[Dict[str, Any]]:
    """Fetch `event_subscription` rows for `user_id` via `fetch_user_subscriptions_from_db`."""
    uid = str(user_id or "").strip()
    if not uid:
        return []
    if db is not None:
        return fetch_user_subscriptions_from_db(uid, db=db)

    if fetch_user_subscriptions_from_db is not _DEFAULT_FETCH_USER_SUBSCRIPTIONS:
        return fetch_user_subscriptions_from_db(uid, db_path=db_path or DEFAULT_DB_PATH)

    from database.drl_db_manager import DRLDatabaseManager

    inst = DRLDatabaseManager._instance
    if db_path is None:
        if inst is not None and inst.is_postgres:
            return fetch_user_subscriptions_from_db(uid, db=inst)
        env_url = os.environ.get("DRL_DATABASE_URL", "").strip().lower()
        if env_url.startswith(_POSTGRES_URL_PREFIXES):
            return fetch_user_subscriptions_from_db(uid)

    resolved_path = db_path if db_path is not None else DEFAULT_DB_PATH
    if isinstance(resolved_path, str) and resolved_path.strip().lower().startswith(
        _POSTGRES_URL_PREFIXES
    ):
        return fetch_user_subscriptions_from_db(uid, db_path=resolved_path)

    target_path = Path(resolved_path)
    if inst is not None and inst.is_sqlite:
        try:
            if inst.db_path.resolve() == target_path.resolve():
                return fetch_user_subscriptions_from_db(uid, db=inst)
        except OSError:
            pass
    elif inst is None:
        try:
            if target_path.resolve() == DEFAULT_DB_PATH.resolve():
                return fetch_user_subscriptions_from_db(uid, db_path=target_path)
        except OSError:
            pass

    return fetch_user_subscriptions_from_db(
        uid,
        db=_ReadOnlySQLiteAdapter(target_path),
        db_path=target_path,
    )


def _format_db_event_id(raw_event_id: Any) -> str:
    text = str(raw_event_id).strip()
    return text if text.startswith("db_") else f"db_{text}"


def _parse_planner_int(val: Any, default: Optional[int]) -> Any:
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val
    try:
        return int(val)
    except (TypeError, ValueError):
        return val


def run_weekly_planner(
    payload: Dict[str, Any],
    *,
    candidates: Sequence[RecommendationCandidateInput],
    sample_embeddings: np.ndarray,
    embedder: BaseEmbedder,
    credit_provider: Optional[CreditCalculatorProtocol] = None,
    config: Optional[Dict[str, Any]] = None,
    chip_vec_cache: Optional[Dict[str, List[float]]] = None,
    profile_state: Optional[UserProfileState] = None,
    db: Any = None,
    db_path: Optional[Union[str, Path]] = None,
    confirmed_event_ids: Optional[Sequence[str]] = None,
    planner: Optional[WeeklySchedulePlanner] = None,
    calendar_token: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run P7 Weekly Planner pipeline (`P4 -> SCH(U)/M4 -> CRD(U)/M6 -> P5 -> P6 -> P7 Planner`).

    Strictly independent of P7 MMR and P8 Explain (`D-P7P-16`), hydrates real DB
    user profile & `event_subscription` (`D-P7P-7`), supports `.ics` / Google
    Calendar / `CarRouting` via `ScheduleEngine`, and keeps P5 single-event
    `profile.max_budget_vnd` separate from Planner weekly `planner.max_budget_vnd`
    (`D-P7P-14`).
    """
    t0 = time.perf_counter()
    cfg = config if config is not None else load_recommendation_config()
    pen_cfg = (cfg.get("scoring") or {}).get("penalty_mandatory") or {}
    resolved_db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH

    # 1. Resolve UserProfile (preferring DEMO_PERSONAS if named, else real DB user when bound)
    persona_id = str(payload.get("persona_id") or "").strip()
    req_user_id = str(payload.get("user_id") or "").strip()
    db_user_dict: Optional[Dict[str, Any]] = None
    use_db_user_flag = bool(payload.get("use_db_user", False))
    has_db_binding = (
        (db is not None)
        or (db_path is not None)
        or use_db_user_flag
        or _is_postgres_env()
    )

    if persona_id in DEMO_PERSONAS:
        base = dict(DEMO_PERSONAS[persona_id])
    elif has_db_binding:
        resolved_db = _resolve_readonly_db_handle(db=db, db_path=db_path)
        lookup_uid = (
            req_user_id
            if req_user_id and req_user_id not in ("demo_user", "demo_sv_01") and req_user_id not in DEMO_PERSONAS
            else (persona_id if persona_id else None)
        )
        user_row = fetch_user_from_db(lookup_uid, db=resolved_db, db_path=resolved_db_path)
        if user_row is None and (use_db_user_flag or lookup_uid is None):
            user_row = fetch_user_from_db(None, db=resolved_db, db_path=resolved_db_path)
        if user_row is not None:
            db_user_dict = _serialize_db_user_record(
                user_row,
                db=resolved_db,
                db_path=resolved_db_path,
                config=cfg,
            )
            base = dict(db_user_dict)
        else:
            base = {}
    else:
        base = {}

    if credit_provider is None:
        if db is not None or use_db_user_flag:
            credit_provider = CreditCalculator(
                db=db,
                db_path=resolved_db_path,
                enable_item_2_2_penalty_link=bool(pen_cfg.get("enable_item_2_2_penalty_link", False)),
            )
        else:
            credit_provider = DemoCreditProvider(
                enable_item_2_2_penalty_link=bool(pen_cfg.get("enable_item_2_2_penalty_link", False))
            )

    def _pick(key: str, default: Any) -> Any:
        if key in payload and payload[key] is not None:
            return payload[key]
        if key in base:
            return base[key]
        return default

    default_chips = [] if db_user_dict is not None else ["ai_tech", "academic_nckh"]
    if "interest_chips" in payload and payload["interest_chips"] is not None:
        interest_chips = list(payload["interest_chips"])
    elif "interest_chips" in base:
        interest_chips = list(base["interest_chips"])
    elif profile_state is not None and profile_state.profile.interest_tags:
        interest_chips = list(profile_state.profile.interest_tags)
    else:
        interest_chips = default_chips

    if "format_chips" in payload and payload["format_chips"] is not None:
        format_chips = list(payload["format_chips"])
    elif "format_chips" in base:
        format_chips = list(base["format_chips"])
    elif profile_state is not None and profile_state.format_chips:
        format_chips = list(profile_state.format_chips)
    else:
        format_chips = []

    if "free_text" in payload and payload["free_text"] is not None:
        free_text = payload["free_text"]
    elif "free_text" in base:
        free_text = base["free_text"]
    elif profile_state is not None and profile_state.free_text:
        free_text = profile_state.free_text
    else:
        free_text = ""
    clean_free_text = str(free_text or "").strip() or None

    resolved_chip_cache: Dict[str, List[float]] = (
        chip_vec_cache if chip_vec_cache is not None else {}
    )

    if profile_state is not None:
        if not interest_chips and profile_state.profile.interest_tags:
            interest_chips = list(profile_state.profile.interest_tags)
        if not format_chips and profile_state.format_chips:
            format_chips = list(profile_state.format_chips)
        if clean_free_text is None and profile_state.free_text:
            clean_free_text = profile_state.free_text

        resolved_preset = profile_state.weight_preset
        weights = profile_state.profile.weights
        u_learned = profile_state.u_learned
        u_declared = profile_state.u_declared
        u_free_text = profile_state.u_free_text
        blend_beta = UserProfileManager(embedder=embedder, config=cfg).compute_effective_blend_weight(
            profile_state.u_learned_accum
        )

        _ensure_chip_vectors_cached(
            interest_chips,
            embedder,
            config=cfg,
            chip_vec_cache=resolved_chip_cache,
        )
        if u_free_text is None and clean_free_text:
            ft_key = f"__free_text__:{clean_free_text}"
            if ft_key not in resolved_chip_cache:
                resolved_chip_cache[ft_key] = l2_normalize(embedder.encode_query(clean_free_text))
            u_free_text = resolved_chip_cache[ft_key]

        if profile_state.profile.user_vec is not None:
            user_vec: Optional[List[float]] = list(profile_state.profile.user_vec)
        else:
            user_vec = build_demo_user_vector(
                interest_chips,
                clean_free_text,
                embedder,
                config=cfg,
                chip_vec_cache=resolved_chip_cache,
                format_chips=format_chips,
            )

        hidden_event_ids = _ordered_union(
            profile_state.profile.hidden_event_ids,
            list(payload.get("hidden_event_ids") or []),
        )
        participated_event_ids = _ordered_union(
            profile_state.profile.participated_event_ids,
            list(payload.get("participated_event_ids") or []),
        )
        saved_event_ids = _ordered_union(
            profile_state.profile.saved_event_ids,
            list(payload.get("saved_event_ids") or []),
        )
        default_user_id = profile_state.profile.user_id
    else:
        default_preset = "custom" if db_user_dict is not None else "balanced"
        weight_preset_req = str(_pick("weight_preset", default_preset))
        custom_weights = payload.get("custom_weights") or payload.get("weights") or base.get("weights")
        resolved_preset, weights = resolve_demo_weights(
            weight_preset_req,
            custom_weights if weight_preset_req == "custom" else None,
            config=cfg,
        )
        u_learned = None
        blend_beta = None
        if clean_free_text:
            ft_key = f"__free_text__:{clean_free_text}"
            if ft_key not in resolved_chip_cache:
                resolved_chip_cache[ft_key] = l2_normalize(embedder.encode_query(clean_free_text))
            u_free_text = resolved_chip_cache[ft_key]
        else:
            u_free_text = None
        user_vec = build_demo_user_vector(
            interest_chips,
            clean_free_text,
            embedder,
            config=cfg,
            chip_vec_cache=resolved_chip_cache,
            format_chips=format_chips,
        )
        u_declared = user_vec
        hidden_event_ids = list(payload.get("hidden_event_ids") or [])
        participated_event_ids = list(
            payload.get("participated_event_ids")
            if payload.get("participated_event_ids") is not None
            else (base.get("participated_event_ids") or [])
        )
        saved_event_ids = list(payload.get("saved_event_ids") or [])
        default_user_id = persona_id or "demo_sv_01"

    resolved_user_id = (
        default_user_id
        if profile_state is not None
        else (
            db_user_dict["user_id"]
            if (db_user_dict is not None and req_user_id in ("", "demo_user", "demo_sv_01"))
            else str(_pick("user_id", default_user_id))
        )
    )

    # Hydrate `event_subscription` rows for `user_id` (D-P7P-7, D-P7P-20):
    # - status == 'done' -> merge into participated_event_ids (P5 F1)
    # - status in ('registered', 'in_progress') -> confirmed_event_ids (C_user)
    # - status == 'interested' -> interested_event_ids (I_user)
    subs = _fetch_subscriptions_safe(resolved_user_id, db=db, db_path=db_path)
    db_done_ids: List[str] = []
    db_confirmed_ids: List[str] = []
    db_interested_ids: List[str] = []
    for sub in subs:
        raw_eid = sub.get("event_id")
        if raw_eid is None:
            continue
        st = str(sub.get("status") or "").strip().lower()
        eid_str = _format_db_event_id(raw_eid)
        if st == "done":
            db_done_ids.append(eid_str)
        elif st in ("registered", "in_progress"):
            db_confirmed_ids.append(eid_str)
        elif st == "interested":
            db_interested_ids.append(eid_str)

    resolved_confirmed_ids = _ordered_union(
        db_confirmed_ids,
        [str(x) for x in (confirmed_event_ids or ())],
    )
    confirmed_id_set = set(resolved_confirmed_ids)
    participated_event_ids = [
        eid
        for eid in _ordered_union(participated_event_ids, db_done_ids)
        if eid not in confirmed_id_set
    ]

    pref_raw = _pick("pref_hours", [8.0, 21.0])
    pref_hours = (float(pref_raw[0]), float(pref_raw[1])) if len(pref_raw) == 2 else (8.0, 21.0)

    # D-P7P-14: profile.max_budget_vnd (P5 F6 single-event filter) is strictly independent
    # of planner.max_budget_vnd (Planner weekly total budget B).
    if "max_budget_vnd" in payload:
        max_budget_raw = payload["max_budget_vnd"]
    elif "max_budget_vnd" in base:
        max_budget_raw = base["max_budget_vnd"]
    elif profile_state is not None and profile_state.profile.max_budget_vnd is not None:
        max_budget_raw = profile_state.profile.max_budget_vnd
    else:
        max_budget_raw = 30000
    max_budget_vnd = None if max_budget_raw in ("", None) else max(0, int(max_budget_raw))

    if "max_travel_min" in payload:
        max_travel_raw = payload["max_travel_min"]
    elif "max_travel_min" in base:
        max_travel_raw = base["max_travel_min"]
    elif profile_state is not None and profile_state.profile.max_travel_min is not None:
        max_travel_raw = profile_state.profile.max_travel_min
    else:
        max_travel_raw = 45
    max_travel_min = None if max_travel_raw in ("", None) else max(0, int(max_travel_raw))

    current_by_group_raw = _pick(
        "current_by_group",
        {"C1": 22.0, "C2": 15.0, "C3": 10.0, "C4": 10.0, "C5": 0.0},
    )
    current_by_group = {k: max(0.0, float(v)) for k, v in dict(current_by_group_raw).items()}

    if "target_total" in payload and payload["target_total"] is not None:
        target_total = float(payload["target_total"])
    elif "target_total" in base:
        target_total = float(base["target_total"])
    elif profile_state is not None:
        target_total = float(profile_state.profile.target_total)
    else:
        target_total = 85.0

    if "target_by_group" in payload and payload["target_by_group"] is not None:
        target_by_group_raw = payload["target_by_group"]
    elif "target_by_group" in base:
        target_by_group_raw = base["target_by_group"]
    elif profile_state is not None and profile_state.profile.target_by_group:
        target_by_group_raw = profile_state.profile.target_by_group
    else:
        target_by_group_raw = {}
    target_by_group = {
        k: max(0.0, float(v)) for k, v in dict(target_by_group_raw or {}).items() if v is not None
    }

    planner_payload: Dict[str, Any] = (
        dict(payload["planner"]) if isinstance(payload.get("planner"), dict) else {}
    )
    resolved_interested_ids = _ordered_union(
        db_interested_ids,
        [
            *(
                str(x).strip()
                for x in (payload.get("interested_event_ids") or ())
                if str(x).strip()
            ),
            *(
                str(x).strip()
                for x in (planner_payload.get("interested_event_ids") or ())
                if str(x).strip()
            ),
        ],
    )
    if "reference_now" in payload and payload["reference_now"] not in (None, ""):
        ref_now_str = str(payload["reference_now"])
    elif "reference_now" in planner_payload and planner_payload["reference_now"] not in (None, ""):
        ref_now_str = str(planner_payload["reference_now"])
    elif use_db_user_flag:
        ref_now_str = datetime.now(timezone(timedelta(hours=7))).isoformat()
    elif "reference_now" in base and base["reference_now"] not in (None, ""):
        ref_now_str = str(base["reference_now"])
    else:
        ref_now_str = "2026-10-01T08:00:00+07:00"
    ref_now_dt = parse_reference_now(ref_now_str)

    cohort_val = (
        str(_pick("cohort", "")).strip()
        or (profile_state.profile.cohort if profile_state is not None else None)
        or None
    )
    faculty_val = (
        str(_pick("faculty", "")).strip()
        or (profile_state.profile.faculty if profile_state is not None else None)
        or None
    )
    class_id_val = (
        str(_pick("class_id", "")).strip()
        or (profile_state.profile.class_id if profile_state is not None else None)
        or None
    )

    profile = DemoUserProfile(
        user_id=resolved_user_id,
        cohort=cohort_val,
        faculty=faculty_val,
        class_id=class_id_val,
        interest_chips=interest_chips,
        format_chips=format_chips,
        free_text=clean_free_text,
        user_vec=user_vec,
        home_campus=str(_pick("home_campus", "cs1_nvc")).strip() or None,
        max_travel_min=max_travel_min,
        strict_max_travel=bool(_pick("strict_max_travel", True)),
        max_budget_vnd=max_budget_vnd,
        pref_hours=pref_hours,
        participated_event_ids=participated_event_ids,
        hidden_event_ids=hidden_event_ids,
        credit_preset=str(_pick("credit_preset", "mid_semester")),
        current_by_group=current_by_group,
        target_total=target_total,
        target_by_group=target_by_group,
        schedule_preset=str(_pick("schedule_preset", "light_schedule")),
        weight_preset=resolved_preset,
        weights=weights,
        reference_now=ref_now_dt.isoformat(),
    )

    raw_week_start = (
        planner_payload["week_start"]
        if "week_start" in planner_payload
        else payload.get("week_start")
    )
    week_start_val = (
        str(raw_week_start).strip()
        if raw_week_start not in (None, "")
        else None
    )
    plan_window: Optional[Tuple[datetime, datetime]] = None
    try:
        tz_utc7 = timezone(timedelta(hours=7))
        if week_start_val:
            ws_date = datetime.strptime(week_start_val[:10], "%Y-%m-%d").date()
        else:
            ref_d = ref_now_dt.astimezone(tz_utc7).date()
            ws_date = ref_d - timedelta(days=ref_d.weekday())
        ws_dt = datetime.combine(ws_date, clock_time.min, tz_utc7)
        plan_window = (ws_dt, ws_dt + timedelta(days=7))
    except (TypeError, ValueError):
        plan_window = None

    # 2. Build Module 4 ScheduleEngine (presets, custom slots, .ics, Google Calendar, & CarRouting)
    schedule_engine, sched_provider, schedule_context, m4_weekly, calendar_status = (
        _build_schedule_engine(
            payload,
            profile=profile,
            candidates=candidates,
            ref_now_dt=ref_now_dt,
            cfg=cfg,
            db_user_dict=db_user_dict,
            calendar_token=calendar_token,
            required_window=plan_window,
        )
    )

    # 3. Build Module 6 ledger & shortfall (respecting DB school rubric group_caps if present)
    ledger = credit_provider.build_ledger_from_group_totals(
        profile.current_by_group,
        target_total=profile.target_total,
        target_by_group=profile.target_by_group or None,
    )
    ledger_eval = credit_provider.evaluate_ledger(ledger)
    shortfall = credit_provider.compute_group_shortfall(ledger)
    if db_user_dict is not None and isinstance(db_user_dict.get("group_caps"), dict):
        custom_caps = {
            k: float(v)
            for k, v in db_user_dict["group_caps"].items()
            if v is not None
        }
        if custom_caps:
            merged_curr = {
                grp: min(
                    custom_caps.get(grp, credit_provider.group_caps.get(grp, 0.0)),
                    max(0.0, float(profile.current_by_group.get(grp, 0.0))),
                )
                for grp in ("C1", "C2", "C3", "C4", "C5")
            }
            merged_rem = {
                grp: max(
                    0.0,
                    custom_caps.get(grp, credit_provider.group_caps.get(grp, 0.0)) - merged_curr[grp],
                )
                for grp in ("C1", "C2", "C3", "C4", "C5")
            }
            merged_gap = {
                grp: max(
                    0.0,
                    min(
                        custom_caps.get(grp, credit_provider.group_caps.get(grp, 0.0)),
                        float(profile.target_by_group.get(grp, custom_caps.get(grp, 0.0))),
                    )
                    - merged_curr[grp],
                )
                for grp in ("C1", "C2", "C3", "C4", "C5")
            }
            shortfall = type(shortfall)(
                current_by_group=merged_curr,
                remaining_cap_by_group=merged_rem,
                target_gap_by_group=merged_gap,
                current_total=min(100.0, sum(merged_curr.values())),
                target_total=shortfall.target_total,
            )

    # 4. Prepare candidate pool (+ optional synthetic 6.4 mandatory event)
    active_candidates = list(candidates)
    include_mandatory = bool(_pick("include_mandatory_demo", False))
    if include_mandatory:
        shcd_ev, shcd_cls = create_mandatory_shcd_demo_event(ref_now_dt)
        shcd_ev.metadata["topic"] = ["Orientation", "Mandatory"]
        shcd_ev.metadata["format"] = ["Sinh hoạt công dân"]
        shcd_body = build_recommendation_event_text(shcd_ev, include_prefix=False)
        shcd_ev.metadata["rec_embedding_text"] = f"{DEFAULT_REC_PASSAGE_PREFIX}{shcd_body}"
        shcd_vec = l2_normalize(embedder.encode_passage(shcd_body))
        active_candidates.append(
            RecommendationCandidateInput(
                event=shcd_ev,
                classification=shcd_cls,
                event_vec=shcd_vec,
            )
        )

    event_lookup: Dict[str, Tuple[str, Optional[List[float]]]] = {
        c.event.event_id: (c.event.title, c.event_vec)
        for c in active_candidates
    }

    default_planner_cfg = PlannerConfig.from_config(cfg)

    # 5. Run P5 Hard Filter with confirmed_event_ids bypasses (D-P7P-7, D-P7P-18)
    hard_filter = HardConstraintFilter(config=cfg)
    filter_report = hard_filter.filter_candidates(
        active_candidates,
        profile=profile,
        schedule_provider=schedule_engine,
        credit_provider=credit_provider,
        ledger=ledger,
        reference_now=ref_now_dt,
        confirmed_event_ids=resolved_confirmed_ids or None,
        allow_confirmed_schedule_conflict=default_planner_cfg.allow_confirmed_personal_conflict,
    )

    # 6. Run P6 Multi-Criteria Scoring
    interest_mode_override = payload.get("interest_calibration_mode")
    scorer = MultiCriteriaScorer(config=cfg)
    scored_candidates, _cal_range = scorer.score_candidates(
        filter_report.eligible,
        profile=profile,
        schedule_provider=schedule_engine,
        credit_provider=credit_provider,
        shortfall=shortfall,
        sample_embeddings=sample_embeddings,
        reference_now=ref_now_dt,
        interest_mode_override=interest_mode_override,
        chip_vec_cache=resolved_chip_cache,
        u_learned=u_learned,
        u_free_text=u_free_text,
        u_declared=u_declared,
        blend_beta=blend_beta,
        saved_event_ids=saved_event_ids,
        participated_event_ids=profile.participated_event_ids,
        event_lookup=event_lookup,
    )

    # 7. Run P7 Weekly Schedule Planner (no MMR, no P8 Explain per D-P7P-16)
    active_planner = (
        planner
        if planner is not None
        else WeeklySchedulePlanner(
            config=cfg,
            credit_engine=getattr(credit_provider, "engine", None),
        )
    )

    raw_wt = (
        planner_payload["weekly_target"]
        if "weekly_target" in planner_payload
        else payload.get("weekly_target")
    )
    if raw_wt is None or raw_wt == "":
        weekly_target_val: Any = None
    elif isinstance(raw_wt, bool):
        weekly_target_val = raw_wt
    else:
        try:
            weekly_target_val = float(raw_wt)
        except (TypeError, ValueError):
            weekly_target_val = raw_wt

    raw_mode = planner_payload.get("mode")
    if raw_mode in (None, ""):
        raw_mode = payload.get("planner_mode")
    mode_val = default_planner_cfg.default_mode if raw_mode in (None, "") else str(raw_mode)

    max_events_k_val = _parse_planner_int(
        planner_payload.get("max_events_k"),
        default_planner_cfg.default_max_events_k,
    )
    max_optional_k_val = _parse_planner_int(
        planner_payload.get("max_optional_k"),
        None,
    )
    # D-P7P-14: planner.max_budget_vnd (weekly total B) is NEVER copied from profile.max_budget_vnd
    planner_max_budget_val = _parse_planner_int(
        planner_payload.get("max_budget_vnd"),
        None,
    )

    planner_overrides: Dict[str, Any] = {}
    if isinstance(payload.get("planner_overrides"), dict):
        planner_overrides.update(payload["planner_overrides"])
    for k, v in planner_payload.items():
        if k not in _PLANNER_REQUEST_KEYS and k not in _PLANNER_IGNORED_PAYLOAD_KEYS:
            planner_overrides[k] = v

    planner_request = PlannerRequest(
        week_start=week_start_val,
        weekly_target=weekly_target_val,
        mode=mode_val,
        max_events_k=max_events_k_val,
        max_optional_k=max_optional_k_val,
        max_budget_vnd=planner_max_budget_val,
        confirmed_event_ids=list(resolved_confirmed_ids),
        interested_event_ids=list(resolved_interested_ids),
        reference_now=ref_now_dt.isoformat(),
    )

    planner_result = active_planner.plan(
        scored_candidates,
        shortfall=shortfall,
        request=planner_request,
        profile_weights=profile.weights,
        schedule_context=schedule_context,
        overrides=planner_overrides or None,
    )

    dropped_dicts = [d.to_dict() for d in filter_report.dropped]
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    provider_name = type(credit_provider).__name__
    rule_ver = str(getattr(credit_provider, "rule_version", "drl2025-mvp-v1"))
    effective_caps = (
        dict(db_user_dict["group_caps"])
        if (db_user_dict is not None and isinstance(db_user_dict.get("group_caps"), dict))
        else credit_provider.group_caps
    )
    m6_state = {
        "provider": provider_name,
        "rule_version": rule_ver,
        "group_caps": effective_caps,
        "current_by_group": shortfall.current_by_group,
        "remaining_cap_by_group": shortfall.remaining_cap_by_group,
        "target_gap_by_group": shortfall.target_gap_by_group,
        "current_total": shortfall.current_total,
        "target_total": shortfall.target_total,
    }

    return {
        "elapsed_ms": round(elapsed_ms, 2),
        "module6_provider": provider_name,
        "module6_rule_version": rule_ver,
        "pipeline_summary": {
            "total_input": filter_report.total_input,
            "predicted_input": filter_report.predicted_input,
            "excluded_not_predicted": filter_report.excluded_not_predicted,
            "excluded_status_counts": filter_report.excluded_status_counts,
            "eligible_after_p5": len(filter_report.eligible),
            "dropped_by_p5": len(filter_report.dropped),
            "in_week_candidates": int(planner_result.solver_info.get("candidate_count", 0)),
            "drop_reason_counts": filter_report.reason_counts,
            "confirmed_event_ids": list(resolved_confirmed_ids),
            "interested_event_ids": list(resolved_interested_ids),
            "include_mandatory_demo": include_mandatory,
            "reference_now": ref_now_dt.isoformat(),
        },
        "profile_used": profile.to_dict(),
        "module6_state": m6_state,
        "demo_module6_state": dict(m6_state),
        "demo_module4_state": {
            "engine": "src.schedule.ScheduleEngine",
            "preset_id": sched_provider.preset_id,
            "weekly_slots_count": len(m4_weekly),
            "busy_intervals_count": len(schedule_context.busy_intervals),
            "calendar_status": calendar_status,
            "flexible_intervals_count": len(schedule_context.flexible_intervals),
            "exam_weeks": [list(p) for p in schedule_context.exam_weeks],
            "default_travel_buffer_min": schedule_context.default_travel_buffer_min,
        },
        "planner_result": planner_result.to_dict(),
        "dropped_events": dropped_dicts,
    }
