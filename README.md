# VA DRL — Module 6: Credit Calculation & Evaluation

Module tính điểm và đánh giá kết quả rèn luyện sinh viên thuộc hệ thống **Virtual Assistant Điểm Rèn Luyện (VA DRL)**, xây dựng theo **Quy chế 1028/QĐ-KHTN-CTSV** (Trường ĐH Khoa học Tự nhiên, ĐHQG-HCM).

## Cấu trúc thư mục
- `MODULE6_OVERVIEW.md`: **Đọc file này trước** — Tổng quan workflow, bảng quy đổi `role/level`, hướng dẫn tích hợp cho Module 3/5/7/8 và kết quả benchmark.
- `credits.py`: Core module `CreditCalculationModule` (ánh xạ hoạt động theo Điều 4/Điều 5/Phụ lục, tính điểm theo `event + role + level`, giới hạn 2 lớp, phân loại Điều 7) và `CreditCalculatorProtocolAdapter` tương thích `module6/interface.py` của nhánh `module-3`.
- `benchmark_credits.json`: Bộ `25` test cases chuẩn hóa cho Evaluation Pack (Event + Role + Level, Max-Cap 2 lớp, mốc biên Điều 7, dữ liệu crawl).
- `evaluate_credits.py`: Script chạy chấm điểm Benchmark & đo độ phủ trên `scrape_1311.json`, xuất báo cáo `eval_report.json`.
- `eval_report.json`: Kết quả kiểm chứng tự động (`25/25` PASS, `MAE = 0.0đ`, `108/108` coverage).
- `RISK_PACK_MODULE6.md`: Bảng phân tích rủi ro kỹ thuật/nghiệp vụ và biện pháp giảm thiểu cho Module 6.
- `scrape_1311.json`: `108` sự kiện thực tế tại HCMUS dùng để kiểm thử.
- `server.py` & `index.html`: Web Demo **VA ĐRL** (Chat + Dashboard tính điểm trực quan).
- `run_web.bat` & `share_public.bat`: Script chạy nhanh Web Server & tạo link public trên Windows.
- `drl2025.pdf`: Tài liệu Quy chế 1028/QĐ-KHTN-CTSV.

## Cách chạy

### 1. Chạy trực tiếp Module 6
```bash
python credits.py
```

### 2. Chạy Evaluation Pack (chấm Benchmark & xuất `eval_report.json`)
```bash
python evaluate_credits.py
```

### 3. Tích hợp với Module 3 (`CreditCalculatorProtocol`)
```python
from credits import CreditCalculatorProtocolAdapter

engine = CreditCalculatorProtocolAdapter()
# Hỗ trợ đầy đủ: evaluate_ledger(), compute_group_shortfall(), estimate_event_credit()
```

### 4. Chạy Web Demo Virtual Assistant ĐRL
Chạy file `run_web.bat` hoặc dùng lệnh:
```bash
python server.py
```
Sau đó mở trình duyệt tại: **http://127.0.0.1:8080**
