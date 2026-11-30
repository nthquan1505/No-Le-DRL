# Deterministic Rule-Based DRL Scoring Module (`src/scoring`)

> **Rule Version:** `drl2025-mvp-v1`  
> **Approved Regulation Source:** `res/drl2025.pdf` — *Quy chế đánh giá kết quả rèn luyện sinh viên hệ chính quy Trường ĐH Khoa học Tự nhiên, ĐHQG-HCM* (Decision `1028/QĐ-KHTN-CTSV`, 2020-09-04, printed pages `116–135`, PDF pages `1–20`).  
> **Scope:** Deterministic, rule-based event scoring (`calculate_event_score(event_id, role)`), separated semester/year/whole-course aggregation (`SemesterAggregator`), and Article 7/8 student & disciplinary evaluation policies (`StudentEvaluationPolicy`).

---

## 1. Scoring Architecture

The module enforces strict separation of concerns and does **not** use LLMs, embeddings, KNN, or probabilistic inference to determine points:

```mermaid
flowchart LR
    CLS["Stored Classification<br/>(outputs/classification_events.json<br/>+ read-only drl_database.db)"] --> RES["EventDataResolver<br/>(data_resolver.py)"]
    CFG["Rule Catalog<br/>(configs/drl_scoring_rules.yaml)"] --> EV["RuleBasedEventScorer<br/>calculate_event_score(event_id, role)"]
    RES --> EV
    EV -->|"EventScoreResult<br/>(1 event, no caps)"| AGG["SemesterAggregator<br/>(semester_aggregator.py)"]
    SEM["SemesterRecordInput<br/>(GPA, 2.2, compliance, profile)"] --> AGG
    AGG -->|"SemesterScoreResult<br/>(group caps + total cap 100)"| POL["StudentEvaluationPolicy<br/>(student_policy.py · Art. 7 & 8)"]
    AGG -->|"Year & Whole-Course Mean<br/>(Art. 4.5 & Art. 6)"| POL
```

### Architectural Boundaries

1. **Classification (`src/classification`)** classifies events and persists `status`, `predicted_group_id`, `predicted_criterion_ref`, and `predicted_criterion_key`. The scoring module consumes stored classification results and **never** independently reclassifies events.
2. **Database constraint (`drl_database.db`)**: `events.category` only stores the major group integer `1..5` (`C1..C5`), whereas `outputs/classification_events.json` stores the criterion-level classification (`predicted_criterion_ref`, `predicted_criterion_key`, `status`). When an event exists only in `drl_database.db` without a stored criterion-level classification, the scorer returns `NEEDS_REVIEW` (`missing_fields=["classification.predicted_criterion_ref"]`) rather than guessing.
3. **Student Participation Separation**: `event_id` alone identifies a general event, while student participation is represented by `(user_id, event_id)` in `event_subscription` (`role IN ('participant','host','collaborator')`, `status IN ('interested','registered','in_progress','done')`, `credit`). Every `EventScoreResult` explicitly surfaces `participation_context` (`EVENT_LEVEL_ESTIMATE` vs `STUDENT_SUBSCRIPTION`) and never claims a specific student earned points merely from an event's existence.

---

## 2. Input / Output Contract

### Python Public API (`src/scoring`)

```python
from src.scoring import calculate_event_score, calculateEventScore

result = calculate_event_score(
    event_id="1",              # str or int ("1", 1, "db_1")
    role="participant",        # controlled role / alias
    # Optional runtime context:
    user_id=None,              # optional student ID to inspect event_subscription
    semester_id=None,          # optional semester ID for semester-scoped dedup keys
    metadata_override=None,    # optional objective metadata (level, duration, award_tier...)
    counted_keys=None,         # optional set of already-counted deduplication keys
)
```

### HTTP Endpoints (`app.py`)

| Endpoint | Method | Description |
|---|---|---|
| `/api/scoring/rules` | `GET` | Returns rule catalog metadata (`rule_version`, `source_document`, `defaults`, `group_caps`, `criteria_by_scope`). |
| `/api/scoring/event` | `POST` | Accepts `{"event_id": ..., "role": ..., "user_id": ..., "semester_id": ..., "metadata_override": ..., "counted_keys": ...}` and returns `EventScoreResult.to_dict()` using stored classification records. |

### Output Payload (`EventScoreResult.to_dict()`)

```json
{
  "event_id": "1",
  "category": "1.6",
  "criterion_id": "1.6",
  "group": "C1",
  "role": "PARTICIPANT",
  "raw_role": "participant",
  "points": 5.0,
  "unit": "PER_CONTEST",
  "status": "SCORED",
  "classification_status": "PREDICTED",
  "rule_version": "drl2025-mvp-v1",
  "source_reference": {
    "document": "res/drl2025.pdf",
    "section": "Appendix - Criterion 1.6",
    "page": 127,
    "pdf_page": 12
  },
  "assumptions_applied": [
    "completion_default=COMPLETED"
  ],
  "missing_fields": [],
  "reason": "Matched fixed regulation rule for criterion 1.6 (+5 PER_CONTEST).",
  "deduplication_key": "event:1|criterion:1.6|role:PARTICIPANT",
  "repeatability": "REPEATABLE_PER_CONTEST",
  "participation_context": {
    "scope": "EVENT_LEVEL_ESTIMATE",
    "student_participation_verified": false,
    "user_id": null,
    "note": "event_id identifies a general event, not a verified student-event participation record..."
  },
  "metadata_used": {
    "predicted_criterion_key": "C1.cuoc_thi_hoc_thuat"
  }
}
```

### Supported Statuses

| Status | `points` | Meaning |
|---|---|---|
| `SCORED` | `float` (`> 0` or `< 0`) | Deterministic rule matched with all required objective fields present. |
| `NEEDS_REVIEW` | `null` | Upstream classification is `NEEDS_REVIEW`, category is unmapped, role is missing/unknown, objective metadata is missing, or conflicting metadata exists. Never converted into a confirmed `0`-point score. |
| `NOT_EVENT_SCORABLE` | `null` | Criterion is semester-scoped (`1.1–1.4, 2.1–2.2, 3.7, 4.1, 4.7–4.8, 6.2`), student-profile (`5.7–5.11`), or disciplinary (`6.3, 6.5–6.6`). |
| `SKIPPED` | `null` | Event not found, cancelled, upstream classification is `NO_MATCH`/`SKIPPED_NOT_EVENT`, objective threshold not met (e.g. `< 4` teams in `3.6`), or compliant deduction (`COMPLETED_ALL` in `6.4`). |
| `ALREADY_COUNTED` | `null` | `deduplication_key` already present in `counted_keys`, or `(user_id, event_id)` subscription already has finalized `credit`. |

---

## 3. Category-to-Criterion Mapping & Classification Status Handling

`configs/drl_scoring_rules.yaml` maps **100% of all 51 criteria** (`1.1` through `6.6`) from `outputs/rubric_rebuild_v2/rubric_v2.yaml` across three category-code formats:

1. Official criterion code (`"1.6"`, `"3.10"`, `"4.3"`, `"6.4"`).
2. Legacy/Sample semantic key (`"C1.cuoc_thi_hoc_thuat"`, `"C3.hoat_dong_cap_lop"`, `"C4.hien_mau"`).
3. Generated Rubric v2 key (`"C3.item_3_9"`, `"C3.item_3_10"`, etc.).

Classification status gate:
- `PREDICTED` → resolve `(category, role)` against rule catalog.
- `NEEDS_REVIEW` → return `NEEDS_REVIEW` (`points=null`).
- `NO_MATCH` / `NONE` / `SKIPPED_NOT_EVENT` / `REJECTED` → return `SKIPPED` (`points=null`).

---

## 4. Role Normalization & Role-Specific Rules

### Controlled Role Normalization

| Canonical Role | Controlled Aliases (case/diacritic-insensitive) |
|---|---|
| `PARTICIPANT` | `participant`, `attendee`, `member`, `student`, `volunteer`, `tnv`, `tình nguyện viên`, `tham gia`, `dự thi`, `thí sinh`, `người tham dự`, `huy động lực lượng`, `mobilized`, `gây quỹ`, `fundraiser`, `đại biểu`, `delegate`, `author`, `tác giả` |
| `ORGANIZER` | `organizer`, `host` *(DB canonical)*, `btc`, `ban tổ chức`, `thành viên ban tổ chức`, `thường trực btc` |
| `COLLABORATOR` | `collaborator`, `ctv`, `cộng tác viên`, `cộng tác viên ban tổ chức` |

- Unrecognized roles (e.g., `"spectator"`, `"admin"`) return `NEEDS_REVIEW` (`missing_fields=["role"]`).
- Missing roles return `NEEDS_REVIEW` for positive event criteria; privileged roles (`ORGANIZER`, `COLLABORATOR`) are **never** inferred from event titles.

### Non-Double-Counting Policy (`ROLE_OVERRIDES_BASE_ACTIVITY`)

1. If stored category **already encodes a role-specific criterion** (`1.7`, `3.14`, `4.4`), score it directly with no additional role bonus. Passing `PARTICIPANT` into `1.7`/`3.14`/`4.4` returns `NEEDS_REVIEW`.
2. If stored category is a base activity (`1.6`, `3.1–3.13`, `4.2/4.3/4.5/4.6`) and `role` is `ORGANIZER` or `COLLABORATOR`, redirect once to `1.7`, `3.14`, or `4.4` — **never** add both generic participation points and organizer/collaborator points.
3. Criterion `1.9` explicitly covers *"Tham gia hoặc tổ chức"* (`+5 / activity`), so all three roles score `+5` with no redirect.

### Role-Specific Point Tables (`1.7`, `3.14`, `4.4`)

| Criterion | Role | Activity Level | Points | Unit |
|---|---|---|---:|---|
| `1.7` | `ORGANIZER` | Faculty+ | `+10` | `PER_ACTIVITY` |
| `1.7` | `COLLABORATOR` | Faculty+ | `+5` | `PER_ACTIVITY` |
| `3.14`, `4.4` | `ORGANIZER` | `UNIVERSITY_OR_ABOVE` | `+10` | `PER_ACTIVITY` |
| `3.14`, `4.4` | `COLLABORATOR` | `UNIVERSITY_OR_ABOVE` | `+5` | `PER_ACTIVITY` |
| `3.14`, `4.4` | `ORGANIZER` | `CLASS` or `FACULTY` | `+5` | `PER_ACTIVITY` |
| `3.14`, `4.4` | `COLLABORATOR` | `FACULTY` | `+3` | `PER_ACTIVITY` |
| `3.14`, `4.4` | `COLLABORATOR` | `CLASS` | `NEEDS_REVIEW` | *(not defined in regulation)* |

---

## 5. Completion-Default Assumption & Objective Metadata

- `completion_default: COMPLETED` is applied to valid positive event rules (`assumptions_applied=["completion_default=COMPLETED"]`), assuming ordinary participation/completion conditions (e.g., completing Round 1 in `1.6`/`3.1`, certificate obtained in `3.2`/`4.2`, `>= 3` times/month in `1.8`).
- Objective fields that select the point tier or eligibility are **never guessed**:
  - `activity_level` (`3.1`, `3.6`, `3.14`, `4.4`, `5.3`)
  - `participating_teams_count` (`3.6`: must be `>= 4`)
  - `selection_mode` (`3.12`: `OFFICIAL_SELECTED` vs `3.13`: `SELF_APPLIED`)
  - `volunteer_duration_hours` (`4.3`: `<24h -> +5`, `[24h, 168h) -> +10`, `>=168h -> +15`; optional timestamp span fallback logs `"volunteer_duration_inferred_from_event_timestamps"`)
  - `award_tier` (`5.1` six tiers `+5..+20`; `5.2` two tiers `+5/+3`)
  - `publication_level` (`5.4`: `INTERNATIONAL` vs `5.5`: `DOMESTIC_OR_NATIONAL`)
  - `awarding_org_licensed_in_vn` (`5.6`)
  - `deduction_outcome` / `civic_week_outcome` (`6.1`, `6.4` — deductions are never fabricated from event existence alone)

---

## 6. Units, Repeatability & Deduplication

Supported units: `PER_EVENT`, `PER_CONTEST`, `PER_ACTIVITY`, `PER_PROJECT`, `PER_PAPER`, `PER_AWARD`, `PER_SURVEY`, `PER_CAMPAIGN`, `PER_OCCASION`, `PER_SEMESTER`.

Stable deduplication keys (never event title alone):
- Standard activity: `event:<event_id>|criterion:<criterion_id>|role:<role>`
- Semester-scoped (`1.8`, `3.4`, `4.2`, semester records): `semester:<semester_id>|criterion:<criterion_id>`
- Awards (`5.1`, `5.2`, `5.6`): keyed by `award_content_id` / `competition_id` (fallback `event_id`).
- Projects (`1.5`, `3.11`): keyed by `project_id` (fallback `event_id`).
- Papers (`5.4`, `5.5`): keyed by `paper_id` (fallback `event_id`).

Exclusivity enforced in `SemesterAggregator`:
- `5.1`: highest award form only per `award_content_id`.
- `5.2`: highest prize only per `competition_id`, and **excluded** if the same `award_content_id`/`competition_id` is scored under `5.1`.
- `5.11`: **excluded** if any of `5.8`, `5.9`, or `5.10` applies.

---

## 7. Group Caps, Total Cap, Year & Whole-Course Aggregation

Implemented strictly in `SemesterAggregator` (`src/scoring/semester_aggregator.py`), never inside `calculate_event_score`:

- Group caps (Article 4.2): `C1=30`, `C2=20`, `C3=25`, `C4=25`, `C5=30`, `P=unlimited`.
- Semester formula (Article 4.2–4.4):
  - `group_score[g] = min(sum(valid positive items in g), group_cap[g])`
  - `raw_total = sum(group_score[C1..C5]) + sum(valid deductions)`
  - `final_total = min(raw_total, 100)`
- **Lower-bound floor**: `res/drl2025.pdf` states max `100` but does not explicitly state a floor of `0`. Therefore `apply_lower_bound_floor: false` is the default; callers may opt into `apply_lower_bound_floor=True` (`lower_bound_floor=0`) which logs `"lower_bound_floor_assumption=0"`.
- **Year & Whole-Course averages** (Articles 4.5 & 6):
  - `ProgramType.REGULAR`: excludes summer semesters (`is_summer_semester=True`).
  - `ProgramType.SPECIAL_SCHEME`: includes all 3 official semesters/year.

---

## 8. Unsupported Non-Event Criteria & Article 8 Overrides

- Semester-level (`1.1–1.4`, `2.1–2.2`, `3.7`, `4.1`, `4.7–4.8`, `6.2`), student-profile (`5.7–5.11`), and disciplinary (`6.3`, `6.5–6.6`) criteria return `NOT_EVENT_SCORABLE` from `calculate_event_score(event_id, role)` and are evaluated exclusively via `SemesterAggregator.evaluate_semester_criteria(SemesterRecordInput)`.
  - `2.2` strictly checks `evaluated_courses_ratio > 0.5` (more than 50%, not `>= 50%`) and requires `completed_program_evaluation=True` when `is_final_year=True`.
- Article 7 & Article 8 policies are isolated in `StudentEvaluationPolicy`:
  - Reprimand (`KHIEN_TRACH`): rank capped at `KHA` (`<= 79`).
  - Warning (`CANH_CAO`): rank capped at `TRUNG_BINH` (`<= 64`).
  - Suspension (`DINH_CHI`) / Expulsion (`BUOC_THOI_HOC`) / Completed awaiting graduation: `NOT_EVALUATED`.
  - Temporary leave / No registered courses: fixed `50` (`TRUNG_BINH`).
  - Late graduation (no law violation & no discipline): deductions waived in late semester.
  - Whole-course bonuses: Valedictorian `+10` (no discipline), National award+ `+5` (no rule violation or discipline), capped at `100`.

---

## 9. Complete 51-Criterion Scope & Traceability Matrix (`res/drl2025.pdf`)

| Criterion | Group | Support Category | Points / Rule | Unit | Required Objective Metadata | PDF / Printed Page |
|---|---|---|---|---|---|---|
| `1.1` | C1 | Semester-scoring only | `+15` | `PER_SEMESTER` | `no_academic_violation` | p.11 / 126 |
| `1.2` | C1 | Semester-scoring only | `+5 / +7 / +10 / +15` (GPA bands) | `PER_SEMESTER` | `semester_gpa` | p.11 / 126 |
| `1.3` | C1 | Semester-scoring only | `+5` | `PER_SEMESTER` | `maintained_excellent_classification` | p.11 / 126 |
| `1.4` | C1 | Semester-scoring only | `+2 / +4 / +6 / +8 / +10` (GPA delta) | `PER_SEMESTER` | `gpa_delta` | p.11 / 126 |
| `1.5` | C1 | Event-scoring supported | `+15` | `PER_PROJECT` | *(none beyond role)* | p.12 / 127 |
| `1.6` | C1 | Event-scoring supported | `+5` *(ORG/CTV → `1.7`)* | `PER_CONTEST` | *(none beyond role)* | p.12 / 127 |
| `1.7` | C1 | Event-scoring supported | `ORG: +10`, `CTV: +5` | `PER_ACTIVITY` | `role` (`ORGANIZER`/`COLLABORATOR`) | p.12 / 127 |
| `1.8` | C1 | Event-scoring supported *(once/sem)* | `+5` | `PER_SEMESTER` | *(none beyond role)* | p.12 / 127 |
| `1.9` | C1 | Event-scoring supported | `+5` *(participate or organize)* | `PER_ACTIVITY` | *(none beyond role)* | p.12 / 127 |
| `2.1` | C2 | Semester-scoring only | `+15` | `PER_SEMESTER` | `no_university_rule_violation` | p.12 / 127 |
| `2.2` | C2 | Semester-scoring only | `+5` (`> 50%` + final-year eval) | `PER_SEMESTER` | `evaluated_courses_ratio`, `is_final_year` | p.13 / 128 |
| `2.3` | C2 | Event-scoring supported | `+5` | `PER_SURVEY` | *(none beyond role)* | p.13 / 128 |
| `3.1` | C3 | Event-scoring *(metadata-gated)* | `Univ+: +10`, `Faculty: +5` *(ORG/CTV → `3.14`)* | `PER_CONTEST` | `activity_level` | p.13 / 128 |
| `3.2` | C3 | Event-scoring supported | `+5` *(ORG/CTV → `3.14`)* | `PER_EVENT` | *(none beyond role)* | p.13 / 128 |
| `3.3` | C3 | Event-scoring supported | `+5` *(ORG/CTV → `3.14`)* | `PER_ACTIVITY` | *(none beyond role)* | p.13 / 128 |
| `3.4` | C3 | Event-scoring supported *(once/sem)* | `+5` *(ORG/CTV → `3.14`)* | `PER_SEMESTER` | *(none beyond role)* | p.14 / 129 |
| `3.5` | C3 | Event-scoring supported | `+5` *(ORG/CTV → `3.14`)* | `PER_ACTIVITY` | *(none beyond role)* | p.14 / 129 |
| `3.6` | C3 | Event-scoring *(metadata-gated)* | `+15` (`>= 4` teams, `Univ+`) | `PER_CONTEST` | `participating_teams_count`, `activity_level` | p.14 / 129 |
| `3.7` | C3 | Semester-scoring only | `+10` | `PER_SEMESTER` | `no_social_evils_violation` | p.14 / 129 |
| `3.8` | C3 | Event-scoring supported | `+5` *(ORG/CTV → `3.14`)* | `PER_ACTIVITY` | *(none beyond role)* | p.14 / 129 |
| `3.9` | C3 | Event-scoring supported | `+5` *(ORG/CTV → `3.14`)* | `PER_ACTIVITY` | *(none beyond role)* | p.14 / 129 |
| `3.10` | C3 | Event-scoring supported | `+5` *(ORG/CTV → `3.14`)* | `PER_OCCASION` | *(none beyond role)* | p.14–15 / 129–130 |
| `3.11` | C3 | Event-scoring supported | `+15` *(ORG/CTV → `3.14`)* | `PER_PROJECT` | *(none beyond role)* | p.15 / 130 |
| `3.12` | C3 | Event-scoring *(metadata-gated)* | `+15` (`OFFICIAL_SELECTED`) | `PER_ACTIVITY` | `selection_mode` | p.15 / 130 |
| `3.13` | C3 | Event-scoring *(metadata-gated)* | `+10` (`SELF_APPLIED`) | `PER_ACTIVITY` | `selection_mode` | p.15 / 130 |
| `3.14` | C3 | Event-scoring *(metadata-gated)* | `ORG(Univ+)=10, CTV(Univ+)=5, ORG(Cls/Fac)=5, CTV(Fac)=3` | `PER_ACTIVITY` | `role`, `activity_level` | p.15 / 130 |
| `4.1` | C4 | Semester-scoring only | `+10` | `PER_SEMESTER` | `no_law_violation` | p.16 / 131 |
| `4.2` | C4 | Event-scoring supported *(once/sem)* | `+10` *(ORG/CTV → `4.4`)* | `PER_EVENT` | *(none beyond role)* | p.16 / 131 |
| `4.3` | C4 | Event-scoring *(metadata-gated)* | `<24h: +5`, `24h..<1w: +10`, `>=1w: +15` *(ORG/CTV → `4.4`)* | `PER_ACTIVITY` | `volunteer_duration_hours` | p.16 / 131 |
| `4.4` | C4 | Event-scoring *(metadata-gated)* | `ORG(Univ+)=10, CTV(Univ+)=5, ORG(Cls/Fac)=5, CTV(Fac)=3` | `PER_ACTIVITY` | `role`, `activity_level` | p.16–17 / 131–132 |
| `4.5` | C4 | Event-scoring supported | `+3` *(ORG/CTV → `4.4`)* | `PER_CAMPAIGN` | *(none beyond role)* | p.17 / 132 |
| `4.6` | C4 | Event-scoring supported | `+10` *(ORG/CTV → `4.4`)* | `PER_ACTIVITY` | *(none beyond role)* | p.17 / 132 |
| `4.7` | C4 | Semester-scoring only | `+10` | `PER_SEMESTER` | `class_exec_duties_completed` | p.17 / 132 |
| `4.8` | C4 | Semester-scoring only | `+10` | `PER_SEMESTER` | `union_or_party_classification_met` | p.17 / 132 |
| `5.1` | C5 | Event-scoring *(metadata-gated)* | `+5 / +10 / +15 / +20` *(highest per content)* | `PER_AWARD` | `award_tier` | p.17–18 / 132–133 |
| `5.2` | C5 | Event-scoring *(metadata-gated)* | `+5 / +3` *(highest per comp; excl. `5.1`)* | `PER_AWARD` | `award_tier` | p.18 / 133 |
| `5.3` | C5 | Event-scoring *(metadata-gated)* | `+15` (`CITY_OR_ABOVE`) | `PER_AWARD` | `activity_level` | p.18 / 133 |
| `5.4` | C5 | Event-scoring *(metadata-gated)* | `+25` (`INTERNATIONAL`) | `PER_PAPER` | `publication_level` | p.18 / 133 |
| `5.5` | C5 | Event-scoring *(metadata-gated)* | `+15` (`DOMESTIC_OR_NATIONAL`) | `PER_PAPER` | `publication_level` | p.19 / 134 |
| `5.6` | C5 | Event-scoring *(metadata-gated)* | `+10` (org licensed in VN) | `PER_AWARD` | `awarding_org_licensed_in_vn` | p.19 / 134 |
| `5.7` | C5 | Student-profile only | `+10` | `PER_SEMESTER` | `has_hardship_scholarship_or_council_rec` | p.19 / 134 |
| `5.8` | C5 | Student-profile only | `+20` | `PER_SEMESTER` | `is_orphan_both_parents` | p.19 / 134 |
| `5.9` | C5 | Student-profile only | `+10` | `PER_SEMESTER` | `is_disabled_student` | p.19 / 134 |
| `5.10` | C5 | Student-profile only | `+10` | `PER_SEMESTER` | `is_poor_or_near_poor` | p.19 / 134 |
| `5.11` | C5 | Student-profile only | `+10` *(excl. `5.8–5.10`)* | `PER_SEMESTER` | `has_tuition_exemption` | p.19 / 134 |
| `6.1` | P | Event-deduction *(metadata-gated)* | `-5` (`NON_COMPLIANT`) | `PER_OCCASION` | `deduction_outcome` | p.19 / 134 |
| `6.2` | P | Semester-scoring only | `-15` | `PER_SEMESTER` | `missing_residence_declaration` | p.20 / 135 |
| `6.3` | P | Disciplinary only | `-5` / occurrence | `PER_OCCASION` | `failed_official_duty_occurrences` | p.20 / 135 |
| `6.4` | P | Event-deduction *(metadata-gated)* | `-20` (missed) / `-10` (failed reflection) | `PER_OCCASION` | `civic_week_outcome` | p.20 / 135 |
| `6.5` | P | Disciplinary only | `-10` | `PER_SEMESTER` | `discipline_level=REPRIMAND` | p.20 / 135 |
| `6.6` | P | Disciplinary only | `-20` | `PER_SEMESTER` | `discipline_level=WARNING` | p.20 / 135 |

---

## 10. Known Policy Ambiguities & MVP Assumptions Requiring Owner Approval

1. **Repeatability where regulation omits explicit unit**:
   - `3.2`, `3.6`, `5.3`: MVP allows once per distinct `event_id` (`MVP_ONCE_PER_EVENT`), bounded by group cap.
   - `3.4`, `4.2`: MVP enforces `ONCE_PER_SEMESTER` / `MVP_ONCE_PER_SEMESTER` to avoid unlimited repetition.
2. **Non-double-counting policy (`ROLE_OVERRIDES_BASE_ACTIVITY`)**: When a student is `ORGANIZER`/`COLLABORATOR` for an event classified under `1.6`, `3.1–3.13`, or `4.2/4.3/4.5/4.6`, the rule redirects to `1.7`/`3.14`/`4.4` instead of stacking both participation and organizer scores.
3. **Class-level Collaborator in `3.14` and `4.4`**: `res/drl2025.pdf` lists Organizer(Class/Faculty)=`+5` and Collaborator(Faculty)=`+3`, omitting Collaborator(Class). The module returns `NEEDS_REVIEW` rather than guessing `0` or `+3`.
4. **Lower-bound floor (`apply_lower_bound_floor: false`)**: `res/drl2025.pdf` specifies max `100` without stating a minimum floor of `0`. Default preserves raw negative totals; enable `apply_lower_bound_floor: true` in `configs/drl_scoring_rules.yaml` if the school enforces a `0` floor.
5. **Timestamp fallback for `4.3` duration**: When `volunteer_duration_hours` is absent but valid `start_datetime`/`end_datetime` exist, the scorer computes span hours and logs `"volunteer_duration_inferred_from_event_timestamps"`. Set `allow_event_timestamp_duration_fallback: false` to require explicit actual working hours strictly.
6. **Database schema gap (`drl_database.db`)**: `events.category` stores only the major group `1..5`, and `rubric.max_credit` in the existing local SQLite row currently stores `'[30,25,25,20,30]'` instead of the official `C1=30, C2=20, C3=25, C4=25, C5=30` order. The scoring module uses the authoritative regulation caps from `configs/drl_scoring_rules.yaml` and reads criterion-level classifications from `outputs/classification_events.json` without mutating production DB data.
