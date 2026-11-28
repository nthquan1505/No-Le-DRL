# Risk Pack — Module 6: Credit Calculation & Evaluation

Tài liệu tổng hợp các rủi ro kỹ thuật & nghiệp vụ của **Module 6** (`credits.py`, Quy chế ĐRL **1028/QĐ-KHTN-CTSV** - ĐH KHTN, ĐHQG-HCM) cùng biện pháp giảm thiểu để đưa vào báo cáo hệ thống.

---

## 1. Ma trận Rủi ro & Biện pháp Giảm thiểu

| ID | Nhóm rủi ro | Mô tả rủi ro | Mức độ | Biện pháp đã cài đặt / Hướng xử lý |
| :--- | :--- | :--- | :--- | :--- |
| **R1** | Dữ liệu đầu vào (Crawl) | **Trùng lặp bài đăng cùng 1 sự kiện**: Fanpage Đoàn/Hội thường đăng 2–3 bài (mở đơn, nhắc hạn, công bố vòng 1) dẫn đến cộng điểm 2 lần (VD: `sample_009` & `sample_048`, `sample_015` & `sample_131` trong `scrape_1311.json`). | **Cao** | Khử trùng ở tầng Database/Vault bằng ràng buộc `UNIQUE(user_id, event_id)` (hoặc `post_id`) trước khi truyền `completed_events_list` vào `calculate_earned_points()`. |
| **R2** | Phân loại & Ánh xạ | **Sự kiện ngoài danh mục (`Unmapped`)** hoặc gắn tag quá chung chung (VD: Hiến máu bị gắn tag `Activity`). | **Trung bình** | Tầng suy luận ngữ cảnh `_infer_canonical_key_from_dict()` bắt từ khóa đặc thù trước, fallback qua `raw_category_aliases`; nếu vẫn không khớp trả về `Unmapped` (`0đ`) và ghi vào `unmapped_events` thay vì crash hoặc cộng sai. |
| **R3** | Vai trò (`role`) & Cấp (`level`) | **Khai báo sai vai trò (BTC/CTV) hoặc cấp (Trường/Khoa)**: Sinh viên tự chọn vai trò BTC (`+10đ`) nhưng thực tế chỉ là người tham gia (`+5đ`), hoặc thiếu thông tin cấp tổ chức. | **Cao** | Mặc định an toàn là `role="participant"`. Với `btc`/`ctv`, yêu cầu **Module 7 (Evidence Vault)** xác thực giấy xác nhận của Thường trực Ban tổ chức (theo mục `1.7`, `3.14`, `4.4`) trước khi ghi nhận vào ledger chính thức. |
| **R4** | Thời lượng sự kiện | **Thiếu `start_datetime` / `end_datetime`** ở hoạt động tình nguyện (Mục `4.3`), không xác định được ngắn hạn (`5đ`), trung hạn (`10đ`) hay dài hạn (`15đ`). | **Trung bình** | `_parse_duration_hours()` bắt ngoại lệ an toàn và fallback về mức tối thiểu bảo thủ (`Volunteer_Short` = `+5đ`) tránh cộng khống điểm. |
| **R5** | Ngoại lệ Quy chế (Điều 8 & GPA) | **Khống chế bậc xếp loại khi bị kỷ luật** (Điều 8: Khiển trách không quá *Khá*, Cảnh cáo không quá *Trung bình*) và **điểm GPA học kỳ** (`1.2–1.4`) không thể suy ra từ bài đăng Facebook. | **Trung bình** | Ghi rõ trong phạm vi giới hạn hệ thống: điểm GPA và quyết định kỷ luật cần đồng bộ từ Phòng CTSV / người dùng nhập bổ sung; kiến trúc `DRL_KHTN_RULES` tách rời giúp mở rộng thêm rule mà không sửa thuật toán lõi. |
| **R6** | Giới hạn học kỳ | **Cộng gộp sự kiện khác học kỳ** làm sai điểm sàn `50đ` và giới hạn tối đa (`30/20/25/25/30`) vốn tính riêng từng học kỳ chính thức (Khoản 5 Điều 4). | **Cao** | Ràng buộc luồng gọi: luôn lọc `WHERE user_id = ? AND semester_id = ?` trước khi truyền danh sách sự kiện vào `calculate_earned_points()` hoặc `evaluate_ledger()`. |

---

## 2. Giả định & Giới hạn Hệ thống (System Boundaries)
1. **Điểm nền mặc định (`50đ`)**: Hệ thống giả định sinh viên không vi phạm quy chế thi (`1.1`: `+15đ`), nội quy (`2.1`: `+15đ`), tệ nạn xã hội (`3.7`: `+10đ`) và pháp luật (`4.1`: `+10đ`). Có thể tắt từng mục nền qua `disabled_baseline_items` trong `UserLedger`.
2. **Tính quyết định (Deterministic)**: Module 6 không sử dụng LLM/xác suất khi tính điểm nhằm đảm bảo `MAE = 0.0` và tính minh bạch khi sinh viên khiếu nại điểm (Điều 12).
3. **Tính tương thích liên module**: Mọi thay đổi nội bộ trong `credits.py` được cách ly qua `CreditCalculatorProtocolAdapter` (`evaluate_ledger`, `compute_group_shortfall`, `estimate_event_credit`), giảm thiểu rủi ro xung đột khi tích hợp với Module 3, Module 5 và Module 8.
