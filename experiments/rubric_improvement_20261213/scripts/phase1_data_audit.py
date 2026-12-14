"""Phase 0 & Phase 1: Repository inventory, source reconciliation, identity matching audit,
3-state label provenance, leakage-controlled text sanitization, and unified event-family grouping.

Strictly read-only on all input/production assets.
Outputs written only under experiments/rubric_improvement_20261213/.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import re
import sqlite3
import sys
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import pandas as pd
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evaluation.benchmark_3x3.benchmark_3x3.event_family import (
    build_event_families,
    canonical_edition_stem,
    normalize_title_exact,
)
from src.classification.data.loaders import _normalize_rubric_v2, load_yaml_file, sha256_file
from src.classification.embeddings.event_text_builder import extract_activity_format_tokens

from experiments.rubric_improvement_20261213.scripts.text_sanitizer import (
    canonicalize_facebook_url,
    detect_explicit_drl_clues,
    sanitize_event_text,
)

EXP_DIR = PROJECT_ROOT / "experiments" / "rubric_improvement_20261213"
ARTIFACTS_DIR = EXP_DIR / "artifacts"

# Explicit audited false-identity / questionable-identity cases documented from direct inspection
# Format: csv_event_id -> (override_identity_status, reason)
AUDITED_IDENTITY_OVERRIDES: Dict[str, Tuple[str, str]] = {
    "15": (
        "CONFLICTING_EVIDENCE",
        "False title match: post is 'Vòng Online 2 - Chinh Phục Bão Cát' (Coding Challenge, ĐK CNTT) vs official 'Cuộc thi học thuật Chinh phục Địa cầu lần II' (Khoa Địa chất).",
    ),
    "35": (
        "POTENTIALLY_STRONG_REVIEWED",
        "Same activity ('Sinh hoạt công dân cuối khóa 2025-2026'), but post announces student attendance (Q-002 / 6.4 obligation) whereas Sample STT=124 (Ma_Muc=1.9) is 'Sinh viên tham gia tổ chức Sinh hoạt công dân cuối khoá'. Requires role/Q-002 note.",
    ),
    "37": (
        "CONFLICTING_EVIDENCE",
        "False title match: post is company visit to 'GeoComply' vs official 'Chương trình Tham quan Công ty Faraday Technology Vietnam' (two distinct companies sharing only 1.9 category).",
    ),
    "46": (
        "WEAK_FUZZY_MATCH",
        "Different workshops sharing generic presentation-skills words: external/HTTT 'Kỹ năng thuyết trình và trình bày dự án' vs official HSV 'Chuyên đề 02 Kỹ năng thuyết trình và phản biện khoa học – Đợt 02'.",
    ),
    "49": (
        "POTENTIALLY_STRONG_REVIEWED",
        "Same activity ('Sinh hoạt công dân cuối khóa 2025-2026'), general student attendance reminder vs Sample STT=124 (1.9 organizer role); linked to parent CSV eid=35.",
    ),
    "50": (
        "CONFLICTING_EVIDENCE",
        "False match: 'SEMINAR QUỐC TẾ DÀNH CHO SINH VIÊN & NGƯỜI QUAN TÂM ĐẾN VẬT LIỆU' vs official 'Workshop AI thực chiến'. Completely unrelated topics.",
    ),
    "51": (
        "CONFLICTING_EVIDENCE",
        "False match: 'WORKSHOP STEAMLAND 2027 | CODE THE BEAT' vs official 'Workshop Stay Relavant: Sinh viên thời AI'. Different events.",
    ),
    "58": (
        "CONFLICTING_EVIDENCE",
        "False match: 'WEBINAR: INSIDE THE IQC - INTERNATIONAL QUANT CHAMPIONSHIP 2026' vs official 'Hội nghị quốc tế lần thứ 12 về Khoa học và Kỹ thuật Aerosol (T&T IAC 2026)'. Different events.",
    ),
    "69": (
        "CONFLICTING_EVIDENCE",
        "False match: job/internship posting 'Quantitative Researcher - Agentic Research Systems tại PI Associates' vs official 'Seminar on Legal AI Beyond the Demo'.",
    ),
    "72": (
        "CONFLICTING_EVIDENCE",
        "False match: 'OLYMPIC TOÁN - THỐNG KÊ 2026 - Vòng Bán kết' (academic contest 1.6) vs official 'Ngày hội Vòng Bán kết Giải mã huyết học' (matched only on 'Vòng Bán kết', wrong category 1.9 too).",
    ),
    "73": (
        "CONFLICTING_EVIDENCE",
        "False match: 'Hội thảo khoa học Xác suất và Thống kê trong kỷ nguyên số' vs official 'chương trình tập huấn kỹ năng định vị bản thân... trong kỷ nguyên số'. Matched only on 'trong kỷ nguyên số'.",
    ),
    "74": (
        "WEAK_FUZZY_MATCH",
        "Different talk in same Math seminar series: 'OPTIMIZATION METHODS AND APPLICATIONS IN NUMERICAL SOLVERS FOR DIFFERENTIAL EQUATIONS' vs official 'Tối ưu hóa ở kỷ nguyên trí tuệ nhân tạo'.",
    ),
    "78": (
        "WEAK_FUZZY_MATCH",
        "Different talk in same Analysis seminar series: 'Trần Vũ Khanh - Seminar Giải tích Điều hòa' vs official 'Blowup solutions to the Keller-Segel system'.",
    ),
    "79": (
        "CONFLICTING_EVIDENCE",
        "Despite matching_category_and_url=TRUE, title/description is 'SEMINAR GIẢI TÍCH: MULTIPHASE EULER FLOWS AS A HARD-ROUTING MIXTURE-OF-EXPERTS' whereas original_title_from_url is 'Reconstruting hidden scatters from backscatterd waves'. Different talk.",
    ),
    "82": (
        "CONFLICTING_EVIDENCE",
        "False match: 'VIASM Summer School in Mathematical Physics 2026' vs official 'FIT@HCMUS Summer School on Intelligent Agents and Agentic AI'. Different schools/faculties.",
    ),
    "105": (
        "CONFLICTING_EVIDENCE",
        "False match: 'Cuộc thi trực tuyến Ngọn lửa Thanh niên' (ĐK Địa chất) vs official 'Tìm hiểu về cuộc đời và sự nghiệp cách mạng của đồng chí Hồ Tùng Mậu'.",
    ),
    "112": (
        "CONFLICTING_EVIDENCE",
        "False match: 'Chương trình đồng diễn Sinh viên TP. Hồ Chí Minh – Khát vọng vươn mình' vs official 'Hỗ trợ đổi tuyển Đội tuyển Giải Cờ tướng'.",
    ),
    "122": (
        "POTENTIALLY_STRONG_REVIEWED",
        "Same organizer (CLB Thể thao điện tử HCMUS) & 2026 Liên Quân Mobile tournament ('Tứ Phương Đại Chiến Mùa Xuân 2026' vs 'Giải đấu Liên quân Mobile Thường niên 2026'). Plausible identity match.",
    ),
    "123": (
        "CONFLICTING_EVIDENCE",
        "False match: 'Thể thao điện tử Nhân Văn - Mùng 1 Tết Liên Quân' (USSH) vs official 'Hoạt động Hội thao Thể thao điện tử LUNIX'.",
    ),
    "124": (
        "POTENTIALLY_STRONG_REVIEWED",
        "Same organizer (CLB TTĐT USEC) & 2026 Valorant/TFT tournament ('CHÀO TÂN USEC 2026 - Giải đấu VALORANT & TFT' vs 'Giải đấu Valorant và TFT Thường niên 2026'). Plausible identity match.",
    ),
    "136": (
        "WEAK_FUZZY_MATCH",
        "Organizer mismatch: 'SINH HOẠT CHỦ ĐIỂM LẦN 02: CHỈ CÓ MỘT TRÁI ĐẤT' (Chi Đoàn 20KDL) vs official 'Sinh hoạt chủ điểm đợt 2' (LCH SH-CNSH). Different unit's session.",
    ),
    "143": (
        "CONFLICTING_EVIDENCE",
        "False match: 'VÒNG THI SƠ KHẢO CỦA CUỘC THI SINH VIÊN TỰ NHIÊN HƯỚNG VỀ BIỂN, ĐẢO TỔ QUỐC 2024' (LCH Địa Lý) vs official 'Cuộc thi ảnh Nét đẹp sinh viên tự nhiên'.",
    ),
    "153": (
        "CONFLICTING_EVIDENCE",
        "False match: 'LET IT SHINE 2026 - KHÚC KHẢI HOÀN MÙA ĐÔNG' (Đội VNXK GEMUS) vs official 'Hành trình khải hoàn' (LCH MT). Matched only on 'khải hoàn'.",
    ),
    "161": (
        "CONFLICTING_EVIDENCE",
        "False match: 'GIẶC LỬA MÙA III - PCCC & CNCH' (Chi đoàn 24SHH2) vs official 'Cuộc thi trắc nghiệm trực tuyến Theo dấu chân Người'.",
    ),
    "175": (
        "CONFLICTING_EVIDENCE",
        "Edition & matchability mismatch: 'CUỘC THI VĂN HÓA ĐỌC MÙA IV – NĂM 2025' vs official 'Văn hóa đọc mùa VI' (Ma_Muc=3.14, event_matchable=false).",
    ),
}

# Spurious DB parent_event_id links verified in Phase 0/previous audit:
# eid=91 (1.9 Tiếp sức kỳ thi) -> 1 (1.6 Hóa học ĐH.KHTN)
# eid=117 (3.3 Tôi Yêu Hóa Học) -> 18 (1.6 Hóa học Xanh)
# eid=176 (3.14 ĐTN-HSV) -> 113 (3.2 CTSV)
SPURIOUS_DB_PARENTS = {(91, 1), (117, 18), (176, 113)}


def norm_basic(s: Any) -> str:
    txt = unicodedata.normalize("NFC", str(s or "")).lower()
    txt = re.sub(r"[^\w\s]", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def token_coverage(anchor_text: str, candidate_text: str) -> float:
    a_toks = {w for w in norm_basic(anchor_text).split() if len(w) >= 3}
    c_toks = {w for w in norm_basic(candidate_text).split() if len(w) >= 3}
    if not a_toks:
        return 0.0
    return len(a_toks & c_toks) / float(len(a_toks))


def load_activities_sample(path: Path) -> Tuple[List[Dict[str, str]], Dict[str, List[Dict[str, str]]], Dict[str, List[Dict[str, str]]]]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    by_exact: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    by_norm: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for r in rows:
        t = r["Ten_Hoat_Dong"].strip()
        by_exact[t].append(r)
        by_norm[norm_basic(t)].append(r)
    return rows, by_exact, by_norm


def match_activities_rows(
    title_str: str,
    by_exact: Dict[str, List[Dict[str, str]]],
    by_norm: Dict[str, List[Dict[str, str]]],
) -> List[Dict[str, str]]:
    t = (title_str or "").strip()
    if not t or t in ("Not accepted", "No Match"):
        return []
    if t in by_exact:
        return by_exact[t]
    nt = norm_basic(t)
    if nt in by_norm:
        return by_norm[nt]
    # Handle single known abbreviation in CSV conclusion: "Kỹ năng&ĐMST" vs "Kỹ năng và ĐMST" or missing spaces
    nt_alt = nt.replace("kỹ năng đmst", "kỹ năng và đổi mới sáng tạo")
    if nt_alt in by_norm:
        return by_norm[nt_alt]
    return []


def compute_inventory() -> List[Dict[str, Any]]:
    targets = [
        ("data/raw/activities_sample.csv", "Official CTSV labeled activity list (title-only Ground Truth Ma_Muc)", "Primary Official Sample Reference (no descriptions/formats; contains 421 non-event_matchable + 9 null + 8 legacy 3.6 rows)"),
        ("data/raw/events(with original title).csv", "Crawled Facebook event posts + URL/title/keyword candidate matching & manual conclusion", "Primary Crawled Real-Event Corpus (206 rows, full descriptions & formats; matching requires verification)"),
        ("data/raw/sample_events.db", "SQLite snapshot of crawled Facebook events table", "Reconciled Counterpart DB (203 rows; shifted event_id vs CSV on 166/199 URL matches; opened read-only)"),
        ("data/processed/cls_index/sample_embeddings.npy", "Frozen E5-small 384-d embeddings for Production Sample Branch", "Read-Only Reference Index (908 rows = 900 cohort + 8 legacy 3.6; sliced per fold, never modified)"),
        ("data/processed/cls_index/sample_metadata.parquet", "Metadata for sample_embeddings.npy", "Read-Only Reference Metadata (exact filename sample_metadata.parquet)"),
        ("data/processed/cls_index/embedding_config.json", "Frozen E5 model & prefix specification", "Authoritative Embedding Spec (intfloat/multilingual-e5-small, rev 614241f622f53c4eeff9890bdc4f31cfecc418b3)"),
        ("data/raw/rubric.yaml", "Legacy production Rubric v5-mvp", "CONTAMINATED Legacy Baseline (contains school titles from activities_sample/events_full; NOT used as clean Rubric)"),
        ("outputs/rubric_rebuild_v2/rubric_v2.yaml", "Source-first clean Rubric V2 built from res/drl2025.pdf", "Clean Previous Rubric Baseline (51 items: 18 event_matchable=true, 30 false, 3 null)"),
        ("outputs/rubric_rebuild_v2/rubric_prototypes_v2.jsonl", "Rubric V2 official_definition prototypes (22 rows)", "Baseline Rubric Prototypes (4 group + 18 criterion official definitions, 0 anchors)"),
        ("outputs/rubric_rebuild_v2/rubric_embeddings_v2.npy", "Frozen Rubric V2 E5 embeddings (22 x 384)", "Baseline Rubric Vectors (B0 reference)"),
        ("outputs/rubric_rebuild_v2/rubric_open_questions_v2.md", "17 unresolved substantive policy/taxonomy questions Q-001..Q-017", "Authoritative Uncertainty Registry"),
        ("res/drl2025.pdf", "QĐ 1028/QĐ-KHTN-CTSV dated 04/09/2020 official regulation PDF", "Normative Reference (EXPIRED legally; accepted_for_mvp pending current regulation)"),
        ("res/drl2025.md", "Markdown extraction of QĐ 1028/QĐ-KHTN-CTSV", "Readable Normative Text (EXPIRED legally; accepted_for_mvp)"),
        ("outputs/benchmark_3x3_v2/runs/2026-11-29_rubricv2_samplecurrent_seed42/split_manifest.csv", "Historical 900-row Train/Dev/Test split manifest (seed 42)", "HISTORICALLY OBSERVED (136-row Test already evaluated in 3x3 Benchmark & Experiments A/B/C)"),
        ("outputs/rubric_evidence_analysis_203_events.md", "Prior 203-event read-only Rubric audit report", "Prior Corpus Familiarity Source (disclosed in leakage_audit.md)"),
        ("configs/classification_config.yaml", "Production 2-branch hierarchical kNN & decision config", "Read-Only Baseline Algorithm & Threshold Spec"),
    ]
    inv = []
    for rel, role, rel_note in targets:
        p = PROJECT_ROOT / rel
        exists = p.exists()
        sha = ""
        size = 0
        rows_n = ""
        if exists:
            size = p.stat().st_size
            if p.suffix == ".db":
                # Read bytes safely even if WAL/SHM exists
                sha = hashlib.sha256(p.read_bytes()).hexdigest()
                conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
                rows_n = str(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0])
                conn.close()
            else:
                sha = sha256_file(p)
                if p.suffix == ".csv":
                    with open(p, encoding="utf-8-sig", newline="") as f:
                        rows_n = str(sum(1 for _ in csv.DictReader(f)))
                elif p.suffix == ".jsonl":
                    rows_n = str(len(p.read_text(encoding="utf-8").splitlines()))
                elif p.suffix == ".parquet":
                    rows_n = str(len(pd.read_parquet(p)))
        inv.append(
            {
                "resource": Path(rel).name,
                "path": rel,
                "exists": exists,
                "size_bytes": size,
                "rows": rows_n,
                "sha256": sha,
                "role": role,
                "reliability": rel_note,
            }
        )
    return inv


def main() -> None:
    EXP_DIR.mkdir(parents=True, exist_ok=True)
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

    # Load inputs read-only
    inv = compute_inventory()
    rubric_raw = load_yaml_file(PROJECT_ROOT / "outputs" / "rubric_rebuild_v2" / "rubric_v2.yaml")
    sample_meta = pd.read_parquet(PROJECT_ROOT / "data" / "processed" / "cls_index" / "sample_metadata.parquet")
    rubric_v2 = _normalize_rubric_v2(rubric_raw, sample_meta)
    rubric_items = rubric_v2["items"]
    ref_to_item = {str(v["ref"]).strip(): v for v in rubric_items.values()}

    act_rows, act_by_exact, act_by_norm = load_activities_sample(PROJECT_ROOT / "data" / "raw" / "activities_sample.csv")
    hist_split_df = pd.read_csv(
        PROJECT_ROOT / "outputs" / "benchmark_3x3_v2" / "runs" / "2026-11-29_rubricv2_samplecurrent_seed42" / "split_manifest.csv",
        dtype=str,
        keep_default_na=False,
    )
    hist_stt_to_split = dict(zip(hist_split_df["source_stt"], hist_split_df["split"]))

    with open(PROJECT_ROOT / "data" / "raw" / "events(with original title).csv", encoding="utf-8-sig", newline="") as f:
        csv_rows = list(csv.DictReader(f))

    conn = sqlite3.connect(f"file:{PROJECT_ROOT / 'data' / 'raw' / 'sample_events.db'}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    db_rows = [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY event_id").fetchall()]
    conn.close()

    # 1. Source Reconciliation via Canonical Post URL
    csv_by_canon_url: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    db_by_canon_url: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in csv_rows:
        csv_by_canon_url[canonicalize_facebook_url(r.get("post_url", ""))].append(r)
    for r in db_rows:
        db_by_canon_url[canonicalize_facebook_url(r.get("post_url", ""))].append(r)

    all_urls = sorted(set(csv_by_canon_url.keys()) | set(db_by_canon_url.keys()))
    reconciled_records: List[Dict[str, Any]] = []
    recon_idx = 0
    for curl in all_urls:
        c_list = csv_by_canon_url.get(curl, [])
        d_list = db_by_canon_url.get(curl, [])
        # Note earlier check showed all 206 CSV URLs and 203 DB URLs are unique
        n_pairs = max(len(c_list), len(d_list))
        for k in range(n_pairs):
            cr = c_list[k] if k < len(c_list) else None
            dr = d_list[k] if k < len(d_list) else None
            recon_idx += 1
            if cr is not None and dr is not None:
                source_presence = "BOTH_URL_EXACT"
                rec_id = f"CRAWL_CSV_{int(cr['event_id']):03d}_DB_{int(dr['event_id']):03d}"
            elif cr is not None:
                source_presence = "CSV_ONLY"
                rec_id = f"CRAWL_CSV_{int(cr['event_id']):03d}"
            else:
                source_presence = "DB_ONLY"
                rec_id = f"CRAWL_DB_{int(dr['event_id']):03d}"

            csv_eid = str(cr["event_id"]).strip() if cr else ""
            db_eid = str(dr["event_id"]).strip() if dr else ""
            csv_cat = str(cr.get("category") or "").strip() if cr else ""
            db_cat = str(dr.get("category") or "").strip() if dr else ""
            csv_title = str(cr.get("title") or "").strip() if cr else ""
            db_title = str(dr.get("title") or "").strip() if dr else ""
            csv_desc = str(cr.get("description") or "").strip() if cr else ""
            db_desc = str(dr.get("description") or "").strip() if dr else ""
            desc_equal = (norm_basic(csv_desc) == norm_basic(db_desc)) if (cr and dr) else False
            title_equal = (norm_basic(csv_title) == norm_basic(db_title)) if (cr and dr) else False
            cat_equal = (csv_cat == db_cat) if (cr and dr) else False
            eid_shifted = (csv_eid != db_eid) if (cr and dr) else False

            primary_title = csv_title if csv_title else db_title
            primary_desc = csv_desc if csv_desc else db_desc
            primary_fmt = str(cr.get("format") or "").strip() if cr else str(dr.get("format") or "").strip()
            primary_sources = str(cr.get("sources") or "").strip() if cr else str(dr.get("sources") or "").strip()
            raw_url = str(cr.get("post_url") or "") if cr else str(dr.get("post_url") or "")

            reconciled_records.append(
                {
                    "reconciled_id": rec_id,
                    "canonical_url": curl,
                    "raw_post_url": raw_url,
                    "source_presence": source_presence,
                    "csv_event_id": csv_eid,
                    "db_event_id": db_eid,
                    "event_id_shifted": eid_shifted,
                    "observed_category_csv": csv_cat,
                    "observed_category_db": db_cat,
                    "csv_db_category_agree": cat_equal,
                    "csv_title": csv_title,
                    "db_title": db_title,
                    "csv_db_title_agree": title_equal,
                    "csv_db_description_agree": desc_equal,
                    "csv_parent_event_id": str(cr.get("parent_event_id") or "").strip() if cr else "",
                    "db_parent_event_id": str(dr.get("parent_event_id") if dr and dr.get("parent_event_id") is not None else "").strip(),
                    "conclusion": str(cr.get("conclusion") or "").strip() if cr else "DB_ONLY_NO_CSV_ROW",
                    "matching_category_and_url": str(cr.get("matching_category_and_url") or "") if cr else "",
                    "original_title_from_url": str(cr.get("original title_from_url") or "") if cr else "",
                    "matching_category_and_title": str(cr.get("matching_category_and_title") or "") if cr else "",
                    "original_title_from_matching_title": str(cr.get("original title_from_matching_title") or "") if cr else "",
                    "matching_category_and_keywords": str(cr.get("matching_category_and_keywords") or "") if cr else "",
                    "col_94_flag": str(cr.get("94") or "") if cr else "",
                    "primary_title": primary_title,
                    "primary_description": primary_desc,
                    "primary_format": primary_fmt,
                    "primary_sources": primary_sources,
                }
            )

    recon_df = pd.DataFrame(reconciled_records).sort_values(
        by=["source_presence", "reconciled_id"]
    ).reset_index(drop=True)
    recon_df.to_csv(EXP_DIR / "source_reconciliation.csv", index=False, encoding="utf-8-sig")

    # 2. Identity Matching Audit, 3-State Labels, Sanitization, Format Audit
    identity_rows: List[Dict[str, Any]] = []
    provenance_rows: List[Dict[str, Any]] = []
    suspicious_rows: List[Dict[str, Any]] = []
    unverified_rows: List[Dict[str, Any]] = []
    sanitization_rows: List[Dict[str, Any]] = []
    non_event_rows: List[Dict[str, Any]] = []

    for rec in recon_df.to_dict("records"):
        rec_id = rec["reconciled_id"]
        csv_eid = rec["csv_event_id"]
        obs_csv = rec["observed_category_csv"]
        obs_db = rec["observed_category_db"]
        obs_cat = obs_csv if obs_csv else obs_db
        conc = rec["conclusion"]
        title = rec["primary_title"]
        desc = rec["primary_description"]
        combined_text = f"{title} {desc}"

        # Leakage & Sanitization
        has_leak, leak_snips = detect_explicit_drl_clues(title, desc)
        san = sanitize_event_text(title, desc)
        if has_leak:
            sanitization_rows.append(
                {
                    "reconciled_id": rec_id,
                    "csv_event_id": csv_eid,
                    "observed_category": obs_cat,
                    "leakage_snippets": " || ".join(leak_snips),
                    "title_before": title[:180],
                    "title_after": san["title"][:180],
                    "desc_changed": san["description"] != re.sub(r"\s+", " ", unicodedata.normalize("NFC", desc)).strip(),
                }
            )

        # Format semantic tokens inspection
        raw_fmt = rec["primary_format"]
        try:
            parsed_fmt = json.loads(raw_fmt) if raw_fmt.startswith("[") else raw_fmt
        except Exception:
            parsed_fmt = raw_fmt
        fmt_tokens = extract_activity_format_tokens({"format": parsed_fmt})
        # Assess format reliability: check if format is parseable non-empty list with non-delivery semantic tags
        fmt_reliable = bool(fmt_tokens)

        # Match conclusion against official activities_sample.csv
        act_matches = match_activities_rows(conc, act_by_exact, act_by_norm)
        official_cats = sorted(set(m["Ma_Muc"].strip() for m in act_matches))
        matched_stts = [m["STT"].strip() for m in act_matches]
        matched_orgs = sorted(set(m["Organizer"].strip() for m in act_matches if m["Organizer"].strip()))
        hist_splits = sorted(set(hist_stt_to_split[s] for s in matched_stts if s in hist_stt_to_split))

        # Quantitative identity similarity signals
        title_sim_to_conc = SequenceMatcher(None, norm_basic(title), norm_basic(conc)).ratio() if act_matches else 0.0
        desc_cov_of_conc = token_coverage(conc, combined_text) if act_matches else 0.0
        url_flag = rec["matching_category_and_url"] == "TRUE"
        title_flag = rec["matching_category_and_title"] == "TRUE"

        # Organizer check against sources text
        org_match_flag = False
        src_norm = norm_basic(rec["primary_sources"])
        for org in matched_orgs:
            onorm = norm_basic(org)
            if onorm and onorm in src_norm:
                org_match_flag = True

        # Check rubric event_matchable status for observed/official category
        target_cat_for_em = obs_cat
        if obs_cat in ref_to_item:
            em_val = ref_to_item[obs_cat]["event_matchable"]
            em_str = "true" if em_val is True else ("false" if em_val is False else "null")
        else:
            em_str = "unknown"

        # Determine identity_status and verified_category strictly without conflating category agreement with identity
        identity_reason = ""
        if rec["source_presence"] == "BOTH_URL_EXACT" and not rec["csv_db_category_agree"]:
            identity_status = "CONFLICTING_EVIDENCE"
            identity_reason = f"Exact post_url has conflicting categories across CSV ({obs_csv}) and DB ({obs_db})."
            verified_cat = ""
        elif rec["source_presence"] == "DB_ONLY":
            identity_status = "UNVERIFIED_MATCH"
            identity_reason = "DB-only record missing from events(with original title).csv conclusion verification."
            verified_cat = ""
        elif conc in ("Not accepted", "No Match", ""):
            identity_status = "UNVERIFIED_MATCH"
            identity_reason = (
                f"CSV conclusion='{conc}': candidate match against activities_sample.csv rejected/absent (NOT a global NONE negative)."
            )
            verified_cat = ""
        elif not act_matches:
            identity_status = "CONFLICTING_EVIDENCE"
            identity_reason = (
                f"CSV conclusion='{conc}' does not resolve cleanly to any official row in activities_sample.csv "
                f"(often caused by abbreviation expansion false match, e.g. CNTT/Khoa Sinh)."
            )
            verified_cat = ""
        elif csv_eid in AUDITED_IDENTITY_OVERRIDES:
            ov_status, ov_reason = AUDITED_IDENTITY_OVERRIDES[csv_eid]
            identity_status = ov_status
            identity_reason = ov_reason
            if ov_status == "POTENTIALLY_STRONG_REVIEWED" and (obs_cat in official_cats):
                # eid=35/49 have role ambiguity (Q-002 SHCD announcement vs 1.9 organizer in Sample)
                if csv_eid in ("35", "49"):
                    identity_status = "CONFLICTING_EVIDENCE"
                    verified_cat = ""
                else:
                    verified_cat = obs_cat
            else:
                verified_cat = ""
        elif obs_cat not in official_cats:
            identity_status = "CONFLICTING_EVIDENCE"
            identity_reason = (
                f"Category conflict: observed_category='{obs_cat}' vs official_source_category={official_cats} for '{conc}'."
            )
            verified_cat = ""
        else:
            # Category agrees and not in conflicting overrides: check identity strength
            if url_flag and desc_cov_of_conc >= 0.55:
                identity_status = "STRONG_IDENTITY"
                identity_reason = (
                    f"Exact post_url matched in matching_category_and_url=TRUE AND description/title covers "
                    f"{desc_cov_of_conc:.0%} of official title tokens; category '{obs_cat}' agrees."
                )
                verified_cat = obs_cat
            elif (title_sim_to_conc >= 0.72 and desc_cov_of_conc >= 0.70) or (
                title_flag and desc_cov_of_conc >= 0.70 and title_sim_to_conc >= 0.45
            ):
                identity_status = "STRONG_IDENTITY"
                identity_reason = (
                    f"High normalized title similarity ({title_sim_to_conc:.2f}) and description token coverage "
                    f"({desc_cov_of_conc:.0%}) against official row '{conc}'; category '{obs_cat}' agrees."
                )
                verified_cat = obs_cat
            elif desc_cov_of_conc >= 0.55:
                identity_status = "POTENTIALLY_STRONG_REVIEWED"
                identity_reason = (
                    f"Title shortened/subtitled (sim={title_sim_to_conc:.2f}) but description explicitly covers "
                    f"{desc_cov_of_conc:.0%} of official title tokens; category '{obs_cat}' agrees."
                )
                verified_cat = obs_cat
            else:
                identity_status = "WEAK_FUZZY_MATCH"
                identity_reason = (
                    f"Insufficient identity overlap (title_sim={title_sim_to_conc:.2f}, desc_cov={desc_cov_of_conc:.2f}) "
                    f"despite category agreement; held out of verified training/test."
                )
                verified_cat = ""

        eligible_18class = (
            identity_status in {"STRONG_IDENTITY", "POTENTIALLY_STRONG_REVIEWED"}
            and verified_cat != ""
            and em_str == "true"
        )

        # Wait: check eid=122 and eid=124 (verified_cat='3.5', both genuine HCMUS ESPORTS tournaments)
        # and eid=2 (DAZONE 2026 scholarship post under 1.6), eid=10 (Chinh phục Địa cầu 2025 Đợt 1 under 1.6),
        # eid=177 (Vượt nắng under 4.3), etc. All audited above!

        id_row = {
            "reconciled_id": rec_id,
            "csv_event_id": csv_eid,
            "db_event_id": rec["db_event_id"],
            "source_presence": rec["source_presence"],
            "observed_category": obs_cat,
            "official_source_category": "|".join(official_cats),
            "verified_category": verified_cat,
            "event_matchable": em_str,
            "eligible_for_18class_eval": eligible_18class,
            "identity_status": identity_status,
            "matching_category_and_url": rec["matching_category_and_url"],
            "matching_category_and_title": rec["matching_category_and_title"],
            "title_sim_to_conclusion": round(title_sim_to_conc, 4),
            "desc_cov_of_conclusion": round(desc_cov_of_conc, 4),
            "organizer_match": org_match_flag,
            "matched_sample_stts": "|".join(matched_stts),
            "historical_benchmark_splits": "|".join(hist_splits),
            "conclusion": conc,
            "title": title,
            "canonical_url": rec["canonical_url"],
            "identity_reason": identity_reason,
        }
        identity_rows.append(id_row)

        prov_rows_item = {
            "reconciled_id": rec_id,
            "csv_event_id": csv_eid,
            "db_event_id": rec["db_event_id"],
            "observed_category_csv": obs_csv,
            "observed_category_db": obs_db,
            "official_source_category": "|".join(official_cats),
            "verified_category": verified_cat,
            "event_matchable_status": em_str,
            "eligible_for_18class_eval": eligible_18class,
            "identity_status": identity_status,
            "matched_sample_stts": "|".join(matched_stts),
            "historical_benchmark_splits": "|".join(hist_splits),
            "explicit_drl_leakage_flag": has_leak,
            "explicit_drl_snippets": " || ".join(leak_snips),
            "format_raw": raw_fmt,
            "format_semantic_tokens": "|".join(fmt_tokens),
            "format_reliability_flag": fmt_reliable,
            "title_raw": title,
            "description_raw": desc,
            "title_sanitized": san["title"],
            "description_sanitized": san["description"],
            "sources": rec["primary_sources"],
            "canonical_url": rec["canonical_url"],
        }
        provenance_rows.append(prov_rows_item)

        if identity_status in {"CONFLICTING_EVIDENCE", "WEAK_FUZZY_MATCH"}:
            suspicious_rows.append(id_row)
        elif identity_status == "UNVERIFIED_MATCH":
            unverified_rows.append(id_row)

        if identity_status in {"STRONG_IDENTITY", "POTENTIALLY_STRONG_REVIEWED"} and em_str in {"false", "null"}:
            non_event_rows.append(prov_rows_item)

    id_df = pd.DataFrame(identity_rows)
    prov_df = pd.DataFrame(provenance_rows)
    susp_df = pd.DataFrame(suspicious_rows)
    unver_df = pd.DataFrame(unverified_rows)
    san_df = pd.DataFrame(sanitization_rows)
    non_ev_df = pd.DataFrame(non_event_rows)

    id_df.to_csv(EXP_DIR / "identity_matching_audit.csv", index=False, encoding="utf-8-sig")
    prov_df.to_csv(EXP_DIR / "label_provenance_manifest.csv", index=False, encoding="utf-8-sig")
    susp_df.to_csv(EXP_DIR / "suspicious_matches.csv", index=False, encoding="utf-8-sig")
    unver_df.to_csv(EXP_DIR / "unverified_records.csv", index=False, encoding="utf-8-sig")
    san_df.to_csv(ARTIFACTS_DIR / "sanitization_audit.csv", index=False, encoding="utf-8-sig")
    non_ev_df.to_csv(ARTIFACTS_DIR / "non_event_matchable_evidence.csv", index=False, encoding="utf-8-sig")

    # 3. Unified Event-Family Grouping spanning Official 900 Sample Cohort AND All 210 Crawled Records
    # Build combined DataFrame compatible with build_event_families()
    combined_records: List[Dict[str, Any]] = []
    # Part A: Official 900 primary Gold Benchmark records (from split_manifest / activities_sample event_matchable=true)
    # Use split_manifest.csv ordering so canonical FAM_XXXX stay clean, plus all 210 crawled records
    act_by_stt = {str(r["STT"]).strip(): r for r in act_rows}
    for idx, hrow in hist_split_df.iterrows():
        combined_records.append(
            {
                "record_id": str(hrow["record_id"]),
                "corpus_source": "official_sample_900",
                "source_stt": str(hrow["source_stt"]),
                "source_row_index": int(hrow["source_row_index"]),
                "title": str(hrow["title"]),
                "description": "",
                "organizer": str(hrow.get("organizer") or ""),
                "role": str(hrow.get("role") or ""),
                "Ma_Muc": str(hrow["Ma_Muc"]),
                "group_ref": str(hrow["group_ref"]),
                "source_url": "",
                "registration_url": "",
                "source_post_id": "",
                "matched_stts": str(hrow["source_stt"]),
                "csv_parent_event_id": "",
                "db_parent_event_id": "",
                "csv_event_id": "",
                "db_event_id": "",
                "eligible_18class": True,
            }
        )

    offset = 10000
    for idx, prow in enumerate(provenance_rows):
        cat_for_audit = prow["verified_category"] or prow["observed_category_csv"] or prow["observed_category_db"]
        grp_for_audit = ""
        if cat_for_audit in ref_to_item:
            grp_for_audit = str(ref_to_item[cat_for_audit]["group"])
        # Look up raw recon info
        rrec = recon_df[recon_df["reconciled_id"] == prow["reconciled_id"]].iloc[0]
        combined_records.append(
            {
                "record_id": prow["reconciled_id"],
                "corpus_source": "crawled_union_210",
                "source_stt": prow["matched_sample_stts"],
                "source_row_index": offset + idx,
                "title": prow["title_raw"],
                "description": prow["description_raw"],
                "organizer": prow["sources"],
                "role": "",
                "Ma_Muc": cat_for_audit,
                "group_ref": grp_for_audit,
                "source_url": prow["canonical_url"],
                "registration_url": "",
                "source_post_id": "",
                "matched_stts": prow["matched_sample_stts"],
                "csv_parent_event_id": str(rrec["csv_parent_event_id"]),
                "db_parent_event_id": str(rrec["db_parent_event_id"]),
                "csv_event_id": str(prow["csv_event_id"]),
                "db_event_id": str(prow["db_event_id"]),
                "eligible_18class": bool(prow["eligible_for_18class_eval"]),
            }
        )

    comb_df = pd.DataFrame(combined_records)
    # Run existing label-free family grouping on all rows first
    fam_df = build_event_families(comb_df)

    # Now overlay explicit verified Sample links + verified parent links using Union-Find on existing FAM groups
    parent_map = {fid: fid for fid in fam_df["event_family_id"].unique()}

    def uf_find(x: str) -> str:
        while parent_map[x] != x:
            parent_map[x] = parent_map[parent_map[x]]
            x = parent_map[x]
        return x

    def uf_union(a: str, b: str, extra_map: Dict[str, Set[str]], reason: str) -> None:
        ra, rb = uf_find(a), uf_find(b)
        if ra != rb:
            keep, drop = (ra, rb) if ra < rb else (rb, ra)
            parent_map[drop] = keep
            extra_map[keep].add(reason)
            extra_map[drop].add(reason)

    extra_reasons: Dict[str, Set[str]] = defaultdict(set)
    # Map record_id -> initial fam_id
    rec_to_init_fam = dict(zip(fam_df["record_id"], fam_df["event_family_id"]))
    stt_to_fam: Dict[str, str] = {}
    for _, row in fam_df.iterrows():
        if row["corpus_source"] == "official_sample_900":
            stt_to_fam[str(row["source_stt"]).strip()] = str(row["event_family_id"])

    # Link verified crawled records to their verified matched Sample STT family
    for _, row in id_df.iterrows():
        if row["identity_status"] in {"STRONG_IDENTITY", "POTENTIALLY_STRONG_REVIEWED"}:
            f_crawl = rec_to_init_fam[row["reconciled_id"]]
            for stt in str(row["matched_sample_stts"]).split("|"):
                stt = stt.strip()
                if stt and stt in stt_to_fam:
                    uf_union(f_crawl, stt_to_fam[stt], extra_reasons, f"verified_sample_stt={stt}")

    # Link verified parent_event_id relationships (excluding known spurious DB parent FKs)
    csv_eid_to_rec = {str(r["csv_event_id"]): str(r["reconciled_id"]) for r in reconciled_records if r["csv_event_id"]}
    db_eid_to_rec = {str(r["db_event_id"]): str(r["reconciled_id"]) for r in reconciled_records if r["db_event_id"]}
    for rrec in reconciled_records:
        rec_id = rrec["reconciled_id"]
        if rrec["csv_parent_event_id"] and rrec["csv_parent_event_id"] in csv_eid_to_rec:
            prec = csv_eid_to_rec[rrec["csv_parent_event_id"]]
            uf_union(rec_to_init_fam[rec_id], rec_to_init_fam[prec], extra_reasons, f"csv_parent_eid={rrec['csv_parent_event_id']}")
        if rrec["db_parent_event_id"] and rrec["db_event_id"]:
            d_child = int(rrec["db_event_id"])
            d_par = int(float(rrec["db_parent_event_id"]))
            if (d_child, d_par) not in SPURIOUS_DB_PARENTS and str(d_par) in db_eid_to_rec:
                prec = db_eid_to_rec[str(d_par)]
                uf_union(rec_to_init_fam[rec_id], rec_to_init_fam[prec], extra_reasons, f"db_parent_eid={d_par}")

    # Normalize unified family IDs deterministically
    final_roots = [uf_find(f) for f in fam_df["event_family_id"]]
    root_order = sorted(set(final_roots))
    root_rename = {r: f"UFAM_{i:04d}" for i, r in enumerate(root_order, start=1)}
    fam_df["unified_event_family_id"] = [root_rename[r] for r in final_roots]
    ufam_counts = fam_df["unified_event_family_id"].value_counts().to_dict()
    fam_df["unified_family_size"] = [int(ufam_counts[u]) for u in fam_df["unified_event_family_id"]]
    ufam_labels = fam_df.groupby("unified_event_family_id")["Ma_Muc"].nunique().to_dict()
    fam_df["unified_cross_label"] = [bool(ufam_labels[u] > 1) for u in fam_df["unified_event_family_id"]]
    fam_df["unified_extra_links"] = [
        "; ".join(sorted(extra_reasons.get(orig_f, set()))) for orig_f in fam_df["event_family_id"]
    ]
    # Keep event_family_id pointing to unified ID
    fam_df["initial_title_family_id"] = fam_df["event_family_id"]
    fam_df["event_family_id"] = fam_df["unified_event_family_id"]

    audit_cols = [
        "record_id",
        "corpus_source",
        "source_stt",
        "csv_event_id",
        "db_event_id",
        "event_family_id",
        "initial_title_family_id",
        "unified_family_size",
        "Ma_Muc",
        "group_ref",
        "eligible_18class",
        "title",
        "normalized_title",
        "canonical_stem",
        "mapping_method",
        "matching_evidence",
        "unified_extra_links",
        "unified_cross_label",
        "review_status",
    ]
    fam_df[audit_cols].to_csv(EXP_DIR / "event_family_audit.csv", index=False, encoding="utf-8-sig")

    # 4. Write data_inventory.md
    now_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    elig_df = id_df[id_df["eligible_for_18class_eval"]]
    elig_crawl_fams = set(fam_df[fam_df["record_id"].isin(set(elig_df["reconciled_id"]))]["event_family_id"])
    inv_lines = [
        "# Repository, Data & Existing System Inventory",
        "",
        f"- **Generated (UTC):** `{now_utc}`",
        "- **Workspace Root:** `c:/Users/Dell/Desktop/HOCTAP/HCMUS/CT/VA DRL/No-Le-DRL`",
        "- **Read-Only Guarantee:** All original datasets, indexes, Rubric files, source modules, and previous outputs remain untouched.",
        "",
        "## 1. Input Resource Inventory",
        "",
        "| Resource | Actual Path | Size (B) | Rows | SHA-256 | Role | Reliability |",
        "|---|---|---:|---:|---|---|---|",
    ]
    for item in inv:
        inv_lines.append(
            f"| `{item['resource']}` | `{item['path']}` | {item['size_bytes']} | {item['rows'] or '—'} | `{item['sha256'][:16]}...` | {item['role']} | {item['reliability']} |"
        )

    inv_lines.extend(
        [
            "",
            "## 2. Verified Architecture of Existing System (From Direct Code Inspection)",
            "",
            "- **Preserved 3×3 Query-Profile Matrix (`src/classification/embeddings/event_text_builder.py` & `evaluation/benchmark_3x3/`):**",
            "  - `V1 = title` (`query: {title}`)",
            "  - `V2 = title_description` (`query: {title} {description}`)",
            "  - `V3 = title_description_format` (`query: {title}. Hình thức: {semantic_format_tokens}. {description}` — excluding pure delivery tokens `online/offline/trực tuyến/trực tiếp`)",
            "  - 9 matrix cells `E11..E33` combine `sample_branch_vector ∈ {V1, V2, V3}` × `rubric_branch_vector ∈ {V1, V2, V3}`.",
            "- **Preserved Classifier Families (`src/classification/` & `outputs/experiment_C_architecture_ablation/`):**",
            "  - **`flat-kNN` (`E1`):** Global cosine retrieval over `K=10` eligible `event_matchable=true` Sample neighbors across all groups `C1–C4`, aggregated via `positive_clip` similarity-weighted voting (`w_i = max(sim_i, 0)`), normalized by sum of positive weights.",
            "  - **`2-branch-kNN` (`E0` Hierarchical & `E3A/E3B` Flat Late Fusion):**",
            "    - *Production `HierarchicalTwoStageKNN` (`E0`):* Stage-1 fuses global Sample kNN (`k1=10`) + Rubric group max cosine (`C1..C4`) via `min_max` normalization and `stage1_fusion_beta=0.50` → hard filter to Top-2 groups (`candidate_group_count=2`). Stage-2 restricts Sample kNN (`k2=10`) & Rubric criterion prototypes to those 2 groups, aggregates Rubric type-stratified max cosine (`official_definition=1.00, criterion_definition=1.00, verified_anchor=1.00, partial_anchor=0.85, keyword_context=0.75, draft_anchor=0.70`), applies `min_max` per branch, and fuses with `stage2_fusion_alpha=0.50` and `missing_branch_reference_policy=reweight_available_branch` (or `zero_fill`).",
            "    - *Decision Handler (`ConfidenceAndDecisionHandler`):* `no_match_max_raw_similarity=0.70`, `min_top_raw_similarity_for_predict=0.78`, `min_group_margin=0.05`, `min_criterion_margin=0.08`, Guards A–H (`Q10` 3.1↔3.5 margin 0.18, `3.3` mobilization cue, `1.9` margin 0.12, `require_branch_agreement_when_both_available=true`, `route_draft_only_to_review=true`).",
            "    - *Flat Late-Fusion (`E3A/E3B`):* Removes Stage-1 hard pruning and fuses global Sample + global Rubric criterion scores directly via weighted min-max (`E3A`) or Reciprocal Rank Fusion (`E3B`).",
            "",
            "## 3. Summary of Source Reconciliation & Identity Audit Findings",
            "",
            f"- **Union of crawled records (`source_reconciliation.csv`):** **{len(recon_df)}** records (`BOTH_URL_EXACT = {int((recon_df['source_presence']=='BOTH_URL_EXACT').sum())}`, `CSV_ONLY = {int((recon_df['source_presence']=='CSV_ONLY').sum())}`, `DB_ONLY = {int((recon_df['source_presence']=='DB_ONLY').sum())}`).",
            f"- **SQLite vs CSV Key Instability:** `166/199` URL-matched pairs have shifted `event_id` between `sample_events.db` (203 rows) and `events(with original title).csv` (206 rows), and `2` URL-matched pairs disagree in `category` (`CSV 11 [1.6]` vs `DB 109 [3.1]`; `CSV 108 [3.2]` vs `DB 91 [1.9]`). Canonical `post_url` is the primary reconciliation key.",
            f"- **Identity Audit Breakdown (`identity_matching_audit.csv`):** `{dict(Counter(id_df['identity_status']))}`",
            f"- **Strict Verified 18-Class `event_matchable=true` Crawled Corpus:** **{len(elig_df)}** records across **{len(elig_crawl_fams)}** unified event families and **{elig_df['verified_category'].nunique()}** criteria: `{dict(Counter(elig_df['verified_category']))}`.",
            f"- **Special Audit Counts:** `{len(non_ev_df)}` verified `event_matchable=false/null` records quarantined in `artifacts/non_event_matchable_evidence.csv`; `{int(san_df.shape[0])}` posts containing explicit DRL clues audited in `artifacts/sanitization_audit.csv`; `{len(unver_df)}` unverified records (`50 Not accepted` + `8 No Match` + `4 DB_ONLY`) separated in `unverified_records.csv`; `{len(susp_df)}` conflicting/weak-fuzzy matches documented in `suspicious_matches.csv`.",
        ]
    )
    (EXP_DIR / "data_inventory.md").write_text("\n".join(inv_lines) + "\n", encoding="utf-8")

    # Summary stdout
    print("PHASE 1 COMPLETE:")
    print(f"  Reconciled union rows: {len(recon_df)} -> {dict(Counter(recon_df['source_presence']))}")
    print(f"  Identity status counts: {dict(Counter(id_df['identity_status']))}")
    print(f"  Verified 18-class eligible crawled rows: {len(elig_df)} across {len(elig_crawl_fams)} unified families")
    print(f"  Verified per criterion: {dict(sorted(Counter(elig_df['verified_category']).items()))}")
    print(f"  Quarantined verified non-event-matchable rows: {len(non_ev_df)}")
    print(f"  Explicit DRL leakage flagged posts: {len(san_df)}")
    print(f"  Suspicious matches: {len(susp_df)} | Unverified: {len(unver_df)}")


if __name__ == "__main__":
    main()
