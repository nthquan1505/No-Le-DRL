"""Unit tests for P4 User Profile, Cold-Start & Behavior Adaptation (`src/recommendation/user_profile.py`)."""

from __future__ import annotations

import random
import unittest
from typing import Any, Dict, List, Optional, Tuple

from src.contract_validator import validate_scoring_weights
from src.embedder import create_embedder
from src.recommendation.user_profile import (
    WEIGHT_KEYS,
    AttributionEntry,
    BehaviorSignal,
    OnboardingInput,
    UserProfileManager,
    UserProfileState,
    _list_to_weights,
    _project_bounded_simplex,
    _weights_to_list,
)
from src.schemas import ScoringWeights
from src.vector_ops import cosine_similarity, l2_norm


def _legacy_adapt_weights(
    *,
    profile_cfg: Dict[str, Any],
    current_weights: ScoringWeights,
    declared_weights: ScoringWeights,
    action: str,
    score_components: Optional[Dict[str, float]],
    dismiss_reason: Optional[str],
) -> Tuple[ScoringWeights, bool]:
    """Exact copy of the pre-P8 weight adaptation formula for regression parity checks."""
    adapt_cfg = profile_cfg.get("weight_adaptation") or {}
    if not bool(adapt_cfg.get("enabled", True)):
        return current_weights, False

    boosts_map = adapt_cfg.get("dismiss_reason_boosts") or {}
    reason_boosts = (
        boosts_map.get(dismiss_reason) if (action == "dismiss" and dismiss_reason) else None
    )
    if score_components is None and not reason_boosts:
        return current_weights, False

    lo = float(adapt_cfg.get("min_weight", 0.05))
    hi = float(adapt_cfg.get("max_weight", 0.70))
    pull = max(0.0, min(1.0, float(adapt_cfg.get("declared_anchor_pull", 0.10))))
    rates = adapt_cfg.get("action_learning_rates") or {}
    lr = float(rates.get(action, 0.0))

    w_curr = _weights_to_list(current_weights)
    w_decl = _weights_to_list(declared_weights)
    w_new = list(w_curr)

    if score_components is not None and lr != 0.0:
        comps = UserProfileManager._extract_component_vector(score_components)
        mean_c = sum(comps) / 4.0
        for i in range(4):
            w_new[i] += lr * (comps[i] - mean_c)

    if isinstance(reason_boosts, dict):
        for i, key in enumerate(WEIGHT_KEYS):
            if key in reason_boosts:
                w_new[i] += float(reason_boosts[key])

    for i in range(4):
        w_new[i] = (1.0 - pull) * w_new[i] + pull * w_decl[i]

    projected = _project_bounded_simplex(w_new, lo=lo, hi=hi)
    return _list_to_weights(projected), True


def _max_attribution_error(state: UserProfileState) -> float:
    w_curr = _weights_to_list(state.profile.weights)
    w_decl = _weights_to_list(state.declared_weights)
    acc_sum = [0.0, 0.0, 0.0, 0.0]
    for entry in state.weight_attribution.values():
        for i in range(4):
            acc_sum[i] += entry.acc[i]
    return max(abs(w_curr[i] - (w_decl[i] + acc_sum[i])) for i in range(4))


class TestUserProfileManager(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.embedder, _ = create_embedder()
        cls.manager = UserProfileManager(embedder=cls.embedder)

        cls.vec_ai = cls.embedder.encode_query(
            "Cuộc thi An toàn thông tin HCMUS CTF lập trình AI Machine Learning Khoa CNTT"
        )
        cls.vec_vol = cls.embedder.encode_query(
            "Chiến dịch tình nguyện Mùa Hè Xanh hiến máu quyên góp vì cộng đồng"
        )

    def test_cold_start_e5_vector_alignment_and_empty_case(self) -> None:
        state = self.manager.create_cold_start_profile(
            OnboardingInput(
                user_id="sv_001",
                interest_chips=["ai_tech"],
                cohort="K23",
                faculty="Khoa CNTT",
                home_campus="cs1_nvc",
            )
        )
        self.assertIsNotNone(state.u_declared)
        self.assertIsNotNone(state.profile.user_vec)
        assert state.profile.user_vec is not None
        self.assertEqual(len(state.profile.user_vec), 384)
        self.assertAlmostEqual(l2_norm(state.profile.user_vec), 1.0, places=5)

        sim_ai = cosine_similarity(state.profile.user_vec, self.vec_ai)
        sim_vol = cosine_similarity(state.profile.user_vec, self.vec_vol)
        self.assertGreater(sim_ai, sim_vol)

        # Empty cold start must succeed cleanly without forcing a vector
        empty_state = self.manager.create_cold_start_profile(
            OnboardingInput(user_id="sv_empty")
        )
        self.assertIsNone(empty_state.u_declared)
        self.assertIsNone(empty_state.profile.user_vec)
        self.assertTrue(validate_scoring_weights(empty_state.profile.weights).is_valid)

    def test_preset_and_custom_weights_normalization(self) -> None:
        preset_state = self.manager.create_cold_start_profile(
            OnboardingInput(user_id="sv_preset", weight_preset="need_points")
        )
        self.assertEqual(preset_state.weight_preset, "need_points")
        self.assertAlmostEqual(preset_state.profile.weights.w1_gain, 0.55, places=6)
        self.assertTrue(validate_scoring_weights(preset_state.profile.weights).is_valid)

        custom_state = self.manager.create_cold_start_profile(
            OnboardingInput(
                user_id="sv_custom",
                custom_weights=ScoringWeights(
                    w1_gain=2.0,
                    w2_interest=2.0,
                    w3_fit=1.0,
                    w4_urgency=1.0,
                ),
            )
        )
        self.assertEqual(custom_state.weight_preset, "custom")
        self.assertAlmostEqual(custom_state.profile.weights.total(), 1.0, places=6)
        self.assertAlmostEqual(custom_state.profile.weights.w1_gain, 2.0 / 6.0, places=6)
        self.assertTrue(validate_scoring_weights(custom_state.profile.weights).is_valid)

    def test_behavior_vector_adaptation_and_reset(self) -> None:
        state = self.manager.create_cold_start_profile(
            OnboardingInput(user_id="sv_vec", interest_chips=["ai_tech"])
        )
        assert state.profile.user_vec is not None
        sim_vol_before = cosine_similarity(state.profile.user_vec, self.vec_vol)

        self.manager.record_behavior(
            state,
            BehaviorSignal(event_id="evt_vol_1", action="joined", event_vector=self.vec_vol),
        )
        self.assertIn("evt_vol_1", state.profile.participated_event_ids)
        self.assertIsNotNone(state.u_learned)
        assert state.profile.user_vec is not None
        self.assertAlmostEqual(l2_norm(state.profile.user_vec), 1.0, places=5)
        sim_vol_after_join = cosine_similarity(state.profile.user_vec, self.vec_vol)
        self.assertGreater(sim_vol_after_join, sim_vol_before)

        # Dismiss pushes vector away from dismissed event
        self.manager.record_behavior(
            state,
            BehaviorSignal(event_id="evt_vol_2", action="dismiss", event_vector=self.vec_vol),
        )
        self.assertIn("evt_vol_2", state.profile.hidden_event_ids)
        sim_vol_after_dismiss = cosine_similarity(state.profile.user_vec, self.vec_vol)
        self.assertLess(sim_vol_after_dismiss, sim_vol_after_join)

        # Reset restores cold-start vector and declared weights
        self.manager.reset_learned_behavior(state)
        self.assertIsNone(state.u_learned)
        self.assertEqual(state.behavior_count, 0)
        self.assertEqual(state.profile.user_vec, state.u_declared)

    def test_behavior_driven_weight_adaptation_and_bounds(self) -> None:
        # 1. Repeated joined on high-gain events -> increases w1_gain
        s_gain = self.manager.create_cold_start_profile(
            OnboardingInput(user_id="sv_w_gain", weight_preset="balanced")
        )
        init_w1 = s_gain.profile.weights.w1_gain
        for idx in range(5):
            self.manager.record_behavior(
                s_gain,
                BehaviorSignal(
                    event_id=f"eg_{idx}",
                    action="joined",
                    score_components={"gain": 0.95, "interest": 0.20, "fit": 0.45, "urgency": 0.20},
                ),
            )
            w = s_gain.profile.weights
            self.assertTrue(validate_scoring_weights(w).is_valid)
            for val in (w.w1_gain, w.w2_interest, w.w3_fit, w.w4_urgency):
                self.assertGreaterEqual(val, 0.05 - 1e-9)
                self.assertLessEqual(val, 0.70 + 1e-9)
        self.assertGreater(s_gain.profile.weights.w1_gain, init_w1)

        # 2. Repeated joined on high-interest events -> increases w2_interest
        s_int = self.manager.create_cold_start_profile(
            OnboardingInput(user_id="sv_w_int", weight_preset="balanced")
        )
        init_w2 = s_int.profile.weights.w2_interest
        for idx in range(5):
            self.manager.record_behavior(
                s_int,
                BehaviorSignal(
                    event_id=f"ei_{idx}",
                    action="joined",
                    score_components={"gain": 0.25, "interest": 0.95, "fit": 0.45, "urgency": 0.15},
                ),
            )
            self.assertTrue(validate_scoring_weights(s_int.profile.weights).is_valid)
        self.assertGreater(s_int.profile.weights.w2_interest, init_w2)

        # 3. Dismiss due to too_far -> increases w3_fit
        s_fit = self.manager.create_cold_start_profile(
            OnboardingInput(user_id="sv_w_fit", weight_preset="balanced")
        )
        init_w3 = s_fit.profile.weights.w3_fit
        self.manager.record_behavior(
            s_fit,
            BehaviorSignal(
                event_id="ef_1",
                action="dismiss",
                dismiss_reason="too_far",
            ),
        )
        self.assertTrue(validate_scoring_weights(s_fit.profile.weights).is_valid)
        self.assertGreater(s_fit.profile.weights.w3_fit, init_w3)

    def test_state_serialization_roundtrip(self) -> None:
        state = self.manager.create_cold_start_profile(
            OnboardingInput(
                user_id="sv_ser",
                interest_chips=["ai_tech", "soft_skills"],
                free_text="  Quan tâm lập trình AI và an toàn thông tin  ",
                weight_preset="interest_first",
                cohort="K23",
                home_campus="cs2_lt",
            )
        )
        self.assertEqual(state.free_text, "Quan tâm lập trình AI và an toàn thông tin")
        self.assertIsNotNone(state.u_free_text)
        assert state.u_free_text is not None
        self.assertEqual(len(state.u_free_text), 384)
        self.assertAlmostEqual(l2_norm(state.u_free_text), 1.0, places=5)

        self.manager.record_behavior(
            state,
            BehaviorSignal(
                event_id="ev_ser_1",
                action="save",
                event_vector=self.vec_ai,
                score_components={"gain": 0.6, "interest": 0.9, "fit": 0.7, "urgency": 0.4},
                event_title="Hội thảo AI HCMUS",
            ),
        )
        self.manager.record_behavior(
            state,
            BehaviorSignal(
                event_id="ev_ser_2",
                action="dismiss",
                dismiss_reason="too_far",
                event_title="Hoạt động ở Thủ Đức",
            ),
        )
        raw_dict = state.to_dict()
        restored = UserProfileState.from_dict(raw_dict)
        self.assertEqual(restored.profile.user_id, "sv_ser")
        self.assertEqual(restored.home_campus, "cs2_lt")
        self.assertEqual(restored.weight_preset, "interest_first")
        self.assertEqual(restored.behavior_count, 2)
        self.assertEqual(restored.profile.saved_event_ids, ["ev_ser_1"])
        self.assertEqual(restored.free_text, state.free_text)
        self.assertEqual(restored.u_free_text, state.u_free_text)
        self.assertAlmostEqual(
            restored.profile.weights.w2_interest,
            state.profile.weights.w2_interest,
            places=8,
        )
        self.assertEqual(set(restored.weight_attribution.keys()), set(state.weight_attribution.keys()))
        self.assertIn("learn:save", restored.weight_attribution)
        self.assertIn("dismiss:too_far", restored.weight_attribution)
        self.assertEqual(restored.weight_attribution["learn:save"].last_example_title, "Hội thảo AI HCMUS")
        self.assertEqual(restored.weight_attribution["dismiss:too_far"].last_example_event_id, "ev_ser_2")
        self.assertLess(_max_attribution_error(restored), 1e-6)

        # Backward compatibility: old JSON without weight_attribution / free_text / u_free_text
        old_json = dict(raw_dict)
        old_json.pop("weight_attribution", None)
        old_json.pop("free_text", None)
        old_json.pop("u_free_text", None)
        restored_old = UserProfileState.from_dict(old_json)
        self.assertEqual(restored_old.weight_attribution, {})
        self.assertIsNone(restored_old.free_text)
        self.assertIsNone(restored_old.u_free_text)
        self.assertEqual(restored_old.profile.user_id, "sv_ser")

    def test_weight_attribution_200_seeded_signals_and_legacy_parity(self) -> None:
        rng = random.Random(20260401)
        actions = ("click", "save", "joined", "dismiss")
        dismiss_reasons = (
            "too_far",
            "inconvenient_time",
            "too_busy",
            "low_points",
            "not_interested",
            "deadline_too_close",
            None,
        )

        # Custom config with small anchor pull for part of test, and also test default config
        # Run 200 seeded steps on default config including extreme boundary-forcing segments
        state = self.manager.create_cold_start_profile(
            OnboardingInput(
                user_id="sv_attr_200",
                weight_preset="need_points",  # starts near upper bound (w1_gain=0.55)
            )
        )
        legacy_weights = ScoringWeights(**state.profile.weights.to_dict())
        declared_weights = ScoringWeights(**state.declared_weights.to_dict())

        hit_min = False
        hit_max = False
        seen_reasons = set()

        for step in range(200):
            if step < 30:
                # Force w1_gain toward max_weight=0.70 and others toward min_weight=0.05
                action = "joined" if step % 2 == 0 else "dismiss"
                reason = "low_points" if action == "dismiss" else None
                comps: Optional[Dict[str, float]] = (
                    {"gain": 1.0, "interest": 0.0, "fit": 0.0, "urgency": 0.0}
                    if action == "joined"
                    else None
                )
            elif step < 50:
                # Force w3_fit up and w4_urgency down to min_weight=0.05
                action = "dismiss"
                reason = "too_far" if step % 2 == 0 else "inconvenient_time"
                comps = {"gain": 0.0, "interest": 0.0, "fit": 0.0, "urgency": 1.0}
            else:
                action = rng.choice(actions)
                reason = rng.choice(dismiss_reasons) if action == "dismiss" else None
                if action == "dismiss" and reason is not None and rng.random() < 0.5:
                    comps = None
                else:
                    comps = {
                        "gain": rng.random(),
                        "interest": rng.random(),
                        "fit": rng.random(),
                        "urgency": rng.random(),
                    }

            if reason is not None:
                seen_reasons.add(reason)

            sig = BehaviorSignal(
                event_id=f"ev_{step}",
                action=action,
                score_components=comps,
                dismiss_reason=reason,
                event_title=f"Sự kiện #{step}" if step % 3 != 0 else None,
            )

            expected_w, _ = _legacy_adapt_weights(
                profile_cfg=self.manager._profile_cfg,
                current_weights=legacy_weights,
                declared_weights=declared_weights,
                action=action,
                score_components=comps,
                dismiss_reason=reason,
            )
            legacy_weights = expected_w

            self.manager.record_behavior(state, sig)
            actual_w = state.profile.weights

            # 1. Exact parity (< 1e-12) against legacy formula
            actual_list = _weights_to_list(actual_w)
            expected_list = _weights_to_list(expected_w)
            max_legacy_diff = max(abs(a - b) for a, b in zip(actual_list, expected_list))
            self.assertLess(
                max_legacy_diff,
                1e-12,
                f"Step {step}: weight diverged from legacy formula by {max_legacy_diff}",
            )

            # 2. Exact attribution decomposition invariant (< 1e-6) at EVERY step
            attr_err = _max_attribution_error(state)
            self.assertLess(
                attr_err,
                1e-6,
                f"Step {step}: attribution invariant error {attr_err}",
            )
            self.assertTrue(validate_scoring_weights(actual_w).is_valid)

            if any(v <= 0.05 + 1e-7 for v in actual_list):
                hit_min = True
            if any(v >= 0.70 - 1e-7 for v in actual_list):
                hit_max = True

        self.assertTrue(hit_min, "Expected at least one coordinate to hit min_weight=0.05")
        self.assertTrue(hit_max, "Expected at least one coordinate to hit max_weight=0.70")
        self.assertEqual(
            seen_reasons,
            {
                "too_far",
                "inconvenient_time",
                "too_busy",
                "low_points",
                "not_interested",
                "deadline_too_close",
            },
        )
        self.assertIn("adjust", state.weight_attribution)

    def test_weight_attribution_dismiss_centering_and_examples(self) -> None:
        state = self.manager.create_cold_start_profile(
            OnboardingInput(user_id="sv_center", weight_preset="balanced")
        )
        self.manager.record_behavior(
            state,
            BehaviorSignal(
                event_id="ev_c1",
                action="dismiss",
                dismiss_reason="too_far",
                event_title="  Hội thảo ở Thủ Đức  ",
            ),
        )
        entry = state.weight_attribution["dismiss:too_far"]
        self.assertIsInstance(entry, AttributionEntry)
        self.assertEqual(entry.count, 1)
        self.assertEqual(entry.last_example_event_id, "ev_c1")
        self.assertEqual(entry.last_example_title, "Hội thảo ở Thủ Đức")
        # Zero-sum centered boost: sum(acc) ~ 0, fit positive, others negative
        self.assertAlmostEqual(sum(entry.acc), 0.0, places=9)
        self.assertGreater(entry.acc[2], 0.0)
        self.assertLess(entry.acc[0], 0.0)
        self.assertLess(entry.acc[1], 0.0)
        self.assertLess(entry.acc[3], 0.0)
        # Interior step -> adjust residual is at most rounding noise (<= 1e-7)
        if "adjust" in state.weight_attribution:
            self.assertLessEqual(
                max(abs(x) for x in state.weight_attribution["adjust"].acc),
                1e-7,
            )
        self.assertLess(_max_attribution_error(state), 1e-6)

        # Second dismiss without event_title preserves previous non-empty title
        self.manager.record_behavior(
            state,
            BehaviorSignal(
                event_id="ev_c2",
                action="dismiss",
                dismiss_reason="too_far",
                event_title="   ",
            ),
        )
        self.assertEqual(entry.count, 2)
        self.assertEqual(entry.last_example_event_id, "ev_c2")
        self.assertEqual(entry.last_example_title, "Hội thảo ở Thủ Đức")

        # inconvenient_time also boosts w3_fit
        w3_before = state.profile.weights.w3_fit
        self.manager.record_behavior(
            state,
            BehaviorSignal(
                event_id="ev_c3",
                action="dismiss",
                dismiss_reason="inconvenient_time",
                event_title="Workshop tối muộn",
            ),
        )
        self.assertGreater(state.profile.weights.w3_fit, w3_before)
        self.assertIn("dismiss:inconvenient_time", state.weight_attribution)
        self.assertLess(_max_attribution_error(state), 1e-6)

    def test_reset_and_set_custom_weights_attribution(self) -> None:
        state = self.manager.create_cold_start_profile(
            OnboardingInput(user_id="sv_reset_attr", weight_preset="balanced")
        )
        self.manager.record_behavior(
            state,
            BehaviorSignal(
                event_id="ev_j1",
                action="joined",
                score_components={"gain": 0.9, "interest": 0.2, "fit": 0.3, "urgency": 0.1},
                event_title="Sự kiện điểm cao",
            ),
        )
        self.manager.record_behavior(
            state,
            BehaviorSignal(
                event_id="ev_d1",
                action="dismiss",
                dismiss_reason="too_far",
            ),
        )
        self.assertGreater(len(state.weight_attribution), 0)

        # set_custom_weights(update_declared=False) -> records manual_override and preserves invariant
        self.manager.set_custom_weights(
            state,
            ScoringWeights(w1_gain=0.25, w2_interest=0.35, w3_fit=0.25, w4_urgency=0.15),
            update_declared=False,
        )
        self.assertIn("manual_override", state.weight_attribution)
        self.assertEqual(state.weight_attribution["manual_override"].count, 1)
        self.assertLess(_max_attribution_error(state), 1e-6)

        # Subsequent behavior after manual_override still preserves invariant
        self.manager.record_behavior(
            state,
            BehaviorSignal(
                event_id="ev_s2",
                action="save",
                score_components={"gain": 0.3, "interest": 0.9, "fit": 0.6, "urgency": 0.2},
            ),
        )
        self.assertLess(_max_attribution_error(state), 1e-6)

        # reset_learned_behavior clears weight_attribution and restores declared weights
        self.manager.reset_learned_behavior(state)
        self.assertEqual(state.weight_attribution, {})
        self.assertEqual(state.profile.weights.to_dict(), state.declared_weights.to_dict())
        self.assertEqual(state.profile.participated_event_ids, ["ev_j1"])
        self.assertEqual(state.profile.hidden_event_ids, [])
        self.assertEqual(state.profile.saved_event_ids, [])
        self.assertLess(_max_attribution_error(state), 1e-6)

        # Accumulate again, then set_custom_weights(update_declared=True) -> clears attribution
        self.manager.record_behavior(
            state,
            BehaviorSignal(
                event_id="ev_d2",
                action="dismiss",
                dismiss_reason="low_points",
            ),
        )
        self.assertIn("dismiss:low_points", state.weight_attribution)
        self.manager.set_custom_weights(
            state,
            ScoringWeights(w1_gain=0.50, w2_interest=0.20, w3_fit=0.20, w4_urgency=0.10),
            update_declared=True,
        )
        self.assertEqual(state.weight_attribution, {})
        self.assertEqual(state.weight_preset, "custom")
        self.assertEqual(state.profile.weights.to_dict(), state.declared_weights.to_dict())
        self.assertLess(_max_attribution_error(state), 1e-6)


if __name__ == "__main__":
    unittest.main()
