# P8 · EXPLAIN v3.1 — Đặc tả thiết kế Backend & API (MMR-only, Grounded Templates & SQLite Behavior Store)

> [!NOTE]
> Phiên bản **v3.1** là bản đặc tả đã hiệu chỉnh sau review để triển khai **Backend + SQLite Behavior Store + API + Unit Tests**. Phần giao diện UI Tab 3–4 được giữ làm bản thiết kế tham khảo cho giai đoạn sau (**§8**).

## Lịch sử thay đổi v3 → v3.1

| Mã | Mục bị ảnh hưởng | Lý do thay đổi |
|---|---|---|
| `C3b` | Toàn tài liệu (`D-P8-12`, §1, §2, §4, §7, §9, §10) | Đổi `weight_ledger`/`LedgerEntry` thành `weight_attribution`/`AttributionEntry` để tránh nhầm với sổ điểm `UserLedger`/`LedgerEntry` của Module 6. |
| `C4` | `D-P8-13`, §2.1, §3.3, §4.3d, §5.2, §6, §9 | Tách cosine `Interest` theo nguồn (`chip`/`learned`/`free_text`/`similar_event`) kèm ngưỡng tối thiểu cho chip để không gán nhầm sự kiện khớp hành vi thành khớp chip. |
| `C7` | `D-P8-4a`, `D-P8-10a`, §4.3e, §5.3, §5.4, §6, §8, §9, §10 | Bỏ `combos` bắt buộc (~10.000 tổ hợp không phủ hết), thêm Lớp 3 tùy chọn `explain.smooth` (mặc định tắt) có token masking + guardrail + cache + fallback và bổ sung bố cục card tách chip ở §8. |

---

## §0. Quyết định đã chốt (`D-P8-1` .. `D-P8-13`)

| Mã | Quyết định | Ghi chú triển khai |
|---|---|---|
| `D-P8-1` | **Chỉ giải thích danh sách cuối của MMR** (`selected_events`). Khi MMR tắt, giải thích `top_n` đầu của P6 như các slot `relevance` (trừ mục bắt buộc `mandatory`). **Bỏ hoàn toàn câu so sánh thứ hạng** (`rank_declared` / `rank_delta` trong câu chữ). | Không xuất hiện câu *"được đẩy từ hạng #A lên #B"*. |
| `D-P8-2` | **Giữ nguyên công thức chấm điểm P6 hiện tại** (có thể hiệu chỉnh ở bước sau). P8 phân mức `level(s_i)` theo vị trí tương đối (`percentile`) trên tập ứng viên sau P5. | Xem số liệu đo thực tế trên `drl_database.db` ở **§1**. |
| `D-P8-3` | **Giữ nguyên trường `reasoning` cũ** làm bảng kiểm chứng công thức/debug; **thêm trường mới `explanation`** của P8 v3.1. | Không làm gãy test P5–P6 hiện có. |
| `D-P8-4` | ~~**Template 2 lớp**: code đầy đủ Lớp 1 (mệnh đề đơn phủ 100% mã) + khung Lớp 2 `combos` (mặc định rỗng `{}`) + validator kiểm tra placeholder và chống chứa chữ số cứng.~~ | *Đã thay bằng `D-P8-4a` (lý do C7: số tổ hợp `primary × secondary × tradeoff` ≈ 10.000 nên `combos` offline không thể phủ hết).* |
| `D-P8-4a` | **Kiến trúc giải thích 3 tầng mở rộng (Lớp 1 mặc định + Lớp 3 tùy chọn)**: Lớp 1 template deterministic phủ 100% mã kèm validator là mặc định; Lớp 2 (`combos`) **bỏ khỏi phạm vi bắt buộc** (chỉ giữ như tối ưu tùy chọn cho vài tổ hợp phổ biến nhất); thêm Lớp 3 tùy chọn `explain.smooth` (`enabled: false` mặc định) dùng model nhẹ để làm mượt câu sau khi đã mask token và kiểm hậu guardrail. | Xem chi tiết kiến trúc masking, guardrail, cache và tiêu chí đo thử ở **§5.4**. |
| `D-P8-5` | **Phạm vi đợt code hiện tại — Backend + API + Test**: `P4 Weight Attribution` + `profile_store` + `P6 ScoreTrace` + `P8 Explainer` (+ khung `explain_smoother` có guardrail, tắt mặc định) + `pipeline` + endpoints `app.py` + unit tests. **UI tạm để giai đoạn sau** (xem **§8**). | Không cần chỉnh sửa các phần UI test cũ trong đợt này. |
| `D-P8-6` | **Chỉ lưu hành vi & trạng thái hồ sơ user trong `drl_database.db`** bằng **2 bảng mới** (`rec_user_profile`, `rec_behavior_log`). **Không lưu nội dung giải thích (`explanation`) vào DB** vì giải thích được sinh động theo thời điểm gợi ý. | Quản lý riêng qua `src/recommendation/profile_store.py`, không sửa `ALLOWED_TABLES` của `drl_db_manager.py`, không FK sang bảng `users`. |
| `D-P8-7` | **Định nghĩa "Ưu tiên cao"**: `w_i >= 0.25` (cấu hình được qua `explain.high_priority_min_weight`), **không giới hạn trong top-2**. | Xử lý tự nhiên cả trường hợp chỉ có 1 trọng số cao (`55%`) lẫn 3 trọng số cùng cao (`>= 25%`). |
| `D-P8-8` | **Lý do khi người dùng bấm Ẩn (`dismiss_reason`)**: bỏ `schedule_conflict` (vì P5 đã lọc cứng trùng lịch trước đó); thay bằng **`too_far`** và **`inconvenient_time`**; giữ 4 lý do `too_busy`, `low_points`, `not_interested`, `deadline_too_close` (giữ `deadline_too_close → +0.06` vào `w4_urgency`). | Riêng `schedule_conflict` **vẫn giữ nguyên** trong danh sách 8 `DropReason` của P5 Hard Filter. |
| `D-P8-9` | **Sự kiện bắt buộc (`is_mandatory == True`)** luôn ưu tiên **`SEL_MANDATORY`** làm lý do chính. | Đứng đầu ưu tiên ngang với `SEL_EXPLORATION`. |
| `D-P8-10` | ~~**Zero-hallucination tại runtime**: **0 lần gọi LLM** khi phục vụ request; mọi con số được Python format rồi điền bằng `str.format()`.~~ | *Đã thay bằng `D-P8-10a` (lý do C7: cho phép bật tùy chọn model nhẹ làm mượt câu có token masking + guardrail, vẫn giữ 0 LLM ở cấu hình mặc định).* |
| `D-P8-10a` | **Trung thực số liệu & 0 LLM ở chế độ mặc định**: Ở cấu hình mặc định (`explain.smooth.enabled: false`), runtime gọi **0 LLM** và mọi con số điền bằng `str.format()`. Khi bật tùy chọn Lớp 3, model nhẹ chỉ nhận câu đã thay tiêu đề/số bằng token (`<T1>`, `<N1>`) và bắt buộc qua guardrail hậu kiểm — mọi vi phạm hoặc timeout đều fallback về câu Lớp 1. | Validator template Lớp 1 vẫn cấm tuyệt đối chữ số cứng `0-9`. |
| `D-P8-11` | **Chỉ chọn `weight_preset` ban đầu; đổi lựa chọn ban đầu sẽ reset toàn bộ hồ sơ**: Khi người dùng đổi preset / khai báo ban đầu trên cùng `user_id`, tạo lại hồ sơ mới hoàn toàn (xóa cả trọng số đã học lẫn danh sách đã lưu/ẩn/tham gia trước đó). | Tránh trộn lẫn hành vi cũ với mục tiêu/preset mới. |
| `D-P8-12` | **Đổi tên tránh nhầm với Module 6 (`C3b`)**: Dùng `weight_attribution` và `AttributionEntry` (thay cho `weight_ledger` / `LedgerEntry` / *"P4 Ledger"*) trong toàn bộ P4–P8. | Module 6 ([module6/interface.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/module6/interface.py#L16-L29)) đã định nghĩa sẵn `UserLedger` và `LedgerEntry` cho sổ điểm ĐRL học kỳ. |
| `D-P8-13` | **Phân tách nguồn khớp `Interest` (`C4`)**: Tách cosine theo từng nguồn (`chip` / `learned` / `free_text`), áp ngưỡng tối thiểu cho `best_chip` để không gán nhầm chip khi cosine yếu, và hỗ trợ 4 detail `MATCH_CHIP`, `MATCH_LEARNED`, `MATCH_TEXT`, `MATCH_SIMILAR_EVENT` (`similar_title` tối đa 60 ký tự) cùng fallback `MATCH_PROFILE`. | Tránh gán sai sự kiện khớp nhờ hành vi hoặc văn bản tự do thành khớp chip. |

---

## §1. Luồng dữ liệu & Bối cảnh số liệu thực tế

```mermaid
flowchart LR
  DB[("drl_database.db")] -->|"doc trang thai & attribution"| STORE["P4 UserProfileState + Weight Attribution"]
  STORE -->|"w_now, u_now, hidden/joined"| PIPE["pipeline.py"]
  PIPE -->|"PREDICTED + 8 rang buoc"| P5["P5 FilterReport"]
  P5 -->|"eligible"| P6["P6 Score + ScoreTrace (toan pool)"]
  P5 -->|"dropped"| WN["P8 Why not?"]
  P6 --> P7["P7 MMR Selector (selected_events)"]
  P7 --> P8["P8 Explainer (Lop 1 -> Lop 3 tuy chon)"]
  STORE -->|"w_decl, weight_attribution"| P8
  P8 --> OUT["Banner T1 + Ly do T2 + Canh bao T3"]
  OUT --> API["app.py API"]
  WN --> API
  API --> CLIENT["Client / Test (UI giai doan sau)"]
  CLIENT -->|"Luu / Tham gia / An / Reset"| STORE
```

### Vì sao giữ P6 và dùng `percentile` cho `level(s_i)` trong P8?
Kết quả đo trực tiếp trên `drl_database.db` (persona `balanced_cs1`, `reference_now = 2026-04-01T08:00:00+07:00`, trọng số `w = (0.40, 0.25, 0.20, 0.15)`, `N = 34` ứng viên đạt P5):

| Thành phần `s_i` | Min | p25 | Median | Mean | p75 | Max | Số lần làm động lực `c_i` lớn nhất |
|---|---:|---:|---:|---:|---:|---:|---|
| `gain` | `0.189` | `0.247` | `0.247` | `0.276` | `0.333` | `0.333` | **4 / 34** (Top-5: **0 / 5**) |
| `interest` | `0.290` | `0.475` | `0.583` | `0.586` | `0.661` | `0.925` | **14 / 34** (Top-5: **5 / 5**) |
| `fit` | `0.490` | `0.640` | `0.835` | `0.799` | `0.920` | `1.000` | **16 / 34** (Top-5: **0 / 5**) |
| `urgency` | `0.000` | `0.000` | `0.000` | `0.006` | `0.000` | `0.200` | **0 / 34** (Top-5: **0 / 5**) |

Vì `Gain` đang bị dải `0.189–0.333` (trong khi `Fit` trải `0.490–1.000`), nếu dùng ngưỡng cố định `>= 0.75` thì `Gain` **không bao giờ** đạt mức `"high"`. Tạm giữ công thức điểm P6 để không đổi hành vi xếp hạng khi người dùng còn hiệu chỉnh P6 sau này, đồng thời để P8 phân mức `level(s_i)` dựa trên **vị trí tương đối trong tập ứng viên sau P5** (`percentile`) kết hợp ngưỡng chặn dưới/trên khi mẫu nhỏ hoặc đồng nhất.

---

## §2. P4 — Phân rã nguồn gốc trọng số (`weight_attribution`) & Lưu trữ SQLite

File chính: [user_profile.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/user_profile.py) và file mới `src/recommendation/profile_store.py`.

> **Lưu ý đặt tên (`D-P8-12` / `C3b`)**: Dùng `weight_attribution` và `AttributionEntry` (thay cho `weight_ledger`/`LedgerEntry`) để tách biệt hoàn toàn với `UserLedger` và `LedgerEntry` của Module 6 ([module6/interface.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/module6/interface.py#L16-L29)) vốn quản lý sổ điểm ĐRL học kỳ.

### 2.1 Cấu trúc dữ liệu bổ sung trong `user_profile.py`

- **`AttributionEntry` (`@dataclass`)**:
  ```python
  @dataclass
  class AttributionEntry:
      acc: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])  # [gain, interest, fit, urgency]
      count: int = 0
      last_example_event_id: Optional[str] = None
      last_example_title: Optional[str] = None

      def to_dict(self) -> Dict[str, Any]: ...
      @classmethod
      def from_dict(cls, data: Dict[str, Any]) -> "AttributionEntry": ...
  ```
- **`BehaviorSignal`**: thêm trường tùy chọn `event_title: Optional[str] = None`.
- **`UserProfileState`**: thêm các trường sau:
  ```python
  weight_attribution: Dict[str, AttributionEntry] = field(default_factory=dict)
  free_text: Optional[str] = None                  # lưu văn bản tự do lúc onboarding (C4)
  u_free_text: Optional[List[float]] = None        # vector E5 L2-norm của free_text (C4)
  ```
  Cập nhật `UserProfileState.to_dict()` và `UserProfileState.from_dict()`: nếu dict cũ không có khóa `"weight_attribution"`, `"free_text"` hoặc `"u_free_text"` thì mặc định là `{}` / `None` (bảo toàn tương thích ngược). Khi `create_cold_start_profile` encode `free_text` trong [user_profile.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/user_profile.py#L288-L289), lưu lại vector đó vào `state.u_free_text` để P6 `ScoreTrace` dùng trực tiếp mà không phải encode lại mỗi request.

### 2.2 Danh sách bucket hợp lệ

| Bucket key | Nguồn phát sinh | Dùng cho Tầng 1 |
|---|---|---|
| `dismiss:too_far` | `dismiss_reason == "too_far"` (`→ w3_fit`) | Có |
| `dismiss:inconvenient_time` | `dismiss_reason == "inconvenient_time"` (`→ w3_fit`) | Có |
| `dismiss:too_busy` | `dismiss_reason == "too_busy"` (`→ w3_fit`) | Có |
| `dismiss:low_points` | `dismiss_reason == "low_points"` (`→ w1_gain`) | Có |
| `dismiss:not_interested` | `dismiss_reason == "not_interested"` (`→ w2_interest`) | Có |
| `dismiss:deadline_too_close` | `dismiss_reason == "deadline_too_close"` (`→ w4_urgency`) | Có |
| `learn:click`, `learn:save`, `learn:joined`, `learn:dismiss` | `lr · (comps − mean(comps))` khi `score_components` có mặt và `lr != 0` | Có |
| `adjust` | Phần chênh do phép chiếu biên `[min_weight, max_weight]` + sai số làm tròn | **Không** (chỉ dùng nội bộ để bảo toàn tổng) |
| `manual_override` | `set_custom_weights(..., update_declared=False)` | **Không** (chỉ dùng nội bộ để bảo toàn tổng) |

### 2.3 Thuật toán cập nhật & Bất biến phân rã chính xác

Ký hiệu vector 4 chiều theo thứ tự `[gain, interest, fit, urgency]`, với `p = declared_anchor_pull = 0.10`:

1. **Tính thành phần biến thiên (giữ nguyên 100% đầu ra `w'` của code hiện tại)**:
   - Nếu có `score_components` và `lr != 0`:
     $$\Delta_{\text{learn}} = \text{lr} \cdot (\text{comps} - \overline{\text{comps}}), \quad \text{ngược lại } [0, 0, 0, 0]$$
     *(tổng 4 chiều của $\Delta_{\text{learn}}$ luôn bằng `0`)*.
   - Nếu `action == "dismiss"` và `dismiss_reason` nằm trong `dismiss_reason_boosts`:
     - $\Delta_{\text{boost}}$ = vector thô lấy từ config (ví dụ `[0, 0, 0.06, 0]`).
     - $\Delta_{\text{boost}, c} = \Delta_{\text{boost}} - \overline{\Delta_{\text{boost}}}$ (ví dụ `[-0.015, -0.015, +0.045, -0.015]`) — **chỉ dùng để ghi nhận phân rã nguồn gốc**, tổng 4 chiều bằng `0`.
   - Cập nhật và chiếu (y hệt [user_profile.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/user_profile.py#L352-L369)):
     $$w_{\text{new}} = w_{\text{curr}} + \Delta_{\text{learn}} + \Delta_{\text{boost}}$$
     $$w_{\text{pulled}} = (1 - p)\, w_{\text{new}} + p\, w_{\text{decl}}$$
     $$w' = \Pi_{[lo, hi]}(w_{\text{pulled}})$$

   > **Vì sao chuẩn hóa $\Delta_{\text{boost}, c}$ khi ghi nhận `weight_attribution` không làm đổi $w'$?**
   > Phép chiếu Euclid lên tập $S = \{w \in [lo, hi]^4 : \sum_i w_i = 1\}$ bất biến khi cộng cùng một hằng số $k$ vào mọi tọa độ ($\Pi(v + k\mathbf{1}) = \Pi(v)$) vì trên tập $\sum_i w_i = 1$, ta có $\sum_i (w_i - (v_i + k))^2 = \|w - v\|^2 + 4k^2 - 2k(1 - \sum_i v_i)$, trong đó phần dư chỉ phụ thuộc $v$ và $k$ chứ không phụ thuộc $w$. Nhờ đưa $-\overline{\Delta_{\text{boost}}}$ vào thẳng bucket `dismiss:<reason>`, phần trọng số bị nhường đi ở 3 tiêu chí còn lại được quy đúng về nguyên nhân `dismiss` thay vì trôi vào bucket ẩn `adjust`; bucket `adjust` lúc này chỉ chứa phần cắt biên `[lo, hi]` và sai số làm tròn `1e-8`.

2. **Chữ ký `_adapt_weights` & Cập nhật `weight_attribution` trong `record_behavior`**:
   - Đổi `_adapt_weights(...)` trả về **3-tuple**:
     `(updated_weights: ScoringWeights, weights_changed: bool, source_deltas: Dict[str, List[float]])`
     trong đó `source_deltas` chứa:
     - `"learn:{action}": [(1 - p) * x for x in delta_learn]` (nếu `max(|x|) > 1e-12`)
     - `"dismiss:{dismiss_reason}": [(1 - p) * x for x in delta_boost_centered]` (nếu `max(|x|) > 1e-12`)
   - **Lưu ý cài đặt**: cập nhật mọi điểm gọi `_adapt_weights` để unpack 3-tuple (hiện tại duy nhất tại `record_behavior` dòng 456 của [user_profile.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/user_profile.py#L456)).
   - Trong `record_behavior`, khi `weights_changed == True`:
     1. Suy giảm toàn bộ bảng phân rã hiện có: mọi `entry` trong `state.weight_attribution` nhân `(1.0 - p)`.
     2. Với từng `(bucket, d_vec)` trong `source_deltas`: cộng `d_vec` vào `entry.acc`, tăng `entry.count += 1`, gán `entry.last_example_event_id = eid`, nếu `signal.event_title` khác rỗng thì gán `entry.last_example_title = signal.event_title.strip()`.
     3. Tính phần dư chiếu biên/làm tròn:
        $$\text{residual}_i = (w'_i - w^{\text{declared}}_i) - \sum_{c} \text{acc}_{c, i}$$
        Nếu `max(|residual|) > 1e-12`, cộng `residual` vào `state.weight_attribution["adjust"].acc`.
   - Khi đó đẳng thức sau luôn đúng với độ chính xác máy (`< 1e-6`):
     $$w^{\text{current}}_i = w^{\text{declared}}_i + \sum_{c \in \text{weight\_attribution}} \text{acc}_{c, i}$$

3. **Reset & Custom weights**:
   - `reset_learned_behavior(state)`: xóa trắng `state.weight_attribution.clear()` (giữ nguyên `participated_event_ids`, chỉ xóa `saved_event_ids` và `hidden_event_ids` như thiết kế hiện tại).
   - `set_custom_weights(state, weights, update_declared=True)`:
     - Nếu `update_declared == True`: `state.weight_attribution.clear()`.
     - Nếu `update_declared == False`: cộng `w_new - w_old` vào `state.weight_attribution["manual_override"].acc` và tăng `count += 1` để giữ nguyên bất biến.

> [!NOTE]
> Lỗi L2-norm trên vector `u_learned` khi `u_learned_accum` chỉ có 1 hướng duy nhất (đã ghi trong [recommendation_p4_p5_p6_report.md](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/docs/recommendation_p4_p5_p6_report.md#L107)) nằm **ngoài phạm vi** P8; không sửa trong đợt này.

### 2.4 Lưu trữ SQLite (`src/recommendation/profile_store.py`)

- Tạo class `RecProfileStore(db_path: Path | str)` dùng `sqlite3` chuẩn thư viện Python, tự chạy `CREATE TABLE IF NOT EXISTS` và `CREATE INDEX IF NOT EXISTS` trong `__init__`.
- **Chỉ lưu hành vi và trạng thái hồ sơ người dùng** (2 bảng bên dưới); **không lưu `explanation` hay feedback giải thích vào DB** vì câu giải thích được sinh động theo ngữ cảnh tại thời điểm gợi ý.
- **Không** sửa `ALLOWED_TABLES` trong [drl_db_manager.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/database/drl_db_manager.py#L63-L65) và **không** khai báo `FOREIGN KEY` tham chiếu sang bảng `users` (vì bảng `users` đang trống 0 dòng ở chế độ demo).
- Mọi cột thời gian lưu chuỗi ISO-8601 UTC+7 (`+07:00`).

```sql
CREATE TABLE IF NOT EXISTS rec_user_profile (
    user_id TEXT PRIMARY KEY,
    state_json TEXT NOT NULL,
    declared_signature TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rec_behavior_log (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('click', 'save', 'joined', 'dismiss')),
    dismiss_reason TEXT,
    score_components_json TEXT,
    weights_before_json TEXT NOT NULL,
    weights_after_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rec_behavior_log_user_time
    ON rec_behavior_log (user_id, created_at);
```

- **Public methods của `RecProfileStore`**:
  - `load_state(user_id: str) -> Optional[Tuple[UserProfileState, str]]`
  - `save_state(state: UserProfileState, declared_signature: str) -> None`
  - `append_behavior(*, user_id: str, event_id: str, action: str, dismiss_reason: Optional[str], score_components: Optional[Dict[str, float]], weights_before: Dict[str, float], weights_after: Dict[str, float]) -> int`
  - `list_behaviors(user_id: str, limit: int = 50) -> List[Dict[str, Any]]` (hỗ trợ kiểm tra/audit hành vi user)
- **Quy tắc test**: Toàn bộ unit test của `RecProfileStore` bắt buộc dùng file SQLite tạm (`tmp_path` / `tempfile`), tuyệt đối không ghi vào `drl_database.db` thật.

### 2.5 Nối P4 vào `pipeline.py` & `app.py`

1. **`run_recommendation_demo(...)`** trong [pipeline.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/pipeline.py#L305):
   - Bổ sung tham số tùy chọn:
     - `profile_state: Optional[UserProfileState] = None`
     - `explainer: Optional[Explainer] = None` (hoặc tự khởi tạo khi `explain.enabled == True`)
   - Khi `profile_state` được truyền vào:
     - Dùng `profile_state.profile.weights` (đã qua học) cho P6; cập nhật `weight_preset = profile_state.weight_preset`.
     - Dùng `profile_state.profile.user_vec` nếu khác `None` (nếu là `None` thì giữ vector xây từ `interest_chips` + `free_text` trên form như hiện tại).
     - `hidden_event_ids` = hợp bảo toàn thứ tự của `profile_state.profile.hidden_event_ids` và `payload.get("hidden_event_ids")`.
     - `participated_event_ids` = hợp bảo toàn thứ tự của `profile_state.profile.participated_event_ids` và `payload.get("participated_event_ids")`.
     - Truyền `(declared_weights = profile_state.declared_weights, current_weights = profile_state.profile.weights, weight_preset = profile_state.weight_preset, weight_attribution = profile_state.weight_attribution)` sang `Explainer`, và truyền `(u_learned = profile_state.u_learned, u_free_text = profile_state.u_free_text, saved_event_ids = profile_state.profile.saved_event_ids, participated_event_ids = profile_state.profile.participated_event_ids)` sang `build_score_traces` phục vụ tách nguồn `Interest` (`C4`).
   - Khi `profile_state is None`: `declared_weights = weights` hiện tại, `weight_attribution = {}` (`u_free_text` lấy trực tiếp lúc encode `free_text` trong `build_demo_user_vector` nếu có).

2. **Quản lý hồ sơ theo chữ ký khai báo (`declared_signature`) trong [app.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/app.py)**:
   - Theo `D-P8-11`, bước khởi tạo ban đầu chỉ nhận **`weight_preset`** trong danh sách preset hợp lệ (`balanced`, `need_points`, `interest_first`, `exam_week`) cùng `interest_chips` và `free_text` (không dùng custom weights ở bước khai báo ban đầu; nếu payload gửi `"custom"` thì fallback về `"balanced"` hoặc trả lỗi validate rõ ràng).
   - Công thức chữ ký (SHA-1 hex):
     ```python
     sig_payload = {
         "weight_preset": resolved_preset,
         "interest_chips": sorted(str(c).strip() for c in interest_chips if str(c).strip()),
         "free_text": str(free_text or "").strip(),
     }
     declared_signature = hashlib.sha1(
         json.dumps(sig_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
     ).hexdigest()
     ```
   - Trong `run_recommendation` / `run_mmr_selection`:
     - Nếu `payload.get("use_learned_profile", True)` là `False`: chạy thuần theo thông số request (không đọc/không ghi đè `rec_user_profile`), `profile_reset_reason = None`.
     - Khi `use_learned_profile` là `True`:
       - Nếu `user_id` chưa có trong `rec_user_profile` → gọi `UserProfileManager.create_cold_start_profile(...)` với `weight_preset = resolved_preset`, lưu vào DB (`save_state(...)`); `profile_reset_reason = "created"`.
       - Nếu đã có nhưng `saved_sig != declared_signature` → **reset toàn bộ**: gọi mới `UserProfileManager.create_cold_start_profile(...)` từ preset & sở thích mới (xóa sạch `weight_attribution`, `u_learned`, `saved_event_ids`, `hidden_event_ids`, `participated_event_ids`, `behavior_count=0`), lưu ghi đè DB và trả `profile_reset_reason = "declared_changed"`.
       - Nếu khớp chữ ký → dùng `state` đã nạp từ DB, `profile_reset_reason = None`.

---

## §3. P6 — `ScoreTrace` (giữ nguyên công thức tính điểm)

File: [scoring.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/scoring.py).

- Bổ sung trường `score_trace: Optional[ScoreTrace] = None` vào `ScoredCandidate` ([scoring.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/scoring.py#L55)) và serialize trong `ScoredCandidate.to_dict()`.
- Tính toàn bộ `ScoreTrace` bằng hàm `build_score_traces(...)` **ngay sau khi chấm xong toàn bộ tập ứng viên đạt P5** trong `MultiCriteriaScorer.score_candidates()` (vì `pct` và `level` cần nhìn toàn pool).

### 3.1 Schema `ScoreTrace`

| Trường | Kiểu | Định nghĩa |
|---|---|---|
| `raw` | `Dict[str, float]` | `{"gain": s1, "interest": s2, "fit": s3, "urgency": s4, "penalty": pen}` |
| `weights` | `Dict[str, float]` | `{"w1_gain": w1, "w2_interest": w2, "w3_fit": w3, "w4_urgency": w4}` |
| `contrib` | `Dict[str, float]` | `c_i = w_i * s_i` cho 4 khóa `gain, interest, fit, urgency` |
| `share` | `Dict[str, float]` | `c_i / (c_1 + c_2 + c_3 + c_4)` (**loại trừ `penalty`**). Nếu mẫu số `<= 1e-12` → cả 4 `share_i = 0.0`. |
| `prio_rank` | `Dict[str, int]` | Thứ hạng `1..4` sắp theo `w_i` giảm dần; phá hòa cố định: `gain > interest > fit > urgency`. |
| `is_high_priority` | `Dict[str, bool]` | `w_i >= explain.high_priority_min_weight` (mặc định `0.25`). |
| `level` | `Dict[str, str]` | `"high" | "mid" | "low" | "na"` cho 4 khóa `gain, interest, fit, urgency`. |
| `pct` | `Dict[str, Optional[float]]` | Percentile trong pool (chỉ tính trên các phần tử không `na`). |
| `is_missing_default` | `Dict[str, bool]` | `interest`: `True` khi `user_vec is None` hoặc `interest_cos_raw is None`; `urgency`: `True` khi `days_to_deadline is None`; `gain`/`fit`: `False`. |
| `evidence` | `Dict[str, Dict[str, Any]]` | Facts chuẩn hóa để P8 điền vào template. |

### 3.2 Quy tắc tính `pct` và `level(s_i)`

Với từng thành phần `k` trong `("gain", "interest", "fit", "urgency")`:
1. Nếu `is_missing_default[k] == True`: `level[k] = "na"`, `pct[k] = None`.
2. Trên tập ứng viên có `is_missing_default[k] == False` (số lượng `N_valid`, giá trị `{v_1..v_{N_valid}}`):
   - $\text{pct} = \dfrac{n_{\text{less}} + 0.5 \cdot n_{\text{equal}}}{N_{\text{valid}}}$ (tính bằng `float`).
   - $\text{span} = \max(v) - \min(v)$.
   - **Chặn sàn cứng**: nếu `s_i <= 0.05` (`level.floor_low`) → **`"low"`** ngay lập tức (tránh tình huống toàn pool `urgency == 0.0` khiến `pct = 0.50` bị gọi nhầm là `"mid"`).
   - Ngược lại, nếu `N_valid < 5` (`min_pool_size`) hoặc `span < 0.05` (`min_span`): dùng **ngưỡng tuyệt đối**:
     - `s_i >= 0.70` (`abs_high`) → `"high"`
     - `s_i <= 0.30` (`abs_low`) → `"low"`
     - còn lại → `"mid"`
   - Ngược lại (pool đủ lớn và có phân tách): dùng **percentile**:
     - `pct >= 0.67` (`high_pct`) → `"high"`
     - `pct <= 0.33` (`low_pct`) → `"low"`
     - còn lại → `"mid"`

### 3.3 Cấu trúc `evidence`

```python
evidence = {
    "gain": {
        "effective_points": ce.effective_points,       # float
        "expected_points": ce.expected_points,         # float
        "rubric_item_id": ce.rubric_item_id,           # str | None (vd "3.1")
        "group_id": ce.group_id,                       # str | None (vd "C3")
        "criterion_name": criterion_name,              # str
        "credit_source": ce.source,                    # "explicit" | "rule" | "rule_fallback"
        "capped_by": ce.capped_by,                     # None | "group" | "total" | ...
        "group_gap_points": gain_details.get("group_gap_points", 0.0),
        "remaining_cap_group": remaining_cap_by_group.get(ce.group_id or ""),
    },
    "interest": {
        "cos_raw": cos_raw,                            # float | None (cosine với user_vec tổng)
        "interest_source": interest_source,            # "chip" | "learned" | "free_text" | "profile"
        "source_cosines": {                            # cosine thô theo từng nguồn E5 L2-norm
            "chip": best_chip_cos,                     # float | None
            "learned": learned_cos,                    # float | None
            "free_text": free_text_cos,                # float | None
        },
        "best_chip_id": best_chip_id,                  # str | None (None nếu scaled(best_chip_cos) < min_source_scaled)
        "best_chip_label": best_chip_label,            # str | None (None nếu scaled(best_chip_cos) < min_source_scaled)
        "similar_event_id": similar_event_id,          # str | None (sự kiện gần nhất trong saved ∪ joined)
        "similar_title": similar_title,                # str | None (cắt tối đa 60 ký tự, thêm "…" nếu vượt)
        "similar_action": similar_action,              # "save" | "joined" | None
        "similar_event_cos": similar_event_cos,        # float | None
    },
    "fit": {
        "online_mode": ev.online_mode,                 # "online" | "hybrid" | "offline" | None
        "estimated_travel_min": fit_res.estimated_travel_min,
        "nearest_slack_min": fit_res.nearest_slack_min,  # DemoFitAssessment | None
        "in_exam_week": fit_res.in_exam_week,
        "f_pref": sub_scores.get("f_pref"),            # float | None
        "location": ev.location or "",
    },
    "urgency": {
        "days_to_deadline": days_left,                 # float | None
        "deadline_date": eff_dl.strftime("%d/%m/%Y") if eff_dl else None,
    },
    "mandatory": {
        "is_mandatory": mi.is_mandatory,
        "penalty_if_missed": mi.penalty_if_missed,
        "reason": mi.reason,
    },
}
```

> **Quy tắc tách nguồn `Interest` (`D-P8-13` / `C4`)** — làm rõ *user đang thiên hướng thích hoạt động gì và event này khớp với hướng đó như thế nào*:
> 1. Tính cosine trực tiếp trên không gian E5 L2-chuẩn hóa với tối đa 3 nguồn có mặt (cùng `event_vec`), rồi quy từng cosine về thang `[0, 1]` theo `cal_range` (`[c_min, c_max]`) của chính user đó bằng `scale_interest_clipped_minmax(cos_s, cal_range)`:
>    - `chip`: `best_chip_cos = max_{cid in user_chips} dot(event_vec, chip_vec[cid])` (từ `chip_vec_cache`). **Ngưỡng tối thiểu**: nếu `scaled(best_chip_cos) < explain.interest_detail.min_source_scaled` (mặc định `0.35`) thì xóa `best_chip_id = None`, `best_chip_label = None` (không gán nhầm chip khi khớp yếu).
>    - `learned`: `learned_cos = dot(event_vec, u_learned)` nếu `u_learned` khác `None`.
>    - `free_text`: `free_text_cos = dot(event_vec, u_free_text)` nếu `u_free_text` khác `None`.
> 2. **Chọn `interest_source`**: trong các nguồn đạt `scaled(cos_s) >= min_source_scaled` (`0.35`), chọn nguồn có **cosine (tương đương `scaled`) lớn nhất** (so sánh trực tiếp trên mặt cầu đơn vị E5 để `u_learned` không bị trọng số trộn `beta = 0.70` lấn át; phá hòa: `chip > learned > free_text`). Nếu không có nguồn nào đạt ngưỡng → `interest_source = "profile"`.
> 3. **Truy vết `similar_event`** (khi `interest_source == "learned"` hoặc khi `saved_event_ids ∪ participated_event_ids` không rỗng): quét tập sự kiện đã lưu/đã tham gia còn có `event_vec` trong pool (ưu tiên nhãn `"joined"` nếu trùng ID), tìm sự kiện có `similar_event_cos = dot(event_vec, past_vec)` lớn nhất. Nếu `similar_event_cos >= explain.interest_detail.min_similar_event_cos` (mặc định `0.80`), lưu `similar_event_id`, `similar_action` (`"joined"` hoặc `"save"`) và `similar_title` (cắt tối đa `60` ký tự theo `similar_title_max_chars`, thêm `"…"` ở cuối nếu bị cắt).

---

## §4. P8 Core Engine — `src/recommendation/explainer.py`

### 4.1 Dataclass đầu ra & Public API

```python
@dataclass(frozen=True)
class ReasonItem:
    code: str                   # vd "MATCH_PRIORITY.GAIN.FILL_SHORTFALL"
    role: str                   # "primary" | "secondary" | "tradeoff"
    component: str              # "selection" | "gain" | "interest" | "fit" | "urgency"
    facts: Dict[str, Any]
    text: str

@dataclass(frozen=True)
class WarningItem:
    code: str                   # vd "WARN_GROUP_CAP_NEAR"
    severity: str               # "high" | "medium" | "low"
    facts: Dict[str, Any]
    text: str

@dataclass(frozen=True)
class EventExplanation:
    event_id: str
    primary: ReasonItem
    secondary: List[ReasonItem]
    tradeoff: Optional[ReasonItem]
    warnings: List[WarningItem]
    summary_text: str
    reason_codes: List[str]

@dataclass(frozen=True)
class ProfileBanner:
    code: str                   # "BANNER.PRIORITY_2+SHIFT_UP.DISMISS" | "BANNER.PRIORITY_1+DECLARED" | ...
    facts: Dict[str, Any]
    text: str
    show_reset_button: bool

@dataclass(frozen=True)
class ListExplanation:
    banner: ProfileBanner
    events: Dict[str, EventExplanation]  # event_id -> EventExplanation
    template_version: str

@dataclass(frozen=True)
class WhyNotItem:
    code: str
    label: str
    detail: str                 # giữ DropReason.message từ P5
    suggestion: str

@dataclass(frozen=True)
class WhyNotExplanation:
    event_id: str
    items: List[WhyNotItem]
```

**API chính của `Explainer`**:
- `Explainer(templates_config=None, explain_config=None, smoother=None)`
- `explain_list(selected_or_ranked_items, *, current_weights, declared_weights, weight_preset, preset_label, weight_attribution) -> ListExplanation`
  *(Nếu MMR bật: nhận `selected_events`; nếu MMR tắt: [selector.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/selector.py#L593-L622) vẫn trả `top_n` item với `slot_type` là `"mandatory"` hoặc `"relevance"` nên `explain_list` xử lý đồng nhất trên `selected`.)*
- `explain_why_not(dropped_candidates, *, eligible_count: int) -> Tuple[Dict[str, WhyNotExplanation], Optional[Dict[str, Any]]]` *(trả map theo `event_id` + `why_not_summary` khi `eligible_count == 0`)*.

### 4.2 Tầng 1 · Banner Hồ sơ ưu tiên (`ProfileBanner`)

1. **Phần đầu — Nêu trọng số đang ưu tiên**:
   - Tập ưu tiên cao: `H = [k for k in ("gain", "interest", "fit", "urgency") if w[k] >= 0.25]`, sắp giảm dần theo `w[k]` (tie-break: `gain > interest > fit > urgency`).
   - Nếu `len(H) == 0`: lấy 1 thành phần có `w[k]` lớn nhất → mã prefix `BANNER.PRIORITY_1`.
   - Nếu `len(H) == 1`: nêu đúng thành phần đó → mã prefix `BANNER.PRIORITY_1`.
   - Nếu `len(H) >= 2`: nêu **2** thành phần đứng đầu `H[:2]` → mã prefix `BANNER.PRIORITY_2`.
   - Phần trăm hiển thị: làm tròn số nguyên (`round(w * 100)`), đảm bảo đọc khớp cấu hình.
2. **Phần sau — Nguồn gốc thay đổi trọng số**:
   - Xét độ lệch `delta[i] = w_now[i] - w_decl[i]`:
     - **Ưu tiên chiều TĂNG**: nếu tồn tại tiêu chí có `delta[i] >= 0.05` (`explain.weight_shift_min`), chọn `i* = argmax_i delta[i]` (hướng `UP`) — giúp câu giải thích đi thẳng vào ưu tiên vừa được đẩy lên (vd *"Mức sự thuận tiện tăng từ 20% lên 27%..."*).
     - Ngược lại, nếu không có tiêu chí nào tăng `>= 0.05` nhưng tồn tại tiêu chí giảm `delta[i] <= -0.05`, chọn `i* = argmin_i delta[i]` (hướng `DOWN`).
     - Ngược lại (`max_i |delta[i]| < 0.05`): dùng `BANNER.DECLARED` (*"Theo lựa chọn ban đầu của bạn: {preset_label}."*).
   - Khi có `i*`:
     - Lọc các bucket trong `weight_attribution` loại trừ `"adjust"` và `"manual_override"`, chỉ xét bucket có `acc[i*]` **cùng dấu** với `delta[i*]` và `abs(acc[i*]) > 1e-6`.
     - Chọn bucket có `abs(acc[i*])` lớn nhất:
       - Nếu bucket bắt đầu bằng `dismiss:` → `BANNER.SHIFT_{UP|DOWN}.DISMISS` (điền `{n}`, `{dismiss_reason_label}`).
       - Nếu bucket bắt đầu bằng `learn:` → `BANNER.SHIFT_{UP|DOWN}.LEARN` (điền `{action_label}`, `{example_title}` — nếu `last_example_title` rỗng thì dùng nhánh phụ không nêu ví dụ).
       - Nếu không có bucket hợp lệ → `BANNER.SHIFT_{UP|DOWN}.GENERIC`.
   - Hai vế được ghép thành `text = f"{part1_text} {part2_text}"` và `code = f"{part1_code}+{part2_suffix}"` (vd `"BANNER.PRIORITY_2+SHIFT_UP.DISMISS"` hoặc `"BANNER.PRIORITY_1+DECLARED"`).
3. **Nút Reset (`show_reset_button`)**: `True` khi `max_i |w_now[i] - w_decl[i]| >= 0.01` **hoặc** `len(weight_attribution) > 0`.

### 4.3 Tầng 2 · Luật chọn lý do cho từng event (`EventExplanation`)

#### (a) Lý do chính (`primary` — luôn có 1)
1. Nếu `is_mandatory == True` hoặc `slot_type == "mandatory"` → **`SEL_MANDATORY`**.
2. Ngược lại, nếu `slot_type == "exploration"` → **`SEL_EXPLORATION.UNSEEN_GROUP`** (khi `exploration_is_unseen_group == True`) hoặc **`SEL_EXPLORATION.NOVEL_TOPIC`**.
3. Ngược lại, lấy thành phần `comp = argmax_{k in 4 tiêu chí, level != "na"} share[k]` (phá hòa theo `w[k]` giảm dần, rồi `gain > interest > fit > urgency`):
   - Nếu `w[comp] >= 0.25`: mã **`MATCH_PRIORITY.<COMP>.<DETAIL>`**. Nếu `(w_now[comp] - w_decl[comp]) >= 0.05` (`explain.behavior_link_min`), điền `{behavior_suffix} = " (theo thói quen gần đây của bạn)"`; ngược lại `{behavior_suffix} = ""`.
   - Nếu `w[comp] < 0.25`: mã **`STRENGTH.<COMP>.<DETAIL>`** (không ghép cụm *"khớp với ưu tiên của bạn"*).

#### (b) Lý do phụ (`secondary` — 0 đến 2; tối đa **1** nếu `primary` là `SEL_MANDATORY` hoặc `SEL_EXPLORATION`)
- Duyệt các thành phần `k` khác `primary.component`:
  - Loại bỏ `level[k] == "na"`.
  - Yêu cầu `level[k] == "high"` **VÀ** `share[k] >= 0.15` (`explain.secondary_min_share`).
- Sắp theo `share[k]` giảm dần, cắt lấy `max_items` (`1` hoặc `2`).
- Nhãn `ReasonItem.code`: `MATCH_PRIORITY.<K>.<DETAIL>` nếu `w[k] >= 0.25`, ngược lại `BONUS.<K>.<DETAIL>` (render phần văn bản từ bảng `secondary["<K>.<DETAIL>"]`).

#### (c) Đánh đổi (`tradeoff` — 0 đến 1)
- Chọn từ các thành phần `k` khác `primary.component` thỏa mãn đồng thời:
  - `w[k] >= 0.25` (là ưu tiên cao của sinh viên)
  - `level[k] == "low"`
  - `is_missing_default[k] == False` (`level[k] != "na"`)
- **Ngoại lệ chống câu vô lý / tự mâu thuẫn**:
  - Khi `primary.code == "SEL_MANDATORY"`: **bỏ qua `k == "gain"`** (không sinh `TRADEOFF.GAIN.*`, vì hoạt động bắt buộc dùng để tránh trừ điểm chứ không nhằm cộng điểm).
  - Khi `primary.code` bắt đầu bằng `"SEL_EXPLORATION"`: **bỏ qua `k == "interest"`** (không sinh `TRADEOFF.INTEREST.*`, vì slot khám phá chủ đích mở rộng khỏi sở thích cũ).
- Nếu có nhiều ứng viên: chọn thành phần có `w[k]` lớn nhất (phá hòa: `raw[k]` nhỏ nhất, rồi `gain > interest > fit > urgency`).
- Sinh mã **`TRADEOFF.<K>.<DETAIL>`**.

#### (d) Bảng chọn `<DETAIL>` từ `evidence`

| Thành phần | Chiều thuận (`MATCH_PRIORITY` / `STRENGTH` / `secondary`) | Chiều đánh đổi (`TRADEOFF`) |
|---|---|---|
| `GAIN` | `FILL_SHORTFALL` nếu `group_gap_points > 0`; ngược lại `POINTS` | `LOW_POINTS` |
| `INTEREST` | Theo `interest_source` (`C4`): nếu `"chip"` và có `best_chip_label` → `MATCH_CHIP`; nếu `"learned"` và có `similar_title` → `MATCH_SIMILAR_EVENT`, ngược lại → `MATCH_LEARNED`; nếu `"free_text"` → `MATCH_TEXT`; ngược lại → `MATCH_PROFILE` | `OFF_TOPIC` |
| `FIT` | Theo thứ tự: `ONLINE` (`online_mode == "online"`) > `NEARBY` (`estimated_travel_min <= 15`) > `FREE_TIME` (`f_pref is not None and f_pref >= 0.99`) > `CONVENIENT` | Theo thứ tự: `EXAM_WEEK` (`in_exam_week`) > `LONG_TRAVEL` (`estimated_travel_min > 30`) > `TIGHT_SLACK` (`nearest_slack_min is not None and nearest_slack_min < 30`) > `OUTSIDE_PREF` (`f_pref is not None and f_pref < 0.65`) > `GENERAL` |
| `URGENCY` | `VERY_SOON` (`days_to_deadline <= 2.0`) > `UPCOMING` | `FAR_DEADLINE` |

#### (e) Ghép `summary_text` (Lớp 1 mặc định → Lớp 3 tùy chọn)
1. **Lớp 1 (mặc định — 0 LLM)**: ghép deterministic từ template đơn:
   ```text
   {primary.text}[ Cộng thêm: {sec_1}; {sec_2}.][ {tradeoff.text}]
   ```
   *(Nếu tùy chọn Lớp 2 `combos` trong YAML có khai báo khóa `(primary, secondary, tradeoff)` khớp thì dùng câu trong `combos` làm câu nền thay cho ghép mệnh đề.)*
2. **Lớp 3 (`explain.smooth`, mặc định `enabled: false`)**: chỉ khi được bật, đưa `summary_text` đã render qua pipeline mask token → model nhẹ → guardrail hậu kiểm → phục hồi token (**§5.4**). Mọi vi phạm guardrail, timeout hoặc lỗi → giữ nguyên `summary_text` Lớp 1.
3. Không xuất hiện câu hay chữ số về `rank_declared` hoặc `rank_delta`.

### 4.4 Tầng 3 · Cảnh báo (`warnings`)

Thu thập các cảnh báo thỏa điều kiện, **loại bỏ cảnh báo trùng nội dung** với `primary` (`primary.code == "SEL_MANDATORY"` → bỏ `WARN_MANDATORY_PENALTY`) và với `tradeoff` (`TRADEOFF.FIT.EXAM_WEEK ↔ WARN_EXAM_WEEK`, `TRADEOFF.FIT.TIGHT_SLACK ↔ WARN_TIGHT_SLACK`, `TRADEOFF.FIT.LONG_TRAVEL ↔ WARN_LONG_TRAVEL`), sắp theo mức độ `high → medium → low`, UI hiển thị tối đa `3` (`warnings.max_shown`):

| Mã cảnh báo | Severity | Điều kiện kích hoạt | Ý nghĩa cho sinh viên |
|---|---|---|---|
| `WARN_MANDATORY_PENALTY` | `high` | `is_mandatory == True` | Bắt buộc tham gia, bỏ lỡ bị trừ `{penalty_pts}` điểm ĐRL. |
| `WARN_DEADLINE_SOON` | `high` | `days_to_deadline is not None and days_to_deadline <= 3.0` | Còn `{days}` ngày đến hạn đăng ký/diễn ra (`{deadline_date}`). |
| `WARN_GROUP_CAP_REACHED` | `medium` | `capped_by == "group"` hoặc (`remaining_cap_group is not None and remaining_cap_group <= 0`) | Nhóm `{group_id}` đã chạm trần điểm (chỉ xuất hiện ở sự kiện ngoại lệ). |
| `WARN_GROUP_CAP_NEAR` | `medium` | `remaining_cap_group is not None and 0 < (remaining_cap_group - effective_points) <= 2.0` | Tham gia hoạt động này xong nhóm `{group_id}` chỉ còn `{cap_left}` điểm là chạm trần. |
| `WARN_EXAM_WEEK` | `medium` | `in_exam_week == True` | Diễn ra trong tuần thi. |
| `WARN_POINTS_ESTIMATED` | `medium` | `credit_source == "rule_fallback"` | Điểm ĐRL ước tính bảo thủ theo quy chế (bài đăng không ghi rõ). |
| `WARN_TIGHT_SLACK` | `low` | `nearest_slack_min is not None and nearest_slack_min < 30` | Sát giờ học trong ngày (chỉ trống `{slack}` phút). |
| `WARN_LONG_TRAVEL` | `low` | `online_mode != "online" and estimated_travel_min > 30` | Cần di chuyển xa (`~{travel}` phút). |
| `WARN_MISSING_DEADLINE` | `low` | `days_to_deadline is None` | Bài đăng thiếu hạn đăng ký/thời gian diễn ra cụ thể. |

> [!NOTE]
> Không tạo cảnh báo `NEEDS_REVIEW` trong P8 vì cổng kiểm soát P5 ([filter.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/filter.py#L4-L5)) chỉ cho phép các sự kiện đạt trạng thái `PREDICTED` đi vào P6–P7.

### 4.5 P5 · Định dạng *"Why not?"* (`WhyNotExplanation`)

Mỗi `DropReason` trên `DroppedCandidate` được chuyển thành `WhyNotItem(code, label, detail=reason.message, suggestion)`:
- Map đầy đủ **tất cả 8 mã P5**: `already_participated`, `hidden_by_user`, `expired`, `audience_mismatch`, `schedule_conflict`, `over_budget`, `too_far`, `no_credit_gain`.
- Khi `eligible_count == 0` (toàn bộ ứng viên bị lọc sạch ở P5), `explain_why_not` tạo thêm `why_not_summary`: tổng hợp top-3 `DropReason.code` xuất hiện nhiều nhất kèm gợi ý nới ràng buộc tương ứng (mốc ngày, ngân sách, khoảng cách di chuyển, hoặc trần điểm).

---

## §5. Kho template `configs/explain_templates.vi.yaml` & Validator

File mới: `configs/explain_templates.vi.yaml` và `src/recommendation/explain_templates.py`.

### 5.1 Cấu trúc YAML & Quy tắc biến thể / format số
```yaml
version: "3.1.0"
labels:
  components:
    gain: "điểm ĐRL"
    interest: "sở thích"
    fit: "sự thuận tiện"
    urgency: "độ gấp"
  dismiss_reasons:
    too_far: "đường đi xa"
    inconvenient_time: "khung giờ bất tiện"
    too_busy: "đang bận"
    low_points: "ít điểm"
    not_interested: "không hợp sở thích"
    deadline_too_close: "sát hạn"
  actions:
    click: "xem"
    save: "lưu"
    joined: "tham gia"
    dismiss: "ẩn"
connectors:
  behavior_suffix: " (theo thói quen gần đây của bạn)"
  secondary_prefix: "Cộng thêm: "
  secondary_sep: "; "
clauses: { ... }
secondary: { ... }
whynot: { ... }
combos: {}   # Tùy chọn (bỏ khỏi phạm vi bắt buộc theo D-P8-4a; chỉ tối ưu các tổ hợp rất phổ biến nếu cần)
```

- **Chọn biến thể deterministic**: `idx = int(hashlib.sha1(f"{event_id}|{code}".encode("utf-8")).hexdigest(), 16) % len(variants)` (với Banner dùng `sha1(code)`). Không bị đổi câu ngẫu nhiên khi tải lại trang.
- **Format số trước khi điền**: Python format mọi số trước khi gọi `.format(**facts)` (ví dụ điểm nguyên `3.0` → `"3"`, điểm lẻ `2.5` → `"2.5"`, phần trăm/phút là số nguyên, ngày `days_to_deadline < 1` → `"dưới một ngày"` hoặc `f"{d:.1f}"`).

### 5.2 Bảng câu mẫu chuẩn cho Lớp 1 (tuyệt đối không chứa chữ số cứng `0-9` trong chuỗi template)

| Mã | Chuỗi template mẫu (Lớp 1) | Placeholders |
|---|---|---|
| `BANNER.PRIORITY_2` | `"Đang ưu tiên {comp_a} ({pct_a}%) và {comp_b} ({pct_b}%)."` | `comp_a, pct_a, comp_b, pct_b` |
| `BANNER.PRIORITY_1` | `"Đang ưu tiên mạnh {comp_a} ({pct_a}%)."` | `comp_a, pct_a` |
| `BANNER.DECLARED` | `"Theo lựa chọn ban đầu của bạn: {preset_label}."` | `preset_label` |
| `BANNER.SHIFT_UP.DISMISS` | `"Mức {component} tăng từ {from_pct}% lên {to_pct}% vì bạn đã ẩn {n} hoạt động do {dismiss_reason_label}."` | `component, from_pct, to_pct, n, dismiss_reason_label` |
| `BANNER.SHIFT_DOWN.DISMISS` | `"Mức {component} giảm từ {from_pct}% xuống {to_pct}% sau khi bạn ẩn {n} hoạt động do {dismiss_reason_label}."` | `component, from_pct, to_pct, n, dismiss_reason_label` |
| `BANNER.SHIFT_UP.LEARN` | `"Mức {component} tăng từ {from_pct}% lên {to_pct}% vì các hoạt động bạn đã {action_label} (vd: “{example_title}”) thường mạnh về tiêu chí này."` | `component, from_pct, to_pct, action_label, example_title` |
| `BANNER.SHIFT_UP.LEARN_NO_TITLE` | `"Mức {component} tăng từ {from_pct}% lên {to_pct}% vì các hoạt động bạn đã {action_label} thường mạnh về tiêu chí này."` | `component, from_pct, to_pct, action_label` |
| `BANNER.SHIFT_DOWN.LEARN` | `"Mức {component} giảm từ {from_pct}% xuống {to_pct}% do các hoạt động bạn đã {action_label} gần đây thiên về tiêu chí khác."` | `component, from_pct, to_pct, action_label` |
| `BANNER.SHIFT_UP.GENERIC` | `"Mức {component} tăng từ {from_pct}% lên {to_pct}% dựa trên lịch sử tương tác của bạn."` | `component, from_pct, to_pct` |
| `BANNER.SHIFT_DOWN.GENERIC` | `"Mức {component} giảm từ {from_pct}% xuống {to_pct}% dựa trên lịch sử tương tác của bạn."` | `component, from_pct, to_pct` |
| `SEL_MANDATORY` | `"Hoạt động bắt buộc ({criterion_name}) — nếu không tham gia sẽ bị trừ {penalty_pts} điểm ĐRL."` | `criterion_name, penalty_pts` |
| `SEL_EXPLORATION.UNSEEN_GROUP` | `"Gợi ý khám phá: thuộc nhóm {group_id} chưa có trong danh sách."` | `group_id` |
| `SEL_EXPLORATION.NOVEL_TOPIC` | `"Gợi ý khám phá: mở rộng sang chủ đề mới để danh sách đỡ trùng lặp."` | *(không)* |
| `MATCH_PRIORITY.GAIN.FILL_SHORTFALL` | `"Cộng {points} điểm vào nhóm {group_id} bạn còn thiếu {gap} điểm, khớp với ưu tiên điểm ĐRL của bạn{behavior_suffix}."` | `points, group_id, gap, behavior_suffix` |
| `MATCH_PRIORITY.GAIN.POINTS` | `"Cộng {points} điểm ĐRL ({group_id}), khớp với ưu tiên điểm ĐRL của bạn{behavior_suffix}."` | `points, group_id, behavior_suffix` |
| `STRENGTH.GAIN.FILL_SHORTFALL` | `"Cộng {points} điểm vào nhóm {group_id} bạn đang còn thiếu {gap} điểm."` | `points, group_id, gap` |
| `STRENGTH.GAIN.POINTS` | `"Cộng {points} điểm ĐRL thuộc nhóm {group_id}."` | `points, group_id` |
| `MATCH_PRIORITY.INTEREST.MATCH_CHIP` | `"Khớp chủ đề bạn quan tâm ({chip_label}), đúng với ưu tiên sở thích của bạn{behavior_suffix}."` | `chip_label, behavior_suffix` |
| `MATCH_PRIORITY.INTEREST.MATCH_LEARNED` | `"Phù hợp với những hoạt động bạn hay tương tác gần đây, khớp với ưu tiên sở thích của bạn{behavior_suffix}."` | `behavior_suffix` |
| `MATCH_PRIORITY.INTEREST.MATCH_TEXT` | `"Khớp với mô tả sở thích bạn đã nhập, đúng với ưu tiên sở thích của bạn{behavior_suffix}."` | `behavior_suffix` |
| `MATCH_PRIORITY.INTEREST.MATCH_SIMILAR_EVENT` | `"Gần với hoạt động bạn đã {similar_action} (“{similar_title}”), khớp với ưu tiên sở thích của bạn{behavior_suffix}."` | `similar_action, similar_title, behavior_suffix` |
| `MATCH_PRIORITY.INTEREST.MATCH_PROFILE` | `"Nội dung gần với hồ sơ sở thích của bạn, khớp với ưu tiên sở thích{behavior_suffix}."` | `behavior_suffix` |
| `STRENGTH.INTEREST.MATCH_CHIP` | `"Khớp với chủ đề bạn quan tâm ({chip_label})."` | `chip_label` |
| `STRENGTH.INTEREST.MATCH_LEARNED` | `"Phù hợp với những hoạt động bạn hay tương tác gần đây."` | *(không)* |
| `STRENGTH.INTEREST.MATCH_TEXT` | `"Khớp với mô tả sở thích bạn đã nhập."` | *(không)* |
| `STRENGTH.INTEREST.MATCH_SIMILAR_EVENT` | `"Gần với hoạt động bạn đã {similar_action} (“{similar_title}”)."` | `similar_action, similar_title` |
| `STRENGTH.INTEREST.MATCH_PROFILE` | `"Nội dung gần với hồ sơ sở thích của bạn."` | *(không)* |
| `MATCH_PRIORITY.FIT.ONLINE` | `"Tổ chức trực tuyến, không cần di chuyển, khớp với ưu tiên thuận tiện của bạn{behavior_suffix}."` | `behavior_suffix` |
| `MATCH_PRIORITY.FIT.NEARBY` | `"Di chuyển ngắn (khoảng {travel} phút) và không trùng lịch, khớp với ưu tiên thuận tiện của bạn{behavior_suffix}."` | `travel, behavior_suffix` |
| `MATCH_PRIORITY.FIT.FREE_TIME` | `"Nằm đúng khung giờ rảnh và không trùng lịch, khớp với ưu tiên thuận tiện của bạn{behavior_suffix}."` | `behavior_suffix` |
| `MATCH_PRIORITY.FIT.CONVENIENT` | `"Không trùng lịch học và phù hợp thời gian biểu, khớp với ưu tiên thuận tiện của bạn{behavior_suffix}."` | `behavior_suffix` |
| `STRENGTH.FIT.ONLINE` | `"Tổ chức trực tuyến, không mất thời gian di chuyển."` | *(không)* |
| `STRENGTH.FIT.NEARBY` | `"Không trùng lịch học và chỉ mất khoảng {travel} phút di chuyển."` | `travel` |
| `STRENGTH.FIT.FREE_TIME` | `"Nằm trọn trong khung giờ rảnh bạn đã chọn."` | *(không)* |
| `STRENGTH.FIT.CONVENIENT` | `"Không trùng lịch học của bạn."` | *(không)* |
| `MATCH_PRIORITY.URGENCY.VERY_SOON` | `"Sắp hết hạn (còn {days} ngày, tới {deadline_date}), khớp với ưu tiên độ gấp của bạn{behavior_suffix}."` | `days, deadline_date, behavior_suffix` |
| `MATCH_PRIORITY.URGENCY.UPCOMING` | `"Đang mở đăng ký (còn {days} ngày), khớp với ưu tiên độ gấp của bạn{behavior_suffix}."` | `days, behavior_suffix` |
| `STRENGTH.URGENCY.VERY_SOON` | `"Sắp đóng đăng ký trong {days} ngày tới ({deadline_date})."` | `days, deadline_date` |
| `STRENGTH.URGENCY.UPCOMING` | `"Hạn đăng ký còn {days} ngày."` | `days` |
| **Mảnh `secondary.*`** | `GAIN.FILL_SHORTFALL`: `"{points} điểm cho nhóm {group_id} đang thiếu"`, `GAIN.POINTS`: `"cộng thêm {points} điểm ĐRL"`, `INTEREST.MATCH_CHIP`: `"hợp sở thích {chip_label}"`, `INTEREST.MATCH_LEARNED`: `"gần với các hoạt động bạn hay tương tác"`, `INTEREST.MATCH_TEXT`: `"khớp mô tả sở thích bạn nhập"`, `INTEREST.MATCH_SIMILAR_EVENT`: `"gần với hoạt động “{similar_title}” bạn đã {similar_action}"`, `INTEREST.MATCH_PROFILE`: `"hợp hồ sơ sở thích"`, `FIT.ONLINE`: `"tổ chức trực tuyến"`, `FIT.NEARBY`: `"di chuyển ngắn ({travel} phút)"`, `FIT.FREE_TIME`: `"đúng khung giờ rảnh"`, `FIT.CONVENIENT`: `"không trùng lịch"`, `URGENCY.VERY_SOON`: `"chỉ còn {days} ngày đến hạn"`, `URGENCY.UPCOMING`: `"hạn còn {days} ngày"`. | *(khớp tương ứng)* |
| `TRADEOFF.GAIN.LOW_POINTS` | `"Đổi lại, mức cộng {points} điểm hơi thấp so với ưu tiên điểm ĐRL của bạn."` | `points` |
| `TRADEOFF.INTEREST.OFF_TOPIC` | `"Đổi lại, chủ đề này không thật sát nhóm sở thích bạn ưu tiên."` | *(không)* |
| `TRADEOFF.FIT.EXAM_WEEK` | `"Đổi lại, hoạt động diễn ra đúng tuần thi dù bạn đang ưu tiên sự thuận tiện."` | *(không)* |
| `TRADEOFF.FIT.LONG_TRAVEL` | `"Đổi lại, cần khoảng {travel} phút di chuyển."` | `travel` |
| `TRADEOFF.FIT.TIGHT_SLACK` | `"Đổi lại, giờ diễn ra khá sát tiết học (chỉ trống {slack} phút)."` | `slack` |
| `TRADEOFF.FIT.OUTSIDE_PREF` | `"Đổi lại, khung giờ nằm ngoài khoảng giờ rảnh bạn ưu tiên."` | *(không)* |
| `TRADEOFF.FIT.GENERAL` | `"Đổi lại, mức độ thuận tiện lịch trình chưa thật lý tưởng."` | *(không)* |
| `TRADEOFF.URGENCY.FAR_DEADLINE` | `"Đổi lại, thời hạn còn xa ({days} ngày) trong khi bạn đang ưu tiên việc gấp."` | `days` |
| `WARN_*` | `WARN_MANDATORY_PENALTY`: `"Bắt buộc: vắng mặt bị trừ {penalty_pts} điểm ĐRL."`<br/>`WARN_DEADLINE_SOON`: `"Hạn gần: còn {days} ngày ({deadline_date})."`<br/>`WARN_GROUP_CAP_REACHED`: `"Nhóm {group_id} đã chạm trần điểm."`<br/>`WARN_GROUP_CAP_NEAR`: `"Nhóm {group_id} chỉ còn {cap_left} điểm là chạm trần."`<br/>`WARN_EXAM_WEEK`: `"Diễn ra trong tuần thi."`<br/>`WARN_POINTS_ESTIMATED`: `"Điểm ĐRL ước tính bảo thủ theo quy chế."`<br/>`WARN_TIGHT_SLACK`: `"Sát giờ học (trống {slack} phút)."`<br/>`WARN_LONG_TRAVEL`: `"Di chuyển xa (~{travel} phút)."`<br/>`WARN_MISSING_DEADLINE`: `"Chưa có hạn đăng ký cụ thể."` | *(khớp từng warning)* |
| `whynot` (8 mã P5) | Mỗi mã gồm `label` + `suggestion` (vd `too_far`: `"Quá giới hạn di chuyển"` / `"Chọn hoạt động online, cùng cơ sở hoặc tăng mức di chuyển tối đa."`, `schedule_conflict`: `"Trùng lịch học / lịch thi"` / `"Kiểm tra lại thời khóa biểu demo hoặc chọn khung giờ khác."`, `no_credit_gain`: `"Không còn điểm ĐRL cộng thêm"` / `"Nhóm đã đạt trần hoặc hoạt động không thuộc diện cộng điểm."`, ...). | *(không)* |

### 5.3 Validator tự động cho Template Lớp 1 (`src/recommendation/explain_templates.py`)
`validate_templates_config(cfg)` kiểm tra:
1. Có mặt đủ 100% tập `REQUIRED_CODES` (`BANNER.*`, `SEL_*`, `MATCH_PRIORITY.*`, `STRENGTH.*` gồm cả `MATCH_CHIP` / `MATCH_LEARNED` / `MATCH_TEXT` / `MATCH_SIMILAR_EVENT` / `MATCH_PROFILE`, `secondary.*`, `TRADEOFF.*`, `WARN_*`, 8 mã `whynot`).
2. Mọi biến thể trong cùng một mã có **tập `{placeholder}` giống hệt nhau**.
3. Không có bất kỳ chữ số `0-9` nào xuất hiện trực tiếp trong chuỗi template (`re.search(r"\d", stripped)` phải rỗng sau khi bỏ `{...}`).
4. Render thử với `SAMPLE_FACTS` cho độ dài chuỗi mỗi câu/card `<= 240` ký tự.
5. **Tùy chọn `combos` (không bắt buộc)**: nếu khóa `combos` có mặt và khác rỗng, chỉ kiểm tra tập placeholder của từng tổ hợp phải là tập con của hợp placeholder các `clauses`/`secondary` cấu thành và không chứa chữ số cứng.
- CLI kiểm tra nhanh: `.venv/bin/python -m src.recommendation.explain_templates --check`.

### 5.4 Lớp 3 tùy chọn: Làm mượt câu chữ bằng model nhẹ (`explain.smooth` — `src/recommendation/explain_smoother.py`)

> [!IMPORTANT]
> Mặc định `explain.smooth.enabled = false` → hệ thống chạy thuần **Lớp 1 deterministic (0 LLM)**. Chỉ khi chủ động bật `enabled: true` và cấu hình provider thì Lớp 3 mới được gọi. Lý do thay thế `combos` offline (`C7`): tổng số tổ hợp hợp lệ (`~23 primary × ~56 secondary × 9 tradeoff ≈ 10.000`) quá lớn để phủ bằng bảng tĩnh, trong khi một model rất nhẹ có masking + guardrail có thể làm mượt câu mà vẫn giữ nguyên 100% tính trung thực.

#### (a) Luồng xử lý, Phạm vi & Token Masking
- **Phạm vi áp dụng**: Chỉ chạy làm mượt cho **`summary_text` Tầng 2** (nơi ghép nhiều mệnh đề); **không** chạy cho Banner Tầng 1 và chip cảnh báo Tầng 3 vì chúng vốn đã ngắn gọn, giúp giảm độ trễ và không gian cache.
1. **Đầu vào tối giản**: chỉ nhận chuỗi `rendered_text` đã sinh từ Lớp 1 (kèm `facts` đã format, `reason_codes`, `template_version`) — **không** truyền toàn bộ bản ghi DB hay mô tả dài của sự kiện vào model.
2. **Mask trước khi gửi model**: thay toàn bộ thực thể động nhạy cảm bằng token cố định qua bảng ánh xạ hai chiều `token_map`:
   - Tiêu đề sự kiện / tên mục / tên chủ đề (`similar_title`, `criterion_name`, `chip_label`, `example_title`, `group_id`) → `<T1>`, `<T2>`, …
   - Toàn bộ con số / phần trăm / ngày tháng trong `facts` (`points`, `gap`, `travel`, `slack`, `days`, `deadline_date`, `penalty_pts`, `pct_*`, `n`) → `<N1>`, `<N2>`, …
3. **Gọi provider trừu tượng**:
   ```python
   class TextSmootherProvider(Protocol):
       model_id: str
       def smooth(self, masked_text: str, *, timeout_ms: int) -> str: ...
   ```
   Cấu hình `explain.smooth.provider` hỗ trợ 2 nhóm backend trừu tượng (`"local_small"` cho model cục bộ nhỏ, hoặc `"api_small"` cho API cỡ nhỏ); **chưa chốt model cụ thể trong đặc tả này**.
4. **Hậu kiểm Guardrail (chạy trên output trước & sau khi phục hồi token)**:
   - **Bảo toàn 100% token**: multiset/tập các token `<T*>`, `<N*>` trong output phải **trùng khớp tuyệt đối** với input (không thiếu, không nhân bản thừa, không tự bịa token lạ).
   - **Cấm chữ số ngoài `facts`**: chuỗi output *trước khi phục hồi token* **không được chứa bất kỳ chữ số `0-9` nào** (bảo đảm sau khi phục hồi không lọt số bịa hoặc số bị sửa).
   - **Không thêm thực thể mới**: output không được chèn tên riêng/thực thể ngoài danh sách cho phép — cụ thể kiểm tra: không có mã nhóm/mục ĐRL (`C1..C5`, `\d+\.\d+`), không có cụm từ viết hoa liên tiếp / chuỗi trong ngoặc kép mới nào không tồn tại trong câu Lớp 1 gốc hoặc `token_map`.
   - **Giới hạn độ dài**: câu sau phục hồi không rỗng và có độ dài `<= explain.smooth.max_length` (mặc định `240` ký tự).
   - **Fallback an toàn**: vi phạm bất kỳ điều kiện nào ở trên → hủy kết quả model, ghi log mã lý do từ chối (`token_mismatch`, `unexpected_digit`, `new_entity`, `too_long`, `timeout`, `provider_error`), và **trả về nguyên vẹn câu Lớp 1**.
5. **Cache & Timeout**:
   - Cache in-memory (LRU, tối đa `cache_max_entries: 512`) theo khóa:
     `sha1(json({"reason_codes": reason_codes, "facts": formatted_facts, "template_version": template_version, "model_id": provider.model_id}, sort_keys=True))`
   - Timeout ngắn (`timeout_ms: 1500` mặc định); hết giờ hoặc lỗi kết nối lập tức fallback về câu Lớp 1, không làm chậm hay lỗi API đề xuất.

#### (b) Việc cần đo thử (Benchmark lựa chọn model làm mượt)
Trước khi bật `explain.smooth.enabled: true` trên môi trường thực tế, cần chạy benchmark so sánh giữa 1–2 ứng viên `"local_small"` và 1–2 ứng viên `"api_small"` trên cùng tập ~30–50 câu Lớp 1 đại diện theo **4 tiêu chí**:

| Tiêu chí | Chỉ số đo | Mục tiêu tối thiểu |
|---|---|---|
| 1. **Độ trung thực số liệu & thực thể** | Tỷ lệ pass guardrail (`%`), tỷ lệ lọt sai số sau guardrail | Pass guardrail `>= 95%`; lọt lỗi sau guardrail `= 0%` |
| 2. **Độ trễ** | `p50` và `p95` (ms/câu) + tổng thời gian cho Top-5 MMR (cold cache) | `< 300ms`/câu (`p95 <= 1200ms`) |
| 3. **Chi phí / Tài nguyên** | RAM/CPU/VRAM nếu chạy local, hoặc USD / 1.000 lượt gọi nếu dùng API | Phù hợp chạy chung server sinh viên, không cần GPU riêng |
| 4. **Chất lượng tiếng Việt** | Chấm mù 1–5 điểm (tự nhiên, đúng ngữ nghĩa ĐRL HCMUS, không cụt/rườm rà) so với Lớp 1 | Cao hơn rõ rệt Lớp 1, không sai thuật ngữ ĐRL |

---

## §6. Bổ sung cấu hình (`configs/recommendation_config.yaml`)

Trong [recommendation_config.yaml](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/configs/recommendation_config.yaml):

1. **Cập nhật `profile.weight_adaptation.dismiss_reason_boosts`** (xóa `schedule_conflict`, thay bằng `too_far` và `inconvenient_time` cùng `+0.06` vào `w3_fit`):
   ```yaml
   dismiss_reason_boosts:
     too_far:
       w3_fit: 0.06
     inconvenient_time:
       w3_fit: 0.06
     too_busy:
       w3_fit: 0.06
     low_points:
       w1_gain: 0.06
     not_interested:
       w2_interest: 0.06
     deadline_too_close:
       w4_urgency: 0.06
   ```
   *(Cập nhật luôn test tại [test_user_profile.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/tests/test_user_profile.py#L156-L170) dùng `dismiss_reason="too_far"` thay cho `"schedule_conflict"`.)*

2. **Thêm khối `explain:`**:
   ```yaml
   explain:
     enabled: true
     templates_path: "configs/explain_templates.vi.yaml"
     high_priority_min_weight: 0.25
     weight_shift_min: 0.05
     behavior_link_min: 0.05
     secondary_min_share: 0.15
     max_secondary: 2
     level:
       min_pool_size: 5
       min_span: 0.05
       high_pct: 0.67
       low_pct: 0.33
       abs_high: 0.70
       abs_low: 0.30
       floor_low: 0.05
     warnings:
       deadline_soon_days: 3.0
       cap_near_points: 2.0
       tight_slack_min: 30
       long_travel_min: 30
       max_shown: 3
     fit_detail:
       nearby_travel_min: 15
     interest_detail:
       min_source_scaled: 0.35         # Ngưỡng trên điểm đã chuẩn hóa [0, 1] theo cal_range của user
       min_similar_event_cos: 0.80     # Cosine E5 trực tiếp giữa cặp sự kiện (saved/joined vs ứng viên)
       similar_title_max_chars: 60
     smooth:
       enabled: false                  # Mặc định tắt (0 LLM tại runtime)
       provider: null                  # "local_small" | "api_small" | null
       model_id: null                  # Chưa chốt — xem mục Benchmark §5.4b
       timeout_ms: 1500
       max_length: 240
       cache_max_entries: 512
   ```

3. **Cơ sở chọn các con số ngưỡng mặc định *(trạng thái `provisional` — có thể hiệu chỉnh sau qua dữ liệu thật)***:

   | Tham số | Giá trị | Lý do chọn |
   |---|---:|---|
   | `high_priority_min_weight` | `0.25` | Có 4 tiêu chí tổng bằng `1.0`, nên `0.25` là **mức trung bình đều (`1/4`)**. Tiêu chí đạt `>= 25%` là bằng hoặc cao hơn trung bình (tự động nhận đúng 1 tiêu chí ở preset `55/15/15/15`, 2 tiêu chí ở `40/25/20/15`, hoặc 3 tiêu chí ở `30/30/30/10`). |
   | `weight_shift_min` & `behavior_link_min` | `0.05` | Lệch `>= 5%` là đủ lớn để tránh "nhiễu" sau 1 cú `click` nhẹ (`lr = 0.02`, đổi `< 1–2%`), chỉ kích hoạt khi có ít nhất ~1–2 lần `dismiss` có lý do (`+0.06`) hoặc vài lần `save/joined`. |
   | `secondary_min_share` | `0.15` | Nếu một tiêu chí phụ đóng góp `< 15%` tổng điểm có trọng số thì ảnh hưởng rất nhỏ; cắt ở `15%` giúp câu giải thích chỉ nêu 1–2 điểm mạnh thực sự đáng kể. |
   | `level.high_pct` / `low_pct` | `0.67` / `0.33` | Chia tập ứng viên sau P5 thành **3 phần bằng nhau (tertiles)**: 1/3 đứng đầu là *Cao*, 1/3 giữa là *Trung bình*, 1/3 đáy là *Thấp* — hoạt động ổn định kể cả khi thang điểm P6 chưa chuẩn hóa đồng đều (như `Gain` đang ở `0.19–0.33`). |
   | `min_pool_size` / `min_span` / `abs_high` / `abs_low` / `floor_low` | `5` / `0.05` / `0.70` / `0.30` / `0.05` | Khi pool quá nhỏ (`< 5` bài) hoặc mọi bài có điểm gần như bằng nhau (`span < 0.05`), percentile mất ý nghĩa nên chuyển về ngưỡng tuyệt đối `0.70 / 0.30`; riêng `<= 0.05` luôn là *Thấp* để không gọi `Urgency = 0.00` là *Trung bình*. |
   | `interest_detail.min_source_scaled` / `min_similar_event_cos` / `similar_title_max_chars` | `0.35` / `0.80` / `60` | Ngưỡng `0.35` trên thang chuẩn hóa `[0, 1]` theo `cal_range` của từng user (tương đương `~0.783` khi dải là `[0.72, 0.90]` nhưng tự co giãn đúng với mọi user) giúp lọc nguồn khớp yếu; `0.80` cho cặp sự kiện–sự kiện để chỉ viện dẫn khi sát chủ đề; cắt `similar_title` ở `60` ký tự để không vượt trần `240` ký tự. |
   | `smooth.timeout_ms` / `max_length` / `cache_max_entries` | `1500` / `240` / `512` | Timeout `1.5s` chặn rủi ro nghẽn API; trần `240` ký tự khớp validator Lớp 1; cache `512` mục đủ phủ phiên demo/người dùng lặp lại mà tốn rất ít RAM. |
   | `deadline_soon_days` | `3.0` | Khớp mức độ nhắc gấp chuẩn cho sinh viên (còn `<= 3` ngày cần đăng ký ngay; `<= 2` ngày là `VERY_SOON` ở Tầng 2). |
   | `cap_near_points` | `2.0` | Đa số hoạt động HCMUS cộng tối thiểu `3` điểm; nếu sau hoạt động này nhóm chỉ còn `<= 2` điểm thì sinh viên không cần săn thêm hoạt động lớn ở nhóm đó nữa. |
   | `tight_slack_min` / `long_travel_min` / `nearby_travel_min` | `30` / `30` / `15` | Khớp trực tiếp cấu hình Module 4 hiện tại ([recommendation_config.yaml](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/configs/recommendation_config.yaml#L96-L104)): `default_travel_buffer_min = 30`, `comfort_slack_min = 30`, cùng cơ sở `same_campus = 10` phút (`<= 15`), khác cơ sở `cross_campus = 45` phút (`> 30`). |
   | `warnings.max_shown` | `3` | Giới hạn mật độ thông tin trên mỗi thẻ sự kiện (chỉ giữ 3 cảnh báo mức độ cao nhất) để người đọc không bị quá tải. |

---

## §7. Hợp đồng API Backend (`app.py`)

Mở rộng [app.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/app.py#L626-L720):

1. **`POST /api/recommendation/run` & `POST /api/recommendation/mmr`**:
   - Input nhận thêm: `user_id: str` (mặc định `"demo_sv_01"`), `use_learned_profile: bool = True`.
   - Output giữ nguyên toàn bộ khóa cũ (`selected_events`, `ranked_events`, `dropped_events`, `profile_used`, `mmr_selection`, ...) và **bổ sung**:
     - `explanation`: `{"banner": ProfileBanner.to_dict(), "events": {event_id: EventExplanation.to_dict()}}` (đồng thời gắn `selected_events[i]["explanation"] = EventExplanation.to_dict()` trực tiếp lên từng phần tử của `selected_events`).
     - `why_not_summary`: `None` hoặc tóm tắt top-3 lý do bị loại khi `eligible_after_p5 == 0` (đồng thời gắn `dropped_events[i]["why_not"] = [WhyNotItem.to_dict(), ...]`).
     - `profile_learning`:
       ```json
       {
         "user_id": "balanced_cs1",
         "current_weights": {"w1_gain": 0.36, "w2_interest": 0.23, "w3_fit": 0.27, "w4_urgency": 0.14},
         "declared_weights": {"w1_gain": 0.40, "w2_interest": 0.25, "w3_fit": 0.20, "w4_urgency": 0.15},
         "weight_preset": "balanced",
         "behavior_count": 3,
         "attribution_summary": [{"bucket": "dismiss:too_far", "count": 3, "acc": [-0.04, -0.02, 0.07, -0.01], "last_example_event_id": "ev_12", "last_example_title": "..."}],
         "profile_reset_reason": null
       }
       ```
2. **`POST /api/recommendation/behavior`**:
   - Body: `{user_id, event_id, action, dismiss_reason?, score_components?, event_title?}`.
   - Backend tự tra `event_vec` từ `self.rec_candidates` theo `event_id` (client không phải gửi 384 số).
   - Kiểm tra `dismiss_reason` phải rỗng hoặc nằm trong 6 mã mới của `dismiss_reason_boosts`; nếu `user_id` chưa có hồ sơ trong `rec_user_profile`, trả HTTP `400` với thông báo rõ ràng (*"Chưa khởi tạo hồ sơ user_id; hãy chạy đề xuất trước"*).
   - Thực thi `record_behavior(...)` → ghi `save_state(...)` + `append_behavior(...)` vào SQLite → trả `{profile_learning, weights_changed}`.
3. **`POST /api/recommendation/profile/reset`**:
   - Body: `{user_id}` → nạp state từ `RecProfileStore`, gọi `UserProfileManager.reset_learned_behavior(state)`, lưu DB và trả `{profile_learning}`.
4. **`GET /api/recommendation/profile?user_id=...`**:
   - Trả `{exists, profile_learning, saved_event_ids, hidden_event_ids, participated_event_ids}`.

---

## §8. Giao diện người dùng *(Giai đoạn sau — tạm hoãn trong đợt code Backend)*

> [!NOTE]
> Theo thống nhất (`D-P8-5`), đợt code hiện tại **chưa cần sửa giao diện** (`prototype/index.html`, `prototype/app.js`, `prototype/styles.css`). Mục này giữ sẵn thiết kế khung để triển khai ở bước UI sau khi backend & API ổn định.

- **Gợi ý bố cục thẻ sự kiện trên Tab 4 (`C7` — tránh phải ghép câu văn dài)**:
  Thay vì dồn `primary + secondary + tradeoff` thành một đoạn văn dài (vốn dễ cứng câu nếu không có model làm mượt), thẻ sự kiện MMR nên tách trực quan thành **4 hàng độc lập**:
  1. **Một câu lý do chính (`primary.text`)**: in đậm rõ ràng (tô nhấn riêng khi là `SEL_MANDATORY` hoặc `SEL_EXPLORATION`).
  2. **Các chip lý do phụ (`secondary[].text`)**: hiển thị dạng badge/pill ngắn gọn ngay dưới câu chính (vd `[+3 điểm nhóm C3 đang thiếu]` `[Tổ chức trực tuyến]`).
  3. **Một dòng đánh đổi (`tradeoff.text`)** *(khi có)*: chữ nghiêng/màu trung tính để báo trung thực điểm yếu.
  4. **Các chip cảnh báo (`warnings[]`, tối đa 3)**: tô màu theo `severity` (`high` đỏ/cam, `medium` vàng, `low` xám).
  *(Khi cần copy/API rút gọn dạng văn bản thuần hoặc hiển thị 1 dòng, vẫn dùng `summary_text` của Lớp 1 hoặc Lớp 3 `explain.smooth`.)*
- **Phân tách hiển thị**:
  - **Tab 4 (MMR)** là nơi hiển thị chính Banner Tầng 1 (câu tóm tắt + so sánh 4 trọng số hiện tại vs ban đầu + nút **"Về lại mức ưu tiên ban đầu"** khi `show_reset_button == true`) và khối **"Vì sao gợi ý?"** theo bố cục 4 hàng ở trên; phần `reasoning` cũ giữ trong `<details>` bên dưới.
  - **Tab 3 (Scoring P5–P6)** giữ vai trò kiểm thử bảng điểm P6 và sub-tab *"Bị lọc cứng P5 · Why not?"* (hiển thị `label` + `suggestion` từ `why_not` và `why_not_summary`).
- **Tương tác hành vi** (khi làm UI): bổ sung ô `user_id` và cụm nút **Lưu** (`save`) / **Đã tham gia** (`joined`) / **Ẩn ▾** (6 lý do `dismiss_reason` + *"Không nêu lý do"*) gọi `POST /api/recommendation/behavior` rồi chạy lại `/api/recommendation/mmr`.

---

## §9. Kế hoạch kiểm thử

### 9.1 Kiểm thử tự động (`pytest`)
1. **`tests/test_user_profile.py`**:
   - Bất biến phân rã trọng số (`weight_attribution`): chạy chuỗi **200 tín hiệu ngẫu nhiên cố định seed** (pha trộn `click/save/joined/dismiss` đủ 6 lý do + ép chạm biên `min_weight=0.05` / `max_weight=0.70`), kiểm tra $\max_i |w_i - (w^{\text{decl}}_i + \sum_c \text{acc}_{c, i})| < 10^{-6}$ sau **mỗi bước**.
   - Đối chiếu trọng số đầu ra trùng tuyệt đối (sai số `< 1e-12`) với bản chép công thức cũ (legacy formula) đặt ngay trong file test.
   - Kiểm tra `reset_learned_behavior` xóa `weight_attribution`, `set_custom_weights(update_declared=True)` xóa `weight_attribution`, `set_custom_weights(update_declared=False)` ghi `manual_override` giữ đẳng thức.
   - Kiểm tra roundtrip `to_dict`/`from_dict` (gồm cả `weight_attribution`, `free_text`, `u_free_text`) và load thành công JSON cũ không có các khóa này.
   - Sửa test `dismiss_reason="schedule_conflict"` ([test_user_profile.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/tests/test_user_profile.py#L156-L170)) sang `"too_far"`.
2. **`tests/test_rec_profile_store.py`** *(mới, dùng SQLite tạm `tmp_path`, không chạm `drl_database.db`)*: tạo đúng 2 bảng `rec_user_profile` & `rec_behavior_log`, lưu/đọc state, ghi log behavior, kiểm tra đổi `declared_signature` reset toàn bộ hồ sơ.
3. **`tests/test_score_trace.py`** *(mới)*:
   - Kiểm tra `share` loại trừ `penalty`, `prio_rank` khi trọng số bằng nhau, `level` theo percentile vs ngưỡng tuyệt đối khi `N < 5` hoặc `span < 0.05`, chặn sàn `<= 0.05`, trạng thái `na` khi thiếu deadline/`user_vec`.
   - **Kiểm thử C4 (`Interest` đa nguồn)**: tách đúng `source_cosines` (`chip` / `learned` / `free_text`); sự kiện khớp hành vi (`u_learned`) có `learned_cos > chip_cos` thì `interest_source == "learned"` (không gán nhầm chip); `scaled(best_chip_cos) < min_source_scaled` → xóa `best_chip_label = None`; `similar_event` chọn đúng sự kiện gần nhất trong `saved ∪ joined` đạt `min_similar_event_cos` và cắt `similar_title` tối đa `60` ký tự (có `"…"`).
4. **`tests/test_explainer.py`** *(mới)*:
   - Kiểm tra 3 nhánh Banner (`DECLARED`, `SHIFT_UP/DOWN.DISMISS/LEARN`, `GENERIC`), ưu tiên chiều TĂNG khi có tiêu chí tăng `>= 0.05`, lọc đúng bucket cùng dấu từ `weight_attribution` và bỏ qua `adjust`.
   - Kiểm tra ưu tiên `SEL_MANDATORY` / `SEL_EXPLORATION` (bao gồm bỏ `TRADEOFF.GAIN.*` và `WARN_MANDATORY_PENALTY` trên `SEL_MANDATORY`, bỏ `TRADEOFF.INTEREST.*` trên `SEL_EXPLORATION`), ngưỡng `w >= 0.25`, `behavior_suffix` chỉ xuất hiện ở `MATCH_PRIORITY` có `+Δw >= 0.05`, cắt `secondary` (1 hoặc 2), chọn `tradeoff` theo `w` lớn nhất.
   - Kiểm tra đủ **5 nhánh `INTEREST` (`C4`)**: `MATCH_CHIP`, `MATCH_LEARNED`, `MATCH_TEXT`, `MATCH_SIMILAR_EVENT`, `MATCH_PROFILE`, cùng toàn bộ nhánh detail M4/M6/Urgency, cảnh báo + chống trùng với `tradeoff`, 8 mã `Why not?`.
   - **Numeric Grounding Test**: mọi cụm số xuất hiện trong câu P8 phải nằm trong `facts` đã format; không có câu nhắc tới thứ hạng.
5. **`tests/test_explain_templates.py`** *(mới)*: validate file `configs/explain_templates.vi.yaml` thật đạt 100% (bao gồm đủ các mã mới `MATCH_LEARNED`, `MATCH_TEXT`, `MATCH_SIMILAR_EVENT`), đồng thời test validator bắt được file YAML lỗi (thiếu mã, lệch placeholder, chứa chữ số cứng `0-9`, hoặc vượt 240 ký tự).
6. **`tests/test_explain_smoother.py`** *(mới — kiểm thử guardrail Lớp 3 `C7` bằng stub provider)*:
   - Cấu hình mặc định `enabled: false` → provider nhận **0 lần gọi**, trả nguyên câu Lớp 1.
   - Masking & phục hồi token `<T1>`, `<N1>` chính xác trên câu mẫu hợp lệ.
   - **Số bị đổi / chèn chữ số lạ** (output có số `0-9` trước khi phục hồi, hoặc mất/thừa `<N1>`) → fallback về câu Lớp 1, ghi nhận lý do từ chối.
   - **Thực thể lạ** (model tự chèn tên sự kiện / nhóm `C4` / chuỗi ngoặc kép mới ngoài câu gốc & `token_map`) → fallback về câu Lớp 1.
   - **Vượt độ dài `max_length`** → fallback về câu Lớp 1.
   - **Timeout / exception từ provider** → fallback về câu Lớp 1, không làm lỗi pipeline.
   - **Cache hit**: gọi lặp lại cùng `(reason_codes, formatted_facts, template_version, model_id)` chỉ gọi provider đúng **1 lần**.
7. **Hồi quy**: Toàn bộ test suite Recommendation & Module 6 cũ phải pass *(ngoại trừ lỗi sẵn `test_behavior_vector_adaptation_and_reset` thuộc phạm vi ngoài P8; **không chạy** `test_classification_system.py` vì config đang bật `write_back_category: true` vào DB)*.

### 9.2 Kiểm thử luồng API End-to-End (trên `PrototypeService` / HTTP)
1. Gọi `POST /api/recommendation/mmr` với `user_id = "balanced_cs1"`, `weight_preset = "balanced"`, `reference_now = "2026-04-01T08:00:00+07:00"` → Banner Tầng 1 trả `BANNER.DECLARED`, mỗi item trong `selected_events` có trường `explanation` hợp lệ và không chứa câu so sánh thứ hạng.
2. Gọi `POST /api/recommendation/behavior` 3 lần với `action = "dismiss"`, `dismiss_reason = "too_far"` rồi gọi lại `/api/recommendation/mmr` → Banner Tầng 1 chuyển sang `SHIFT_UP.DISMISS` báo mức *sự thuận tiện* tăng do `dismiss:too_far`, `show_reset_button == true`, `profile_learning.attribution_summary` chứa bucket `dismiss:too_far`, và bản ghi tồn tại trong `rec_behavior_log`.
3. Gọi `POST /api/recommendation/profile/reset` → trọng số về `(0.40, 0.25, 0.20, 0.15)`, Banner về `BANNER.DECLARED`.
4. Gọi lại `/api/recommendation/mmr` với cùng `user_id` nhưng đổi `weight_preset = "exam_week"` → reset toàn bộ hồ sơ, `profile_reset_reason == "declared_changed"`.

---

## §10. Thứ tự triển khai (Đợt Backend + API + Test)

1. Cập nhật [recommendation_config.yaml](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/configs/recommendation_config.yaml) (`explain:` gồm `interest_detail` + `smooth`, và 6 `dismiss_reason_boosts`), tạo `configs/explain_templates.vi.yaml` (có đủ mã C4) và `src/recommendation/explain_templates.py` + `tests/test_explain_templates.py`.
2. Cài `AttributionEntry`, `weight_attribution`, `free_text`, `u_free_text` vào [user_profile.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/user_profile.py) + cập nhật `tests/test_user_profile.py`.
3. Tạo `src/recommendation/profile_store.py` (2 bảng SQLite: `rec_user_profile`, `rec_behavior_log`) + `tests/test_rec_profile_store.py`.
4. Cài `ScoreTrace` & `build_score_traces` (kèm tách nguồn `Interest` theo `chip`/`learned`/`free_text`/`similar_event`) vào [scoring.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/scoring.py) + `tests/test_score_trace.py`.
5. Cài `src/recommendation/explain_smoother.py` (Lớp 3 tùy chọn: token masking, guardrail, LRU cache, timeout/fallback, `TextSmootherProvider` protocol) + `tests/test_explain_smoother.py`.
6. Cài `src/recommendation/explainer.py` (Tầng 1/2/3 + Why-not, gọi `explain_smoother` khi `explain.smooth.enabled == True`) + `tests/test_explainer.py`.
7. Nối `profile_state`, `ScoreTrace`, `Explainer` vào [pipeline.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/pipeline.py), [__init__.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/__init__.py), [recommender.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommender.py) và bổ sung endpoint vào [app.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/app.py).
8. Chạy toàn bộ bộ `pytest` và kiểm thử API End-to-End theo **§9.2** *(phần UI ở **§8** và benchmark chọn model ở **§5.4b** triển khai ở bước sau)*.

---

## §11. Vấn đề đã biết, nằm ngoài phạm vi P8

- **Lỗi L2-norm trên `u_learned`** ([recommendation_p4_p5_p6_report.md](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/docs/recommendation_p4_p5_p6_report.md#L107)): khi `u_learned_accum` chỉ có 1 hướng vector, tín hiệu `dismiss` không làm đổi vector chuẩn hóa `u_learned` (gây lỗi ở `test_behavior_vector_adaptation_and_reset`).
- **Merge artifact trong [main.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/main.py#L58-L440)**: còn phần CLI `typer` của nhánh server ghép bên dưới `main()`.
- **File WAL/SHM đang được Git theo dõi**: `drl_database.db-shm` và `drl_database.db-wal` nằm trong Git index nên mọi thao tác mở `drl_database.db` sẽ làm git báo modified trên 3 file DB.

---

## §12. Câu hỏi còn mở (kèm khuyến nghị mặc định)

1. **Cách so sánh để chọn `interest_source` trong `C4` (cosine trực tiếp vs nhân trọng số trộn `beta`)**:
   - *Vấn đề*: Trong [user_profile.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/user_profile.py#L310-L316), `u_declared` chiếm `beta = 0.70` còn `u_learned` chiếm `0.30`. Nếu nhân `0.70` trực tiếp với raw cosine E5 (`[0.72, 0.92]`), `chip` gần như luôn thắng `learned`.
   - *Khuyến nghị mặc định (đang ghi ở §3.3)*: So sánh **cosine trực tiếp** giữa `chip` / `learned` / `free_text` sau khi lọc ngưỡng tối thiểu theo `cal_range` (`min_source_scaled = 0.35`), để nguồn thực sự gần sự kiện nhất được chọn công bằng.
2. **Xử lý khi sự kiện `saved/joined` không còn nằm trong `rec_candidates` (hết hạn hoặc đã bị lọc)**:
   - *Vấn đề*: Để tìm `MATCH_SIMILAR_EVENT` (`C4`), cần `event_vec` và `title` của các sự kiện user đã lưu/tham gia trước đó.
   - *Khuyến nghị mặc định*: Tra trong tập `active_candidates` toàn DB (trước lọc P5, nên vẫn giữ cả sự kiện đã quá hạn mà user từng tham gia); nếu sự kiện quá cũ không còn trong DB thì tự động fallback sang `MATCH_LEARNED` (không phải lưu thêm vector 384 chiều của từng sự kiện vào `rec_user_profile`).
3. **Cách kiểm tra "không thêm thực thể mới" trong guardrail `C7` (§5.4a)**:
   - *Vấn đề*: Kiểm tra NER đầy đủ bằng model nặng sẽ làm mất ưu điểm nhẹ của Lớp 3.
   - *Khuyến nghị mặc định*: Dùng kiểm tra rule-based nhẹ (không thêm mã nhóm `C1..C5` / mã mục `\d+\.\d+`, không thêm chữ số `0-9` trước khi phục hồi token, không thêm cụm trong dấu ngoặc kép hoặc chuỗi viết hoa tên riêng mới ngoài từ vựng câu Lớp 1 + `token_map`).
4. **Phạm vi triển khai provider thật cho `explain.smooth` trong đợt code hiện tại**:
   - *Khuyến nghị mặc định*: Đợt code hiện tại cài đầy đủ `explain_smoother.py` (`TextSmootherProvider` protocol + masking + guardrail + LRU cache + timeout/fallback + unit tests bằng stub), để `enabled: false`; việc chọn và cắm model cụ thể (`local_small` hay `api_small`) thực hiện ở bước benchmark **§5.4b**.
