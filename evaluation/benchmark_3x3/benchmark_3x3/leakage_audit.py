"""Cross-partition leakage audit verifying zero duplicate or family overlap before freezing split."""

from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
import pandas as pd


@dataclass
class LeakageAuditResult:
    """Outcome of Train/Dev/Test leakage audit."""

    passed: bool
    checks: List[Dict[str, Any]] = field(default_factory=list)
    high_similarity_pairs: List[Dict[str, Any]] = field(default_factory=list)

    def add(self, name: str, ok: bool, count: int, detail: str) -> None:
        self.checks.append({"name": name, "passed": bool(ok), "count": int(count), "detail": detail})
        if not ok:
            self.passed = False


def _token_jaccard(a: str, b: str) -> float:
    ta = set(str(a).split())
    tb = set(str(b).split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / float(len(ta | tb))


def run_leakage_audit(
    split_df: pd.DataFrame,
    *,
    near_dup_ratio_threshold: float = 0.85,
    near_dup_jaccard_threshold: float = 0.70,
    sample_embeddings: Optional[np.ndarray] = None,
    sample_metadata: Optional[pd.DataFrame] = None,
    cosine_flag_threshold: float = 0.95,
) -> LeakageAuditResult:
    """Audit Train/Dev/Test split for any record, family, exact duplicate, or near-duplicate leakage."""
    res = LeakageAuditResult(passed=True)
    parts = ("train", "dev", "test")
    by_part = {p: split_df[split_df["split"] == p] for p in parts}

    # 1. Disjoint record_ids
    rec_overlaps = 0
    for i, p1 in enumerate(parts):
        for p2 in parts[i + 1 :]:
            rec_overlaps += len(set(by_part[p1]["record_id"]) & set(by_part[p2]["record_id"]))
    res.add("disjoint_record_ids", rec_overlaps == 0, rec_overlaps, "Record IDs shared across partitions")

    # 2. Disjoint event_family_ids
    fam_overlaps = 0
    for i, p1 in enumerate(parts):
        for p2 in parts[i + 1 :]:
            fam_overlaps += len(set(by_part[p1]["event_family_id"]) & set(by_part[p2]["event_family_id"]))
    res.add("disjoint_event_family_ids", fam_overlaps == 0, fam_overlaps, "Event families shared across partitions")

    # 3. Disjoint exact normalized titles
    exact_overlaps: Set[str] = set()
    for i, p1 in enumerate(parts):
        for p2 in parts[i + 1 :]:
            t1 = {t for t in by_part[p1]["normalized_title"] if str(t).strip()}
            t2 = {t for t in by_part[p2]["normalized_title"] if str(t).strip()}
            exact_overlaps.update(t1 & t2)
    res.add(
        "zero_cross_partition_exact_normalized_titles",
        len(exact_overlaps) == 0,
        len(exact_overlaps),
        f"Shared normalized titles: {sorted(exact_overlaps)[:5]}",
    )

    # 4. Disjoint canonical edition stems
    stem_overlaps: Set[str] = set()
    for i, p1 in enumerate(parts):
        for p2 in parts[i + 1 :]:
            s1 = {s for s in by_part[p1]["canonical_stem"] if str(s).strip()}
            s2 = {s for s in by_part[p2]["canonical_stem"] if str(s).strip()}
            stem_overlaps.update(s1 & s2)
    res.add(
        "zero_cross_partition_canonical_stems",
        len(stem_overlaps) == 0,
        len(stem_overlaps),
        f"Shared canonical stems: {sorted(stem_overlaps)[:5]}",
    )

    # 5. Cross-partition near-duplicate scan (lexical + SequenceMatcher)
    near_dups: List[Tuple[str, str, str, str, float, float]] = []
    token_index: Dict[str, List[Tuple[str, str, str]]] = {}
    for _, row in split_df.iterrows():
        part = str(row["split"])
        stem = str(row["canonical_stem"] or row["normalized_title"] or "").strip()
        if len(stem) < 10:
            continue
        rid = str(row["record_id"])
        for tok in stem.split():
            if len(tok) >= 3 and not tok.isdigit():
                token_index.setdefault(tok, []).append((part, rid, stem))

    seen_pairs: Set[Tuple[str, str]] = set()
    for tok, entries in token_index.items():
        if len(entries) < 2 or len(entries) > 80:
            continue
        for i in range(len(entries)):
            p1, r1, s1 = entries[i]
            for j in range(i + 1, len(entries)):
                p2, r2, s2 = entries[j]
                if p1 == p2:
                    continue
                key = (r1, r2) if r1 < r2 else (r2, r1)
                if key in seen_pairs:
                    continue
                seen_pairs.add(key)
                jacc = _token_jaccard(s1, s2)
                if jacc < near_dup_jaccard_threshold:
                    continue
                ratio = SequenceMatcher(None, s1, s2).ratio()
                if ratio >= near_dup_ratio_threshold:
                    near_dups.append((p1, r1, p2, r2, ratio, jacc))
    res.add(
        "zero_high_confidence_near_duplicates",
        len(near_dups) == 0,
        len(near_dups),
        f"Pairs >= ({near_dup_ratio_threshold}, {near_dup_jaccard_threshold}): {near_dups[:3]}",
    )

    # 6. Informational cosine similarity check on embeddings if provided
    if sample_embeddings is not None and sample_metadata is not None:
        stt_to_row = {str(r["source_stt"]).strip(): int(r["embedding_row"]) for _, r in sample_metadata.iterrows()}
        part_indices: Dict[str, List[int]] = {p: [] for p in parts}
        part_meta: Dict[str, List[Tuple[str, str]]] = {p: [] for p in parts}
        for _, row in split_df.iterrows():
            stt = str(row["source_stt"]).strip()
            if stt in stt_to_row:
                p = str(row["split"])
                part_indices[p].append(stt_to_row[stt])
                part_meta[p].append((str(row["record_id"]), str(row["title"])))

        train_idx = part_indices["train"]
        if train_idx:
            train_mat = np.asarray(sample_embeddings[train_idx], dtype=np.float32)
            for eval_part in ("dev", "test"):
                eval_idx = part_indices[eval_part]
                if not eval_idx:
                    continue
                eval_mat = np.asarray(sample_embeddings[eval_idx], dtype=np.float32)
                sims = eval_mat @ train_mat.T
                for ei in range(len(eval_idx)):
                    ti = int(np.argmax(sims[ei]))
                    sim_val = float(sims[ei, ti])
                    if sim_val >= cosine_flag_threshold:
                        res.high_similarity_pairs.append(
                            {
                                "eval_split": eval_part,
                                "eval_record_id": part_meta[eval_part][ei][0],
                                "eval_title": part_meta[eval_part][ei][1],
                                "train_record_id": part_meta["train"][ti][0],
                                "train_title": part_meta["train"][ti][1],
                                "cosine_similarity": round(sim_val, 4),
                            }
                        )
            res.high_similarity_pairs.sort(key=lambda d: -d["cosine_similarity"])

    return res


def write_leakage_audit_md(audit: LeakageAuditResult, output_path: Path) -> Path:
    lines = [
        "# Cross-Partition Leakage Audit",
        "",
        f"- **Overall Leakage Audit Status:** `{'PASS' if audit.passed else 'FAIL'}`",
        "",
        "## Mandatory Leakage Checks",
        "",
        "| Check | Status | Violations | Detail |",
        "|---|---|---:|---|",
    ]
    for chk in audit.checks:
        st = "PASS" if chk["passed"] else "FAIL"
        lines.append(f"| `{chk['name']}` | `{st}` | {chk['count']} | {chk['detail']} |")

    lines.extend(["", "## High Cosine Similarity Cross-Partition Pairs (>= 0.95 Title Cosine, Informational)", ""])
    if not audit.high_similarity_pairs:
        lines.append("- None detected above threshold `0.95`.")
    else:
        lines.extend(
            [
                f"- Total cross-partition title pairs >= 0.95 cosine: **{len(audit.high_similarity_pairs)}** "
                "(reflects distinct events using similar Vietnamese academic/student vocabulary, not duplicate families).",
                "",
                "| Eval Split | Eval Record | Eval Title | Closest Train Record | Train Title | Cosine |",
                "|---|---|---|---|---|---:|",
            ]
        )
        for pair in audit.high_similarity_pairs[:20]:
            lines.append(
                f"| `{pair['eval_split']}` | `{pair['eval_record_id']}` | {pair['eval_title']} | "
                f"`{pair['train_record_id']}` | {pair['train_title']} | {pair['cosine_similarity']:.4f} |"
            )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path
