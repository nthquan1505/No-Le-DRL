#!/usr/bin/env python3
"""Offline Hybrid Keyword Mining & Quality Gate for P4 Interest Chips.

Combines:
1. Soft semantic assignment of DB events (`drl_database.db`) & sample HCMUS activities
   (`data/raw/activities_sample.csv`) onto canonical `interest_chips`.
2. Per-chip c-TF-IDF extraction (with Vietnamese administrative/seasonal stopword filtering)
   to surface high-signal HCMUS domain keywords.
3. Pseudo-Relevance Hybrid Prototype evaluation (`0.65 * E5_query + 0.35 * Top-M Centroid`)
   and Quality Gate reporting (pairwise chip separation, dataset coverage, top-3 matches).
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.embedder import create_embedder
from src.recommendation.config import load_recommendation_config
from src.recommendation.rec_embedder import DEFAULT_REC_PASSAGE_PREFIX, build_recommendation_event_text

VI_ADMIN_STOPWORDS = frozenset(
    {
        "sinh",
        "viên",
        "trường",
        "đại",
        "học",
        "khoa",
        "tự",
        "nhiên",
        "đhqg",
        "hcm",
        "tp",
        "hồ",
        "chí",
        "minh",
        "năm",
        "2021",
        "2022",
        "2023",
        "2024",
        "2025",
        "2026",
        "2027",
        "tham",
        "gia",
        "đăng",
        "ký",
        "thời",
        "gian",
        "địa",
        "điểm",
        "link",
        "ban",
        "tổ",
        "chức",
        "chương",
        "trình",
        "hoạt",
        "động",
        "sự",
        "kiện",
        "tại",
        "của",
        "và",
        "với",
        "các",
        "cho",
        "trong",
        "được",
        "từ",
        "đến",
        "về",
        "là",
        "có",
        "này",
        "bạn",
        "cùng",
        "những",
        "một",
        "để",
        "khi",
        "sẽ",
        "hay",
        "như",
        "không",
        "điểm",
        "rèn",
        "luyện",
        "giấy",
        "chứng",
        "nhận",
        "cơ",
        "sở",
        "nguyễn",
        "văn",
        "cừ",
        "linh",
        "trung",
        "cộng",
        "đồng",
        "offline",
        "online",
        "trực",
        "tiếp",
        "tuyến",
        "ngày",
        "tháng",
        "giờ",
        "phòng",
        "giảng",
        "đường",
        "miễn",
        "phí",
        "đối",
        "tượng",
        "mở",
        "cổng",
        "lần",
        "thứ",
        "kỳ",
        "kì",
        "đợt",
        "cấp",
        "hcmus",
        "khtn",
        "đoàn",
        "hội",
        "clb",
        "câu",
        "lạc",
        "bộ",
        "chính",
        "thức",
        "thông",
        "báo",
        "tri",
        "ân",
    }
)


def _load_db_events(db_path: Path) -> List[Dict[str, Any]]:
    if not db_path.is_file():
        return []
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT event_id, title, description, keywords, topic, format
            FROM events
            WHERE COALESCE(is_cancelled, 0) = 0
            ORDER BY event_id ASC;
            """
        ).fetchall()
    finally:
        conn.close()

    out: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        for col in ("keywords", "topic", "format"):
            try:
                d[col] = json.loads(d.get(col) or "[]")
            except Exception:
                d[col] = []
        d["eid_str"] = f"db_{int(d['event_id'])}"
        out.append(d)
    return out


def _load_sample_csv_titles(csv_path: Path) -> List[str]:
    if not csv_path.is_file():
        return []
    with csv_path.open("r", encoding="utf-8") as f:
        return [
            str(row.get("Ten_Hoat_Dong") or "").strip()
            for row in csv.DictReader(f)
            if str(row.get("Ten_Hoat_Dong") or "").strip()
        ]


def mine_chips_and_evaluate(
    *,
    db_path: Path,
    sample_csv: Optional[Path],
    config_path: Optional[Path],
    top_k: int = 10,
    top_m_centroid: int = 6,
) -> Dict[str, Any]:
    cfg = load_recommendation_config(config_path)
    chips_cfg: Dict[str, Dict[str, str]] = dict(cfg.get("interest_chips") or {})
    chip_ids = list(chips_cfg.keys())
    if not chip_ids:
        raise ValueError("No `interest_chips` found in recommendation_config.yaml")

    embedder, _ = create_embedder()
    chip_query_vecs = np.asarray(
        embedder.encode_queries([str(chips_cfg[cid]["text"]) for cid in chip_ids]),
        dtype=np.float32,
    )
    chip_query_vecs /= np.clip(np.linalg.norm(chip_query_vecs, axis=1, keepdims=True), 1e-12, None)

    db_events = _load_db_events(db_path)
    event_texts = [
        build_recommendation_event_text(ev, include_prefix=False, passage_prefix=DEFAULT_REC_PASSAGE_PREFIX)
        for ev in db_events
    ]
    sample_titles = _load_sample_csv_titles(sample_csv) if sample_csv else []

    if event_texts:
        ev_vecs = np.asarray(embedder.encode_passages(event_texts), dtype=np.float32)
        ev_vecs /= np.clip(np.linalg.norm(ev_vecs, axis=1, keepdims=True), 1e-12, None)
    else:
        ev_vecs = np.zeros((0, chip_query_vecs.shape[1]), dtype=np.float32)

    all_docs: List[str] = [
        f"{ev.get('title', '')} {' '.join(ev.get('keywords') or ())} {' '.join(ev.get('topic') or ())}"
        for ev in db_events
    ] + list(sample_titles)

    if sample_titles:
        sample_vecs = np.asarray(embedder.encode_passages(sample_titles), dtype=np.float32)
        sample_vecs /= np.clip(np.linalg.norm(sample_vecs, axis=1, keepdims=True), 1e-12, None)
        combined_vecs = np.vstack([ev_vecs, sample_vecs]) if ev_vecs.size else sample_vecs
    else:
        combined_vecs = ev_vecs

    # Soft assignment of all docs -> chip buckets (top-1 + close second if >= top1 - 0.015)
    chip_docs_text: List[str] = [""] * len(chip_ids)
    if combined_vecs.size and all_docs:
        sim_all = chip_query_vecs @ combined_vecs.T  # (C, N_docs)
        buckets: List[List[str]] = [[] for _ in chip_ids]
        for doc_idx in range(len(all_docs)):
            col = sim_all[:, doc_idx]
            ranked = np.argsort(-col)
            c1 = int(ranked[0])
            buckets[c1].append(all_docs[doc_idx])
            if len(ranked) > 1:
                c2 = int(ranked[1])
                if float(col[c1] - col[c2]) <= 0.015:
                    buckets[c2].append(all_docs[doc_idx])
        chip_docs_text = [" ".join(b).lower() if b else str(chips_cfg[cid]["text"]).lower() for cid, b in zip(chip_ids, buckets)]

    vec = TfidfVectorizer(ngram_range=(1, 2), min_df=1, token_pattern=r"(?u)\b[a-zA-ZÀ-ỹ0-9_-]{2,}\b")
    tfidf = vec.fit_transform(chip_docs_text)
    vocab = np.array(vec.get_feature_names_out())

    # Hybrid prototypes (0.65 * query_vec + 0.35 * Top-M centroid from DB events)
    sim_db = chip_query_vecs @ ev_vecs.T if ev_vecs.size else np.zeros((len(chip_ids), 0), dtype=np.float32)
    hybrid_vecs = np.zeros_like(chip_query_vecs)
    per_chip_report: List[Dict[str, Any]] = []

    for c_idx, cid in enumerate(chip_ids):
        row_scores = tfidf[c_idx].toarray()[0]
        mined_terms: List[str] = []
        seen_subterms = set()
        for ti in np.argsort(-row_scores):
            term = str(vocab[ti]).strip()
            parts = term.split()
            if not parts or any(p in VI_ADMIN_STOPWORDS for p in parts):
                continue
            if term in seen_subterms:
                continue
            seen_subterms.add(term)
            mined_terms.append(term)
            if len(mined_terms) >= top_k:
                break

        if ev_vecs.size:
            top_ev_idxs = np.argsort(-sim_db[c_idx])[: max(1, min(top_m_centroid, len(db_events)))]
            centroid = np.mean(ev_vecs[top_ev_idxs], axis=0)
            c_norm = float(np.linalg.norm(centroid))
            if c_norm > 1e-12:
                centroid = centroid / c_norm
                hv = 0.65 * chip_query_vecs[c_idx] + 0.35 * centroid
            else:
                hv = chip_query_vecs[c_idx]
        else:
            top_ev_idxs = np.array([], dtype=int)
            hv = chip_query_vecs[c_idx]
        hv /= max(1e-12, float(np.linalg.norm(hv)))
        hybrid_vecs[c_idx] = hv

        top_matches = [
            {
                "event_id": db_events[int(ei)]["eid_str"],
                "title": str(db_events[int(ei)]["title"]),
                "cosine": round(float(sim_db[c_idx, int(ei)]), 4),
            }
            for ei in top_ev_idxs[:3]
        ]
        per_chip_report.append(
            {
                "chip_id": cid,
                "label": str(chips_cfg[cid]["label"]),
                "mined_keywords": mined_terms,
                "top_db_events": top_matches,
            }
        )

    # Quality Gate metrics
    pairwise = chip_query_vecs @ chip_query_vecs.T
    mask = ~np.eye(len(chip_ids), dtype=bool)
    off_diag = pairwise[mask]
    max_pair_idx = np.unravel_index(int(np.argmax(np.where(mask, pairwise, -1.0))), pairwise.shape)

    coverage = {}
    if ev_vecs.size:
        best_cos = (chip_query_vecs @ ev_vecs.T).max(axis=0)
        coverage = {
            "events_count": len(db_events),
            "min_cos": round(float(best_cos.min()), 4),
            "median_cos": round(float(np.median(best_cos)), 4),
            "max_cos": round(float(best_cos.max()), 4),
        }

    return {
        "chip_count": len(chip_ids),
        "sample_csv_rows": len(sample_titles),
        "quality_gate": {
            "max_pairwise_cosine": round(float(off_diag.max()), 4) if off_diag.size else 0.0,
            "closest_pair": [chip_ids[max_pair_idx[0]], chip_ids[max_pair_idx[1]]],
            "mean_pairwise_cosine": round(float(off_diag.mean()), 4) if off_diag.size else 0.0,
            "coverage": coverage,
        },
        "chips": per_chip_report,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Mine HCMUS domain keywords & audit P4 interest chips.")
    parser.add_argument("--db", type=Path, default=REPO_ROOT / "drl_database.db")
    parser.add_argument("--sample-csv", type=Path, default=REPO_ROOT / "data" / "raw" / "activities_sample.csv")
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--write-report", type=Path, default=None)
    args = parser.parse_args(argv)

    report = mine_chips_and_evaluate(
        db_path=args.db,
        sample_csv=args.sample_csv if args.sample_csv.is_file() else None,
        config_path=args.config,
        top_k=args.top_k,
    )

    qg = report["quality_gate"]
    cov = qg.get("coverage") or {}
    print(
        f"[mine_interest_chips] chips={report['chip_count']}, "
        f"max_pair_cos={qg['max_pairwise_cosine']} {qg['closest_pair']}, "
        f"mean_pair_cos={qg['mean_pairwise_cosine']}, "
        f"coverage={cov}"
    )
    for item in report["chips"]:
        print(f"\n- {item['chip_id']} ({item['label']}):")
        print(f"  Keywords: {', '.join(item['mined_keywords'])}")
        for ev in item["top_db_events"]:
            print(f"    {ev['cosine']:.4f} | {ev['title'][:80]}")

    if args.write_report is not None:
        args.write_report.parent.mkdir(parents=True, exist_ok=True)
        args.write_report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\nSaved report -> {args.write_report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
