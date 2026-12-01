"""Unit tests for Layer 3 Optional Text Smoother & Guardrails (§5.4, §9.1 #6)."""

from __future__ import annotations

import time
from typing import Callable, List

from src.recommendation.config import load_recommendation_config
from src.recommendation.explain_smoother import (
    ExplainSmoother,
    SmoothConfig,
    TextSmootherProvider,
    build_cache_key,
    mask_text,
    restore_text,
)


class StubSmootherProvider:
    """Deterministic stub implementing TextSmootherProvider for unit tests."""

    def __init__(
        self,
        fn: Callable[[str], str],
        *,
        model_id: str = "stub-small-v1",
        delay_sec: float = 0.0,
    ) -> None:
        self.model_id = model_id
        self._fn = fn
        self._delay_sec = delay_sec
        self.calls: List[str] = []

    def smooth(self, masked_text: str, *, timeout_ms: int) -> str:
        self.calls.append(masked_text)
        if self._delay_sec > 0:
            time.sleep(self._delay_sec)
        return self._fn(masked_text)


SAMPLE_TEXT = (
    "Cộng 5 điểm vào nhóm C3 bạn còn thiếu 8 điểm, khớp với ưu tiên điểm ĐRL của bạn. "
    "Cộng thêm: tổ chức trực tuyến."
)
SAMPLE_FACTS = {
    "points": "5",
    "group_id": "C3",
    "gap": "8",
}
SAMPLE_CODES = ["MATCH_PRIORITY.GAIN.FILL_SHORTFALL", "BONUS.FIT.ONLINE"]


def test_disabled_by_default_makes_zero_provider_calls() -> None:
    rec_cfg = load_recommendation_config()
    smooth_cfg = SmoothConfig.from_dict(rec_cfg["explain"]["smooth"])
    assert smooth_cfg.enabled is False

    provider = StubSmootherProvider(lambda s: "Không bao giờ được gọi.")
    assert isinstance(provider, TextSmootherProvider)

    smoother = ExplainSmoother(config=smooth_cfg, provider=provider)
    result = smoother.smooth_summary(
        SAMPLE_TEXT,
        facts=SAMPLE_FACTS,
        reason_codes=SAMPLE_CODES,
        template_version="3.1.0",
    )
    assert result.text == SAMPLE_TEXT
    assert result.smoothed is False
    assert result.rejection_reason == "disabled"
    assert len(provider.calls) == 0


def test_enabled_without_provider_falls_back_cleanly() -> None:
    smoother = ExplainSmoother(config=SmoothConfig(enabled=True), provider=None)
    result = smoother.smooth_summary(
        SAMPLE_TEXT,
        facts=SAMPLE_FACTS,
        reason_codes=SAMPLE_CODES,
        template_version="3.1.0",
    )
    assert result.text == SAMPLE_TEXT
    assert result.smoothed is False
    assert result.rejection_reason == "no_provider"


def test_mask_and_restore_preserves_titles_codes_dates_and_numbers() -> None:
    text = (
        "Cộng 3 điểm vào nhóm C3 bạn còn thiếu 3 điểm, khớp với ưu tiên điểm ĐRL của bạn. "
        "Cộng thêm: gần với hoạt động “Hội thảo AI 2026” bạn đã lưu; chỉ còn 2.5 ngày đến hạn (15/04/2026)."
    )
    facts = {
        "points": "3",
        "group_id": "C3",
        "gap": "3",
        "similar_title": "Hội thảo AI 2026",
        "similar_action": "lưu",
        "days": "2.5",
        "deadline_date": "15/04/2026",
    }

    masked, token_map = mask_text(text, facts)
    # Entity values get <T*> tokens; numeric values get <N*> tokens
    assert "<T1>" in masked and token_map["<T1>"] == "C3"
    assert "<T2>" in masked and token_map["<T2>"] == "Hội thảo AI 2026"
    assert "<N1>" in masked and token_map["<N1>"] == "3"
    assert "<N2>" in masked and token_map["<N2>"] == "3"
    assert "<N3>" in masked and token_map["<N3>"] == "2.5"
    assert "<N4>" in masked and token_map["<N4>"] == "15/04/2026"

    # Zero bare digits remain outside <T*> / <N*> tags
    import re

    stripped = re.sub(r"<[TN]\d+>", "", masked)
    assert not re.search(r"\d", stripped)

    # Exact lossless roundtrip
    assert restore_text(masked, token_map) == text


def test_valid_smoothing_passes_guardrail_and_restores_tokens() -> None:
    def valid_rewrite(masked: str) -> str:
        assert "<N1>" in masked and "<T1>" in masked and "<N2>" in masked
        return (
            "Hoạt động trực tuyến này cộng <N1> điểm cho nhóm <T1> bạn còn thiếu <N2> điểm, "
            "phù hợp với ưu tiên điểm ĐRL của bạn."
        )

    provider = StubSmootherProvider(valid_rewrite)
    smoother = ExplainSmoother(config=SmoothConfig(enabled=True), provider=provider)
    result = smoother.smooth_summary(
        SAMPLE_TEXT,
        facts=SAMPLE_FACTS,
        reason_codes=SAMPLE_CODES,
        template_version="3.1.0",
    )
    assert result.smoothed is True
    assert result.from_cache is False
    assert result.rejection_reason is None
    assert result.text == (
        "Hoạt động trực tuyến này cộng 5 điểm cho nhóm C3 bạn còn thiếu 8 điểm, "
        "phù hợp với ưu tiên điểm ĐRL của bạn."
    )
    assert len(provider.calls) == 1


def test_guardrail_rejects_missing_duplicated_or_altered_tokens() -> None:
    # 1. Missing <N2>
    p_missing = StubSmootherProvider(
        lambda _: "Cộng <N1> điểm cho nhóm <T1>, phù hợp ưu tiên điểm ĐRL."
    )
    res1 = ExplainSmoother(SmoothConfig(enabled=True), p_missing).smooth_summary(
        SAMPLE_TEXT, facts=SAMPLE_FACTS, reason_codes=SAMPLE_CODES, template_version="3.1.0"
    )
    assert res1.smoothed is False
    assert res1.text == SAMPLE_TEXT
    assert res1.rejection_reason == "token_mismatch"

    # 2. Duplicated <N1>
    p_dup = StubSmootherProvider(
        lambda _: "Cộng <N1> và <N1> điểm cho nhóm <T1> còn thiếu <N2> điểm ĐRL."
    )
    res2 = ExplainSmoother(SmoothConfig(enabled=True), p_dup).smooth_summary(
        SAMPLE_TEXT, facts=SAMPLE_FACTS, reason_codes=SAMPLE_CODES, template_version="3.1.0"
    )
    assert res2.smoothed is False
    assert res2.text == SAMPLE_TEXT
    assert res2.rejection_reason == "token_mismatch"

    # 3. Hallucinated <T9>
    p_extra = StubSmootherProvider(
        lambda _: "Cộng <N1> điểm cho nhóm <T1> (<T9>) còn thiếu <N2> điểm ĐRL."
    )
    res3 = ExplainSmoother(SmoothConfig(enabled=True), p_extra).smooth_summary(
        SAMPLE_TEXT, facts=SAMPLE_FACTS, reason_codes=SAMPLE_CODES, template_version="3.1.0"
    )
    assert res3.smoothed is False
    assert res3.text == SAMPLE_TEXT
    assert res3.rejection_reason == "token_mismatch"


def test_guardrail_rejects_unexpected_digit_before_restore() -> None:
    provider = StubSmootherProvider(
        lambda _: (
            "Hoạt động trực tuyến cộng <N1> điểm cho nhóm <T1> còn thiếu <N2> điểm "
            "và thưởng thêm 2 điểm ĐRL."
        )
    )
    smoother = ExplainSmoother(SmoothConfig(enabled=True), provider)
    result = smoother.smooth_summary(
        SAMPLE_TEXT,
        facts=SAMPLE_FACTS,
        reason_codes=SAMPLE_CODES,
        template_version="3.1.0",
    )
    assert result.smoothed is False
    assert result.text == SAMPLE_TEXT
    assert result.rejection_reason == "unexpected_digit"


def test_guardrail_rejects_new_entities() -> None:
    cases = [
        # Hallucinated DRL group C4
        "Hoạt động nhóm C4 cộng <N1> điểm vào nhóm <T1> còn thiếu <N2> điểm ĐRL.",
        # Hallucinated rubric item 3.1
        "Hoạt động mục 3.1 cộng <N1> điểm vào nhóm <T1> còn thiếu <N2> điểm ĐRL.",
        # Hallucinated quoted title
        "Hoạt động “Hackathon Blockchain” cộng <N1> điểm vào nhóm <T1> còn thiếu <N2> điểm ĐRL.",
        # Hallucinated ALL-CAPS acronym
        "Hoạt động tại HCMUS cộng <N1> điểm vào nhóm <T1> còn thiếu <N2> điểm ĐRL.",
        # Hallucinated consecutive capitalized entity phrase
        "Hoạt động Khoa Công Nghệ cộng <N1> điểm vào nhóm <T1> còn thiếu <N2> điểm ĐRL.",
        # Hallucinated mid-sentence proper noun
        "Hoạt động trực tuyến do Google tổ chức cộng <N1> điểm vào nhóm <T1> còn thiếu <N2> điểm ĐRL.",
    ]
    for bad_output in cases:
        provider = StubSmootherProvider(lambda _, out=bad_output: out)
        smoother = ExplainSmoother(SmoothConfig(enabled=True), provider)
        result = smoother.smooth_summary(
            SAMPLE_TEXT,
            facts=SAMPLE_FACTS,
            reason_codes=SAMPLE_CODES,
            template_version="3.1.0",
        )
        assert result.smoothed is False, f"Should reject: {bad_output}"
        assert result.text == SAMPLE_TEXT
        assert result.rejection_reason == "new_entity", f"Got {result.rejection_reason} for {bad_output}"


def test_guardrail_rejects_too_long_and_empty_outputs() -> None:
    long_provider = StubSmootherProvider(
        lambda _: (
            "Hoạt động trực tuyến cộng <N1> điểm cho nhóm <T1> còn thiếu <N2> điểm ĐRL "
            + "rất thuận tiện cho sinh viên " * 10
        )
    )
    res_long = ExplainSmoother(
        SmoothConfig(enabled=True, max_length=240), long_provider
    ).smooth_summary(
        SAMPLE_TEXT, facts=SAMPLE_FACTS, reason_codes=SAMPLE_CODES, template_version="3.1.0"
    )
    assert res_long.smoothed is False
    assert res_long.text == SAMPLE_TEXT
    assert res_long.rejection_reason == "too_long"

    empty_provider = StubSmootherProvider(lambda _: "   ")
    res_empty = ExplainSmoother(SmoothConfig(enabled=True), empty_provider).smooth_summary(
        SAMPLE_TEXT, facts=SAMPLE_FACTS, reason_codes=SAMPLE_CODES, template_version="3.1.0"
    )
    assert res_empty.smoothed is False
    assert res_empty.text == SAMPLE_TEXT
    assert res_empty.rejection_reason == "empty_output"


def test_timeout_and_provider_exception_fallback_safely() -> None:
    # Wall-clock timeout
    slow_provider = StubSmootherProvider(
        lambda s: s,
        delay_sec=0.35,
    )
    smoother = ExplainSmoother(
        SmoothConfig(enabled=True, timeout_ms=40),
        slow_provider,
    )
    t0 = time.monotonic()
    res_slow = smoother.smooth_summary(
        SAMPLE_TEXT, facts=SAMPLE_FACTS, reason_codes=SAMPLE_CODES, template_version="3.1.0"
    )
    elapsed = time.monotonic() - t0
    assert res_slow.smoothed is False
    assert res_slow.text == SAMPLE_TEXT
    assert res_slow.rejection_reason == "timeout"
    assert elapsed < 0.25  # Returned well before 0.35s sleep finished

    # Explicit TimeoutError
    def raise_timeout(_: str) -> str:
        raise TimeoutError("backend timed out")

    res_to = ExplainSmoother(
        SmoothConfig(enabled=True), StubSmootherProvider(raise_timeout)
    ).smooth_summary(
        SAMPLE_TEXT, facts=SAMPLE_FACTS, reason_codes=SAMPLE_CODES, template_version="3.1.0"
    )
    assert res_to.smoothed is False
    assert res_to.text == SAMPLE_TEXT
    assert res_to.rejection_reason == "timeout"

    # Generic provider exception
    def raise_err(_: str) -> str:
        raise RuntimeError("connection refused")

    res_err = ExplainSmoother(
        SmoothConfig(enabled=True), StubSmootherProvider(raise_err)
    ).smooth_summary(
        SAMPLE_TEXT, facts=SAMPLE_FACTS, reason_codes=SAMPLE_CODES, template_version="3.1.0"
    )
    assert res_err.smoothed is False
    assert res_err.text == SAMPLE_TEXT
    assert res_err.rejection_reason == "provider_error"


def test_lru_cache_hit_and_eviction() -> None:
    provider = StubSmootherProvider(
        lambda _: (
            "Hoạt động trực tuyến cộng <N1> điểm cho nhóm <T1> còn thiếu <N2> điểm, "
            "khớp ưu tiên điểm ĐRL."
        ),
        model_id="tiny-vi-v1",
    )
    smoother = ExplainSmoother(
        SmoothConfig(enabled=True, cache_max_entries=2),
        provider,
    )

    r1 = smoother.smooth_summary(
        SAMPLE_TEXT, facts=SAMPLE_FACTS, reason_codes=SAMPLE_CODES, template_version="3.1.0"
    )
    r2 = smoother.smooth_summary(
        SAMPLE_TEXT, facts=SAMPLE_FACTS, reason_codes=SAMPLE_CODES, template_version="3.1.0"
    )
    assert r1.smoothed is True and r1.from_cache is False
    assert r2.smoothed is True and r2.from_cache is True
    assert r1.text == r2.text
    assert len(provider.calls) == 1
    assert smoother.cache_size == 1

    # Different facts -> cache miss
    facts_b = {"points": "3", "group_id": "C2", "gap": "4"}
    text_b = "Cộng 3 điểm vào nhóm C2 bạn còn thiếu 4 điểm, khớp với ưu tiên điểm ĐRL của bạn."
    r3 = smoother.smooth_summary(
        text_b, facts=facts_b, reason_codes=SAMPLE_CODES, template_version="3.1.0"
    )
    assert r3.from_cache is False
    assert len(provider.calls) == 2
    assert smoother.cache_size == 2

    # Third distinct key evicts oldest entry (max_entries=2)
    facts_c = {"points": "4", "group_id": "C1", "gap": "6"}
    text_c = "Cộng 4 điểm vào nhóm C1 bạn còn thiếu 6 điểm, khớp với ưu tiên điểm ĐRL của bạn."
    smoother.smooth_summary(
        text_c, facts=facts_c, reason_codes=SAMPLE_CODES, template_version="3.1.0"
    )
    assert smoother.cache_size == 2
    assert len(provider.calls) == 3

    # Cache key changes with template_version and model_id
    k1 = build_cache_key(
        reason_codes=SAMPLE_CODES,
        formatted_facts=SAMPLE_FACTS,
        template_version="3.1.0",
        model_id="m1",
    )
    k2 = build_cache_key(
        reason_codes=SAMPLE_CODES,
        formatted_facts=SAMPLE_FACTS,
        template_version="3.1.1",
        model_id="m1",
    )
    k3 = build_cache_key(
        reason_codes=SAMPLE_CODES,
        formatted_facts=SAMPLE_FACTS,
        template_version="3.1.0",
        model_id="m2",
    )
    assert len({k1, k2, k3}) == 3
