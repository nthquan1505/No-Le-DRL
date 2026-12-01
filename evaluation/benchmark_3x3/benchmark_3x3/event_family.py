"""Label-free deterministic event-family grouping to prevent cross-split leakage."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, List, Set, Tuple

import pandas as pd


_STOPWORDS = frozenset(
    {
        "hoat",
        "dong",
        "hoạt",
        "động",
        "chuong",
        "trinh",
        "chương",
        "trình",
        "su",
        "kien",
        "sự",
        "kiện",
        "hoi",
        "thao",
        "hội",
        "thảo",
        "cuoc",
        "thi",
        "cuộc",
        "giai",
        "giải",
        "ngay",
        "ngày",
        "sinh",
        "vien",
        "viên",
        "khoa",
        "truong",
        "trường",
        "hcmus",
        "lan",
        "lần",
        "thu",
        "thứ",
        "nam",
        "năm",
        "hoc",
        "học",
        "ky",
        "kỳ",
        "cua",
        "của",
        "va",
        "và",
        "ve",
        "về",
        "cho",
        "tai",
        "tại",
        "trong",
        "the",
        "of",
        "and",
        "for",
        "in",
    }
)

_EDITION_PATTERNS = (
    re.compile(r"\bnăm học\s*(?:20\d{2}\s*[-–/]\s*20\d{2}|2\d\s*[-–/]\s*2\d)\b"),
    re.compile(r"\bnh\s*2\d\s*[-–/]\s*2\d\b"),
    re.compile(r"\bhọc\s*kỳ\s*(?:[123]|i{1,3}|iv)\b"),
    re.compile(r"\bhk\s*[123]\b"),
    re.compile(r"\btháng\s*\d{1,2}(?:\s*[/\-]\s*\d{2,4})?\b"),
    re.compile(r"\b\d{1,2}\s*/\s*\d{1,2}(?:\s*/\s*\d{2,4})?\b"),
    re.compile(r"\b20\d{2}\s*[-–/]\s*20\d{2}\b"),
    re.compile(r"\b20\d{2}\b"),
    re.compile(r"\blần\s*(?:thứ)?\s*(?:[ivxlcdm]+|\d+)\b"),
    re.compile(r"\b(?:mùa|season|đợt|kỳ|số|chặng|vòng|khóa|batch|round)\s*(?:thứ\s*)?(?:[ivxlcdm]+|\d+)\b"),
)

_GENERIC_PREFIX_RE = re.compile(r"^(?:hoạt động|chương trình|sự kiện)\s+")


def normalize_title_exact(text: str) -> str:
    norm = unicodedata.normalize("NFC", str(text or "")).lower()
    norm = re.sub(r"[\"'`“”‘’()\[\]{}:;,.!?/\\|–—\-_+*]+", " ", norm)
    return re.sub(r"\s+", " ", norm).strip()


def canonical_edition_stem(text: str, *, min_stem_chars: int = 6, min_stem_tokens: int = 2) -> str:
    """Strip edition/year/semester markers while guarding against collapsing to empty/generic stems."""
    base = normalize_title_exact(text)
    if not base:
        return ""
    stripped = base
    for pat in _EDITION_PATTERNS:
        stripped = pat.sub(" ", stripped)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    no_prefix = _GENERIC_PREFIX_RE.sub("", stripped).strip()

    meaningful_tokens = [t for t in no_prefix.split() if t not in _STOPWORDS and not t.isdigit()]
    if len(no_prefix) >= min_stem_chars and len(meaningful_tokens) >= min_stem_tokens:
        return no_prefix
    fallback_tokens = [t for t in stripped.split() if t not in _STOPWORDS and not t.isdigit()]
    if len(stripped) >= min_stem_chars and len(fallback_tokens) >= min_stem_tokens:
        return stripped
    return base


def _distinctive_tokens(text: str) -> Set[str]:
    return {t for t in text.split() if len(t) >= 2 and t not in _STOPWORDS and not t.isdigit()}


def _jaccard(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        if ra < rb:
            self.parent[rb] = ra
        else:
            self.parent[ra] = rb
        return True


def build_event_families(
    primary_df: pd.DataFrame,
    *,
    fuzzy_high_threshold: float = 0.88,
    fuzzy_jaccard_threshold: float = 0.75,
    fuzzy_review_threshold: float = 0.82,
    min_stem_chars: int = 6,
    min_stem_tokens: int = 2,
) -> pd.DataFrame:
    """Group cohort records into leakage-safe `event_family_id`s using label-free evidence only."""
    if len(primary_df) == 0:
        return primary_df.copy()

    df = primary_df.copy().reset_index(drop=True)
    n = len(df)
    uf = _UnionFind(n)
    methods: List[str] = ["singleton"] * n
    evidences: List[str] = [""] * n
    review_flags: List[str] = ["AUTO_OK"] * n

    norm_titles = [normalize_title_exact(t) for t in df["title"]]
    stems = [
        canonical_edition_stem(t, min_stem_chars=min_stem_chars, min_stem_tokens=min_stem_tokens)
        for t in df["title"]
    ]
    df["normalized_title"] = norm_titles
    df["canonical_stem"] = stems

    def union_with_reason(i: int, j: int, method: str, evidence: str, review: str = "AUTO_OK") -> None:
        if uf.union(i, j):
            for idx in (i, j):
                if methods[idx] == "singleton":
                    methods[idx] = method
                evidences[idx] = f"{evidences[idx]}; {evidence}".strip("; ")
                if review != "AUTO_OK":
                    review_flags[idx] = review

    # Step 1: Pre-supplied non-empty event_family_id
    if "provided_event_family_id" in df.columns:
        by_prov: Dict[str, List[int]] = {}
        for idx, fid in enumerate(df["provided_event_family_id"]):
            fval = str(fid or "").strip()
            if fval:
                by_prov.setdefault(fval, []).append(idx)
        for fval, idxs in by_prov.items():
            for k in idxs[1:]:
                union_with_reason(idxs[0], k, "provided_event_family_id", f"provided={fval}")

    # Step 2: Shared source_post_id, source_url, or registration_url
    for col in ("source_post_id", "source_url", "registration_url"):
        if col not in df.columns:
            continue
        by_val: Dict[str, List[int]] = {}
        for idx, val in enumerate(df[col]):
            sval = str(val or "").strip().lower()
            if sval:
                by_val.setdefault(sval, []).append(idx)
        for sval, idxs in by_val.items():
            for k in idxs[1:]:
                union_with_reason(idxs[0], k, f"shared_{col}", f"{col}={sval[:80]}")

    # Step 3: Exact normalized title duplicates
    by_exact: Dict[str, List[int]] = {}
    for idx, nt in enumerate(norm_titles):
        if nt:
            by_exact.setdefault(nt, []).append(idx)
    for nt, idxs in by_exact.items():
        if len(idxs) > 1:
            for k in idxs[1:]:
                union_with_reason(idxs[0], k, "exact_normalized_title", f"exact={nt[:80]}")

    # Step 4: Canonical edition/semester/year stem
    by_stem: Dict[str, List[int]] = {}
    for idx, st in enumerate(stems):
        if st:
            by_stem.setdefault(st, []).append(idx)
    for st, idxs in by_stem.items():
        if len(idxs) > 1:
            for k in idxs[1:]:
                union_with_reason(idxs[0], k, "canonical_edition_stem", f"stem={st[:80]}")

    # Step 5: Conservative fuzzy near-duplicate matching over unique canonical stems
    unique_stem_rep: Dict[str, int] = {}
    for idx, st in enumerate(stems):
        if st and st not in unique_stem_rep:
            unique_stem_rep[st] = idx

    rep_items = list(unique_stem_rep.items())
    rep_tokens = {st: _distinctive_tokens(st) for st, _ in rep_items}
    token_to_stems: Dict[str, List[str]] = {}
    for st, toks in rep_tokens.items():
        for tok in toks:
            token_to_stems.setdefault(tok, []).append(st)

    desc_list = [normalize_title_exact(d) for d in df["description"]] if "description" in df.columns else [""] * n
    checked_pairs: Set[Tuple[str, str]] = set()
    for st_a, idx_a in rep_items:
        toks_a = rep_tokens[st_a]
        if len(st_a) < 10 or len(toks_a) < 2:
            continue
        candidates: Set[str] = set()
        for tok in toks_a:
            candidates.update(token_to_stems.get(tok, ()))
        for st_b in candidates:
            if st_b <= st_a:
                continue
            pair = (st_a, st_b)
            if pair in checked_pairs:
                continue
            checked_pairs.add(pair)
            idx_b = unique_stem_rep[st_b]
            if uf.find(idx_a) == uf.find(idx_b):
                continue
            toks_b = rep_tokens[st_b]
            if len(st_b) < 10 or len(toks_b) < 2:
                continue
            jacc = _jaccard(toks_a, toks_b)
            if jacc < 0.65:
                continue
            ratio = SequenceMatcher(None, st_a, st_b).ratio()
            desc_bonus = False
            if desc_list[idx_a] and desc_list[idx_b] and ratio >= 0.80:
                da = _distinctive_tokens(desc_list[idx_a])
                db = _distinctive_tokens(desc_list[idx_b])
                if _jaccard(da, db) >= 0.70:
                    desc_bonus = True

            if (ratio >= fuzzy_high_threshold and jacc >= fuzzy_jaccard_threshold) or desc_bonus:
                union_with_reason(
                    idx_a,
                    idx_b,
                    "high_confidence_fuzzy_title",
                    f"ratio={ratio:.3f},jacc={jacc:.3f}",
                    review="NEEDS_REVIEW_FUZZY_MATCH",
                )
            elif ratio >= fuzzy_review_threshold and jacc >= 0.72:
                # Conservative merge in borderline near-duplicate band to preclude cross-split leakage
                union_with_reason(
                    idx_a,
                    idx_b,
                    "conservative_near_duplicate",
                    f"ratio={ratio:.3f},jacc={jacc:.3f}",
                    review="NEEDS_MANUAL_REVIEW",
                )

    # Assign deterministic sorted FAM_0001..FAM_XXXX IDs
    comp_members: Dict[int, List[int]] = {}
    for idx in range(n):
        comp_members.setdefault(uf.find(idx), []).append(idx)

    def comp_sort_key(root_id: int) -> Tuple[int, str]:
        members = comp_members[root_id]
        min_row = min(int(df.loc[m, "source_row_index"]) for m in members)
        return (min_row, str(df.loc[members[0], "record_id"]))

    ordered_roots = sorted(comp_members.keys(), key=comp_sort_key)
    root_to_fam: Dict[int, str] = {r: f"FAM_{num:04d}" for num, r in enumerate(ordered_roots, start=1)}

    fam_ids = [root_to_fam[uf.find(i)] for i in range(n)]
    df["event_family_id"] = fam_ids
    fam_sizes = df["event_family_id"].value_counts().to_dict()
    df["family_size"] = [int(fam_sizes[fid]) for fid in fam_ids]

    # Audit cross-label families post-grouping (never used during grouping!)
    fam_labels = df.groupby("event_family_id")["Ma_Muc"].nunique().to_dict()
    df["cross_label_family"] = [bool(fam_labels[fid] > 1) for fid in fam_ids]
    df["mapping_method"] = methods
    df["matching_evidence"] = evidences
    df["review_status"] = [
        "NEEDS_MANUAL_REVIEW" if (review_flags[i] == "NEEDS_MANUAL_REVIEW") else (
            "NEEDS_REVIEW_CROSS_LABEL" if (fam_labels[fam_ids[i]] > 1 and review_flags[i] == "AUTO_OK") else review_flags[i]
        )
        for i in range(n)
    ]
    return df


def write_event_family_mapping(family_df: pd.DataFrame, output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cols = [
        "record_id",
        "source_stt",
        "source_row_index",
        "event_family_id",
        "family_size",
        "title",
        "normalized_title",
        "canonical_stem",
        "organizer",
        "role",
        "Ma_Muc",
        "group_ref",
        "mapping_method",
        "matching_evidence",
        "cross_label_family",
        "review_status",
    ]
    out = family_df.copy()
    for c in cols:
        if c not in out.columns:
            out[c] = ""
    out[cols].to_csv(output_path, index=False, encoding="utf-8-sig")
    return output_path
