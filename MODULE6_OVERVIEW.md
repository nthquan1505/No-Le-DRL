# Module 6: Credit Calculation & Evaluation — Tài liệu Tổng quan & Workflow cho Nhóm

Tài liệu này giúp các thành viên trong nhóm (`Module 3`, `Module 5`, `Module 7`, `Module 8`) nắm nhanh **đọc file nào**, **workflow tính điểm hoạt động ra sao**, và **gọi API/hàm nào để tích hợp**.

---

## 1. Bản đồ File (Team nên đọc theo thứ tự này)

| Thứ tự | File | Mục đích | Dành cho ai |
| :---: | :--- | :--- | :--- |
| **1** | `MODULE6_OVERVIEW.md` *(file này)* | Hiểu toàn bộ workflow, cách gọi hàm & hợp đồng Input/Output | **Cả nhóm** |
| **2** | `credits.py` | Code lõi Module 6 (`CreditCalculationModule` + `CreditCalculatorProtocolAdapter`) | Dev tích hợp (`Module 3`, `5`, `7`, `8`) |
| **3** | `benchmark_credits.json` & `eval_report.json` | Bộ `25` ca kiểm thử chuẩn & số liệu kiểm chứng (`100%` pass) | Nhóm làm **Evaluation Pack** & **Báo cáo** |
| **4** | `RISK_PACK_MODULE6.md` | 6 rủi ro kỹ thuật/nghiệp vụ & hướng giảm thiểu | Nhóm làm **Risk Pack** & **Báo cáo** |
| **5** | `evaluate_credits.py` | Script chạy lại toàn bộ benchmark + `108` sự kiện `scrape_1311.json` | Kiểm thử / CI |

---

## 2. Workflow Tổng quan của Module 6

```mermaid
flowchart TD
    IN["Input: Event + Role (participant/btc/ctv) + Level (truong/khoa)"] --> S1["1. map_event_to_drl_criteria() / calculate_event_credit()\nĐối chiếu Điều 4, Điều 5 & Phụ lục QĐ 1028"]
    S1 --> S2["2. Cộng dồn vào điểm sàn mặc định (50đ)\nMuc_1: 15 | Muc_2: 15 | Muc_3: 10 | Muc_4: 10 | Muc_5: 0 | Muc_6: 0"]
    S2 --> S3["3. validate_max_cap_limit() — Giới hạn Lớp 1\nMuc_1..5: 30 / 20 / 25 / 25 / 30 | Muc_6: Không giới hạn"]
    S3 --> S4["4. Giới hạn Lớp 2 & Xếp loại\nÉp tổng vào [0, 100] (Điều 4) -> Phân loại 6 bậc (Điều 7)"]
    S4 --> OUT["Output JSON Payload / LedgerEvaluation\n(total_earned_points, classification, capped_by_category, max_cap_alerts)"]
```

---

## 3. Quy tắc Tính điểm theo Quy chế 1028/QĐ-KHTN-CTSV

### A. Điểm nền mặc định (`50đ`) & Mức tối đa Lớp 1
- **Điểm mặc định (không vi phạm)**: `Muc_1 (15đ)` + `Muc_2 (15đ)` + `Muc_3 (10đ)` + `Muc_4 (10đ)` = **`50đ`**.
- **Giới hạn tối đa từng Mục (Khoản 2 Điều 4)**:
  - `Muc_1` (Học tập & NCKH): tối đa **`30đ`**
  - `Muc_2` (Chấp hành nội quy): tối đa **`20đ`**
  - `Muc_3` (Chính trị, VH-VN, TDTT): tối đa **`25đ`**
  - `Muc_4` (Xây dựng cộng đồng): tối đa **`25đ`**
  - `Muc_5` (Nội dung khuyến khích): tối đa **`30đ`**
  - `Muc_6` (Điểm trừ): **không giới hạn** (`max_cap = None`)
- **Giới hạn Lớp 2**: Tổng `6` mục sau Lớp 1 được chốt trong đoạn **`[0, 100]`** (Khoản 3, 4 Điều 4).

### B. Quy đổi điểm theo Vai trò (`role`) & Cấp tổ chức (`level`)
Hàm `calculate_event_credit(event, role=..., level=...)` tự động quy đổi điểm khi cùng một sự kiện có vai trò khác nhau:

| Vai trò (`role`) | `Muc_1` (Mục 1.7) | `Muc_3` (Mục 3.14) | `Muc_4` (Mục 4.4) |
| :--- | :--- | :--- | :--- |
| **`participant`** *(Tham gia)* | Theo tiểu mục (`1.5`: 15đ, `1.6/1.8/1.9`: 5đ) | `3.1`: Trường **10đ** / Khoa **5đ**; các mục khác **5đ** | `4.2`: **10đ**; `4.3`: `<24h` **5đ** / `24h–<1w` **10đ** / `>=1w` **15đ** |
| **`btc`** *(Ban tổ chức)* | **10đ** | Trường **10đ** / Khoa **5đ** | Trường **10đ** / Khoa **5đ** |
| **`ctv`** *(Cộng tác viên)* | **5đ** | Trường **5đ** / Khoa **3đ** | Trường **5đ** / Khoa **3đ** |

---

## 4. Cách các Module khác gọi Module 6

### A. Dành cho Module 3 (`Classification & Recommendation`)
Module 6 đã có sẵn lớp **`CreditCalculatorProtocolAdapter`** khớp hoàn toàn `CreditCalculatorProtocol` trong `module6/interface.py` (nhánh `module-3`):
```python
from credits import CreditCalculatorProtocolAdapter

adapter = CreditCalculatorProtocolAdapter()
estimate = adapter.estimate_event_credit(event, rubric_item_id="3.2", ledger=user_ledger, role="btc", inferred_level="truong")
shortfall = adapter.compute_group_shortfall(user_ledger)   # Lấy remaining_cap_by_group để ưu tiên gợi ý
evaluation = adapter.evaluate_ledger(user_ledger)          # Tính điểm tổng học kỳ
```

### B. Dành cho Module 5 (`Progress Tracking`), Module 7 (`Vault`) & Module 8 (`UI/Dashboard`)
Module 7 truyền danh sách hoạt động đã xác thực vào `calculate_earned_points()`:
```python
from credits import CreditCalculationModule, DRL_KHTN_RULES

engine = CreditCalculationModule(DRL_KHTN_RULES)
payload = engine.calculate_earned_points([
    {"title": "Bản lĩnh IT 2026", "event_category": "Academic_Competition", "role": "btc", "level": "khoa"},
    {"title": "Hiến máu đợt 1", "event_category": "Blood_Donation"},
])
```
**Output `payload` trả về**:
```json
{
  "raw_by_category": {"Muc_1": 25, "Muc_2": 15, "Muc_3": 10, "Muc_4": 20, "Muc_5": 0, "Muc_6": 0},
  "capped_by_category": {"Muc_1": 25, "Muc_2": 15, "Muc_3": 10, "Muc_4": 20, "Muc_5": 0, "Muc_6": 0},
  "subtotal_points": 70,
  "total_earned_points": 70,
  "classification": "Khá",
  "max_cap_alerts": [],
  "unmapped_events": []
}
```
- **Module 5** lấy `payload["total_earned_points"]` truyền vào `track_user_milestones(current_points, target_points)` và đọc `payload["max_cap_alerts"]`.
- **Module 8** lấy `payload["capped_by_category"]`, `payload["total_earned_points"]`, `payload["classification"]` để vẽ Dashboard & xuất báo cáo.

---

## 5. Kết quả Kiểm chứng (Evaluation Pack Summary)
Chạy lại bất cứ lúc nào bằng lệnh `python evaluate_credits.py` (chi tiết trong `eval_report.json`):
- **Tổng Benchmark Cases**: `25/25` (**`100.0%`**)
- **Event + Role Accuracy**: **`100.0%`** (`MAE = 0.0đ`)
- **Ledger Score Exact Match**: **`100.0%`** (`MAE = 0.0đ`)
- **Classification Accuracy (Điều 7)**: **`100.0%`**
- **CreditCalculatorProtocol Adapter**: **`PASS`** (`4/4` checks)
- **Độ phủ trên `108` sự kiện thực tế (`scrape_1311.json`)**: `108/108` (**`100.0%`**, `Unmapped = 0`; phân bố: `Muc_1: 54`, `Muc_3: 38`, `Muc_4: 16`)
