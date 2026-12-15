# Bugfix 05 — Preserve DB User `interest_chips` and `format_chips` in `build_demo_profile_from_db_user`

## 1. Root Cause
In `src/recommendation/pipeline.py`, `build_demo_profile_from_db_user()` called `_serialize_db_user_record()`, which used `map_db_preferences_to_chips()` to split `users.preferred_topics` and `users.preferred_formats` into canonical `interest_chips`, canonical `format_chips`, and leftover `free_text`. However, `build_demo_profile_from_db_user()` then:
1. Hardcoded `interest_chips=[]` and omitted `format_chips` entirely when constructing `DemoUserProfile`.
2. Computed `user_vec = l2_normalize(embedder.encode_query(free_text))` solely from `free_text`, ignoring `interest_chips` and `format_chips` and returning `user_vec=None` whenever a DB user's preferences mapped cleanly to canonical chips (`free_text=None`).

This broke `tests/test_db_multivector_architecture.py` (which still assumed `preferred_formats=["seminar", "contest"]` fell into `free_text`) and silently discarded chip-based user interests in `DemoUserProfile` hydration.

---

## 2. Cases & Edge Cases Handled
| Case | Before Fix | After Fix |
|---|---|---|
| DB user with mixed custom topics (`["AI", "bảo mật"]`) and canonical formats (`["seminar", "contest"]`) | `interest_chips=[]`, `format_chips=[]` dropped; `user_vec` encoded only `free_text` | `format_chips=["fmt_seminar", "fmt_contest"]` preserved; `user_vec` combines `free_text` + `format_chips` |
| Edge case: DB user with only canonical/aliased chips (`preferred_topics=["ai_tech"]`, `preferred_formats=["seminar"]`, `free_text=None`) | `interest_chips=[]`, `format_chips=[]`, `user_vec=None` | `interest_chips=["it_ai"]` (alias normalized), `format_chips=["fmt_seminar"]`, `free_text=None`, `user_vec` computed via `build_demo_user_vector` |
| `embedder=None` | `user_vec=None` | `user_vec=None`, chips and `free_text` still preserved |

---

## 3. Approach
- Updated `build_demo_profile_from_db_user()` in `src/recommendation/pipeline.py` to read `interest_chips` and `format_chips` from `serialized`, pass both plus `free_text` into `build_demo_user_vector(...)` when `embedder is not None`, and populate `interest_chips` and `format_chips` on the returned `DemoUserProfile`.
- Updated `tests/test_db_multivector_architecture.py` to assert `profile.format_chips == ["fmt_seminar", "fmt_contest"]`, non-empty `user_vec`, and add coverage for the chip-only (`free_text=None`) DB user edge case.

---

## 4. Verification
Verified via:
- `.venv/bin/python3 -m pytest tests/test_db_multivector_architecture.py -v` (all 7 tests pass)
