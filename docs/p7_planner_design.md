# P7 · WEEKLY PLANNER v1.0 — Đặc tả thiết kế Backend & API (3-Stage CP-SAT: Feasibility → Core Plan → Optional)

> [!NOTE]
> Phiên bản **v1.0** là tài liệu đặc tả kỹ thuật cho bộ lập kế hoạch hoạt động theo tuần (**P7 · Schedule Planner**), triển khai song song với bộ chọn danh sách đa dạng **P7 · MMR Selector** ([selector.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/selector.py)).
> Phạm vi đợt triển khai kế tiếp tập trung vào **Backend (`src/recommendation/planner.py`) + Config YAML + Pipeline/API (`app.py`) + Unit Tests**; phần giao diện UI được giữ ở mức thiết kế khung (**§8**).

---

## §0. Quyết định đã chốt (`D-P7P-1` .. `D-P7P-16`)

| Mã | Quyết định | Ghi chú triển khai |
|---|---|---|
| `D-P7P-1` | **Phạm vi lập lịch = 1 tuần (7 ngày liên tiếp theo `UTC+7`)**: khung `[week_start, week_end)` tính từ `00:00` ngày bắt đầu (mặc định Thứ 2 của tuần chứa `reference_now`) đến `00:00` ngày thứ 8. P5 luôn lọc `F3 (expired)` theo `reference_now` (không tự dời `reference_now` theo `week_start`). | Phù hợp với các giới hạn theo tuần của sinh viên (`K` hoạt động/tuần, ngân sách `B`). |
| `D-P7P-2` | **Vị trí trong pipeline — chạy sau `P5 + P6`, song song với `P7 MMR`**: Planner nhận trực tiếp danh sách `ScoredCandidate` từ P6 ([scoring.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/scoring.py)) kèm `GroupShortfall` từ Module 6 ([credit_engine.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/module6/credit_engine.py)). | Không tính lặp lại `Interest`, `Fit`, `travel_min`, `credit_estimate` hay 8 luật lọc cứng P5. |
| `D-P7P-3` | **Mô hình chống trùng lịch theo 21 buổi cố định chuẩn HCMUS**: mỗi ngày chia 3 buổi cố định (*Sáng* `[07:00, 11:30)`, *Chiều* `[13:30, 17:30)`, *Tối* `[17:30, 24:00)` — tức sau 17h30), tổng $21$ buổi $j \in \{0..20\}$. Ma trận nhị phân $a_{ij} \in \{0, 1\}$ và ràng buộc $\sum_{i \in E} a_{ij} x_i \le 1\ (\forall j)$. **Không** áp dụng đệm di chuyển chi tiết giữa các sự kiện bên trong Planner. | Khớp trực tiếp khung giờ học sáng/chiều/tối của HCMUS. Xung đột giữa sự kiện với TKB cá nhân (có đệm di chuyển 30 phút) đã do Module 4 / P5 lọc trước. |
| `D-P7P-4` | **Quy tắc lọc khung tuần, phân loại Online & ánh xạ buổi $a_{ij}$**: (a) **Online không có thời gian cố định** (thiếu `start_datetime` nhưng còn hạn trong tuần, hoặc `start = 00:00:00` & `end = None`, hoặc online mở tự do nhiều ngày / $> 6\text{h}$ như cuộc thi ảnh `id=21`, trắc nghiệm `id=60`) **không bị loại** và **không ràng buộc buổi** ($a_{ij} = 0\ \forall j$), trình bày riêng ở khu vực `flexible_events` (`display_track = "online_flexible"`) thay vì fix vào lưới 7×3; (b) **Online có thời gian cố định** ($\le 6\text{h}$ trong 1 ngày, như talkshow `id=38`, minigame `id=114`) vẫn chiếm $a_{ij} = 1$ như bình thường (`display_track = "fixed_schedule"`); (c) **Offline/Hybrid** thiếu `start_datetime` bị loại; kéo dài $\ge 3$ ngày (`id=27`) đặt $a_{ij} = 0$ (`display_track = "long_campaign"`); còn lại (`< 3` ngày, gồm hội trại 2N1Đ `id=68`) chiếm mọi buổi giao theo bất đẳng thức ngặt (thiếu `end_datetime` fallback `+120 phút`). | Phân tách rõ ràng giữa hoạt động có lịch cố định (hiển thị trên lưới 7×3) và hoạt động linh hoạt/online không cố định giờ (hiển thị danh sách riêng nhưng vẫn tính vào `K`, `K_opt`, `B`, trần điểm). |
| `D-P7P-5` | **Mục tiêu điểm tuần (`Target`) & Tự kẹp trần 100đ**: chỉ ràng buộc **tổng điểm tăng thêm** ($G \ge \text{Target}$), không ràng buộc mục tiêu riêng từng nhóm `C1..C5`. Nếu user nhập `weekly_target`, lấy `raw_target = max(0, weekly_target)`; nếu bỏ trống, mặc định `raw_target = max(0, target_total - current_total)`. Nếu `raw_target > R_total = max(0, 100 - current_total)`, tự động kẹp **`Target = min(raw_target, R_total)`** kèm cảnh báo `target_capped_by_remaining_total`. | Tránh báo `partial_target` khi kế hoạch đã chạm mức tối đa `100/100` quy chế; khi đạt đủ `R_total` vẫn coi là `optimal` và chạy tiếp Step 3 (`Optional`). Nếu `Target == 0`, Step 2 giữ tập `C` và đi thẳng Step 3. |
| `D-P7P-6` | **Áp trần điểm 2 tầng khớp tuyệt đối quy chế HCMUS (Module 6)**: trần còn lại từng nhóm $g_c = \min(R_c, \sum_{i \in E_c} p_i x_i)$ với $c \in \{\text{C1}..\text{C5}\}$ và trần tổng còn lại $G = \min(R_{\text{total}}, \sum_c g_c)$ với $R_{\text{total}} = \max(0, 100 - S_{\text{curr}})$. Dùng `model.AddMinEquality(...)` của CP-SAT để biến $g_c, G$ luôn khớp chính xác (không bị lỏng ở bước minimize). | Xử lý đúng quy tắc $30+20+25+25+30 = 130 > 100$ của [rubric.yaml](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/data/raw/rubric.yaml). Dùng `p_i = expected_points` (hoặc `p_use` thận trọng cho `rule_fallback`) thay vì `effective_points` lẻ từng sự kiện. |
| `D-P7P-7` | **Nguồn tập `C` từ DB (`event_subscription`) & Sự kiện bắt buộc (`6.4` SHCD)**: Tập sự kiện user đã xác nhận tham gia $C_{\text{user}}$ **đọc trực tiếp từ bảng `event_subscription`** của `drl_database.db` (`status IN ('registered', 'in_progress')`, map `event_id → f"db_{event_id}"`; loại `'done'` vì đã hoàn thành và không ép cứng `'interested'`), **không** tạo tập ghim rời rạc ngoài DB. Khi đi qua P5, các sự kiện thuộc $C_{\text{user}}$ được **miễn kiểm `reg_end_datetime < reference_now`** (chỉ yêu cầu `ev_end > reference_now`) và **miễn lọc `F6 (over_budget)` / `F8 (no_credit_gain)`** để luôn vào được tập `C`; trong CP-SAT, $C_{\text{user}}$ **vẫn tính vào `K` và `B` bình thường**. Riêng sự kiện bắt buộc (`6.4` SHCD, $C_{\text{mand}}$) trong tuần được tự động đưa vào kế hoạch (chiếm buổi $a_{ij}$ nếu có giờ cố định) nhưng **MIỄN tính vào `K` và `B`**. | Upstream đảm bảo $C_{\text{user}}$ hợp lệ; Backend vẫn giữ Defensive Validator trả `400` tường minh nếu vi phạm. Tránh lỗi P5 loại oan sự kiện user đã đăng ký xong chỉ vì hết hạn đăng ký, và tránh `6.4` làm tràn `K`/`B` của user. |
| `D-P7P-8` | **Hạn mức `K` và ngân sách `B` cho `Core` và `Optional`**: ở `Core` áp cứng $\sum_{i \in E \setminus C_{\text{mand}}} x_i \le K$ (bao gồm cả online, trừ `6.4` bắt buộc) và $\sum_{i \in E \setminus C_{\text{mand}}} d_i x_i \le B$. Ở `Optional`, **giữ nguyên toàn bộ `(C1)` ($C_{\text{user}} \cup C_{\text{mand}}$) và khóa cứng `Core`** ($x_i = 1\ \forall i \in C \cup \text{Core}$, không làm mất bất kỳ hoạt động nào đã chọn trước đó), đồng thời cho phép thêm tối đa $K_{\text{opt}}$ sự kiện (mặc định `2`, cấu hình `2–3`), tức tổng hoạt động không bắt buộc $\le |\text{Core} \setminus C_{\text{mand}}| + K_{\text{opt}} \le K + K_{\text{opt}}$ (**được phép vượt nhẹ `K`**). **Ngân sách `B` vẫn áp cứng chung** cho toàn bộ `(Core ∪ Optional) \ C_mand`. | Cho phép sinh viên thấy thêm 2–3 lựa chọn đáng cân nhắc ngay cả khi `Core` đã dùng đủ `K` slot, tuyệt đối không làm mất sự kiện đã xác nhận trước và không vượt trần chi tiêu `B`. |
| `D-P7P-9` | **Toàn bộ `Core ∪ Optional` không trùng buổi với nhau**: giữ nguyên ràng buộc $\sum_{i \in E} a_{ij} x_i \le 1\ (\forall j)$ ở cả Step 3. | Đảm bảo kế hoạch mở rộng là một lịch trình hoàn chỉnh, khả thi toàn phần và đơn giản hóa bài toán. |
| `D-P7P-10` | **Kiến trúc tối ưu 3 tầng có tie-breaker cho nhánh `False`**: Step 1 giải $\max G \Rightarrow G^*$, đặt $T_{\text{eff}} = \min(\text{Target}, G^*)$. **Cả hai nhánh đều chạy Step 2 (`Core Plan`)** với $G \ge T_{\text{eff}}$. Nếu $G^* \ge \text{Target}$ (`feasible`) thì chạy tiếp Step 3 (`Optional`); nếu $G^* < \text{Target}$ (`partial_target`) thì dừng sau Step 2 và trả cảnh báo thiếu điểm. | Loại bỏ lỗi chọn ngẫu nhiên một tập sự kiện kém chất lượng khi có nhiều tổ hợp cùng đạt điểm tối đa $G^*$ ở nhánh không khả thi. |
| `D-P7P-11` | **Hàm mục tiêu `Core Plan` thống nhất `minimize Σ cost_i^(mode) · x_i` với $\text{cost}_i > 0$ (dương ngặt)**: hỗ trợ 3 chế độ `fast` (Nhanh gọn), `interest` (Sở thích — có nhân trọng số theo $p_i$ để tránh bẫy ưu tiên sự kiện ít nhưng chán), và `balanced` (Cân bằng). Luôn cộng sàn dương $\varepsilon > 0$ để không chọn thừa sự kiện 0-cost. | Khớp trực tiếp ý tưởng `cost_i^(mode)` trong bản draft thiết kế và dùng thẳng tín hiệu `Interest`, `Fit`, `duration`, `travel_min` từ P6/M4. |
| `D-P7P-12` | **Hàm mục tiêu `Optional` có ngưỡng kỳ vọng (hurdle $\theta$)**: chỉ cộng sự kiện vào `Optional` nếu lợi ích ròng vượt ngưỡng $\theta$ ($\alpha_{\text{opt}} \cdot \frac{\Delta G}{P_{\text{ref}}} + u_i - \theta > 0$), đồng thời giữ trần $G \le R_{\text{total}}$ (không bị kẹt ở `Target`). | Đúng tinh thần *"Điểm nhận được + thực sự phù hợp để đi"*; nếu không còn sự kiện đủ tốt, `Optional` tự động trả rỗng thay vì nhồi đầy $K_{\text{opt}}$. |
| `D-P7P-13` | **Nguyên hóa CP-SAT, giới hạn thời gian & Greedy Fallback 2 chiến lược**: scale điểm ($\times 100$) và hệ số mục tiêu ($\times 10\,000$) sang `int`; giới hạn `max_time_seconds = 1.0` mỗi tầng; tự động chuyển sang **Greedy Fallback** tất định (kết hợp chiến lược `Δg/cost` và nhánh `Max-Gain` khi `partial_target`) khi môi trường chưa cài `ortools` hoặc solver timeout. | Khớp yêu cầu chịu lỗi trong [module3_implementation_roadmap.md](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/docs/module3_implementation_roadmap.md#L324). |
| `D-P7P-14` | **Tách độc lập 2 tầng ngân sách giữa P5 và Planner**: P5 (`F6`) giữ nguyên việc lọc lệ phí từng sự kiện đơn lẻ theo `profile.max_budget_vnd`; Planner lọc thêm tổng chi phí tuần theo `planner.max_budget_vnd` ($B$). Hai trường không tự ghi đè nhau. | Rõ trách nhiệm giữa bộ lọc đơn lẻ (P5) và ràng buộc tổng tuần (P7 Planner). |
| `D-P7P-15` | **Thứ tự sắp xếp tất định & Định dạng ô `session_grid`**: `core_events` sắp theo `(tier: mandatory → pinned → core, start_datetime asc [flexible cuối], event_id)` và tính `marginal_effective_points` tuần tự theo đúng thứ tự này; `optional_events` sắp theo `(optional_net_utility desc, start_datetime asc, event_id)`; mỗi ô trong `session_grid` lưu object `{"event_id": str, "tier": str}` hoặc `null`. | Xóa bỏ hoàn toàn tính bất định khi chia `marginal_effective_points` lúc chạm trần nhóm và giúp UI/client render lưới 7×3 trực tiếp không cần tra chéo. |
| `D-P7P-16` | **Phạm vi tích hợp API `POST /api/recommendation/plan`**: đọc `RecProfileStore` theo `user_id` (giống `/run` & `/mmr`), đọc `event_subscription` (`registered`, `in_progress`) làm tập $C_{\text{user}}$, và chạy độc lập `P4 → P5 → P6 → P7 Planner` (chưa chạy kèm MMR và P8 Explain trong v1.0). | Đồng bộ hành vi học trọng số/sở thích của user nhưng giữ response Planner gọn, độc lập với luồng Feed MMR. |

---

## §1. Luồng dữ liệu & Bối cảnh số liệu thực tế

### 1.1. Vị trí của P7 Weekly Planner trong hệ thống

```mermaid
flowchart LR
  P4["P4 Profile + Weekly Input<br/>(week_start, weekly_target,<br/>K, B, mode, C)"] --> P5
  DB[("drl_database.db<br/>(PREDICTED events)")] --> P5["P5 · Hard Filter<br/>(8 luật + M4 TKB + M6)"]
  P5 -->|"eligible"| P6["P6 · Multi-Criteria Scoring<br/>(Gain, Interest, Fit, Urgency, Penalty)"]
  P5 -->|"dropped"| WN["P5 Why not?"]

  P6 --> MMR["P7a · MMR Selector<br/>(Top-N Feed đa dạng)"]
  MMR --> P8["P8 · Explainer"]

  P6 --> WF["Week Filter & 21-Session Builder<br/>(E, C, ma trận a_ij, p_i, d_i)"]
  P4 --> WF
  WF --> S1["Step 1 · CP-SAT<br/>max G -> G*"]
  S1 --> CHECK{"G* >= Target ?"}
  CHECK -->|"True (feasible)"| S2T["Step 2 · Core Plan<br/>G >= Target, min Σ cost_i · x_i"]
  CHECK -->|"False (partial_target)"| S2F["Step 2 · Core Plan (Tie-break)<br/>G >= G*, min Σ cost_i · x_i"]
  S2T --> S3["Step 3 · Optional<br/>Giữ C + Khóa Core, <= K_opt, max (ΔG + Σ(u_i - θ)x_i)"]
  S3 --> OUT["PlannerResult<br/>(Core + Optional + Grid 7x3 + Metrics)"]
  S2F --> OUT
```

> [!IMPORTANT]
> Trong bản phác thảo ban đầu vẽ `Hard Filter → CP-SAT → Planner`. Khi ghép vào hệ thống thực tế, **P6 Scoring đặt giữa P5 và CP-SAT** vì hàm mục tiêu của `Core Plan` (mode `interest`, `balanced`, `fast`) và `Optional` cần trực tiếp `Interest_i`, `Fit_i`, `estimated_travel_min` và `credit_estimate` do P6 + M4 + M6 tính sẵn.

### 1.2. Hiện trạng số liệu thực tế trên `drl_database.db`

Khảo sát trực tiếp trên dữ liệu hiện có của hệ thống (`drl_database.db`: `116` sự kiện active; bản snapshot phân loại `outputs/classification_events.json`: `48` sự kiện `PREDICTED`, phân bổ `C1 = 32`, `C3 = 14`, `C4 = 2`):

| Chỉ số khảo sát | Toàn bộ `drl_database.db` (`116` active) | Tập `PREDICTED` (`48` sự kiện) | Hệ quả thiết kế cho Planner 1 tuần |
|---|---:|---:|---|
| Thiếu `start_datetime` | `6` | `1` | Nếu là **offline/hybrid**: loại khỏi pool tuần (`missing_start_datetime`). Nếu là **online** (còn hạn trong tuần): **giữ vào $E$**, đặt $a_{ij} = 0\ \forall j$ và tách sang kênh trình bày riêng `online_flexible`. |
| Thiếu `end_datetime` | `28` | `13` | Bắt buộc áp fallback `end = start + 120 phút` (khớp M4) trước khi tính `duration_min` và ánh xạ buổi $a_{ij}$. |
| Kéo dài nhiều ngày (`end.date > start.date`) | `30` | `10` | Cần phân biệt 3 loại: **offline ngắn 2 ngày** (vd sự kiện `68`: Hội trại 28–29/11 $\to$ chiếm toàn bộ buổi giao), **online bất đồng bộ nhiều ngày** (vd sự kiện `21`: Cuộc thi ảnh online 20–24/11 $\to a_{ij}=0$), và **chiến dịch/cuộc thi kéo dài $\ge 3$ ngày** (vd sự kiện `27`: UIT English Contest `01/11 → 18/11` $\to a_{ij}=0$ + cảnh báo). |
| Mốc giờ `00:00:00` (chỉ có ngày, thiếu `end`) | Có (vd sự kiện `46`, `62`) | `2` | Nếu không xử lý đặc biệt, `[00:00, 02:00)` nằm ngoài `[07:00, 24:00)` khiến $a_{ij} = 0\ \forall j$; cần quy tắc fallback buổi Sáng kèm cảnh báo `missing_exact_time`. |
| Sự kiện trực tuyến (`online`) | `17` | `5` | Có `travel_min = 0`, tự động có chi phí thấp ở mode `fast`; vẫn tính vào hạn mức `K` theo đúng thiết kế draft. |
| Tuần cao điểm tiêu biểu | `2026-11-16` (`15`), `2026-11-23` (`14`), `2026-11-09` (`12`) | `2026-11-16` (`5`), `2026-10-05` (`4`), `2026-10-12` (`4`), `2026-11-23` (`4`) | Quy mô thực tế mỗi tuần chỉ ~`3–20` ứng viên (tối đa stress test `<= 200`), CP-SAT giải tối ưu tuyệt đối trong `< 20 ms`. |
| Trạng thái cài đặt `ortools` hiện tại | Chưa cài trong env mặc định (nằm ở extra `[opt]` của [pyproject.toml](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/pyproject.toml#L23-L25)) | — | Bắt buộc có **Greedy Fallback** hoạt động mượt 100% khi chưa cài `ortools`. |

---

## §2. Chuẩn bị tập ứng viên tuần & Ma trận buổi $a_{ij}$

### 2.1. Xác định khung tuần (`week_window`)

- Múi giờ chuẩn: `UTC+7` (`Asia/Ho_Chi_Minh`).
- Đầu vào `week_start: Optional[str]` (định dạng `YYYY-MM-DD` hoặc ISO-8601):
  - Nếu user truyền `week_start`: chuẩn hóa về `00:00:00+07:00` của ngày đó.
  - Nếu bỏ trống: lấy **Thứ 2** (`weekday() == 0`) của tuần chứa `reference_now`, tại `00:00:00+07:00`.
- `week_end = week_start + 7 ngày` (nửa mở `[week_start, week_end)`).

### 2.2. Lọc ứng viên vào khung tuần (`E_raw → E`)

Nhận đầu vào là danh sách `scored_candidates` đã vượt qua P5 Hard Filter và đã được P6 chấm điểm:

1. **Xử lý sự kiện thiếu `start_datetime`:**
   - Xác định `is_online = (event.online_mode == "online") or (event.online_mode is None and event.is_online is True)`.
   - **Nếu `not is_online` (offline/hybrid):** loại khỏi $E$ và đưa vào `excluded_from_week` với mã `missing_start_datetime`.
   - **Nếu `is_online == True` (online không có thời gian cố định):** **KHÔNG loại**; kiểm tra cửa sổ đăng ký `[reg_start, reg_end]` với khung tuần:
     - Nếu `reg_end_datetime` tồn tại và `reg_end <= week_start` $\to$ loại (`outside_week_window`).
     - Nếu `reg_start_datetime` tồn tại và `reg_start >= week_end` $\to$ loại (`outside_week_window`).
     - Ngược lại $\to$ **giữ vào $E$** với cờ `is_online_flexible = True`, `display_track = "online_flexible"`, đặt thẳng $a_{ij} = 0\ (\forall j \in \{0..20\})$ kèm cảnh báo `online_no_fixed_time`.
2. **Suy diễn khoảng thời gian `[ev_start, ev_end]` (cho sự kiện có `start_datetime`):**
   - Parse `ev_start` theo `UTC+7`.
   - Nếu `end_datetime` tồn tại và `ev_end > ev_start`: giữ nguyên `ev_end`.
   - Ngược lại: `ev_end = ev_start + default_event_duration_min` (mặc định `120` phút, đồng bộ Module 4).
3. **Kiểm tra giao khung tuần (`outside_week_window`):**
   - Sự kiện có `start_datetime` thuộc tập $E$ nếu và chỉ nếu khoảng `[ev_start, ev_end]` **giao khác rỗng** với `[week_start, week_end)`:
     $$\text{ev\_start} < \text{week\_end} \quad \text{VÀ} \quad \text{ev\_end} > \text{week\_start}$$
   - Nếu không giao $\to$ tách ra `excluded_from_week` với mã `outside_week_window`.

### 2.3. Định nghĩa 21 buổi cố định chuẩn HCMUS & Quy tắc xây ma trận $a_{ij}$

Mỗi tuần gồm $7 \times 3 = 21$ buổi cố định, đánh chỉ số $j = 3 \cdot d + s \in \{0, 1, \dots, 20\}$ với $d \in \{0..6\}$ (số ngày tính từ `week_start`) và $s \in \{0, 1, 2\}$:

| `slot_idx` ($s$) | Mã buổi | Nhãn tiếng Việt | Khung giờ trong ngày (`UTC+7`) | Chỉ số $j = 3d + s$ |
|---:|---|---|---|---|
| `0` | `morning` | Sáng | `[07:00, 11:30)` | T2: `0`, T3: `3`, T4: `6`, T5: `9`, T6: `12`, T7: `15`, CN: `18` |
| `1` | `afternoon` | Chiều | `[13:30, 17:30)` | T2: `1`, T3: `4`, T4: `7`, T5: `10`, T6: `13`, T7: `16`, CN: `19` |
| `2` | `evening` | Tối | `[17:30, 24:00)` *(sau 17h30)* | T2: `2`, T3: `5`, T4: `8`, T5: `11`, T6: `14`, T7: `17`, CN: `20` |

**Quy tắc gán $a_{ij} \in \{0, 1\}$ và `display_track` cho từng sự kiện $i \in E$ (khởi tạo toàn `0`, xét theo thứ tự ưu tiên Case A → D):**

1. **Case A — Online không có thời gian cố định (`display_track = "online_flexible"`):**
   - Điều kiện: `is_online == True` **VÀ** rơi vào 1 trong 3 dạng:
     - *(A1)* Thiếu `start_datetime` (đã giữ ở §2.2, vd khảo sát / quiz online không ghi giờ cố định), **hoặc**
     - *(A2)* Chỉ có ngày, không có giờ cố định (`start = 00:00:00` và `end_datetime` gốc là `None`), **hoặc**
     - *(A3)* Online mở tự do nhiều ngày / bất đồng bộ (`async_online_multiday_no_session_block == True` và `ev_end.date() > ev_start.date()` HOẶC `(ev_end - ev_start) > 6 giờ`, như sự kiện `21`: cuộc thi ảnh 5 ngày, sự kiện `60`: trắc nghiệm online 7 ngày).
   - Hành động: giữ **$a_{ij} = 0\ (\forall j \in \{0..20\})$** (không ràng buộc buổi, **không fix vào lưới 7×3**), gắn `is_online_flexible = True`, `display_track = "online_flexible"`. Vẫn tham gia đầy đủ ràng buộc `K`, `K_opt`, `B`, trần điểm và dùng thời lượng hiệu dụng `online_flexible_effort_min = 60` phút.

2. **Case B — Chiến dịch / cuộc thi kéo dài $\ge 3$ ngày (`display_track = "long_campaign"`):**
   - Điều kiện: `(ev_end.date() - ev_start.date()).days >= 3` (dù gắn nhãn `offline` hoặc `hybrid`, như sự kiện `27`: `01/11 → 18/11` dài 18 ngày).
   - Hành động: giữ $a_{ij} = 0\ (\forall j \in \{0..20\})$, gắn `is_long_campaign = True`, `display_track = "long_campaign"` kèm cảnh báo `long_campaign_unblocked` (*"Hoạt động kéo dài nhiều ngày, không khóa cứng toàn bộ buổi trong tuần"*). Vẫn tính vào `K`, `K_opt`, `B`, trần điểm và dùng thời lượng hiệu dụng `online_flexible_effort_min = 60` phút.
   - *(Lưu ý: hội trại 2 ngày 1 đêm như sự kiện `68` `28/11 → 29/11` có hiệu ngày `= 1 < 3` nên **không** rơi vào Case B mà đi xuống Case D và khóa đúng các buổi T7–CN.)*

3. **Case C — Dữ liệu Offline/Hybrid chỉ có ngày (`not is_online`, `start = 00:00:00` và thiếu `end_datetime` gốc, như sự kiện `46`, `62`):**
   - Tính $d = (\text{ev\_start.date()} - \text{week\_start.date()}).\text{days}$.
   - Nếu $0 \le d \le 6$: gán $a_{i,\; 3d + 0} = 1$ (buổi `date_only_fallback_slot = "morning"`), `display_track = "fixed_schedule"` và gắn cảnh báo `missing_exact_time`.

4. **Case D — Sự kiện có thời gian cố định (`display_track = "fixed_schedule"`):**
   - Bao gồm cả **offline/hybrid $< 3$ ngày** VÀ **online có giờ cố định** ($\le 6$ giờ trong 1 ngày, như talkshow online `id=38` `19:00–20:30` hay minigame live `id=114` `20:00`).
   - Cắt khoảng sự kiện vào khung tuần: $[t_s, t_e] = [\max(\text{ev\_start}, \text{week\_start}),\; \min(\text{ev\_end}, \text{week\_end})]$.
   - Với mỗi buổi $j = 3d + s \in \{0..20\}$ có khung $[L_j, R_j)$:
     $$a_{ij} = \begin{cases} 1 & \text{nếu } (t_s < R_j) \land (t_e > L_j) \\ 0 & \text{ngược lại} \end{cases}$$
   - **Xử lý khe trống giờ (Gap Fallback — chỉ chạy khi Case D cho kết quả $\sum_j a_{ij} = 0$):**
     Vì giữa 3 buổi có khe rạng sáng `[00:00, 07:00)` và khe nghỉ trưa `[11:30, 13:30)`, nếu một sự kiện ngắn nằm **hoàn toàn** bên trong khe trống mà không chạm buổi nào:
     - Gọi `mid` là trung điểm của $[t_s, t_e]$ (trên ngày $d$ tương ứng):
       - Nếu `mid < 07:00` (rạng sáng, vd chạy bộ `05:30–06:45`): gán vào buổi **Sáng** ($j = 3d + 0$), cảnh báo `early_morning_mapped`.
       - Nếu `11:30 <= mid < 12:30` (nghỉ trưa lệch sáng): gán vào **Sáng** ($j = 3d + 0$), cảnh báo `lunch_gap_mapped`.
       - Nếu `12:30 <= mid <= 13:30` (nghỉ trưa lệch chiều): gán vào **Chiều** ($j = 3d + 1$), cảnh báo `lunch_gap_mapped`.

> **Kiểm chứng thực nghiệm trên toàn bộ 48 sự kiện `PREDICTED`:**
> - **Online có giờ cố định** (`id=38`: `19:00–20:30`, `id=114`: `20:00 + 2h`) $\to$ **Case D**, chiếm $a_{ij} = 1$ (buổi Tối) như bình thường và lên `session_grid` (kèm badge `Online`, `travel_min = 0`).
> - **Online không có giờ cố định / mở nhiều ngày** (`id=21`: 5 ngày, `id=60`: 7 ngày, hoặc sự kiện online có `start_datetime = None`) $\to$ **Case A**, $a_{ij} = 0\ \forall j$, **không fix vào lưới 7×3**, hiển thị riêng trong `flexible_events` (`online_flexible`).
> - **Offline ranh giới & nhiều ngày:** `id=19` (`08:30–12:00`) $\to$ chỉ Sáng; `id=6, 39` (`13:00–16:30`) và `id=100` (`12:00 + 2h`) $\to$ chỉ Chiều; `id=68` (Hội trại 2N1Đ T7–CN) $\to$ chiếm `j = 15..20`, tự động chặn trùng với `100` (`j=16`) và `99` (`j=18`); `id=27` (cuộc thi 18 ngày) $\to$ **Case B**, $a_{ij} = 0\ \forall j$ (`long_campaign`); `id=46, 62` (`00:00 → None`) $\to$ **Case C** (Sáng + warning).

### 2.4. Chuẩn hóa tham số `p_i`, `d_i`, `duration_i`, `C` và `exclusive_with`

- **Điểm dự kiến $p_i \ge 0$:** lấy từ `credit_estimate` (Module 6), **không** dùng `effective_points` (vốn đã cắt trần đơn lẻ trước khi gộp nhiều sự kiện):
  $$p_i = \begin{cases} 0 & \text{nếu } \texttt{not is\_credit\_eligible} \text{ hoặc } \texttt{is\_mandatory (nhóm P)} \\ 0.7 \cdot P_{\min, i} + 0.3 \cdot P_{\text{exp}, i} & \text{nếu } \texttt{source} == \texttt{rule\_fallback} \\ P_{\text{exp}, i} & \text{ngược lại (}\texttt{explicit} \text{ hoặc } \texttt{rule}\text{)} \end{cases}$$
  *(Thống nhất tuyệt đối với công thức thận trọng $P_{\text{use}}$ trong P6 [scoring.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/scoring.py)).*
- **Chi phí $d_i \ge 0$ (VNĐ):** lấy `event.fee_vnd`. Nếu `fee_vnd is None`, đặt $d_i = 0$ và gắn cờ `fee_unknown = True` (cảnh báo cho sinh viên kiểm tra lại lệ phí).
- **Thời lượng $\text{duration}_i$ (phút):**
  - Nếu `is_online_flexible == True` hoặc `is_long_campaign == True`: dùng `online_flexible_effort_min` (mặc định `60` phút).
  - Ngược lại: $\min\!\big((\text{ev\_end} - \text{ev\_start})\text{ tính bằng phút},\; \text{max\_duration\_cap\_min}\big)$ với `max_duration_cap_min = 480` phút (8 giờ, tránh sự kiện nhiều ngày làm nổ thang đo thời lượng).
- **Tập sự kiện cố định $C = C_{\text{user}} \cup C_{\text{mand}} \subseteq E$:**
  - **$C_{\text{user}}$ (sự kiện user đã xác nhận tham gia từ DB — `D-P7P-7`):** đọc trực tiếp từ bảng `event_subscription` của `drl_database.db` qua `fetch_user_subscriptions_from_db(user_id)` ([db_event_adapter.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/db_event_adapter.py#L175-L188)), lọc các dòng có `status IN ('registered', 'in_progress')` và chuyển `event_id` sang `f"db_{event_id}"` (không lấy `'done'` vì đã hoàn thành và tính vào `current_by_group`, không ép cứng `'interested'` vì mới chỉ quan tâm).
    - **Ngoại lệ khi đi qua P5 (`filter.py`):** truyền `confirmed_event_ids` vào `HardConstraintFilter.filter_candidates(...)`. Với các sự kiện thuộc `confirmed_event_ids`: (i) ở `F3 (expired)` **miễn kiểm `reg_end_datetime < reference_now`**, chỉ loại nếu sự kiện đã thực sự kết thúc (`ev_end <= reference_now`); (ii) **miễn lọc `F6 (over_budget)`** và **`F8 (no_credit_gain)`** để các sự kiện user đã đăng ký luôn đi qua được P5 vào tập $C_{\text{user}}$ của tuần.
    - Trong CP-SAT, $C_{\text{user}}$ **vẫn tính vào `K` và `B` bình thường**.
  - **$C_{\text{mand}}$ (sự kiện bắt buộc `6.4` SHCD):** nếu `auto_pin_mandatory == True`, $C_{\text{mand}} = \{ i \in E \mid \texttt{mandatory\_info.is\_mandatory} \}$. $C_{\text{mand}}$ được tự động khóa vào kế hoạch (chiếm buổi $a_{ij}$ nếu có giờ cố định), nhưng **MIỄN tính vào hạn mức `K` và ngân sách `B`**.
  - **Defensive Pre-Check (`D-P7P-7`):** Upstream đảm bảo $C_{\text{user}}$ hợp lệ, tuy nhiên Planner luôn kiểm tra trước khi gọi solver:
    1. Không có 2 sự kiện nào trong $C_{\text{user}} \cup C_{\text{mand}}$ trùng cùng buổi $j$ ($\sum_{i \in C} a_{ij} \le 1\ \forall j$).
    2. $|C_{\text{user}}| \le K$ *(miễn $C_{\text{mand}}$)*.
    3. $\sum_{i \in C_{\text{user}}} d_i \le B$ *(nếu $B$ không rỗng; miễn $C_{\text{mand}}$)*.
    4. Không có 2 sự kiện nào trong $C_{\text{user}} \cup C_{\text{mand}}$ thuộc cặp `exclusive_with` của `rubric.yaml`.
    Nếu bất kỳ điều kiện nào bị vi phạm $\to$ raise `PlannerValidationError` (API trả HTTP `400` kèm chi tiết cặp sự kiện/ngân sách vi phạm).
- **Cặp loại trừ rubric ($\mathcal{X}_{\text{excl}}$):** cặp $(i, k) \in E \times E$ mà `rubric_item_id` của $i$ và $k$ nằm trong trường `exclusive_with` của nhau theo `RubricCreditEngine`.

---

## §3. Mô hình Toán học CP-SAT (3 Tầng)

### 3.1. Bảng ký hiệu (khớp trực tiếp với bản draft)

| Ký hiệu | Miền giá trị / Kiểu | Ý nghĩa |
|---|---|---|
| $E$ | Tập chỉ số $\{0, \dots, n-1\}$ | Tập sự kiện vượt qua P5 và nằm trong khung 7 ngày. |
| $E_c$ | $E_c \subseteq E$ | Tập con các sự kiện thuộc nhóm điểm $c \in \mathcal{G} = \{\text{C1}, \text{C2}, \text{C3}, \text{C4}, \text{C5}\}$. |
| $C_{\text{user}}$ | $C_{\text{user}} \subseteq E$ | Tập sự kiện user đã xác nhận tham gia từ bảng `event_subscription` (`status IN ('registered', 'in_progress')`). |
| $C_{\text{mand}}$ | $C_{\text{mand}} \subseteq E$ | Tập sự kiện bắt buộc theo quy chế (`6.4` SHCD) nằm trong tuần (**miễn tính vào $K$ và $B$**). Đặt $C = C_{\text{user}} \cup C_{\text{mand}}$. |
| $J$ | $\{0, 1, \dots, 20\}$ | Tập 21 buổi cố định trong tuần (7 ngày × Sáng/Chiều/Tối). |
| $a_{ij}$ | $\{0, 1\}$ | `1` nếu sự kiện $i$ chiếm buổi $j$, ngược lại `0`. |
| $p_i$ | $\mathbb{R}_{\ge 0}$ | Điểm ĐRL dự kiến của sự kiện $i$ (trước khi cắt trần nhóm/tổng). |
| $d_i$ | $\mathbb{Z}_{\ge 0}$ | Chi phí tham gia sự kiện $i$ (VNĐ). |
| $R_c$ | $\mathbb{R}_{\ge 0}$ | **Trần điểm còn lại** của nhóm $c$: `remaining_cap_by_group[c] = max_c - current_c`. |
| $R_{\text{total}}$ | $\mathbb{R}_{\ge 0}$ | **Trần tổng điểm còn lại** của học kỳ: $\max(0,\; 100 - \text{current\_total})$. |
| $\text{Target}$ | $[0, R_{\text{total}}]$ | Mục tiêu điểm hiệu dụng cần kiếm thêm trong tuần: $\min(\text{raw\_target},\; R_{\text{total}})$ với $\text{raw\_target} = \text{weekly\_target}$ (hoặc $\max(0, S_{\text{target}} - S_{\text{curr}})$ nếu bỏ trống). |
| $K$ | $\mathbb{Z}_{\ge 0}$ | Số lượng hoạt động tối đa cho **Core Plan** trong tuần (bao gồm online và $C_{\text{user}}$; **miễn** $C_{\text{mand}}$). |
| $K_{\text{opt}}$ | $\mathbb{Z}_{\ge 0}$ | Số lượng sự kiện tối đa được gợi ý thêm ở **Optional** (mặc định `2`, cho phép tổng vượt nhẹ $K$ lên tối đa $|\text{Core} \setminus C_{\text{mand}}| + K_{\text{opt}} \le K + K_{\text{opt}}$). |
| $B$ | $\mathbb{Z}_{\ge 0}$ (hoặc $\infty$) | Ngân sách tối đa của tuần (VNĐ), áp cứng chung cho `(Core ∪ Optional) \ C_mand`. |
| $x_i$ | $\{0, 1\}$ **(Biến quyết định)** | `1` nếu chọn tham gia sự kiện $i$, `0` nếu không chọn. |
| $g_c$ | $[0, R_c]$ **(Biến phụ)** | Điểm thực nhận tăng thêm ở nhóm $c \in \mathcal{G}$ sau khi áp trần nhóm. |
| $G$ | $[0, R_{\text{total}}]$ **(Biến phụ)** | Tổng điểm ĐRL thực nhận tăng thêm của kế hoạch sau khi áp trần tổng 100. |

### 3.2. Danh sách Biến & Hệ ràng buộc cốt lõi ($\mathcal{F}_{\text{base}}$)

Tổng cộng mô hình CP-SAT gồm **$n + 12$ biến nguyên/nhị phân**:
- `x[i]` $\in \{0, 1\}$ (`n` biến `NewBoolVar`),
- `raw[c]` $\in [0, \sum_{i \in E_c} P_i]$ (`5` biến `NewIntVar`), `g[c]` $\in [0, R_c^{\text{int}}]$ (`5` biến `NewIntVar`),
- `sum_g` $\in [0, \sum_{c} R_c^{\text{int}}]$ (`1` biến `NewIntVar`), `G` $\in [0, R_{\text{total}}^{\text{int}}]$ (`1` biến `NewIntVar`).

Áp dụng cho **Step 1 (Feasibility)** và **Step 2 (Core Plan)**:

- **`(C1)` Sự kiện cố định ($C = C_{\text{user}} \cup C_{\text{mand}}$):**
  $$x_i \in \{0, 1\} \quad \forall i \in E, \qquad x_i = 1 \quad \forall i \in C_{\text{user}} \cup C_{\text{mand}}$$
- **`(C2)` Không trùng buổi (21 buổi cố định — áp dụng cho mọi $i \in E$, kể cả $C_{\text{mand}}$):**
  $$\sum_{i \in E} a_{ij} \cdot x_i \le 1 \quad \forall j \in \{0, \dots, 20\}$$
- **`(C3)` Loại trừ theo quy chế rubric (`exclusive_with`, nếu có):**
  $$x_i + x_k \le 1 \quad \forall (i, k) \in \mathcal{X}_{\text{excl}}$$
- **`(C4)` Trần điểm từng nhóm $c \in \mathcal{G}$ (chính xác, không lỏng khi minimize):**
  $$\text{raw}_c = \sum_{i \in E_c} p_i \cdot x_i, \qquad g_c = \min\!\big(R_c,\; \text{raw}_c\big) \quad \forall c \in \mathcal{G}$$
- **`(C5)` Trần tổng điểm 100:**
  $$\text{sum\_g} = \sum_{c \in \mathcal{G}} g_c, \qquad G = \min\!\big(R_{\text{total}},\; \text{sum\_g}\big)$$
- **`(C6)` Giới hạn số lượng hoạt động tuần cho Core Plan (bao gồm online và $C_{\text{user}}$, miễn $C_{\text{mand}}$ — `D-P7P-7`):**
  $$\sum_{i \in E \setminus C_{\text{mand}}} x_i \le K$$
- **`(C7)` Giới hạn ngân sách tuần (nếu $B$ không rỗng; bao gồm $C_{\text{user}}$, miễn $C_{\text{mand}}$ — `D-P7P-7`):**
  $$\sum_{i \in E \setminus C_{\text{mand}}} d_i \cdot x_i \le B$$

> **Nguyên hóa cho OR-Tools CP-SAT:**
> Vì CP-SAT chỉ hỗ trợ biến và hệ số nguyên (`int`), toàn bộ đại lượng điểm được scale bởi hằng số `SCALE_PTS = 100` (hỗ trợ chính xác đến `0.01` điểm, vd `p_i = 2.5 → P_i = 250`, `R_c → round(R_c * 100)`), và mọi trọng số hàm mục tiêu chuẩn hóa `[0, 1]` được scale bởi `SCALE_OBJ = 10_000`.
> Ràng buộc trần điểm cài đặt trực tiếp bằng hàm gốc của CP-SAT:
> ```python
> raw_c = model.NewIntVar(0, sum(P_i for i in E_c), f"raw_{c}")
> model.Add(raw_c == sum(P_i * x[i] for i in E_c))
> g[c] = model.NewIntVar(0, R_c_int, f"g_{c}")
> model.AddMinEquality(g[c], [R_c_int, raw_c])
>
> sum_g = model.NewIntVar(0, sum(R_c_int.values()), "sum_g")
> model.Add(sum_g == sum(g[c] for c in GROUPS))
> G = model.NewIntVar(0, R_total_int, "G")
> model.AddMinEquality(G, [R_total_int, sum_g])
> ```

### 3.3. Tầng 1 — Kiểm tra khả thi & Tìm trần điểm (`Step 1: Feasibility / Max Gain`)

- **Chuẩn hóa mục tiêu theo trần 100đ (`D-P7P-5`):**
  - Tính `raw_target = max(0.0, weekly_target)` (hoặc `max(0.0, target_total - current_total)` nếu bỏ trống).
  - Nếu `raw_target > R_total`: kẹp $\text{Target} = R_{\text{total}}$ (`target_capped_by_total = True`) và thêm cảnh báo `target_capped_by_remaining_total` (*"Mục tiêu tuần vượt trần 100 điểm quy chế, đã tự điều chỉnh về R_total"*). Ngược lại $\text{Target} = \text{raw\_target}$.
- **Mô hình:** Giải trên $\mathcal{F}_{\text{base}}$ với hàm mục tiêu:
  $$\max \; G$$
- **Kết quả:** Thu được giá trị điểm tối đa khả thi trong tuần là $G^* \in [0, R_{\text{total}}]$.
- **Phân nhánh (`possible?`):**
  - Đặt `is_target_feasible = (G* >= Target)` (so sánh trên đơn vị đã scale nguyên `G_star_int >= Target_int`).
  - Đặt mục tiêu hiệu dụng cho Step 2:
    $$T_{\text{eff}} = \min(\text{Target},\; G^*)$$
- **Trường hợp biên:**
  - Nếu $E = \emptyset$: kết thúc sớm, trả `status = "empty_pool"`, `core_events = []`, `optional_events = []`.
  - Nếu $\text{Target} == 0$: `is_target_feasible = True`, $T_{\text{eff}} = 0$ (không cần chạy CP-SAT cho Step 1; Step 2 trả trực tiếp $\text{Core} = C$, chuyển thẳng sang Step 3 để gợi ý `Optional`).

### 3.4. Tầng 2 — Kế hoạch cốt lõi (`Step 2: Core Plan`)

- **Khi nào chạy:** Luôn chạy cho **cả hai nhánh** (`True` lẫn `False`, theo `D-P7P-10`) để đảm bảo kể cả khi không đủ sự kiện đạt `Target`, tổ hợp đạt $G^*$ điểm vẫn là tổ hợp tối ưu nhất theo chế độ user chọn (thay vì chọn ngẫu nhiên).
- **Ràng buộc:** Hệ $\mathcal{F}_{\text{base}}$ (`(C1)–(C7)`) + bổ sung ràng buộc mục tiêu **`(C8)`**:
  $$G \ge T_{\text{eff}}$$
- **Hàm mục tiêu thống nhất:**
  $$\min \; \sum_{i \in E} \text{cost}_i^{(\text{mode})} \cdot x_i \qquad \text{với } \text{cost}_i^{(\text{mode})} > 0\ (\forall i \in E)$$

#### Công thức chi phí $\text{cost}_i^{(\text{mode})}$ cho 3 chế độ

Tái sử dụng trực tiếp các tín hiệu chuẩn hóa $[0, 1]$ đã có từ P6 & Module 4:
- $\text{Int}_i = \text{Interest}_i \in [0, 1]$ (P6 Clipped Min-Max E5 cosine).
- $\text{Fit}_i = \text{Fit}_i \in [0, 1]$ (Module 4 `compute_fit`, đã gồm di chuyển, độ thoáng TKB `slack`, khung giờ ưa thích `pref_hours`, áp lực tuần thi `exam_week`).
- **Nỗ lực thời gian chuẩn hóa** $\tilde{e}_i \in [0, 1]$:
  $$\tilde{e}_i = \text{clip}\!\left(\frac{\text{duration}_i + 2 \cdot \text{travel\_min}_i}{T_{\text{ref}}},\; 0,\; 1\right) \qquad (\text{mặc định } T_{\text{ref}} = 240\text{ phút})$$
  *(Nhân 2 cho `travel_min` vì tính cả chiều đi và chiều về; sự kiện online có `travel_min = 0` nên có $\tilde{e}_i$ rất thấp.)*
- **Sàn dương tối thiểu** $\varepsilon = 0.05 > 0$: đảm bảo $\text{cost}_i > 0$ ngặt cho mọi sự kiện, ngăn solver thêm sự kiện không đóng góp điểm vào Core Plan; đồng thời tạo ưu tiên nhẹ cho phương án ít sự kiện hơn khi mọi yếu tố khác bằng nhau.
- **Trọng số điểm hiệu dụng cho mode có trọng số điểm:** $p_i^{\text{eff\_w}} = \max(1.0,\; p_i)$ (để sự kiện $p_i = 0$ ngoài $C$ vẫn có cost dương và không làm triệt tiêu biểu thức).

| Chế độ (`mode`) | Công thức $\text{cost}_i^{(\text{mode})}$ | Hành vi tối ưu & Lý do thiết kế |
|---|---|---|
| **`fast`** *(Nhanh gọn)* | $\varepsilon + 0.65\,\tilde{e}_i + 0.35\,(1 - \text{Fit}_i)$ | Tối thiểu hóa tổng thời gian tham gia + thời gian đi lại + độ bất tiện lịch (tuần thi, sát tiết học). Ưu tiên mạnh sự kiện online, ngắn, gần cơ sở và ít sự kiện nhất để đạt $T_{\text{eff}}$. |
| **`interest`** *(Sở thích)* | $\varepsilon + p_i^{\text{eff\_w}} \cdot \Big(0.85\,(1 - \text{Int}_i) + 0.15\,(1 - \text{Fit}_i)\Big)$ | **Tránh bẫy per-event vs per-point:** nếu chỉ dùng $(1 - \text{Int}_i)$ không nhân $p_i$, 1 sự kiện 10đ chán (`Int = 0.5`, cost `0.55`) sẽ thắng 2 sự kiện 5đ hấp dẫn (`Int = 0.7`, tổng cost `0.70`). Khi nhân $p_i$, 1 sự kiện 10đ có cost $\approx 5.0$ còn 2 sự kiện 5đ chỉ có cost $\approx 3.0$, đảm bảo chọn tập có **độ thích trung bình trên mỗi điểm ĐRL cao nhất**. |
| **`balanced`** *(Cân bằng)* | $\varepsilon + p_i^{\text{eff\_w}} \cdot \Big(0.45\,(1 - \text{Int}_i) + 0.35\,(1 - \text{Fit}_i) + 0.20\,\tilde{e}_i\Big)$ | Cân bằng đồng thời sở thích, độ hợp TKB/tuần thi và tổng công sức thời gian bỏ ra. *(Tùy chọn `use_profile_weights_in_balanced: true` cho phép thay tỷ lệ `0.45 / 0.35` theo tỷ số chuẩn hóa của `w2_interest / w3_fit` từ hồ sơ P4 của user.)* |

- **Tie-breaker tất định (Deterministic Tie-Break):** cộng thêm một lượng cực nhỏ vào hệ số mục tiêu nguyên theo `(1 - Urgency_i)` (tối đa `<= 5` đơn vị trên thang `SCALE_OBJ = 10_000`) để khi 2 tổ hợp có chi phí bằng nhau tuyệt đối, solver ưu tiên sự kiện sắp hết hạn đăng ký trước.
- **Đầu ra Step 2:** Tập $\text{Core} = \{ i \in E \mid x_i^* = 1 \}$, cùng điểm thực nhận $G_{\text{core}}$ và $g_{c,\text{core}}$.
- **Điều kiện dừng sớm:**
  - Nếu `is_target_feasible == False` ($G^* < \text{Target}$): **Dừng tại đây** (không chạy Step 3), trả về `status = "partial_target"`, `core_events = Core`, `optional_events = []`, `shortfall_points = Target - G_core`.

### 3.5. Tầng 3 — Kế hoạch mở rộng (`Step 3: Optional`)

- **Khi nào chạy:** Khi `is_target_feasible == True` và còn ít nhất 1 ứng viên $i \in E \setminus \text{Core}$ không trùng buổi với $\text{Core}$.
- **Hệ ràng buộc ($\mathcal{F}_{\text{opt}}$):**
  1. **Giữ nguyên `(C1)` và bổ sung `(C1')` — Bảo toàn tuyệt đối mọi hoạt động cố định `C` và khóa cứng toàn bộ `Core Plan`:**
     $$x_i = 1 \quad \forall i \in C \qquad \text{VÀ} \qquad x_i = 1 \quad \forall i \in \text{Core}$$
     *(Vì $C \subseteq \text{Core}$ do Step 2 tuân thủ `(C1)`, viết gộp là $x_i = 1\ (\forall i \in C \cup \text{Core})$. Mọi hoạt động user đã lưu trước và sự kiện bắt buộc `6.4` đều giữ nguyên `tier = "pinned" / "mandatory"` trong kết quả, tuyệt đối không bị mất hay ghi đè ở Step 3.)*
  2. **Giữ nguyên `(C2)` — Không trùng buổi trên toàn bộ `Core ∪ Optional` (`D-P7P-9`):**
     $$\sum_{i \in E} a_{ij} \cdot x_i \le 1 \quad \forall j \in \{0, \dots, 20\}$$
  3. **Giữ nguyên `(C3)` — Loại trừ rubric (`exclusive_with`):**
     $$x_i + x_k \le 1 \quad \forall (i, k) \in \mathcal{X}_{\text{excl}}$$
  4. **Giữ nguyên `(C4), (C5)` — Trần điểm 2 tầng (chặn trần quy chế $R_{\text{total}}$, KHÔNG chặn ở `Target`):**
     $$g_c = \min\!\left(R_c,\; \sum_{i \in E_c} p_i \cdot x_i\right), \qquad G = \min\!\left(R_{\text{total}},\; \sum_{c \in \mathcal{G}} g_c\right)$$
  5. **Giữ nguyên `(C7)` — Ngân sách chung áp cứng (`D-P7P-7`, `D-P7P-8`):**
     $$\sum_{i \in E \setminus C_{\text{mand}}} d_i \cdot x_i \le B \qquad \text{(nếu } B \text{ không rỗng)}$$
  6. **Bỏ `(C6)` và thêm `(C9)` — Giới hạn số lượng Optional (cho phép tổng vượt nhẹ `K`, `D-P7P-8`):**
     $$\sum_{i \in E \setminus \text{Core}} x_i \le K_{\text{opt}} \qquad (\text{mặc định } K_{\text{opt}} = 2)$$
     *(Như vậy $|\text{(Core} \cup \text{Optional)} \setminus C_{\text{mand}}| \le |\text{Core} \setminus C_{\text{mand}}| + K_{\text{opt}} \le K + K_{\text{opt}}$.)*

- **Hàm mục tiêu với ngưỡng kỳ vọng (Hurdle $\theta$ — `D-P7P-12`):**
  Đặt độ phù hợp đơn lẻ của mỗi sự kiện (không gồm `Gain` để tránh tính trùng với $G - G_{\text{core}}$):
  $$u_i = 0.60 \cdot \text{Int}_i + 0.40 \cdot \text{Fit}_i \in [0, 1]$$
  Giải bài toán tối đa hóa:
  $$\max \; \alpha_{\text{opt}} \cdot \frac{G - G_{\text{core}}}{P_{\text{ref}}} \;+\; \sum_{i \in E \setminus \text{Core}} \big(u_i - \theta\big) \cdot x_i$$
  với tham số mặc định: $\alpha_{\text{opt}} = 0.40$, $P_{\text{ref}} = 10.0$ (khớp `scoring.gain.p_ref` trong [recommendation_config.yaml](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/configs/recommendation_config.yaml#L163)), và ngưỡng kỳ vọng $\theta = 0.60$.
  Khi nguyên hóa trong CP-SAT (`SCALE_PTS = 100`, `SCALE_OBJ = 10_000`):
  $$\text{coef\_G} = \text{round}\!\left(\frac{\text{SCALE\_OBJ} \cdot \alpha_{\text{opt}}}{\text{SCALE\_PTS} \cdot P_{\text{ref}}}\right) = 4, \qquad \text{net\_u\_int}[i] = \text{round}\big((u_i - \theta) \times 10\,000\big)$$
  $$\max \; \text{coef\_G} \cdot \big(G_{\text{int}} - G_{\text{core,int}}\big) + \sum_{i \in E \setminus \text{Core}} \text{net\_u\_int}[i] \cdot x_i$$

  > **Minh họa tác dụng của ngưỡng $\theta = 0.60$:**
  > - *Sự kiện A* (`Int = 0.85, Fit = 0.80` $\Rightarrow u_A = 0.83$, cộng thêm `4đ` vượt target): $4 \times 400 + 2300 = +3900$ (`+0.39 > 0`) $\Rightarrow$ **Được chọn vào Optional**.
  > - *Sự kiện B* (`Int = 0.25, Fit = 0.40` $\Rightarrow u_B = 0.31$, cộng thêm `3đ`): $4 \times 300 - 2900 = -1700$ (`-0.17 < 0`) $\Rightarrow$ **Bị từ chối** dù vẫn rảnh lịch và còn tiền.
  > - *Sự kiện C* (`Int = 0.90, Fit = 0.90` $\Rightarrow u_C = 0.90$, qua được P5 vì trước khi lập lịch vẫn còn dư trần, nhưng sau khi chọn `Core Plan` đã chạm trần nhóm/tổng 100đ nên $\Delta G = 0$): $0 + 3000 = +3000$ (`+0.30 > 0`) $\Rightarrow$ Vẫn được gợi ý nếu user có sở thích cực khớp và rất tiện đi.

- **Đầu ra Step 3:** Tập $\text{Optional} = \{ i \in E \setminus \text{Core} \mid x_i^* = 1 \}$, trả `status = "optimal"`.

#### Bảng đối chiếu nhanh 3 tầng CP-SAT

| Tầng | Ràng buộc áp dụng | Hàm mục tiêu (CP-SAT nguyên) | Kết quả & Nhánh tiếp theo |
|---|---|---|---|
| **Step 1 · Feasibility** | `(C1), (C2), (C3), (C4), (C5), (C6), (C7)` | `Maximize(G)` | $G^*_{\text{int}}$, $T_{\text{eff}}^{\text{int}} = \min(\text{Target}^{\text{int}}, G^*_{\text{int}})$ |
| **Step 2 · Core Plan** | `(C1)–(C7)` + **`(C8)`** ($G \ge T_{\text{eff}}$) | `Minimize(Σ cost_int[i] * x[i])` | Tập `Core` (luôn chứa `C`). Nếu $G^* < \text{Target}$ $\to$ dừng (`partial_target`). |
| **Step 3 · Optional** | **`(C1)` + `(C1')`** ($x_i = 1\ \forall i \in C \cup \text{Core}$), `(C2)–(C5)`, `(C7)`, **`(C9)`** (bỏ `(C6)`) | `Maximize(coef_G*(G - G_core_int) + Σ net_u_int[i]*x[i])` | Tập `Optional` ($\le K_{\text{opt}}$, `status = "optimal"`). |

### 3.6. Hậu kiểm số liệu với Module 6 (Post-Verification)

Sau khi có hai tập `Core` và `Optional`, Planner chạy lại đánh giá trực tiếp bằng công thức trần nhóm/tổng của Module 6 (`RubricCreditEngine`) để xuất `metrics_core` và `metrics_total`:
- `points_gained_by_group`: `{C1..C5}` (điểm tăng thêm thực nhận từng nhóm)
- `total_points_gained`: tổng điểm thực nhận thêm ($G$)
- `projected_total_score`: $\min(100,\; S_{\text{curr}} + G)$
- `total_fee_vnd`, `total_duration_min`, `total_travel_min`, `sessions_used_count`

Đảm bảo bất biến số học: $|G_{\text{solver}} - G_{\text{module6}}| \le 0.01$ (chỉ sai số làm tròn của `SCALE_PTS = 100`).

---

## §4. Thuật toán Greedy Fallback (Khi thiếu `ortools` hoặc Timeout)

Để tuân thủ yêu cầu chịu lỗi của [module3_implementation_roadmap.md](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/docs/module3_implementation_roadmap.md#L324), hệ thống tự động kích hoạt **Deterministic Greedy Fallback** khi:
- `ortools.sat.python.cp_model` chưa được cài đặt (`solver_status = "fallback_no_ortools"`), hoặc
- CP-SAT không tìm được nghiệm khả thi trong `max_time_seconds = 1.0` ở bất kỳ tầng nào (`solver_status = "fallback_timeout"`).

**Quy trình 3 bước tất định của Greedy Fallback (2 chiến lược cho Core Plan):**

1. **Khởi tạo trạng thái từ $C = C_{\text{user}} \cup C_{\text{mand}}$:**
   - Tập đã chọn $S \leftarrow C$; cập nhật mảng buổi đã chiếm `used_sessions[0..20]` (tính cả $C_{\text{mand}}$), số sự kiện thường đã dùng `reg_count = |C_user|`, ngân sách đã dùng `used_budget = Σ_{i ∈ C_user} d_i` *(miễn $C_{\text{mand}}$)*, trần còn lại từng nhóm `rem_group[c]`, trần tổng còn lại `rem_total`, và tập mục `used_rubric_items` (để kiểm `exclusive_with`).
   - Đặt hàm tính điểm tăng thêm biên khi thêm ứng viên $i$:
     $$\Delta g(i \mid S) = \min\!\big(\text{rem\_total},\; \text{rem\_group}[c_i],\; p_i\big)$$
2. **Bước Core Plan (chạy song song 2 chiến lược để không bỏ lỡ nghiệm tối đa điểm ở nhánh `partial_target`):**
   - **Chiến lược A (Hiệu quả theo chế độ — ưu tiên khi đạt `Target`):** lặp khi `reg_count < K` và `G(S_A) < Target`, lọc ứng viên $i \in E \setminus S_A$ hợp lệ (không trùng `used_sessions`, `used_budget + d_i <= B`, không vi phạm `exclusive_with`, và $\Delta g(i \mid S_A) > 0$), chọn $i^* = \arg\max \frac{\Delta g(i \mid S_A)}{\text{cost}_i^{(\text{mode})}}$ (tie-break theo `(Urgency_i, -event_id)`).
   - **Chiến lược B (Max-Gain Greedy — chỉ cần xét khi Chiến lược A chưa đạt `Target`):** lặp từ trạng thái khởi tạo $C$ khi `reg_count < K` và `G(S_B) < Target`, chọn ứng viên hợp lệ tối đa hóa $(\Delta g(i \mid S_B),\; -\text{cost}_i^{(\text{mode})},\; \text{Urgency}_i,\; -\text{event\_id})$.
   - **Chọn nghiệm `Core`:**
     - Nếu Chiến lược A đạt `Target`: chọn $S_A$ (`is_target_feasible = True`).
     - Ngược lại, nếu Chiến lược B đạt `Target`: chọn $S_B$ (`is_target_feasible = True`).
     - Ngược lại (cả 2 đều chưa đạt `Target` $\to$ `is_target_feasible = False`): chọn tổ hợp có $G$ lớn hơn (nếu bằng $G$, chọn tổng `cost` nhỏ hơn) rồi dừng và trả `status = "partial_target"`.
3. **Bước Optional (khi `is_target_feasible == True`, lặp tối đa $K_{\text{opt}}$ lần):**
   - Khởi tạo từ trạng thái cuối của `Core`; lọc ứng viên $i \in E \setminus S$ hợp lệ (không trùng `used_sessions`, `used_budget + d_i <= B`, không vi phạm `exclusive_with`).
   - Tính lợi ích ròng:
     $$\text{net\_opt}(i \mid S) = \alpha_{\text{opt}} \cdot \frac{\Delta g(i \mid S)}{P_{\text{ref}}} + \big(u_i - \theta\big)$$
   - Chọn $i^* = \arg\max \text{net\_opt}(i \mid S)$. Nếu $\text{net\_opt}(i^* \mid S) \le 0$ $\to$ **dừng ngay**; ngược lại thêm $i^*$ vào `Optional` và $S$, cập nhật trạng thái rồi lặp tiếp.

---

## §5. Kiến trúc Module & Hợp đồng Dữ liệu (I/O Contract)

File triển khai chính: **`src/recommendation/planner.py`** (export qua [\_\_init\_\_.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/__init__.py)).

### 5.1. Dataclasses chính

```python
VALID_PLANNER_MODES = ("fast", "interest", "balanced")
VALID_SESSION_NAMES = ("morning", "afternoon", "evening")


@dataclass(frozen=True)
class PlannerConfig:
    enabled: bool = True
    default_mode: str = "balanced"
    default_max_events_k: int = 4
    default_k_opt: int = 2
    default_event_duration_min: int = 120
    max_duration_cap_min: int = 480
    effort_ref_min: float = 240.0
    cost_epsilon: float = 0.05
    auto_pin_mandatory: bool = True
    async_online_multiday_no_session_block: bool = True
    async_online_max_hours: float = 6.0
    online_flexible_effort_min: int = 60
    long_campaign_max_days: int = 3
    date_only_fallback_slot: str = "morning"
    lunch_gap_split_hour: float = 12.5
    session_bounds: Dict[str, Tuple[float, float]] = field(
        default_factory=lambda: {
            "morning": (7.0, 11.5),
            "afternoon": (13.5, 17.5),
            "evening": (17.5, 24.0),
        }
    )
    fast_weights: Tuple[float, float] = (0.65, 0.35)          # (effort, 1-fit)
    interest_weights: Tuple[float, float] = (0.85, 0.15)      # (1-interest, 1-fit)
    balanced_weights: Tuple[float, float, float] = (0.45, 0.35, 0.20)  # (1-int, 1-fit, effort)
    use_profile_weights_in_balanced: bool = False
    optional_alpha_gain: float = 0.40
    optional_p_ref: float = 10.0
    optional_suitability_weights: Tuple[float, float] = (0.60, 0.40)   # (interest, fit)
    optional_hurdle_theta: float = 0.60
    scale_points: int = 100
    scale_objective: int = 10_000
    max_time_seconds: float = 1.0
    prefer_cpsat: bool = True


@dataclass(frozen=True)
class PlannerRequest:
    week_start: Optional[str] = None          # ISO date/datetime; None -> Thứ 2 của reference_now
    weekly_target: Optional[float] = None     # None -> max(0, target_total - current_total)
    mode: str = "balanced"                    # "fast" | "interest" | "balanced"
    max_events_k: int = 4                     # K cho Core Plan (bao gồm online & C_user; miễn 6.4)
    max_optional_k: Optional[int] = None      # K_opt; None -> lấy default_k_opt
    max_budget_vnd: Optional[int] = None      # B áp cứng chung (Core ∪ Optional) \ C_mand; None -> không giới hạn
    confirmed_event_ids: List[str] = field(default_factory=list)  # Nạp từ DB event_subscription (status IN ('registered','in_progress'))
    reference_now: Optional[str] = None


@dataclass(frozen=True)
class PlannedEventItem:
    event_id: str
    title: str
    tier: str                                 # "pinned" | "mandatory" | "core" | "optional"
    rubric_item_id: Optional[str]
    parent_group_id: Optional[str]
    expected_points: float                    # p_i đưa vào CP-SAT
    marginal_effective_points: float          # điểm thực nhận đóng góp (trên thứ tự hiển thị)
    fee_vnd: int
    fee_unknown: bool
    online_mode: Optional[str]
    display_track: str                        # "fixed_schedule" | "online_flexible" | "long_campaign"
    is_online_flexible: bool                  # True nếu online không có giờ cố định (a_ij = 0 ∀ j)
    is_long_campaign: bool                    # True nếu chiến dịch >= 3 ngày (a_ij = 0 ∀ j)
    start_datetime: Optional[str]
    end_datetime: Optional[str]
    duration_min: int
    estimated_travel_min: int
    sessions: List[int]                       # danh sách chỉ số buổi j ∈ 0..20
    session_labels: List[str]                 # vd ["T4 · Chiều (18/11)"]
    interest: float
    fit: float
    urgency: float
    mode_cost: float
    optional_net_utility: Optional[float] = None
    warnings: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class PlanMetrics:
    event_count: int
    online_count: int
    offline_count: int
    sessions_used_count: int
    total_points_gained: float
    points_gained_by_group: Dict[str, float]
    projected_by_group: Dict[str, float]
    projected_total_score: float
    total_fee_vnd: int
    remaining_budget_vnd: Optional[int]
    total_duration_min: int
    total_travel_min: int
    avg_interest: float
    avg_fit: float


@dataclass
class PlannerResult:
    status: str                               # "optimal" | "partial_target" | "empty_pool"
    is_target_feasible: bool
    mode: str
    week_start: str
    week_end: str
    raw_target_points: float                  # Target gốc user nhập (hoặc thiếu học kỳ) trước khi kẹp R_total
    target_points: float                      # Target hiệu dụng sau khi kẹp min(raw_target, R_total)
    target_capped_by_total: bool              # True nếu raw_target > R_total
    target_source: str                        # "weekly_target" | "semester_shortfall"
    max_achievable_points: float              # G* từ Step 1
    shortfall_points: float                   # max(0, target_points - G_core)
    constraints_applied: Dict[str, Any]       # {K, K_opt, B, R_c, R_total, confirmed_ids, mandatory_ids}
    core_events: List[PlannedEventItem]       # sắp theo: tier (mandatory -> pinned -> core), start_datetime asc (flexible cuối), event_id
    optional_events: List[PlannedEventItem]   # sắp theo: optional_net_utility desc, start_datetime asc, event_id
    session_grid: Dict[str, Dict[str, Optional[Dict[str, str]]]]  # Lưới 7x3: {YYYY-MM-DD: {morning/afternoon/evening: {"event_id": str, "tier": str} | None}}
    flexible_events: List[PlannedEventItem]            # Khu vực trình bày riêng (a_ij = 0 ∀ j): online_flexible + long_campaign (không fix vào lưới 7x3)
    metrics_core: PlanMetrics
    metrics_total: PlanMetrics                # tổng hợp Core ∪ Optional
    excluded_from_week: List[Dict[str, Any]]  # [{event_id, title, reason_code, detail}]
    warnings: List[str]
    solver_info: Dict[str, Any]               # {backend, status_step1..3, solve_ms, candidate_count}

    def to_dict(self) -> Dict[str, Any]: ...
```

> **Quy tắc sắp xếp tất định & tính `marginal_effective_points` (`D-P7P-15`):**
> - **`core_events`**: sắp tăng dần theo khóa `(tier_rank, start_sort_key, event_id)` với `tier_rank = {"mandatory": 0, "pinned": 1, "core": 2}` và `start_sort_key = (0, ev_start)` nếu có giờ cố định, `(1, MAX_DT)` nếu là sự kiện linh hoạt thiếu `start_datetime`.
> - **`optional_events`**: sắp theo khóa `(-optional_net_utility, start_sort_key, event_id)`.
> - **`marginal_effective_points`**: tính tuần tự lần lượt qua `core_events` rồi tiếp tục qua `optional_events` (duy trì `rem_group[c]` và `rem_total` giảm dần), đảm bảo tổng `marginal_effective_points` của `core_events` bằng chính xác `metrics_core.total_points_gained` và tổng toàn bộ bằng chính xác `metrics_total.total_points_gained`.

### 5.2. Public API của `WeeklySchedulePlanner`

```python
class PlannerValidationError(ValueError):
    """Raised when pre-pinned set C or request parameters violate hard preconditions."""
    def __init__(self, message: str, violations: List[Dict[str, Any]]) -> None: ...


class WeeklySchedulePlanner:
    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        credit_engine: Optional[RubricCreditEngine] = None,
    ) -> None: ...

    def plan(
        self,
        scored_candidates: Sequence[ScoredCandidate],
        *,
        shortfall: GroupShortfall,
        request: PlannerRequest,
        profile_weights: Optional[ScoringWeights] = None,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> PlannerResult: ...
```

---

## §6. Bổ sung cấu hình (`configs/recommendation_config.yaml`)

Bổ sung nhánh `planner` ngay dưới `selection:` trong [recommendation_config.yaml](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/configs/recommendation_config.yaml#L195):

```yaml
selection:
  mmr:
    # ... giữ nguyên cấu hình MMR hiện có ...
  planner:
    enabled: true
    default_mode: "balanced"                  # "fast" | "interest" | "balanced"
    default_max_events_k: 4                   # Hạn mức K mặc định cho Core Plan trong 1 tuần
    default_k_opt: 2                          # Số gợi ý Optional tối đa (được vượt nhẹ K)
    default_event_duration_min: 120           # Khớp schedule.default_event_duration_min (Module 4)
    max_duration_cap_min: 480                 # Trần thời lượng (8h) tránh event nhiều ngày làm lệch effort
    effort_ref_min: 240.0                     # Mốc chuẩn hóa thời gian (4h = 1.0)
    cost_epsilon: 0.05                        # Sàn dương tối thiểu > 0 để Core Plan không thừa event
    auto_pin_mandatory: true                  # Tự đưa sự kiện bắt buộc (6.4 SHCD) trong tuần vào C
    async_online_multiday_no_session_block: true
    async_online_max_hours: 6.0
    online_flexible_effort_min: 60            # Thời lượng hiệu dụng cho online không giờ cố định / long_campaign
    long_campaign_max_days: 3                 # >= 3 ngày (vd cuộc thi 18 ngày) không khóa buổi
    date_only_fallback_slot: "morning"        # Fallback khi event có start = 00:00:00 và thiếu end
    lunch_gap_split_hour: 12.5                # Mốc chia khe nghỉ trưa [11:30, 13:30) về Sáng/Chiều
    session_bounds:
      morning: [7.0, 11.5]                    # Sáng: 07:00 – 11:30
      afternoon: [13.5, 17.5]                 # Chiều: 13:30 – 17:30
      evening: [17.5, 24.0]                   # Tối: sau 17:30
    mode_weights:
      fast:
        effort: 0.65
        disfit: 0.35
      interest:
        disinterest: 0.85
        disfit: 0.15
      balanced:
        disinterest: 0.45
        disfit: 0.35
        effort: 0.20
        use_profile_weights: false
    optional:
      alpha_gain: 0.40
      p_ref: 10.0                             # Khớp scoring.gain.p_ref
      suitability_interest_weight: 0.60
      suitability_fit_weight: 0.40
      hurdle_theta: 0.60                      # Ngưỡng tối thiểu để "thực sự phù hợp để đi"
    solver:
      prefer_cpsat: true
      max_time_seconds: 1.0                   # Timeout mỗi tầng CP-SAT trước khi fallback Greedy
      scale_points: 100
      scale_objective: 10000
```

| Tham số | Giá trị mặc định | Căn cứ chọn |
|---|---|---|
| `default_max_events_k` / `default_k_opt` | `4` / `2` | Thực tế 1 tuần cao điểm trên `drl_database.db` có `4–15` sự kiện; sinh viên thường tham gia `2–4` sự kiện/tuần và cần tối đa `2` gợi ý phụ để không rối mắt. |
| `effort_ref_min` | `240.0` | Một buổi offline dài 2–3h + 2 lượt di chuyển 30–45p ≈ 3.5–4.5h (`210–270` phút) $\to$ chuẩn hóa `240` phút về `1.0`. |
| `cost_epsilon` | `0.05` | Đủ nhỏ để không lấn át chênh lệch `Interest`/`Fit`, nhưng đủ lớn để chặn tuyệt đối sự kiện 0-cost dư thừa. |
| `optional.hurdle_theta` | `0.60` | Trên tập ứng viên thực đo ở `docs/p8_explain_design.md §1` (median `Interest = 0.583`, median `Fit = 0.835`), $\theta = 0.60$ lọc bỏ các sự kiện yếu và chỉ giữ nhóm trên trung bình khá hoặc có điểm cộng thêm rõ rệt. |
| `solver.scale_points` / `scale_objective` | `100` / `10000` | Đủ chính xác tới `0.01` điểm ĐRL và `1e-4` điểm mục tiêu, tránh tràn số nguyên 64-bit trong CP-SAT. |

---

## §7. Hợp đồng API Backend (`app.py`) & Pipeline (`pipeline.py`)

### 7.1. Tích hợp `src/recommendation/pipeline.py` & `src/recommendation/filter.py`

1. **Mở rộng nhỏ ở P5 ([filter.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/filter.py)):**
   - Thêm tham số tùy chọn `confirmed_event_ids: Optional[Sequence[str]] = None` (mặc định `None`, bảo toàn 100% tương thích ngược với mọi test P5–P8 cũ) vào `HardConstraintFilter.filter_candidates(...)`.
   - Với mọi sự kiện thuộc `confirmed_event_ids` (đọc từ `event_subscription` với `status IN ('registered', 'in_progress')`):
     - Ở `F3 (expired)`: bỏ qua kiểm tra `reg_end_datetime < reference_now`; chỉ đánh dấu `expired` nếu sự kiện đã thực sự kết thúc (`ev_end <= reference_now`, dùng fallback `ev_start + 120p` nếu thiếu `end_datetime`).
     - Ở `F6 (over_budget)` và `F8 (no_credit_gain)`: miễn lọc cứng để các sự kiện user đã đăng ký chắc chắn đi vào tập $C_{\text{user}}$ của Planner.
2. **Hàm điều phối `run_weekly_planner(...)` trong [pipeline.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/pipeline.py):**
   - Nạp hồ sơ P4 (`RecProfileStore` theo `user_id`, giống `POST /api/recommendation/run` & `/mmr` — `D-P7P-16`).
   - Truy vấn bảng `event_subscription` của `user_id` trong `drl_database.db` qua `fetch_user_subscriptions_from_db(user_id)`:
     - `status == 'done'` $\to$ cộng vào `participated_event_ids` (P5 F1).
     - `status IN ('registered', 'in_progress')` $\to$ `confirmed_event_ids` ($C_{\text{user}}$, map `event_id → f"db_{event_id}"`).
   - Chạy lần lượt `P4 → Demo M4 → Demo M6 → P5 (truyền confirmed_event_ids) → P6 Scoring → P7 WeeklySchedulePlanner` (**tách độc lập, chưa chạy MMR và P8 Explain trong v1.0**).
   - **Tách độc lập 2 tầng ngân sách (`D-P7P-14`):** P5 (`F6`) vẫn lọc lệ phí từng sự kiện đơn lẻ theo `profile.max_budget_vnd`; Planner lọc thêm tổng chi phí tuần theo `planner.max_budget_vnd` ($B$). Hai trường **không tự ghi đè nhau**.

### 7.2. Endpoints trong `app.py`

1. **`GET /api/recommendation/bootstrap`** *(mở rộng)*:
   - Giữ nguyên toàn bộ trường cũ, bổ sung khóa `planner_defaults: PlannerConfig.from_config(self.rec_config).to_dict()` và `planner_modes: ["fast", "interest", "balanced"]`.

2. **`POST /api/recommendation/plan`** *(endpoint mới)*:
   - **Request Body:** kế thừa cấu hình profile/M4/M6/reference_now giống `POST /api/recommendation/run` (tự đọc `RecProfileStore` & `event_subscription` theo `user_id`), cộng thêm khối `planner`:
     ```json
     {
       "user_id": "balanced_cs1",
       "persona_id": "balanced_cs1",
       "reference_now": "2026-11-16T08:00:00+07:00",
       "planner": {
         "week_start": "2026-11-16",
         "weekly_target": 10.0,
         "mode": "balanced",
         "max_events_k": 3,
         "max_optional_k": 2,
         "max_budget_vnd": 50000
       }
     }
     ```
     *(Lưu ý: `C_user` được nạp trực tiếp từ bảng `event_subscription` của `user_id` trong `drl_database.db` — không cần trường ghim rời rạc mới.)*
   - **Response Body (`200 OK`):**
     ```json
     {
       "pipeline_summary": {
         "total_input": 116,
         "predicted_input": 48,
         "eligible_after_p5": 19,
         "in_week_candidates": 5
       },
       "planner_result": {
         "status": "optimal",
         "is_target_feasible": true,
         "mode": "balanced",
         "week_start": "2026-11-16",
         "week_end": "2026-11-23",
         "raw_target_points": 10.0,
         "target_points": 10.0,
         "target_capped_by_total": false,
         "target_source": "weekly_target",
         "max_achievable_points": 15.0,
         "shortfall_points": 0.0,
         "constraints_applied": {
           "max_events_k": 3,
           "max_optional_k": 2,
           "max_budget_vnd": 50000,
           "remaining_cap_by_group": {"C1": 8.0, "C2": 5.0, "C3": 15.0, "C4": 15.0, "C5": 30.0},
           "remaining_total_cap": 43.0,
           "confirmed_event_ids": ["db_20"],
           "mandatory_event_ids": []
         },
         "core_events": [ /* List[PlannedEventItem] đã sắp theo D-P7P-15 */ ],
         "optional_events": [ /* List[PlannedEventItem] đã sắp theo D-P7P-15 */ ],
         "session_grid": {
           "2026-11-16": {
             "morning": null,
             "afternoon": {"event_id": "db_26", "tier": "core"},
             "evening": null
           },
           "2026-11-19": {
             "morning": null,
             "afternoon": null,
             "evening": {"event_id": "db_114", "tier": "optional"}
           }
         },
         "flexible_events": [ /* List[PlannedEventItem] có display_track in ("online_flexible", "long_campaign"), vd db_21 */ ],
         "metrics_core": { /* PlanMetrics */ },
         "metrics_total": { /* PlanMetrics */ },
         "excluded_from_week": [ /* sự kiện ngoài khung 7 ngày hoặc offline thiếu start */ ],
         "warnings": [],
         "solver_info": {
           "backend": "cp_sat",
           "status_step1": "OPTIMAL",
           "status_step2": "OPTIMAL",
           "status_step3": "OPTIMAL",
           "solve_ms": 6.4,
           "candidate_count": 5
         }
       },
       "dropped_events": [ /* P5 dropped để debug Why not? */ ]
     }
     ```
   - **Error Response (`400 Bad Request`):** trả khi vi phạm `PlannerValidationError` (vd `mode` không hợp lệ, `K < 0`, hoặc tập `C` vi phạm tiền điều kiện tự trùng buổi / vượt `K` / vượt `B`), kèm mảng `violations[]` chi tiết.

---

## §8. Giao diện người dùng *(Giai đoạn sau — tạm hoãn trong đợt code Backend)*

> [!NOTE]
> Tương tự `D-P8-5`, đợt triển khai tiếp theo chỉ làm Backend + API + Unit Tests. Mục này giữ sẵn thiết kế khung cho **Tab 5: "Lập kế hoạch tuần (P7 Planner)"** sau này:

- **Cột trái (Cấu hình tuần):** chọn tuần (`week_start` + nút nhanh các tuần có nhiều sự kiện), nhập `weekly_target` (để trống = thiếu học kỳ), chọn 3 chế độ (`Nhanh gọn` / `Sở thích` / `Cân bằng`), kéo thanh `K` (số sự kiện/tuần) & `B` (ngân sách tuần), hiển thị danh sách sự kiện đã xác nhận tham gia từ `event_subscription` (`C_user`).
- **Cột phải (Kết quả kế hoạch):**
  1. **Thanh KPI tổng quan:** Điểm đạt được (`Core` / `Core + Optional`) so với `Target`, trạng thái `Đạt mục tiêu` (xanh) hoặc `Không đủ sự kiện — Đạt tối đa G* / Target` (vàng cam), tổng chi phí so với `B`, tổng số buổi & thời gian di chuyển.
  2. **Lưới lịch 7 ngày × 3 buổi (`session_grid`):** hiển thị toàn bộ sự kiện có lịch cố định (`display_track == "fixed_schedule"`, gồm cả offline/hybrid lẫn online có giờ cố định kèm badge `Online`), phân biệt 3 loại thẻ: **Đã xác nhận / Bắt buộc (`C`)**, **Core Plan**, và **Optional (nét đứt)**.
  3. **Khu vực trình bày riêng — Hoạt động linh hoạt trong tuần (`flexible_events`):** tách hẳn ra ngoài khung lưới 7×3, hiển thị dạng thẻ/checklist cho các sự kiện **Online không cố định giờ** (`online_flexible` — khảo sát, quiz, cuộc thi ảnh online nhiều ngày kèm hạn chót/link) và **Chiến dịch dài ngày** (`long_campaign`).
  4. **Danh sách chi tiết Core & Optional:** hiển thị điểm đóng góp theo nhóm `C1..C5`, `Interest`, `Fit`, `fee`, cảnh báo `fee_unknown` / `missing_exact_time` / `online_no_fixed_time` / `target_capped_by_remaining_total`, và nút chuyển trạng thái đăng ký (`event_subscription`).

---

## §9. Kế hoạch kiểm thử (`tests/test_planner.py`)

### 9.1. Unit Tests lõi thuật toán (`tests/test_planner.py`)

| # | Nhóm kiểm thử | Kịch bản & Bất biến cần xác minh |
|---|---|---|
| **T1** | **Ánh xạ khung tuần, phân loại Online & 21 buổi chuẩn HCMUS ($a_{ij}$)** | Khung `7h–11h30`, `13h30–17h30`, `sau 17h30`: (a) **Online không giờ cố định** (`start=None` còn hạn tuần, hoặc `start=00:00` & `end=None`, hoặc online mở nhiều ngày / `> 6h`) được giữ vào $E$, $a_{ij}=0\ \forall j$, `display_track="online_flexible"`, nằm trong `flexible_events` (không lên `session_grid`); (b) **Online có giờ cố định** ($\le 6\text{h}$, vd `19:00–20:30`) chiếm $a_{ij}=1$ bình thường (`display_track="fixed_schedule"`) và chặn trùng buổi với offline; (c) **Offline/Hybrid** thiếu `start_datetime` bị loại (`missing_start_datetime`), sự kiện ranh giới `17:30`/`08:30–12:00`/`12:00+2h`, hội trại 2N1Đ (`< 3` ngày $\to$ khóa buổi), chiến dịch $\ge 3$ ngày (`long_campaign` $\Rightarrow a_{ij}=0$), thiếu `end_datetime` (`+120p`), mốc `00:00:00` fallback `morning`, khe trưa `[11:30, 13:30)` / rạng sáng `< 07:00`. |
| **T2** | **Trần điểm 2 tầng (`C1..C5` & tổng `100`), kẹp Target & thứ tự hiển thị** | (a) Chọn 3 sự kiện C1 mỗi cái 5đ khi $R_{\text{C1}} = 8$ $\Rightarrow g_{\text{C1}} = 8.0$; (b) $R_{\text{C1}}=15, R_{\text{C3}}=15$ nhưng $R_{\text{total}} = 20$ $\Rightarrow G \le 20.0$; (c) Khi `raw_target > R_total` (vd `92đ`, nhập target `15đ`), tự kẹp `target_points = 8.0` kèm `target_capped_by_total=True` và đạt `100/100` trả `status="optimal"` + chạy Step 3; (d) Xác minh thứ tự sắp xếp `core_events`/`optional_events` (`D-P7P-15`), tổng `marginal_effective_points == total_points_gained`, ô `session_grid` đúng dạng `{"event_id", "tier"}`, và khớp 100% hậu kiểm `RubricCreditEngine`. |
| **T3** | **Phân nhánh `Step 1 → Step 2` (`feasible` vs `partial_target`)** | (a) Khi $G^* \ge \text{Target}$: `status == "optimal"`, `is_target_feasible == True`, chạy đủ Step 3. (b) Khi $G^* < \text{Target}$: `status == "partial_target"`, `optional_events == []`, `shortfall_points == Target - G*`, và **tie-breaker hoạt động** (giữa 2 tổ hợp cùng đạt $G^*$, luôn chọn tổ hợp có `cost_i^(mode)` nhỏ hơn). (c) Khi `Target == 0`: `Core == C`, đi thẳng Step 3. |
| **T4** | **Phân biệt hành vi 3 chế độ `Core Plan`** | Xây bộ ứng viên đối chứng cùng đạt `Target = 10đ`: (a) `fast` chọn tổ hợp online/ngắn/gần nhất; (b) `interest` chọn **2 sự kiện 5đ (`Int = 0.85`)** thay vì **1 sự kiện 10đ (`Int = 0.45`)** (xác minh tránh bẫy per-event); (c) `balanced` chọn tổ hợp dung hòa; (d) Sàn $\varepsilon > 0$ ngăn không chọn thừa sự kiện 0-cost khi đã đủ `Target`. |
| **T5** | **Tầng `Optional` & ngưỡng hurdle $\theta$** | (a) Sự kiện chất lượng cao ($u_i > \theta$ hoặc $\alpha\Delta G/P_{\text{ref}} + u_i > \theta$) được chọn; (b) Sự kiện chất lượng kém bị từ chối dù còn trống buổi và còn ngân sách (`optional_events == []`); (c) Tổng sự kiện không bắt buộc được phép vượt nhẹ `K` tối đa tới `len(Core \ C_mand) + K_opt`; (d) Ngân sách `B` vẫn giữ cứng cho `(Core ∪ Optional) \ C_mand`; (e) Không có buổi nào bị trùng trong toàn bộ `Core ∪ Optional`. |
| **T6** | **DB `event_subscription` (`C_user`), P5 bypass, bắt buộc `6.4` (`C_mand`) & `exclusive_with`** | (a) Nạp `C_user` từ `event_subscription` (`registered`, `in_progress`), loại `'done'` và không ép `'interested'`; (b) Sự kiện `registered` có `reg_end < now` (nhưng `ev_end > now`), vượt `profile.max_budget_vnd` hay `0đ` vẫn đi qua P5 vào `C_user`, và luôn bảo toàn ở cả Step 2 lẫn Step 3 (`(C1) + (C1')`, giữ đúng `tier="pinned"`); (c) Sự kiện bắt buộc `6.4` (`p_i = 0`) tự động khóa buổi $a_{ij}$ nhưng **miễn tính vào `K` và `B`** (kể cả khi `|C_user| == K`); (d) 2 sự kiện thuộc cặp `exclusive_with` không bao giờ cùng được chọn; (e) Defensive validation ném `PlannerValidationError` khi `C` vi phạm tiền điều kiện. |
| **T7** | **Greedy Fallback (2 chiến lược) & So sánh với CP-SAT** | Chạy cùng kịch bản với `prefer_cpsat=False` (ép Greedy Fallback): kiểm tra cả nhánh `feasible` lẫn nhánh `partial_target` (xác minh Chiến lược B Max-Gain bắt được tổ hợp điểm cao hơn khi `Δg/cost` chọn kém), 0 trùng buổi, không vượt trần/ngân sách, miễn `6.4` khỏi `K`/`B`. Khi có `ortools`: CP-SAT luôn $\ge$ (Step 1/3) hoặc $\le$ chi phí (Step 2) so với Greedy, và hoàn tất `< 1.0s` trên stress test `200` ứng viên. |
| **T8** | **API End-to-End (`PrototypeService`) & Tách ngân sách P5/Planner** | Kiểm thử `POST /api/recommendation/plan` trên `drl_database.db` (tuần `2026-11-16`, `2026-11-23`), xác minh đọc `RecProfileStore` + `event_subscription`, P5 lọc theo `profile.max_budget_vnd` độc lập với `planner.max_budget_vnd` (`D-P7P-14`), không chạy thừa MMR/P8, và trả `400` khi input không hợp lệ. |

---

## §10. Thứ tự triển khai (Đợt Backend + API + Test)

1. **Cập nhật cấu hình:** thêm nhánh `selection.planner` vào [recommendation_config.yaml](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/configs/recommendation_config.yaml).
2. **Mở rộng nhẹ P5 ([filter.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/filter.py)):** thêm tham số tùy chọn `confirmed_event_ids` để các sự kiện đã xác nhận trong `event_subscription` (`registered`/`in_progress`) được miễn kiểm `reg_end_datetime < reference_now` (chỉ kiểm `ev_end > reference_now`) và miễn `F6`/`F8` (không ảnh hưởng bất kỳ test P5–P8 hiện có).
3. **Xây dựng lõi Planner (`src/recommendation/planner.py`):**
   - `PlannerConfig`, `PlannerRequest`, `PlannedEventItem`, `PlanMetrics`, `PlannerResult`, `PlannerValidationError`.
   - Bộ lọc khung tuần, phân loại `online_flexible` / `long_campaign` / `fixed_schedule` & xây ma trận 21 buổi $a_{ij}$ (`7h–11h30`, `13h30–17h30`, `sau 17h30`).
   - Defensive Validator cho `C_user ∪ C_mand` và xây tập `exclusive_with`.
   - Solver CP-SAT 3 tầng (`Step 1 → Step 2 → Step 3`) dùng `AddMinEquality`, nguyên hóa, kẹp `Target` theo `R_total`, miễn `6.4` khỏi `K`/`B`, và bảo toàn `(C1) + (C1')`.
   - Greedy Fallback 2 chiến lược + sắp xếp tất định (`D-P7P-15`) + hậu kiểm Module 6.
4. **Nối vào pipeline & API:** bổ sung `run_weekly_planner(...)` (đọc `RecProfileStore` + `fetch_user_subscriptions_from_db`) trong [pipeline.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/pipeline.py), export trong [\_\_init\_\_.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/__init__.py), và mở rộng [app.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/app.py) (`GET /api/recommendation/bootstrap`, `POST /api/recommendation/plan`).
5. **Cài đặt `ortools` (tùy chọn cho dev/test):** `pip install -e ".[opt,dev]"` để chạy đầy đủ test cả hai backend (`cp_sat` và `greedy_fallback`).
6. **Viết và chạy kiểm thử:** `tests/test_planner.py` + kiểm tra hồi quy toàn bộ bộ test hiện có (`pytest`).

---

## §11. Phạm vi ngoài v1.0 (Future Work)

1. **Đệm di chuyển chi tiết giữa các sự kiện liên tiếp trong Planner:** nâng cấp từ mô hình 21 buổi cố định sang ràng buộc cặp khoảng thời gian có đệm di chuyển động giữa hai địa điểm (`CS1 NVC ↔ CS2 Linh Trung`) từ Module 4 bản chính thức.
2. **Lập kế hoạch đa tuần / cả học kỳ:** mở rộng ràng buộc $\sum_{i \in E_w} x_i \le K_{\text{week}}\ (\forall w)$ cho kế hoạch 4 tuần hoặc toàn bộ học kỳ.
3. **Gợi ý dự phòng thay thế (Substitute Events):** ngoài `Optional` không trùng giờ với `Core`, bổ sung danh sách 1–2 sự kiện thay thế cho từng mục trong `Core` phòng trường hợp hết chỗ đăng ký.
4. **Tích hợp giải thích tự nhiên (P8 Explain for Planner):** sinh câu giải thích cấp kế hoạch (vì sao chọn bộ Core này theo mode, tiết kiệm bao nhiêu thời gian so với phương án khác, vì sao các sự kiện khác không vào kế hoạch).
5. **Hiệu chỉnh trọng số nội bộ:** tinh chỉnh các hằng số của 3 mode (`fast`, `interest`, `balanced`) và ngưỡng $\theta$ của `Optional` dựa trên khảo sát thực tế sinh viên HCMUS.
