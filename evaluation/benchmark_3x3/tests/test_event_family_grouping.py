"""Tests for deterministic label-free event-family grouping rules."""

from __future__ import annotations

import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.event_family import build_event_families


def _make_df(rows):
    base = []
    for idx, (stt, title, ma_muc) in enumerate(rows, start=1):
        base.append(
            {
                "record_id": f"rec_{stt}",
                "source_stt": str(stt),
                "source_row_index": idx,
                "title": title,
                "description": "",
                "format": "",
                "Ma_Muc": ma_muc,
                "group_ref": f"C{ma_muc[0]}",
                "organizer": "FIT",
                "role": "Tham gia",
            }
        )
    return pd.DataFrame(base)


def test_cross_label_editions_and_urls_share_family_while_unrelated_stay_separate() -> None:
    df = _make_df(
        [
            ("1", "Cuộc thi Thi thử TOEIC 2025", "1.6"),
            ("2", "Cuộc thi Thi thử TOEIC 2026", "1.6"),
            ("3", "Đêm nhạc hội Chào tân sinh viên 2025", "3.5"),
            ("4", "Đêm nhạc hội Chào tân sinh viên 2025", "3.10"),
            ("5", "Hội thảo Trí tuệ nhân tạo ứng dụng", "1.9"),
            ("6", "Hội thảo Khởi nghiệp đổi mới sáng tạo", "1.9"),
        ]
    )
    grouped = build_event_families(df)
    fam_by_stt = dict(zip(grouped["source_stt"], grouped["event_family_id"]))

    # Recurring yearly edition shares same family
    assert fam_by_stt["1"] == fam_by_stt["2"]
    # Same event with different Ma_Muc labels shares same family & flags cross_label_family
    assert fam_by_stt["3"] == fam_by_stt["4"]
    row3 = grouped[grouped["source_stt"] == "3"].iloc[0]
    assert bool(row3["cross_label_family"]) is True
    # Unrelated topics must stay in distinct families despite sharing "Hội thảo"
    assert fam_by_stt["5"] != fam_by_stt["6"]
