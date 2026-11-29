"""Unit tests for P8 EXPLAIN v3.1 Vietnamese templates & validator (§5.1–§5.3, §9.1 #5)."""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import pytest
import yaml

from src.recommendation.config import load_recommendation_config
from src.recommendation.explain_templates import (
    DEFAULT_TEMPLATES_PATH,
    REQUIRED_BANNER_CODES,
    REQUIRED_CLAUSE_CODES,
    REQUIRED_CODES,
    REQUIRED_MATCH_PRIORITY_CODES,
    REQUIRED_SECONDARY_CODES,
    REQUIRED_SELECTION_CODES,
    REQUIRED_STRENGTH_CODES,
    REQUIRED_TRADEOFF_CODES,
    REQUIRED_WARNING_CODES,
    REQUIRED_WHYNOT_CODES,
    SAMPLE_FACTS,
    TemplateValidationError,
    format_count,
    format_days,
    format_minutes,
    format_percent,
    format_points,
    get_whynot_template,
    load_templates_config,
    main,
    render_clause,
    render_combo,
    render_secondary,
    select_variant,
    validate_templates_config,
)


def test_real_templates_yaml_passes_validation_100_percent() -> None:
    cfg = load_templates_config(DEFAULT_TEMPLATES_PATH, validate=True)
    errors = validate_templates_config(cfg)
    assert errors == []
    assert cfg["version"] == "3.1.0"
    assert cfg.get("combos") == {}

    # Verify all required groups are 100% present
    for code in REQUIRED_CLAUSE_CODES:
        assert code in cfg["clauses"], f"Missing clause {code}"
    for code in REQUIRED_SECONDARY_CODES:
        assert code in cfg["secondary"], f"Missing secondary {code}"
    for code in REQUIRED_WHYNOT_CODES:
        assert code in cfg["whynot"], f"Missing whynot {code}"

    assert len(REQUIRED_BANNER_CODES) == 10
    assert len(REQUIRED_SELECTION_CODES) == 3
    assert len(REQUIRED_MATCH_PRIORITY_CODES) == 13
    assert len(REQUIRED_STRENGTH_CODES) == 13
    assert len(REQUIRED_TRADEOFF_CODES) == 8
    assert len(REQUIRED_WARNING_CODES) == 9
    assert len(REQUIRED_SECONDARY_CODES) == 13
    assert len(REQUIRED_WHYNOT_CODES) == 8
    assert len(REQUIRED_CODES) == (
        len(REQUIRED_CLAUSE_CODES)
        + len(REQUIRED_SECONDARY_CODES)
        + len(REQUIRED_WHYNOT_CODES)
    )


def test_c4_interest_codes_all_present_and_renderable() -> None:
    cfg = load_templates_config()
    c4_details = (
        "MATCH_CHIP",
        "MATCH_LEARNED",
        "MATCH_TEXT",
        "MATCH_SIMILAR_EVENT",
        "MATCH_PROFILE",
    )
    for detail in c4_details:
        mp_code = f"MATCH_PRIORITY.INTEREST.{detail}"
        st_code = f"STRENGTH.INTEREST.{detail}"
        sec_code = f"INTEREST.{detail}"

        mp_text = render_clause(cfg, mp_code, SAMPLE_FACTS, event_id="ev_c4")
        st_text = render_clause(cfg, st_code, SAMPLE_FACTS, event_id="ev_c4")
        sec_text = render_secondary(cfg, sec_code, SAMPLE_FACTS, event_id="ev_c4")

        assert 0 < len(mp_text) <= 240
        assert 0 < len(st_text) <= 240
        assert 0 < len(sec_text) <= 240

    # Verify similar_title & similar_action actually appear in MATCH_SIMILAR_EVENT
    sim_text = render_clause(
        cfg,
        "MATCH_PRIORITY.INTEREST.MATCH_SIMILAR_EVENT",
        SAMPLE_FACTS,
        event_id="ev_sim",
    )
    assert SAMPLE_FACTS["similar_title"] in sim_text
    assert SAMPLE_FACTS["similar_action"] in sim_text


def test_no_rank_comparison_wording_in_templates() -> None:
    cfg = load_templates_config()
    forbidden = ("rank_declared", "rank_delta", "hạng #", "từ hạng")
    for section in ("clauses", "secondary"):
        for code, variants in cfg[section].items():
            for text in variants:
                lowered = text.lower()
                for token in forbidden:
                    assert token not in lowered, f"Forbidden rank wording {token!r} in {code}"


def test_recommendation_config_has_p8_explain_and_updated_dismiss_reasons() -> None:
    rec_cfg = load_recommendation_config()
    boosts = rec_cfg["profile"]["weight_adaptation"]["dismiss_reason_boosts"]
    assert "schedule_conflict" not in boosts
    assert set(boosts.keys()) == {
        "too_far",
        "inconvenient_time",
        "too_busy",
        "low_points",
        "not_interested",
        "deadline_too_close",
    }
    assert boosts["too_far"] == {"w3_fit": 0.06}
    assert boosts["inconvenient_time"] == {"w3_fit": 0.06}

    explain = rec_cfg["explain"]
    assert explain["enabled"] is True
    assert explain["templates_path"] == "configs/explain_templates.vi.yaml"
    assert explain["high_priority_min_weight"] == pytest.approx(0.25)
    assert explain["interest_detail"]["min_source_scaled"] == pytest.approx(0.35)
    assert explain["interest_detail"]["min_similar_event_cos"] == pytest.approx(0.80)
    assert explain["interest_detail"]["similar_title_max_chars"] == 60
    assert explain["smooth"]["enabled"] is False
    assert explain["smooth"]["timeout_ms"] == 1500
    assert explain["smooth"]["max_length"] == 240
    assert explain["smooth"]["cache_max_entries"] == 512


def test_validator_catches_missing_codes() -> None:
    base = load_templates_config()

    # Missing clause
    cfg_clause = copy.deepcopy(base)
    del cfg_clause["clauses"]["MATCH_PRIORITY.INTEREST.MATCH_SIMILAR_EVENT"]
    errs = validate_templates_config(cfg_clause)
    assert any("missing_code" in e and "MATCH_SIMILAR_EVENT" in e for e in errs)

    # Missing secondary
    cfg_sec = copy.deepcopy(base)
    del cfg_sec["secondary"]["INTEREST.MATCH_LEARNED"]
    errs = validate_templates_config(cfg_sec)
    assert any("missing_code" in e and "secondary.INTEREST.MATCH_LEARNED" in e for e in errs)

    # Missing whynot
    cfg_wn = copy.deepcopy(base)
    del cfg_wn["whynot"]["too_far"]
    errs = validate_templates_config(cfg_wn)
    assert any("missing_code" in e and "whynot.too_far" in e for e in errs)


def test_validator_catches_placeholder_mismatch_between_variants() -> None:
    cfg = copy.deepcopy(load_templates_config())
    cfg["clauses"]["STRENGTH.GAIN.POINTS"] = [
        "Cộng {points} điểm ĐRL thuộc nhóm {group_id}.",
        "Tích lũy {points} điểm ĐRL ngay trong học kỳ.",  # missing {group_id}
    ]
    errs = validate_templates_config(cfg)
    assert any("placeholder_mismatch" in e and "STRENGTH.GAIN.POINTS" in e for e in errs)


def test_validator_catches_hardcoded_digits_in_templates() -> None:
    base = load_templates_config()

    # Digit in clause
    cfg1 = copy.deepcopy(base)
    cfg1["clauses"]["STRENGTH.FIT.ONLINE"] = ["Tổ chức trực tuyến, tiết kiệm 30 phút di chuyển."]
    errs1 = validate_templates_config(cfg1)
    assert any("hardcoded_digit" in e and "STRENGTH.FIT.ONLINE" in e for e in errs1)

    # Digit in secondary
    cfg2 = copy.deepcopy(base)
    cfg2["secondary"]["FIT.ONLINE"] = ["trực tuyến tiết kiệm 15 phút"]
    errs2 = validate_templates_config(cfg2)
    assert any("hardcoded_digit" in e and "secondary.FIT.ONLINE" in e for e in errs2)

    # Digit in whynot
    cfg3 = copy.deepcopy(base)
    cfg3["whynot"]["too_far"]["suggestion"] = "Giảm khoảng cách dưới 45 phút."
    errs3 = validate_templates_config(cfg3)
    assert any("hardcoded_digit" in e and "whynot.too_far.suggestion" in e for e in errs3)


def test_validator_catches_max_length_exceeded() -> None:
    cfg = copy.deepcopy(load_templates_config())
    cfg["clauses"]["STRENGTH.FIT.ONLINE"] = ["Tổ chức trực tuyến rất thuận tiện. " * 10]
    errs = validate_templates_config(cfg)
    assert any("max_length_exceeded" in e and "STRENGTH.FIT.ONLINE" in e for e in errs)


def test_validator_optional_combos_rules() -> None:
    base = load_templates_config()

    # Valid combo whose placeholders are a subset of constituent union
    cfg_ok = copy.deepcopy(base)
    combo_key = "MATCH_PRIORITY.GAIN.POINTS|FIT.ONLINE|TRADEOFF.FIT.EXAM_WEEK"
    cfg_ok["combos"] = {
        combo_key: [
            "Cộng {points} điểm ĐRL ({group_id}) và tổ chức trực tuyến{behavior_suffix}, dù diễn ra trong tuần thi."
        ]
    }
    assert validate_templates_config(cfg_ok) == []
    rendered = render_combo(cfg_ok, combo_key, SAMPLE_FACTS, event_id="ev_1")
    assert rendered is not None and "C3" in rendered and "5" in rendered

    # Invalid combo: uses placeholder {travel} not present in constituent clauses
    cfg_bad_ph = copy.deepcopy(base)
    cfg_bad_ph["combos"] = {
        "MATCH_PRIORITY.GAIN.POINTS|FIT.ONLINE": [
            "Cộng {points} điểm ĐRL ({group_id}), di chuyển {travel} phút{behavior_suffix}."
        ]
    }
    errs = validate_templates_config(cfg_bad_ph)
    assert any("combo_placeholder_not_subset" in e for e in errs)

    # Invalid combo: hardcoded digit
    cfg_bad_digit = copy.deepcopy(base)
    cfg_bad_digit["combos"] = {
        "STRENGTH.FIT.ONLINE|GAIN.POINTS": [
            "Trực tuyến và cộng 5 điểm ĐRL ({points})."
        ]
    }
    errs_digit = validate_templates_config(cfg_bad_digit)
    assert any("hardcoded_digit" in e for e in errs_digit)


def test_deterministic_variant_selection_matches_sha1_formula() -> None:
    variants = ["v0", "v1", "v2", "v3"]
    event_id = "ev_hcmus_042"
    code = "MATCH_PRIORITY.GAIN.POINTS"
    expected_idx = (
        int(hashlib.sha1(f"{event_id}|{code}".encode("utf-8")).hexdigest(), 16)
        % len(variants)
    )
    chosen_1 = select_variant(variants, event_id=event_id, code=code)
    chosen_2 = select_variant(variants, event_id=event_id, code=code)
    assert chosen_1 == chosen_2 == variants[expected_idx]

    # Banner mode (event_id=None) uses sha1(code)
    banner_idx = int(hashlib.sha1(code.encode("utf-8")).hexdigest(), 16) % len(variants)
    assert select_variant(variants, event_id=None, code=code) == variants[banner_idx]


def test_number_formatters() -> None:
    assert format_points(3.0) == "3"
    assert format_points(2.5) == "2.5"
    assert format_points(1.25) == "1.25"
    assert format_points(0.0) == "0"

    assert format_percent(0.40) == "40"
    assert format_percent(0.266) == "27"

    assert format_minutes(15) == "15"
    assert format_minutes(29.6) == "30"

    assert format_days(0.5) == "0.5"
    assert format_days(2.0) == "2"
    assert format_days(2.5) == "2.5"
    assert format_days(14.3) == "14"

    assert format_count(3) == "3"


def test_whynot_lookup_all_eight_codes() -> None:
    cfg = load_templates_config()
    for code in REQUIRED_WHYNOT_CODES:
        item = get_whynot_template(cfg, code)
        assert item["label"]
        assert item["suggestion"]


def test_cli_check_passes_real_yaml_and_fails_invalid_yaml(tmp_path: Path) -> None:
    assert main(["--check", "--path", str(DEFAULT_TEMPLATES_PATH)]) == 0

    bad_cfg = copy.deepcopy(load_templates_config())
    bad_cfg["clauses"]["STRENGTH.FIT.ONLINE"] = ["Tiết kiệm 20 phút di chuyển."]
    bad_file = tmp_path / "bad_templates.yaml"
    bad_file.write_text(yaml.safe_dump(bad_cfg, allow_unicode=True), encoding="utf-8")

    assert main(["--check", "--path", str(bad_file)]) == 1
    with pytest.raises(TemplateValidationError):
        load_templates_config(bad_file, validate=True)
