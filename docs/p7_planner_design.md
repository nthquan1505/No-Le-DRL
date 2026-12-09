# P7 · WEEKLY PLANNER v2.0 — Đặc tả thiết kế Backend & API (Interval-Based 3-Stage CP-SAT + Google Calendar Layer)

> [!NOTE]
> Phiên bản **v2.0** nâng cấp bộ lập kế hoạch hoạt động theo tuần (**P7 · Schedule Planner** — [planner.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/planner.py)) từ mô hình 21 buổi cố định (v1.0) sang **mô hình khoảng thời gian liên tục theo phút (Interval-Based CP-SAT)** tích hợp trực tiếp **lớp lịch cá nhân Google Calendar**, **lớp bảo vệ hạn đăng ký**, và **ưu tiên mềm cho sự kiện "Quan tâm" (`interested`)**.
> Đặc tả này chỉ chốt thiết kế; mọi chỉnh sửa code sẽ được triển khai sau khi bản v2.0 được kiểm duyệt.

> [!IMPORTANT]
> **Tóm tắt nâng cấp v1.0 → v2.0 (6 quyết định đã chốt):**
> - **`1B` (Interval Conflict thay 21 buổi):** Chống trùng trực tiếp trên khoảng `[ev_start, ev_end)` theo phút với đệm cố định `30` phút khi có hoạt động `offline`/`hybrid` và `0` phút giữa hai hoạt động `online`.
> - **`2A` (Google Calendar Personal Layer):** Trả riêng `personal_events` (cho phép tự overlap nhau trên Calendar UI); chỉ các khoảng `busy_intervals` có giờ cụ thể (`opaque`, không phải `all-day`) mới chặn sự kiện ĐRL chưa đăng ký; `Free` (`transparent`) và `All-day` chỉ hiển thị, không chặn.
> - **`3A` (Overlap Policy cho `C_user` & `6.4`):** Sự kiện đã xác nhận tham gia (`registered`/`in_progress`) và bắt buộc (`6.4` SHCD) không bị loại khi trùng lịch cá nhân — vẫn giữ trong kế hoạch, cho hiển thị song song (overlap) trên Calendar UI và gắn cảnh báo `conflicts_with_personal_calendar`.
> - **`4A` (Offline Date-Only → Dải All-day / Linh hoạt):** Sự kiện offline/hybrid chỉ có ngày (`00:00:00`, thiếu `end_datetime`) đưa vào `flexible_events` (`display_track = "date_only_unscheduled"`, `blocks_time = False`) kèm cảnh báo `missing_exact_time`, không bịa khung giờ đè lên Google Calendar.
> - **`5A` (Real-Time `reference_now` & Chặn hết hạn ĐK):** Chế độ người dùng thật (`use_db_user = True` / `/api/client/plan`) mặc định `reference_now = datetime.now(UTC+7)`; `client.js` gọi `/api/client/plan`; Planner thêm lớp chặn phòng vệ `registration_closed` nếu `reg_end_datetime < reference_now` cho mọi sự kiện chưa đăng ký.
> - **`6A` (Ưu tiên mềm cho `status = "interested"`):** Nạp `I_user` từ `event_subscription` (`interested`), giảm chi phí ở Core Plan ($\gamma_{\text{int}} = 0.55$) và cộng thưởng độ phù hợp ở Optional ($\beta_{\text{int}} = +0.25$), vẫn tôn trọng hạn đăng ký và `F8`.

---

## §0. Quyết định đã chốt (`D-P7P-1` .. `D-P7P-20`)

| Mã | Quyết định | Ghi chú triển khai |
|---|---|---|
| `D-P7P-1` | **Phạm vi lập lịch = 1 tuần (7 ngày liên tiếp theo `UTC+7`)**: khung `[week_start, week_end)` tính từ `00:00` ngày bắt đầu (mặc định Thứ 2 của tuần chứa `reference_now`) đến `00:00` ngày thứ 8. P5 luôn lọc `F3 (expired)` theo `reference_now` (không tự dời `reference_now` theo `week_start`). | Phù hợp với các giới hạn theo tuần của sinh viên (`K` hoạt động/tuần, ngân sách `B`). |
| `D-P7P-2` | **Vị trí trong pipeline — chạy sau `P5 + P6`, song song với `P7 MMR`**: Planner nhận trực tiếp danh sách `ScoredCandidate` từ P6 ([scoring.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/scoring.py)), `GroupShortfall` từ Module 6 ([credit_engine.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/module6/credit_engine.py)), và `ScheduleContext` từ Module 4 ([engine.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/schedule/engine.py)). | Không tính lặp lại `Interest`, `Fit`, `travel_min`, `credit_estimate` hay 8 luật lọc cứng P5. |
| `D-P7P-3` | **Mô hình chống trùng lịch theo khoảng thời gian liên tục (`1B`, thay thế mô hình 21 buổi cố định)**: bỏ ma trận $a_{ij}$ 21 buổi. Trên tập sự kiện có giờ cố định $E_{\text{timed}}$, hai sự kiện $i \ne k$ xung đột thời gian $(i, k) \in \mathcal{K}_{\text{time}}$ khi và chỉ khi $s_i < e_k + \Delta(i, k)$ VÀ $s_k < e_i + \Delta(i, k)$, với đệm cố định $\Delta(i, k) = 0$ phút nếu **cả hai** là `online`, ngược lại $\Delta(i, k) = 30$ phút (`offline_buffer_min = 30`). Ràng buộc `(C2)` trong CP-SAT: $x_i + x_k \le 1\ (\forall (i, k) \in \mathcal{K}_{\text{time}})$ (hoặc dạng clique cực đại). | Khớp độ phân giải theo phút của Google Calendar và Module 4; không còn loại oan 2 sự kiện diễn ra cùng buổi tối nhưng lệch giờ (vd `18:00–19:00` và `20:00–21:00`). |
| `D-P7P-4` | **Quy tắc lọc khung tuần, phân loại Online & Offline thiếu giờ (`4A`)**: (a) **Online không có thời gian cố định** (thiếu `start_datetime` nhưng còn hạn trong tuần, hoặc `start = 00:00:00` & `end = None`, hoặc online mở tự do nhiều ngày / $> 6\text{h}$) **không bị loại**, đặt `blocks_time = False`, `display_track = "online_flexible"`; (b) **Online có giờ cố định** ($\le 6\text{h}$ trong 1 ngày) đặt `blocks_time = True`, `display_track = "fixed_schedule"`, tham gia `(C2)`; (c) **Offline/Hybrid** thiếu `start_datetime` bị loại (`missing_start_datetime`); kéo dài $\ge 3$ ngày đặt `blocks_time = False`, `display_track = "long_campaign"`; **chỉ có ngày (`start = 00:00:00` và `end_datetime` gốc là `None`)** đặt `blocks_time = False`, `display_track = "date_only_unscheduled"` kèm cảnh báo `missing_exact_time` (**không** ép vào khung giờ giả định); còn lại (`< 3` ngày, có giờ) đặt `blocks_time = True`, `display_track = "fixed_schedule"` (thiếu `end_datetime` fallback `+120 phút`). | Phân tách rõ ràng giữa hoạt động lên lưới giờ thực (`timed_plan_events`) và hoạt động linh hoạt/chưa rõ giờ (`flexible_events` ở dải All-day trên cùng), nhưng vẫn tính đủ vào `K`, `K_opt`, `B`, trần điểm. |
| `D-P7P-5` | **Mục tiêu điểm tuần (`Target`) & Tự kẹp trần 100đ**: chỉ ràng buộc **tổng điểm tăng thêm** ($G \ge \text{Target}$), không ràng buộc mục tiêu riêng từng nhóm `C1..C5`. Nếu user nhập `weekly_target`, lấy `raw_target = max(0, weekly_target)`; nếu bỏ trống, mặc định `raw_target = max(0, target_total - current_total)`. Nếu `raw_target > R_total = max(0, 100 - current_total)`, tự động kẹp **`Target = min(raw_target, R_total)`** kèm cảnh báo `target_capped_by_remaining_total`. | Tránh báo `partial_target` khi kế hoạch đã chạm mức tối đa `100/100` quy chế; khi đạt đủ `R_total` vẫn coi là `optimal` và chạy tiếp Step 3 (`Optional`). Nếu `Target == 0`, Step 2 giữ tập `C` và đi thẳng Step 3. |
| `D-P7P-6` | **Áp trần điểm 2 tầng khớp tuyệt đối quy chế HCMUS (Module 6)**: trần còn lại từng nhóm $g_c = \min(R_c, \sum_{i \in E_c} p_i x_i)$ với $c \in \{\text{C1}..\text{C5}\}$ và trần tổng còn lại $G = \min(R_{\text{total}}, \sum_c g_c)$ với $R_{\text{total}} = \max(0, 100 - S_{\text{curr}})$. Dùng `model.AddMinEquality(...)` của CP-SAT để biến $g_c, G$ luôn khớp chính xác. | Xử lý đúng quy tắc $30+20+25+25+30 = 130 > 100$ của [rubric.yaml](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/data/raw/rubric.yaml). |
| `D-P7P-7` | **Nguồn tập `C` & `I_user` từ DB (`event_subscription`) + Sự kiện bắt buộc (`6.4` SHCD)**: Tập $C_{\text{user}}$ đọc từ `event_subscription` (`status IN ('registered', 'in_progress')`, map `event_id → f"db_{event_id}"`; loại `'done'` vào P5 `F1`). Khi đi qua P5, sự kiện thuộc $C_{\text{user}} \cup C_{\text{mand}}$ được **miễn kiểm `reg_end_datetime < reference_now`** (chỉ yêu cầu `ev_end > reference_now`), **miễn `F5 (schedule_conflict)`** (`3A`), và **miễn `F6 (over_budget)` / `F8 (no_credit_gain)`** để luôn vào được kế hoạch. Trong CP-SAT, $C_{\text{user}}$ **vẫn tính vào `K` và `B` bình thường**; $C_{\text{mand}}$ (`6.4`) **MIỄN tính vào `K` và `B`**. Tập `status == 'interested'` nạp thành $I_{\text{user}}$ (xem `D-P7P-20`). | Tránh P5 loại oan sự kiện đã đăng ký hoặc bắt buộc chỉ vì hết hạn ĐK hay trùng lịch cá nhân Google Calendar. |
| `D-P7P-8` | **Hạn mức `K` và ngân sách `B` cho `Core` và `Optional`**: ở `Core` áp cứng $\sum_{i \in E \setminus C_{\text{mand}}} x_i \le K$ (bao gồm cả online & flexible, trừ `6.4`) và $\sum_{i \in E \setminus C_{\text{mand}}} d_i x_i \le B$. Ở `Optional`, **giữ nguyên `(C1)` và khóa cứng `Core`** ($x_i = 1\ \forall i \in C \cup \text{Core}$), cho phép thêm tối đa $K_{\text{opt}}$ sự kiện (mặc định `2`), tức tổng hoạt động không bắt buộc $\le |\text{Core} \setminus C_{\text{mand}}| + K_{\text{opt}} \le K + K_{\text{opt}}$. **Ngân sách `B` vẫn áp cứng chung** cho toàn bộ `(Core ∪ Optional) \ C_mand`. | Không bao giờ làm mất sự kiện đã xác nhận/Core và không vượt trần chi tiêu `B`. |
| `D-P7P-9` | **Toàn bộ `Core ∪ Optional` không trùng khoảng thời gian với nhau**: giữ nguyên ràng buộc `(C2)` ($x_i + x_k \le 1\ \forall (i, k) \in \mathcal{K}_{\text{time}}$) ở cả Step 3. Overlap với **lịch cá nhân Google Calendar** chỉ được phép đối với $C_{\text{user}} \cup C_{\text{mand}}$ (`D-P7P-18`). | Đảm bảo lịch ĐRL đề xuất khả thi hoàn toàn giữa các hoạt động ĐRL với nhau. |
| `D-P7P-10` | **Kiến trúc tối ưu 3 tầng có tie-breaker cho nhánh `False`**: Step 1 giải $\max G \Rightarrow G^*$, đặt $T_{\text{eff}} = \min(\text{Target}, G^*)$. **Cả hai nhánh đều chạy Step 2 (`Core Plan`)** với $G \ge T_{\text{eff}}$. Nếu $G^* \ge \text{Target}$ (`feasible`) thì chạy tiếp Step 3 (`Optional`); nếu $G^* < \text{Target}$ (`partial_target`) thì dừng sau Step 2 và trả cảnh báo thiếu điểm. | Tránh chọn ngẫu nhiên một tập sự kiện kém chất lượng ở nhánh không đủ `Target`. |
| `D-P7P-11` | **Hàm mục tiêu `Core Plan` thống nhất `minimize Σ cost_i^(mode) · x_i` với $\text{cost}_i > 0$ (dương ngặt)**: hỗ trợ 3 chế độ `fast`, `interest`, `balanced`. Luôn giữ sàn dương $\varepsilon = 0.05 > 0$ (kể cả sau khi áp hệ số ưu tiên mềm `interested`). | Không chọn thừa sự kiện 0-cost; tránh bẫy per-event ở mode `interest`. |
| `D-P7P-12` | **Hàm mục tiêu `Optional` có ngưỡng kỳ vọng (hurdle $\theta$)**: chỉ cộng sự kiện vào `Optional` nếu lợi ích ròng vượt ngưỡng $\theta$ ($\alpha_{\text{opt}} \cdot \frac{\Delta G}{P_{\text{ref}}} + u'_i - \theta > 0$), đồng thời giữ trần $G \le R_{\text{total}}$. | Nếu không còn sự kiện đủ tốt, `Optional` tự động trả rỗng thay vì nhồi đầy $K_{\text{opt}}$. |
| `D-P7P-13` | **Nguyên hóa CP-SAT, giới hạn thời gian & Greedy Fallback 2 chiến lược**: scale điểm ($\times 100$) và hệ số mục tiêu ($\times 10\,000$) sang `int`; giới hạn `max_time_seconds = 1.0` mỗi tầng; tự động chuyển sang **Greedy Fallback** tất định khi thiếu `ortools` hoặc timeout. | Khớp yêu cầu chịu lỗi trong [module3_implementation_roadmap.md](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/docs/module3_implementation_roadmap.md#L324). |
| `D-P7P-14` | **Tách độc lập 2 tầng ngân sách giữa P5 và Planner**: P5 (`F6`) giữ nguyên việc lọc lệ phí từng sự kiện đơn lẻ theo `profile.max_budget_vnd`; Planner lọc thêm tổng chi phí tuần theo `planner.max_budget_vnd` ($B$). Hai trường không tự ghi đè nhau. | Rõ trách nhiệm giữa bộ lọc đơn lẻ (P5) và ràng buộc tổng tuần (P7 Planner). |
| `D-P7P-15` | **Thứ tự sắp xếp tất định & Lớp dữ liệu Calendar đầu ra (thay `session_grid`)**: `core_events` sắp theo `(tier: mandatory → pinned → core, start asc [flexible cuối], event_id)` và tính `marginal_effective_points` tuần tự; `optional_events` sắp theo `(optional_net_utility desc, start asc, event_id)`. Thay `session_grid` (7×3) bằng 3 danh sách cho Week Time-Grid UI: **`personal_events`** (lịch cá nhân Google Calendar + TKB M4), **`timed_plan_events`** (các mục `fixed_schedule` trong `Core ∪ Optional` có `[start_datetime, end_datetime]`), và **`flexible_events`** (`online_flexible`, `long_campaign`, `date_only_unscheduled`). | Hiển thị trực tiếp trên giao diện lịch tuần theo trục giờ giống Google Calendar; các lịch cá nhân trùng giờ tự chia cột song song. |
| `D-P7P-16` | **Phạm vi tích hợp API `POST /api/client/plan` & `POST /api/recommendation/plan`**: đọc `RecProfileStore` theo `user_id`, đọc `event_subscription` (`done`, `registered`/`in_progress`, `interested`), nhận `ScheduleContext` (bao gồm Google Calendar nếu đã kết nối), chạy `P4 → M4 → M6 → P5 → P6 → P7 Planner` (chưa chạy kèm MMR và P8 Explain). | Đồng bộ hồ sơ & Google Calendar của user nhưng giữ response Planner gọn, độc lập với Feed MMR. |
| `D-P7P-17` | **Lớp lịch cá nhân Google Calendar & Quy tắc Busy/Free/All-Day (`2A`)**: Mọi sự kiện trong `ScheduleContext` (`busy_intervals`, `flexible_intervals`, `weekly_slots`) giao với `[week_start, week_end)` đều được xuất ra `personal_events` (cho phép tự overlap nhau tự do trên UI). **Chỉ** `weekly_slots` và `busy_intervals` có giờ cụ thể (`transparency != "transparent"` và **không phải `all-day`**) mới hợp thành danh sách khoảng chặn `merged_busy` đối với sự kiện ĐRL chưa đăng ký. Sự kiện `Free` (`transparent`) và sự kiện `All-day` (dù `opaque`) có `blocks_schedule = False`, chỉ hiển thị lên dải trên cùng / nền lịch. | Lịch cá nhân Google Calendar tự trùng giờ nhau không bao giờ làm bài toán CP-SAT bị `infeasible`, và sự kiện All-day (nhắc việc/ngày lễ) không khóa nhầm cả ngày. |
| `D-P7P-18` | **Xử lý overlap giữa `C_user ∪ C_mand` với lịch cá nhân (`3A`)**: Khi sự kiện thuộc $C_{\text{user}}$ (`registered`/`in_progress`) hoặc $C_{\text{mand}}$ (`6.4`) trùng giờ với `merged_busy` (lịch cá nhân Google Calendar / TKB M4), hệ thống **không loại bỏ** ở P5 hay Planner, mà vẫn giữ trong kế hoạch, cho hiển thị song song (overlap) với lịch cá nhân trên Calendar UI và gắn cờ `conflicts_with_personal_calendar = True` + `warnings += ["conflicts_with_personal_calendar"]` + `personal_conflict_detail`. Defensive Pre-Check chỉ chặn nếu **2 sự kiện ĐRL trong $C_{\text{user}} \cup C_{\text{mand}}$** tự trùng giờ với nhau. | Sinh viên nhìn thấy ngay chỗ bị trùng giữa lịch cá nhân và sự kiện ĐRL đã đăng ký/bắt buộc để tự quyết định dời bên nào. |
| `D-P7P-19` | **Thời gian thực `reference_now` & Lớp bảo vệ hết hạn đăng ký (`5A`)**: Khi chạy với người dùng thật (`use_db_user = True` hoặc `/api/client/plan`) mà không truyền `reference_now`, backend mặc định lấy **`datetime.now(UTC+7)`** (chỉ giữ `"2026-10-01T08:00:00+07:00"` cho chế độ demo/persona). Frontend [client.js](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/frontend/client.js) phải gọi `/api/client/plan`. Trong Planner, mọi sự kiện **chưa đăng ký** ($i \notin C_{\text{user}} \cup C_{\text{mand}}$) có `reg_end_datetime < reference_now` bị chặn vào `excluded_from_week` với `reason_code = "registration_closed"`. | Chấm dứt hoàn toàn việc gợi ý sự kiện diễn ra trong tuần tới nhưng đã đóng cổng đăng ký từ tuần trước (vd `db_25`, `db_68`). |
| `D-P7P-20` | **Ưu tiên mềm cho sự kiện `status = "interested"` ("Quan tâm" — `6A`)**: Nạp tập $I_{\text{user}}$ từ `event_subscription` (`status == 'interested'`). Khác với $C_{\text{user}}$, $I_{\text{user}}$ **không** bị ép cứng $x_i = 1$, **vẫn bị chặn** nếu `reg_end_datetime < reference_now` hoặc trùng lịch cá nhân, và mặc định vẫn tuân thủ P5 `F8` (`interested_bypass_zero_gain = False`). Ở **Step 2 (Core Plan)**: nhân chi phí bằng $\gamma_{\text{int}} = 0.55$ (kẹp $\ge \varepsilon = 0.05$). Ở **Step 3 (Optional)**: cộng thưởng $\beta_{\text{int}} = +0.25$ vào $u_i$ ($u'_i = \min(1.0, u_i + \beta_{\text{int}})$). Gắn `is_interested = True` trên `PlannedEventItem`. | Tăng rõ rệt khả năng các sự kiện sinh viên bấm "Quan tâm" được chọn vào Core/Optional trên cả 3 mode mà không phá vỡ trần điểm, ngân sách hay khả năng đạt `Target`. |

---

## §1. Luồng dữ liệu & Bối cảnh số liệu thực tế

### 1.1. Vị trí của P7 Weekly Planner v2.0 trong hệ thống

```mermaid
flowchart LR
  P4["P4 Profile + Weekly Input<br/>(week_start, Target, K, B, mode)"] --> P5
  GC["Google Calendar / M4 ScheduleEngine<br/>(busy_intervals, flexible_intervals, weekly_slots)"] --> P5["P5 · Hard Filter<br/>(8 luật; miễn F5/F6/F8/reg_end cho C)"]
  SUB["DB event_subscription<br/>(done -> F1 | reg/in_prog -> C_user | interested -> I_user)"] --> P5
  DB[("drl_database.db<br/>(PREDICTED events)")] --> P5
  P5 -->|"eligible"| P6["P6 · Multi-Criteria Scoring<br/>(Gain, Interest, Fit, Urgency, Penalty)"]
  P5 -->|"dropped"| WN["P5 Why not?"]

  P6 --> MMR["P7a · MMR Selector<br/>(Top-N Feed đa dạng)"]
  MMR --> P8["P8 · Explainer"]

  P6 --> WF["Week Filter + Deadline Guard +<br/>Interval Conflict Graph & Personal Layer"]
  GC --> WF
  SUB --> WF
  WF --> S1["Step 1 · CP-SAT<br/>max G -> G*"]
  S1 --> CHECK{"G* >= Target ?"}
  CHECK -->|"True (feasible)"| S2T["Step 2 · Core Plan<br/>G >= Target, min Σ cost'_i · x_i"]
  CHECK -->|"False (partial_target)"| S2F["Step 2 · Core Plan (Tie-break)<br/>G >= G*, min Σ cost'_i · x_i"]
  S2T --> S3["Step 3 · Optional<br/>Giữ C + Khóa Core, <= K_opt, max (ΔG + Σ(u'_i - θ)x_i)"]
  S3 --> OUT["PlannerResult v2.0<br/>(Core + Optional + Personal/Timed/Flexible Layers)"]
  S2F --> OUT
```

### 1.2. Bối cảnh dữ liệu thực tế trên `drl_database.db`

- **Sự kiện hết hạn đăng ký trước ngày diễn ra (`5A`):** Khảo sát trực tiếp trên `drl_database.db` cho thấy nhiều sự kiện có `reg_end_datetime` kết thúc trước ngày diễn ra nhiều tuần (vd `db_68`: hết hạn ĐK `2026-10-12`, diễn ra `2026-11-28 → 29`; `db_25`: hết hạn ĐK `2026-11-11`, diễn ra `2026-12-02`). Do đó dùng `reference_now = now()` ở chế độ user thật và chặn `reg_end_datetime < reference_now` trong Planner là bắt buộc.
- **Sự kiện `00:00:00` không có `end_datetime` (`4A`):** Có `2` sự kiện `PREDICTED` (`id=46, 62`) chỉ có ngày, không có giờ cụ thể; v2.0 đưa vào `flexible_events` (`date_only_unscheduled`) thay vì ép vào buổi Sáng.
- **Google Calendar (`2A`):** [calendar.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/schedule/calendar.py#L65-L75) nhận `start.dateTime` hoặc `start.date` (all-day) và phân tách `transparency == "transparent"` sang `flexible_intervals`, còn lại sang `busy_intervals`. Tuy nhiên sự kiện all-day có `transparency == "opaque"` hiện vẫn lọt vào `busy_intervals`; v2.0 quy định nhận diện `all-day` (`"T" not in start`) để đánh dấu `blocks_schedule = False` theo `D-P7P-17`.
- **Solver runtime:** `ortools==9.15.6755` đã cài đặt trong `.venv`, giải bài toán interval CP-SAT quy mô 3–200 ứng viên trong `< 20 ms`, kèm Greedy Fallback tất định.

---

## §2. Tiền xử lý: Khung tuần, Chặn hết hạn ĐK, Lớp lịch cá nhân & Đồ thị xung đột khoảng thời gian

### 2.1. Xác định khung tuần (`week_window`) & `reference_now` (`5A`)

- Múi giờ chuẩn: `UTC+7` (`Asia/Ho_Chi_Minh`).
- **Chuẩn hóa `reference_now`:**
  - Nếu caller truyền `reference_now` (non-empty): parse theo `UTC+7`.
  - Nếu bỏ trống **và** đang ở chế độ user thật (`use_db_user = True` hoặc gọi từ `/api/client/plan`): mặc định **`datetime.now(UTC+7)`**.
  - Nếu bỏ trống ở chế độ demo/persona (`use_db_user = False`): fallback `"2026-10-01T08:00:00+07:00"`.
- **Chuẩn hóa `week_start`:**
  - Nếu user truyền `week_start`: chuẩn hóa về `00:00:00+07:00` của ngày đó.
  - Nếu bỏ trống: lấy **Thứ 2** (`weekday() == 0`) của tuần chứa `reference_now`, tại `00:00:00+07:00`.
- `week_end = week_start + 7 ngày` (nửa mở `[week_start, week_end)`).

### 2.2. Lọc ứng viên vào khung tuần (`E_raw → E`)

Nhận `scored_candidates` từ P6 (đã giữ được $C_{\text{user}} \cup C_{\text{mand}}$ nhờ miễn `F5/F6/F8/reg_end` ở P5):

1. **Lớp bảo vệ hết hạn đăng ký (`5A` — Defense-in-Depth):**
   - Với mọi sự kiện **không** thuộc $C_{\text{user}} \cup C_{\text{mand}}$:
     - Nếu `event.reg_end_datetime` tồn tại và `reg_end < reference_now` $\to$ loại khỏi $E$, đưa vào `excluded_from_week` với `reason_code = "registration_closed"`.
2. **Xử lý sự kiện thiếu `start_datetime`:**
   - Xác định `is_online = (event.online_mode == "online") or (event.online_mode is None and event.is_online is True)`.
   - Nếu `not is_online` (offline/hybrid): loại vào `excluded_from_week` với `reason_code = "missing_start_datetime"`.
   - Nếu `is_online == True`: kiểm tra cửa sổ đăng ký `[reg_start, reg_end]` với `[week_start, week_end)`:
     - Nếu `reg_end` tồn tại và `reg_end <= week_start`, hoặc `reg_start` tồn tại và `reg_start >= week_end` $\to$ loại (`outside_week_window`).
     - Ngược lại $\to$ giữ vào $E$ với `display_track = "online_flexible"`, `blocks_time = False`, cảnh báo `online_no_fixed_time`.
3. **Suy diễn khoảng `[ev_start, ev_end)` (cho sự kiện có `start_datetime`):**
   - Parse `ev_start` theo `UTC+7`. Ghi nhận `has_explicit_end = (end_dt is not None and end_dt > ev_start)`.
   - Nếu `has_explicit_end`: `ev_end = end_dt`. Ngược lại: `ev_end = ev_start + default_event_duration_min` (mặc định `120` phút).
4. **Kiểm tra giao khung tuần (`outside_week_window`):**
   - Giữ nếu `(ev_start < week_end) and (ev_end > week_start)`; ngược lại loại vào `excluded_from_week` (`outside_week_window`).
5. **Đối chiếu với lớp lịch cá nhân chặn (`merged_busy`, theo `2A` & `3A`):**
   - Dùng cùng quy tắc buffer như Module 4 (`0` phút cho `online`, `default_travel_buffer_min = 30` phút cho `offline`/`hybrid`; riêng `online` chỉ kiểm với `is_exam=True` trừ khi `online_conflicts_with_regular_classes=True`).
   - Nếu sự kiện $i \in E$ (`blocks_time == True`) trùng với ít nhất 1 khoảng trong `merged_busy`:
     - Nếu $i \notin C_{\text{user}} \cup C_{\text{mand}}$: loại vào `excluded_from_week` (`personal_schedule_conflict`, bảo vệ phòng trường hợp gọi trực tiếp `WeeklySchedulePlanner.plan(...)` mà không qua P5).
     - Nếu $i \in C_{\text{user}} \cup C_{\text{mand}}$ (`3A`): **KHÔNG loại**; gắn `conflicts_with_personal_calendar = True`, `personal_conflict_detail = ...`, và thêm `"conflicts_with_personal_calendar"` vào `warnings`.

### 2.3. Phân loại `display_track`, Đồ thị xung đột khoảng thời gian $\mathcal{K}_{\text{time}}$ (`1B`) & Lớp lịch cá nhân (`2A`)

#### A. Phân loại `display_track` & `blocks_time` (theo thứ tự ưu tiên Case A → D)

1. **Case A — Online không cố định giờ (`display_track = "online_flexible"`, `blocks_time = False`):**
   - `is_online == True` và thuộc 1 trong 3 dạng: thiếu `start_datetime`; hoặc `start = 00:00:00` & `not has_explicit_end`; hoặc online nhiều ngày / `(ev_end - ev_start) > 6h`.
2. **Case B — Chiến dịch / cuộc thi $\ge 3$ ngày (`display_track = "long_campaign"`, `blocks_time = False`):**
   - `(ev_end.date() - ev_start.date()).days >= 3` (cảnh báo `long_campaign_unblocked`).
3. **Case C — Offline/Hybrid chỉ có ngày (`display_track = "date_only_unscheduled"`, `blocks_time = False` — `4A`):**
   - `not is_online`, `ev_start` có giờ `00:00:00`, và `not has_explicit_end` (vd `id=46, 62`).
   - Không khóa khung giờ trên lưới trục giờ thực; đưa vào `flexible_events` (hiển thị tại dải All-day / Chưa rõ giờ) kèm cảnh báo `missing_exact_time`.
4. **Case D — Sự kiện có thời gian cố định (`display_track = "fixed_schedule"`, `blocks_time = True`):**
   - Mọi sự kiện còn lại (gồm `offline`/`hybrid < 3` ngày có giờ cụ thể, và `online <= 6h` có giờ cụ thể).
   - Đặt khoảng thời gian hiệu dụng $s_i = \text{ev\_start}$, $e_i = \text{ev\_end}$ và đưa $i \in E_{\text{timed}}$.

#### B. Đồ thị xung đột khoảng thời gian $\mathcal{K}_{\text{time}}$ (`1B`)

Với mọi cặp $i, k \in E_{\text{timed}}$ ($i < k$), xác định đệm cố định giữa hai sự kiện:
$$\Delta(i, k) = \begin{cases} \texttt{online\_buffer\_min} = 0\text{ phút} & \text{nếu cả } i \text{ và } k \text{ đều là } \texttt{online} \\ \texttt{offline\_buffer\_min} = 30\text{ phút} & \text{ngược lại} \end{cases}$$

Hai sự kiện $i, k$ **xung đột** ($(i, k) \in \mathcal{K}_{\text{time}}$) khi và chỉ khi:
$$s_i < e_k + \Delta(i, k) \quad \land \quad s_k < e_i + \Delta(i, k)$$

- Trong CP-SAT có thể nạp trực tiếp từng cạnh `model.Add(x[i] + x[k] <= 1)` (với $n \le 200$ và mật độ thưa trong 1 tuần, số cạnh rất nhỏ, giải trong vài ms) hoặc nén theo clique cực đại để tăng tốc truyền lan ràng buộc.

#### C. Trích xuất lớp lịch cá nhân `personal_events` & `merged_busy` (`2A`)

Từ `ScheduleContext` (Google Calendar + lịch học TKB M4):
1. **`weekly_slots`**: mở rộng theo từng ngày $d \in [\text{week\_start.date()}, \text{week\_end.date()})$ (tôn trọng `valid_from`/`valid_until`), tạo `PersonalCalendarItem(is_all_day=False, busy_status="busy", blocks_schedule=True, source="weekly_slot")`.
2. **`busy_intervals`**: với mỗi `BusyInterval` giao với `[week_start, week_end)`:
   - Kiểm tra **`is_all_day`**: `"T" not in str(item.start_datetime)` (định dạng `YYYY-MM-DD` từ Google Calendar All-day).
   - Nếu `is_all_day == True`: tạo `PersonalCalendarItem(is_all_day=True, busy_status="busy", blocks_schedule=False, source="google_calendar")`.
   - Nếu `is_all_day == False`: tạo `PersonalCalendarItem(is_all_day=False, busy_status="busy", blocks_schedule=True, source="google_calendar")`.
3. **`flexible_intervals`** (`transparency == "transparent"` / Free từ Google Calendar):
   - Tạo `PersonalCalendarItem(is_all_day=("T" not in start), busy_status="free", blocks_schedule=False, source="google_calendar")`.
4. **Hợp khoảng chặn (`merged_busy`):**
   - Lọc các mục có `blocks_schedule == True` (không phân biệt chúng có tự overlap nhau hay không), sắp xếp theo `start` tăng dần và **merge các khoảng giao/liền nhau** (nhưng giữ riêng cờ `is_exam = True` cho phần từ sự kiện thi để phục vụ quy tắc online).
   - Toàn bộ danh sách `personal_events` (cả trùng giờ, `free`, `all-day`) được trả về trong `PlannerResult.personal_events` để UI hiển thị đầy đủ lịch cá nhân.

### 2.4. Chuẩn hóa tham số `p_i`, `d_i`, `duration_i`, `C`, `I_user` & Defensive Pre-Check

- **$p_i$, $d_i$**: giữ nguyên công thức v1.0.
- **$\text{duration}_i$ (phút):** nếu `blocks_time == False` (`online_flexible`, `long_campaign`, `date_only_unscheduled`) dùng `online_flexible_effort_min = 60` phút; ngược lại $\min((\text{ev\_end} - \text{ev\_start})\text{ phút}, \text{max\_duration\_cap\_min} = 480)$.
- **Tập cố định $C = C_{\text{user}} \cup C_{\text{mand}}$** và **Tập quan tâm $I_{\text{user}}$**:
  - $C_{\text{user}}$: `event_subscription.status IN ('registered', 'in_progress')`.
  - $I_{\text{user}}$: `event_subscription.status == 'interested'` (nếu một event vừa ở $C$ vừa ở $I_{\text{user}}$ thì $C$ thắng).
- **Defensive Pre-Check (`PlannerValidationError` HTTP `400`):**
  1. Không có 2 sự kiện ĐRL nào trong $C_{\text{user}} \cup C_{\text{mand}}$ xung đột khoảng thời gian với nhau ($(i, k) \in \mathcal{K}_{\text{time}}$). *(Lưu ý `3A`: trùng với `personal_events` **không** ném lỗi mà chỉ gắn cảnh báo `conflicts_with_personal_calendar`.)*
  2. $|C_{\text{user}}| \le K$ *(miễn $C_{\text{mand}}$)*.
  3. $\sum_{i \in C_{\text{user}}} d_i \le B$ *(nếu $B$ không rỗng; miễn $C_{\text{mand}}$)*.
  4. Không có 2 sự kiện nào trong $C_{\text{user}} \cup C_{\text{mand}}$ thuộc cặp `exclusive_with`.

---

## §3. Mô hình Toán học CP-SAT (3 Tầng — v2.0)

### 3.1. Bảng ký hiệu cập nhật

| Ký hiệu | Miền giá trị / Kiểu | Ý nghĩa |
|---|---|---|
| $E$ | $\{0, \dots, n-1\}$ | Tập ứng viên vượt qua P5, còn hạn đăng ký (`5A`), không trùng `merged_busy` (trừ $C$), và nằm trong khung 7 ngày. |
| $E_{\text{timed}}$ | $E_{\text{timed}} \subseteq E$ | Tập sự kiện có giờ cố định (`display_track == "fixed_schedule"`, `blocks_time == True`), mang khoảng $[s_i, e_i)$. |
| $\mathcal{K}_{\text{time}}$ | Tập cặp $(i, k) \subseteq E_{\text{timed}}^2$ | Các cặp sự kiện ĐRL xung đột khoảng thời gian theo `D-P7P-3` ($\Delta \in \{0, 30\}$ phút). |
| $C_{\text{user}}, C_{\text{mand}}, C$ | Tập con của $E$ | Sự kiện đã ĐK (`registered`/`in_progress`), bắt buộc `6.4` (miễn `K`, `B`), $C = C_{\text{user}} \cup C_{\text{mand}}$. |
| $I_{\text{user}}$ | $I_{\text{user}} \subseteq E \setminus C$ | Sự kiện sinh viên đánh dấu `"interested"` (`6A`). |
| $\gamma_{\text{int}}, \beta_{\text{int}}$ | `0.55`, `0.25` | Hệ số giảm chi phí ở Core Plan và điểm thưởng phù hợp ở Optional cho $I_{\text{user}}$. |
| $p_i, d_i, R_c, R_{\text{total}}, \text{Target}, K, K_{\text{opt}}, B$ | Như v1.0 | Điểm dự kiến, phí, trần nhóm/tổng, mục tiêu tuần, hạn mức số lượng và ngân sách. |
| $x_i, g_c, G$ | Biến CP-SAT | Như v1.0 ($n + 12$ biến nguyên/nhị phân). |

### 3.2. Hệ ràng buộc cốt lõi ($\mathcal{F}_{\text{base}}$)

- **`(C1)` Sự kiện cố định:** $x_i \in \{0, 1\}\ \forall i \in E$, và $x_i = 1\ \forall i \in C_{\text{user}} \cup C_{\text{mand}}$.
- **`(C2)` Không trùng khoảng thời gian giữa các sự kiện ĐRL (`1B` — thay thế $\sum a_{ij} x_i \le 1$):**
  $$x_i + x_k \le 1 \quad \forall (i, k) \in \mathcal{K}_{\text{time}}$$
- **`(C3)` Loại trừ rubric (`exclusive_with`):** $x_i + x_k \le 1\ \forall (i, k) \in \mathcal{X}_{\text{excl}}$.
- **`(C4)` Trần nhóm:** $\text{raw}_c = \sum_{i \in E_c} p_i x_i,\; g_c = \min(R_c, \text{raw}_c)\ \forall c \in \mathcal{G}$.
- **`(C5)` Trần tổng 100:** $\text{sum\_g} = \sum_{c \in \mathcal{G}} g_c,\; G = \min(R_{\text{total}}, \text{sum\_g})$.
- **`(C6)` Giới hạn $K$ (miễn $C_{\text{mand}}$):** $\sum_{i \in E \setminus C_{\text{mand}}} x_i \le K$.
- **`(C7)` Giới hạn ngân sách $B$ (miễn $C_{\text{mand}}$):** $\sum_{i \in E \setminus C_{\text{mand}}} d_i x_i \le B$.

### 3.3. Tầng 1 — Feasibility (`Step 1`)

Giữ nguyên như v1.0: giải $\max G$ trên $\mathcal{F}_{\text{base}}$ để lấy $G^*$ và $T_{\text{eff}} = \min(\text{Target}, G^*)$.

### 3.4. Tầng 2 — Core Plan (`Step 2`) với ưu tiên mềm `interested` (`6A`)

- Ràng buộc: $\mathcal{F}_{\text{base}}$ + **`(C8)`** $G \ge T_{\text{eff}}$.
- Tính $\text{cost}_i^{(\text{mode})}$ gốc như v1.0 ($\ge \varepsilon = 0.05$).
- Áp dụng **ưu tiên mềm cho $I_{\text{user}}$ (`D-P7P-20`):**
  $$\text{cost}_i' = \begin{cases} \max\!\big(\varepsilon,\; \gamma_{\text{int}} \cdot \text{cost}_i^{(\text{mode})}\big) & \text{nếu } i \in I_{\text{user}} \quad (\gamma_{\text{int}} = 0.55) \\ \text{cost}_i^{(\text{mode})} & \text{ngược lại} \end{cases}$$
- Hàm mục tiêu: $\min \sum_{i \in E} \text{cost}_i' \cdot x_i$ (cộng tie-break `Urgency_i` $\le 5$ đơn vị trên thang `10_000`).
- Nếu $G^* < \text{Target}$ $\to$ dừng, trả `status = "partial_target"`.

### 3.5. Tầng 3 — Optional (`Step 3`) với ưu tiên mềm `interested` (`6A`)

- Ràng buộc: giữ **`(C1) + (C1')`** ($x_i = 1\ \forall i \in C \cup \text{Core}$), **`(C2)`** (interval non-overlap $\mathcal{K}_{\text{time}}$), **`(C3)–(C5)`**, **`(C7)`**, và **`(C9)`** $\sum_{i \in E \setminus \text{Core}} x_i \le K_{\text{opt}}$.
- Độ phù hợp đơn lẻ có thưởng `interested`:
  $$u_i = 0.60 \cdot \text{Int}_i + 0.40 \cdot \text{Fit}_i, \qquad u'_i = \min\!\Big(1.0,\; u_i + \beta_{\text{int}} \cdot \mathbb{I}[i \in I_{\text{user}}]\Big) \quad (\beta_{\text{int}} = 0.25)$$
- Hàm mục tiêu:
  $$\max \; \alpha_{\text{opt}} \cdot \frac{G - G_{\text{core}}}{P_{\text{ref}}} \;+\; \sum_{i \in E \setminus \text{Core}} \big(u'_i - \theta\big) \cdot x_i$$

### 3.6. Hậu kiểm với Module 6

Giữ nguyên như v1.0: đối chiếu `metrics_core` và `metrics_total` qua `RubricCreditEngine`, đảm bảo $|G_{\text{solver}} - G_{\text{module6}}| \le 0.01$.

---

## §4. Thuật toán Greedy Fallback (v2.0)

Cập nhật từ v1.0:
- Thay mảng `used_sessions[0..20]` bằng tập **`selected_timed`** (các sự kiện $k \in S \cap E_{\text{timed}}$).
- Khi kiểm tra ứng viên $i$: nếu $i \in E_{\text{timed}}$, loại ngay nếu $\exists k \in \texttt{selected\_timed}$ sao cho $(i, k) \in \mathcal{K}_{\text{time}}$ (cùng hàm `has_interval_conflict(i, k)` với CP-SAT).
- Chiến lược A, Chiến lược B và bước Optional dùng trực tiếp $\text{cost}_i'$ và $u'_i$ đã áp dụng ưu tiên mềm cho $I_{\text{user}}$.

---

## §5. Kiến trúc Module & Hợp đồng Dữ liệu (I/O Contract v2.0)

File triển khai chính: [planner.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/planner.py) (export qua [\_\_init\_\_.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/__init__.py)).

### 5.1. Dataclasses chính (v2.0)

```python
VALID_PLANNER_MODES = ("fast", "interest", "balanced")
VALID_DISPLAY_TRACKS = (
    "fixed_schedule",
    "online_flexible",
    "long_campaign",
    "date_only_unscheduled",
)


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
    allow_confirmed_personal_conflict: bool = True   # 3A: giữ C khi trùng lịch cá nhân + gắn warning
    offline_buffer_min: int = 30                     # 1B: đệm cố định khi có >=1 event offline/hybrid
    online_buffer_min: int = 0                       # 1B: đệm giữa 2 event online có giờ cố định
    async_online_multiday_no_session_block: bool = True
    async_online_max_hours: float = 6.0
    online_flexible_effort_min: int = 60
    long_campaign_max_days: int = 3
    interested_cost_multiplier: float = 0.55         # 6A: giảm cost Core Plan cho status="interested"
    interested_optional_bonus: float = 0.25          # 6A: thưởng suitability ở Step 3 Optional
    interested_bypass_zero_gain: bool = False        # 6A: giữ P5 F8 mặc định
    fast_weights: Tuple[float, float] = (0.65, 0.35)
    interest_weights: Tuple[float, float] = (0.85, 0.15)
    balanced_weights: Tuple[float, float, float] = (0.45, 0.35, 0.20)
    use_profile_weights_in_balanced: bool = False
    optional_alpha_gain: float = 0.40
    optional_p_ref: float = 10.0
    optional_suitability_weights: Tuple[float, float] = (0.60, 0.40)
    optional_hurdle_theta: float = 0.60
    scale_points: int = 100
    scale_objective: int = 10_000
    max_time_seconds: float = 1.0
    prefer_cpsat: bool = True


@dataclass(frozen=True)
class PlannerRequest:
    week_start: Optional[str] = None
    weekly_target: Optional[float] = None
    mode: str = "balanced"
    max_events_k: int = 4
    max_optional_k: Optional[int] = None
    max_budget_vnd: Optional[int] = None
    confirmed_event_ids: List[str] = field(default_factory=list)   # registered / in_progress
    interested_event_ids: List[str] = field(default_factory=list)  # 6A: interested
    reference_now: Optional[str] = None


@dataclass(frozen=True)
class PersonalCalendarItem:
    event_id: str
    title: str
    start_datetime: str
    end_datetime: str
    is_all_day: bool
    busy_status: str                 # "busy" | "free"
    blocks_schedule: bool            # True chỉ khi timed + busy
    source: str                      # "google_calendar" | "weekly_slot"
    location: Optional[str] = None
    is_exam: bool = False


@dataclass(frozen=True)
class PlannedEventItem:
    event_id: str
    title: str
    tier: str                        # "pinned" | "mandatory" | "core" | "optional"
    rubric_item_id: Optional[str]
    parent_group_id: Optional[str]
    expected_points: float
    marginal_effective_points: float
    fee_vnd: int
    fee_unknown: bool
    online_mode: Optional[str]
    display_track: str               # "fixed_schedule" | "online_flexible" | "long_campaign" | "date_only_unscheduled"
    is_online_flexible: bool
    is_long_campaign: bool
    is_interested: bool              # 6A
    conflicts_with_personal_calendar: bool = False  # 3A
    personal_conflict_detail: Optional[str] = None  # 3A
    start_datetime: Optional[str] = None
    end_datetime: Optional[str] = None
    duration_min: int = 0
    estimated_travel_min: int = 0
    interest: float = 0.0
    fit: float = 0.0
    urgency: float = 0.0
    mode_cost: float = 0.0
    optional_net_utility: Optional[float] = None
    warnings: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class PlanMetrics:
    event_count: int
    timed_event_count: int
    flexible_event_count: int
    online_count: int
    offline_count: int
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
    status: str                                   # "optimal" | "partial_target" | "empty_pool"
    is_target_feasible: bool
    mode: str
    week_start: str
    week_end: str
    raw_target_points: float
    target_points: float
    target_capped_by_total: bool
    target_source: str
    max_achievable_points: float
    shortfall_points: float
    constraints_applied: Dict[str, Any]           # gồm cả confirmed_event_ids, mandatory_event_ids, interested_event_ids
    core_events: List[PlannedEventItem]
    optional_events: List[PlannedEventItem]
    timed_plan_events: List[PlannedEventItem]     # Các mục fixed_schedule từ Core ∪ Optional lên trục giờ thực
    personal_events: List[PersonalCalendarItem]   # Lớp lịch cá nhân Google Calendar + weekly_slots (cho phép overlap)
    flexible_events: List[PlannedEventItem]       # online_flexible + long_campaign + date_only_unscheduled
    metrics_core: PlanMetrics
    metrics_total: PlanMetrics
    excluded_from_week: List[Dict[str, Any]]
    warnings: List[str]
    solver_info: Dict[str, Any]
```

### 5.2. Public API của `WeeklySchedulePlanner`

```python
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
        schedule_context: Optional[ScheduleContext] = None,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> PlannerResult: ...
```

---

## §6. Cập nhật cấu hình (`configs/recommendation_config.yaml`)

Cập nhật nhánh `selection.planner` trong [recommendation_config.yaml](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/configs/recommendation_config.yaml):

```yaml
selection:
  planner:
    enabled: true
    default_mode: "balanced"
    default_max_events_k: 4
    default_k_opt: 2
    default_event_duration_min: 120
    max_duration_cap_min: 480
    effort_ref_min: 240.0
    cost_epsilon: 0.05
    auto_pin_mandatory: true
    allow_confirmed_personal_conflict: true     # 3A
    offline_buffer_min: 30                        # 1B
    online_buffer_min: 0                          # 1B
    async_online_multiday_no_session_block: true
    async_online_max_hours: 6.0
    online_flexible_effort_min: 60
    long_campaign_max_days: 3
    interested_cost_multiplier: 0.55              # 6A
    interested_optional_bonus: 0.25               # 6A
    interested_bypass_zero_gain: false            # 6A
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
      p_ref: 10.0
      suitability_interest_weight: 0.60
      suitability_fit_weight: 0.40
      hurdle_theta: 0.60
    solver:
      prefer_cpsat: true
      max_time_seconds: 1.0
      scale_points: 100
      scale_objective: 10000
```

---

## §7. Hợp đồng API Backend & Pipeline (`calendar.py`, `filter.py`, `pipeline.py`, `client.js`)

### 7.1. Thay đổi tại các module tích hợp

1. **[calendar.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/schedule/calendar.py) & [engine.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/schedule/engine.py) (`2A`):**
   - Trong `add_calendar_events(...)`, khi `first.get("dateTime")` vắng mặt (chỉ có `first.get("date")`, tức sự kiện **All-day**): không đẩy vào `busy_intervals` chặn lịch, mà đẩy vào `flexible_intervals` (hoặc gắn metadata `is_all_day=True` để `ScheduleEngine` không chặn và Planner xuất vào `personal_events` với `is_all_day=True, blocks_schedule=False`).
2. **[filter.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/filter.py) (`3A`):**
   - Với sự kiện thuộc `confirmed_event_ids` (`C_user`) hoặc `mandatory_info.is_mandatory` (`6.4`), khi bật cờ `allow_confirmed_schedule_conflict` (mặc định `True` trong luồng Planner): **miễn `F5 (schedule_conflict)`** để sự kiện vẫn đi qua P5 và được Planner gắn cảnh báo `conflicts_with_personal_calendar`. *(Hành vi `F5` mặc định cho Feed MMR `/run` & `/mmr` không truyền `confirmed_event_ids` vẫn giữ nguyên 100%.)*
3. **[pipeline.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/recommendation/pipeline.py) (`5A`, `6A`, `2A`):**
   - Khi `use_db_user == True` mà payload không có `reference_now`: dùng `datetime.now(UTC+7)` thay cho `"2026-10-01T08:00:00+07:00"`.
   - Khi đọc `event_subscription`: tách thêm `st == "interested"` vào `db_interested_ids` → truyền `interested_event_ids` vào `PlannerRequest`.
   - Truyền `schedule_context=schedule_context` vào `active_planner.plan(...)`.
4. **[client.js](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/frontend/client.js) (`5A`) & [recommendation_controller.py](file:///Users/Apple/Documents/Computational%20Thinking/No-Le-DRL/src/backend/recommendation_controller.py):**
   - Đổi `loadWeeklyPlan()` trong `client.js` từ `POST /api/recommendation/plan` sang **`POST /api/client/plan`** để luôn bind `user_id` từ session, `use_db_user = True` (`reference_now = now()`) và `calendar_token` Google Calendar.

### 7.2. Ví dụ JSON Response (`POST /api/client/plan` — `200 OK`)

```json
{
  "pipeline_summary": {
    "total_input": 116,
    "predicted_input": 48,
    "eligible_after_p5": 19,
    "in_week_candidates": 5,
    "confirmed_event_ids": ["db_20"],
    "interested_event_ids": ["db_98"],
    "reference_now": "2026-12-09T23:45:00+07:00"
  },
  "demo_module4_state": {
    "engine": "src.schedule.ScheduleEngine",
    "calendar_status": "google_connected",
    "busy_intervals_count": 6,
    "flexible_intervals_count": 2
  },
  "planner_result": {
    "status": "optimal",
    "mode": "balanced",
    "week_start": "2026-12-07",
    "week_end": "2026-12-14",
    "core_events": [
      {
        "event_id": "db_20",
        "tier": "pinned",
        "display_track": "fixed_schedule",
        "is_interested": false,
        "conflicts_with_personal_calendar": true,
        "personal_conflict_detail": "Trùng Họp nhóm đồ án (14:00–15:30)",
        "start_datetime": "2026-12-09T14:00:00+07:00",
        "end_datetime": "2026-12-09T16:00:00+07:00",
        "warnings": ["conflicts_with_personal_calendar"]
      }
    ],
    "optional_events": [
      {
        "event_id": "db_98",
        "tier": "optional",
        "display_track": "fixed_schedule",
        "is_interested": true,
        "conflicts_with_personal_calendar": false,
        "start_datetime": "2026-12-11T18:30:00+07:00",
        "end_datetime": "2026-12-11T20:20:00+07:00"
      }
    ],
    "timed_plan_events": [ "... (fixed_schedule items from Core ∪ Optional) ..." ],
    "personal_events": [
      {
        "event_id": "gcal_abc1",
        "title": "Họp nhóm đồ án",
        "start_datetime": "2026-12-09T14:00:00+07:00",
        "end_datetime": "2026-12-09T15:30:00+07:00",
        "is_all_day": false,
        "busy_status": "busy",
        "blocks_schedule": true,
        "source": "google_calendar"
      },
      {
        "event_id": "gcal_allday_1",
        "title": "Hạn nộp bài tập lớn",
        "start_datetime": "2026-12-10",
        "end_datetime": "2026-12-11",
        "is_all_day": true,
        "busy_status": "busy",
        "blocks_schedule": false,
        "source": "google_calendar"
      }
    ],
    "flexible_events": [ "... (online_flexible, long_campaign, date_only_unscheduled) ..." ],
    "excluded_from_week": [
      { "event_id": "db_25", "reason_code": "registration_closed", "detail": "Hết hạn ĐK 2026-11-11" }
    ]
  }
}
```

---

## §8. Thiết kế giao diện Week Time-Grid Calendar (Client Web App & Prototype Tab 5)

Thay thế bảng 7×3 buổi (Sáng/Chiều/Tối) bằng **Week Time-Grid kiểu Google Calendar**:
1. **Dải trên cùng — All-day & Linh hoạt trong tuần:**
   - Hiển thị sự kiện `personal_events` có `is_all_day == True` (Google Calendar) cùng với `flexible_events` của Planner (`online_flexible`, `long_campaign`, `date_only_unscheduled` kèm badge `Thiếu giờ cụ thể`).
2. **Lưới trục giờ thực (`06:00–23:00` × 7 ngày `T2..CN`):**
   - Đặt vị trí và chiều cao khối theo `(start_datetime, end_datetime)` thực tế.
   - **Lớp lịch cá nhân (`personal_events` có giờ):** nền xám/xanh nhạt (`busy` viền đặc, `free` viền mờ). Khi nhiều lịch cá nhân overlap nhau cùng giờ → áp dụng thuật toán chia cột song song (`column layout`) để hiển thị đầy đủ không che khuất nhau.
   - **Lớp sự kiện ĐRL (`timed_plan_events`):** phân biệt màu theo `tier` (`mandatory` đỏ, `pinned` tím, `core` xanh ngọc, `optional` cam nét đứt). Nếu `is_interested == True` → gắn badge `"Quan tâm"`; nếu `conflicts_with_personal_calendar == True` → hiển thị cạnh lịch cá nhân bị trùng kèm icon cảnh báo `⚠ Trùng lịch cá nhân`.

---

## §9. Kế hoạch kiểm thử v2.0 (`tests/test_planner.py`)

| # | Nhóm kiểm thử | Kịch bản & Bất biến cần xác minh |
|---|---|---|
| **T1** | **Phân loại Track & Xung đột khoảng thời gian (`1B`, `4A`)** | (a) 2 sự kiện cùng tối (`18:00–19:00` & `20:00–21:00`) được phép chọn cùng lúc (hết giới hạn 21 buổi); (b) 2 sự kiện offline cách nhau `20p < 30p` bị chặn bởi `offline_buffer_min = 30`, trong khi 2 sự kiện online sát giờ (`0p` gap) hợp lệ với `online_buffer_min = 0`; (c) Offline chỉ có ngày (`00:00:00`, `end=None`) vào `flexible_events` với `display_track="date_only_unscheduled"` và `blocks_time=False` (`4A`). |
| **T2** | **Trần điểm 2 tầng, kẹp Target & thứ tự hiển thị** | Bảo toàn kiểm thử trần `C1..C5`, tổng `100`, kẹp `Target`, thứ tự `core_events`/`optional_events`, `marginal_effective_points`, và khớp Module 6. |
| **T3** | **Phân nhánh `Step 1 → Step 2` (`feasible` vs `partial_target`)** | Bảo toàn nhánh `optimal`, `partial_target` (kèm tie-breaker), và `Target == 0`. |
| **T4** | **Phân biệt hành vi 3 chế độ `Core Plan`** | Bảo toàn `fast`, `interest` (tránh bẫy per-event), `balanced`, và sàn $\varepsilon > 0$. |
| **T5** | **Tầng `Optional` & ngưỡng hurdle $\theta$** | Bảo toàn hurdle $\theta$, `K_opt` vượt nhẹ `K`, ngân sách chung `B`, và không trùng khoảng thời gian trên toàn bộ `Core ∪ Optional`. |
| **T6** | **`C_user`, `6.4` (`C_mand`) & `exclusive_with`** | Bảo toàn nạp `registered`/`in_progress`, miễn `K`/`B` cho `6.4`, `exclusive_with`, và `PlannerValidationError` khi 2 sự kiện trong `C` tự trùng giờ hoặc vượt `K`/`B`. |
| **T7** | **Greedy Fallback & So sánh CP-SAT** | Cập nhật Greedy dùng `has_interval_conflict`; kiểm tra 0 trùng giờ, `<= 1.0s` trên 200 ứng viên. |
| **T8** | **API End-to-End (`/api/client/plan` & `/api/recommendation/plan`)** | Kiểm tra `timed_plan_events`, `personal_events`, `flexible_events`, tách ngân sách P5/Planner (`D-P7P-14`), và `400` khi input sai. |
| **T9** | **Google Calendar Personal Layer (`2A` & `3A`)** | (a) Nhiều lịch cá nhân tự overlap nhau trong `ScheduleContext` vẫn giải `optimal` (không `infeasible`) và xuất đủ vào `personal_events`; (b) Sự kiện `Free` (`transparent`) và `All-day` (`2026-12-10`) có `blocks_schedule=False` và không chặn ĐRL; (c) `C_user` hoặc `6.4` trùng lịch cá nhân vẫn được giữ trong kế hoạch với `conflicts_with_personal_calendar=True`. |
| **T10** | **Deadline Guard (`5A`) & `interested` Soft Priority (`6A`)** | (a) Khi `use_db_user=True` không truyền `reference_now`, dùng `now()` (không dùng `2026-10-01`); (b) Sự kiện chưa ĐK có `reg_end < reference_now` (dù `ev_start` nằm trong tuần) bị loại với `registration_closed`; (c) Sự kiện `interested` thắng sự kiện tương đương ở Core Plan (nhờ $\gamma_{\text{int}} = 0.55$) và vượt hurdle ở Optional (nhờ $\beta_{\text{int}} = +0.25$), nhưng vẫn bị chặn nếu hết hạn ĐK. |

---

## §10. Thứ tự triển khai v2.0 (Sau khi duyệt đặc tả)

1. **`configs/recommendation_config.yaml`:** cập nhật nhánh `selection.planner` theo §6.
2. **`src/schedule/calendar.py` & `src/schedule/engine.py`:** đánh dấu và tách sự kiện All-day không chặn lịch (`2A`).
3. **`src/recommendation/filter.py`:** miễn `F5 (schedule_conflict)` cho `confirmed_event_ids` & bắt buộc `6.4` khi bật cờ từ luồng Planner (`3A`).
4. **`src/recommendation/planner.py`:** viết lại tầng tiền xử lý & solver sang Interval-Based CP-SAT + Greedy Fallback (`1B`, `4A`), `personal_events` (`2A`), `conflicts_with_personal_calendar` (`3A`), `registration_closed` (`5A`), và ưu tiên mềm `I_user` (`6A`).
5. **`src/recommendation/pipeline.py`:** real-time `reference_now = now()` cho `use_db_user=True` (`5A`), nạp `interested_event_ids` (`6A`), truyền `schedule_context` vào `planner.plan(...)`.
6. **Frontend (`src/frontend/client.js`, `src/frontend/client.html`, `prototype/`):** đổi `client.js` sang `/api/client/plan` (`5A`) và nâng cấp UI từ lưới 7×3 sang **Week Time-Grid** hiển thị `personal_events` (cho phép overlap) + `timed_plan_events` + `flexible_events`.
7. **Kiểm thử (`tests/test_planner.py` & regression):** cập nhật `T1`–`T8`, bổ sung `T9`–`T10`, chạy `pytest` xác minh toàn bộ.

---

## §11. Phạm vi ngoài v2.0 (Future Work)

1. **Đệm di chuyển động giữa 2 sự kiện ĐRL liên tiếp (`1A`):** nâng từ đệm cố định `30` phút sang tính theo cặp cơ sở thực tế từ Module 4 (`cùng cơ sở: 15p`, `CS1 ↔ CS2: 45p`) và tùy chọn trần số sự kiện ĐRL/ngày `M`.
2. **Lập kế hoạch đa tuần / cả học kỳ:** mở rộng cho khung 4 tuần hoặc toàn học kỳ.
3. **Gợi ý dự phòng thay thế (Substitute Events):** đề xuất 1–2 sự kiện thay thế cho mỗi mục trong `Core`.
4. **Tích hợp giải thích tự nhiên (P8 Explain for Planner):** sinh giải thích cấp kế hoạch.
5. **Hiệu chỉnh tham số ưu tiên mềm & trọng số:** tinh chỉnh $\gamma_{\text{int}}, \beta_{\text{int}}, \theta$ theo dữ liệu sử dụng thực tế.
