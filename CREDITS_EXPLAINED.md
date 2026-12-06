# Giải thích từng dòng code trong `credits.py` (Module 6: Credit Calculation & Evaluation)

Tài liệu này giải thích chi tiết từng dòng của tệp [`credits.py`](file:///d:/VA%20DRL/credits.py) (từ dòng `1` đến dòng `432`).

---

## 1. Import thư viện & Khởi tạo Class (Dòng `1–8`)

- **Dòng `1`**: `from datetime import datetime` — Nhập lớp `datetime` để phân tích chuỗi thời gian chuẩn ISO 8601 (`start_datetime`, `end_datetime`) và tính số giờ diễn ra sự kiện.
- **Dòng `2`**: `import json` — Nhập thư viện `json` để đọc file dữ liệu (như `scrape_1311.json`) và định dạng JSON khi in báo cáo kết quả.
- **Dòng `3`**: `from pathlib import Path` — Nhập `Path` để xử lý đường dẫn tệp đa nền tảng (Windows/Linux) sạch sẽ, an toàn.
- **Dòng `6`**: `class CreditCalculationModule:` — Định nghĩa lớp chính của **Module 6** (Tính toán & đánh giá điểm rèn luyện).
- **Dòng `7–8`**: `def __init__(self, drl_rules): self.rules = drl_rules` — Hàm khởi tạo, nhận bộ cấu hình quy chế `drl_rules` (ví dụ `DRL_KHTN_RULES`) và lưu vào thuộc tính `self.rules` để toàn bộ các hàm bên trong dùng chung.

---

## 2. Hàm `_parse_duration_hours(event_dict)` (Dòng `10–23`)

Dùng để tính thời lượng (giờ) của hoạt động, phục vụ phân loại tình nguyện ngắn/trung/dài hạn theo Mục `4.3`.

- **Dòng `10`**: `@staticmethod` — Đánh dấu phương thức tĩnh (không cần dùng `self`).
- **Dòng `11–12`**: Khai báo hàm và docstring mô tả chức năng.
- **Dòng `13–14`**: Lấy giá trị `"start_datetime"` và `"end_datetime"` từ dict sự kiện (trả về `None` nếu không có).
- **Dòng `15–16`**: Nếu thiếu một trong hai mốc thời gian thì trả về `None` ngay.
- **Dòng `17–21`**:
  - **Dòng `18–19`**: Chuyển chuỗi ISO 8601 sang đối tượng `datetime` bằng `datetime.fromisoformat(...)`.
  - **Dòng `20`**: Tính khoảng thời gian chênh lệch ra giây (`.total_seconds()`), rồi chia `3600.0` để đổi sang **số giờ**.
  - **Dòng `21`**: Dùng `max(0.0, hours)` để đảm bảo số giờ không bị âm nếu dữ liệu đầu vào bị ngược giờ.
- **Dòng `22–23`**: Bắt ngoại lệ (`try...except`) nếu chuỗi ngày giờ bị sai định dạng và trả về `None` thay vì làm sập chương trình.

---

## 3. Hàm `_infer_canonical_key_from_dict(self, event_dict)` (Dòng `25–115`)

Hàm phân tích ngữ cảnh thông minh dành cho dữ liệu thô từ `scrape_1311.json` (vì dữ liệu scrape không có sẵn khóa chuẩn như `Blood_Donation` hay `Volunteer_Long`, mà chỉ có `title`, `description`, `category`, `format`, `start_datetime`, `end_datetime`).

- **Dòng `25–29`**: Khai báo hàm và docstring.
- **Dòng `30–32`**: Lấy `title` và `description` (nếu `None` thì đổi thành `""`), chuyển về chữ thường (`.lower()`), rồi ghép thành chuỗi `text` để tìm từ khóa không phân biệt hoa/thường.
- **Dòng `34–39`**: Lấy `category` và `format`; nếu lỡ là chuỗi đơn (`str`) thì bọc thành list `[...]` để xử lý đồng nhất.
- **Dòng `40–41`**: Chuẩn hóa từng phần tử trong `category` và `format` thành chuỗi chữ thường, bỏ khoảng trắng đầu/cuối (`cat_tokens`, `fmt_tokens`).

### Nhóm ưu tiên 1 — Từ khóa chuyên biệt (Dòng `43–70`)
- **Dòng `44–45`**: Nếu `text` chứa `"hiến máu"`, `"giọt hồng"`, `"giọt máu"` $\rightarrow$ trả về `"Blood_Donation"` (Mục `4.2`, `+10đ`).
- **Dòng `47–48`**: Nếu `text` chứa `"mùa hè xanh"`, `"xuân tình nguyện"` $\rightarrow$ trả về `"Volunteer_Long"` (Mục `4.3`, `+15đ`).
- **Dòng `50–51`**: Nếu liên quan đến Olympic Mác-Lênin, Tư tưởng Hồ Chí Minh, Tầm nhìn xuyên thế kỷ, Lý luận chính trị... $\rightarrow$ trả về `"Political_Contest"` (Mục `3.1`, `+10đ`).
- **Dòng `53–54`**: Nếu liên quan đến tuyên truyền pháp luật, hiến pháp, phòng chống lừa đảo mạng, bắt cóc, chủ quyền biển đảo... $\rightarrow$ trả về `"Legal_Propaganda"` (Mục `4.6`, `+10đ`).
- **Dòng `56–59`**:
  - **Dòng `56`**: Kiểm tra các từ khóa thể thao (việt dã, chạy bộ, uprace, marathon, kéo co, cờ vua, esports...).
  - **Dòng `57–58`**: Nếu là giải đấu/cuộc thi (`competition`, `sporting events`, `"tournament"`, `"giải"`) $\rightarrow$ `"Sports_Culture_Contest"` (Mục `3.1`, `+5đ`).
  - **Dòng `59`**: Ngược lại (ngày hội chạy bộ/rèn luyện sức khỏe) $\rightarrow$ `"Sport_Running"` (Mục `3.2`, `+5đ`).
- **Dòng `61–64`**:
  - **Dòng `61`**: Kiểm tra từ khóa hướng nghiệp / doanh nghiệp (việc làm, career, cv, phỏng vấn, tham quan công ty VNG/Netcompany/Saritasa...).
  - **Dòng `62–63`**: Nếu là hội thảo/workshop hướng dẫn CV, phỏng vấn $\rightarrow$ `"Academic_Workshop"` (Mục `1.9`, `+5đ`).
  - **Dòng `64`**: Ngược lại (ngày hội việc làm, tham quan công ty) $\rightarrow$ `"Career_Fair"` (Mục `3.8`, `+5đ`).
- **Dòng `66–69`**:
  - **Dòng `66`**: Kiểm tra từ khóa NCKH, hội nghị khoa học, summer school, mini-course, PhD.
  - **Dòng `67–68`**: Nếu tiêu đề có `"hội nghị"` hoặc `"nckh"` $\rightarrow$ `"Academic_Research"` (Mục `1.5`, `+15đ`).
  - **Dòng `69`**: Ngược lại $\rightarrow$ `"Academic_Workshop"` (Mục `1.9`, `+5đ`).

### Nhóm ưu tiên 2 — Tình nguyện theo thời lượng (Dòng `71–80`)
- **Dòng `72`**: Nếu `cat_tokens` thuộc nhóm tình nguyện (`volunteering`, `volunteer`, `volunteer / community`) hoặc `text` có `"tình nguyện"`:
- **Dòng `73`**: Gọi `self._parse_duration_hours(event_dict)` lấy số giờ.
- **Dòng `74–79`**:
  - `hours >= 24 * 7` ($\ge 1$ tuần) $\rightarrow$ `"Volunteer_Long"` (`+15đ`).
  - `hours >= 24` ($\ge 24$ giờ đến $< 1$ tuần) $\rightarrow$ `"Volunteer_Medium"` (`+10đ`).
  - Còn lại ($< 24$ giờ) $\rightarrow$ `"Volunteer_Short"` (`+5đ`).
- **Dòng `80`**: Nếu không có ngày giờ để tính $\rightarrow$ mặc định `"Volunteer_Short"` (`+5đ`).

### Nhóm ưu tiên 3 — Cuộc thi / Sân chơi (Dòng `82–88`)
- **Dòng `83`**: Nếu thuộc nhóm cuộc thi (`competition`, `competitions`, `contest`).
- **Dòng `84–85`**: Nếu nội dung về văn hóa, nghệ thuật, ảnh, âm nhạc, lịch sử... $\rightarrow$ `"Sports_Culture_Contest"` (Mục `3.1`, `+5đ`).
- **Dòng `86–88`**: Còn lại $\rightarrow$ `"Academic_Competition"` (Mục `1.6`, `+5đ`).

### Nhóm ưu tiên 4 — Thi thử & Hội thảo / Seminar / Workshop (Dòng `90–95`)
- **Dòng `91–92`**: Nếu `category` là `"exam"` hoặc thi thử TOEIC $\rightarrow$ `"Academic_Workshop"` (Mục `1.9`, `+5đ`).
- **Dòng `94–95`**: Nếu `cat_tokens` thuộc nhóm học thuật/kỹ năng (`academic`, `workshop`, `seminar`, `conference`, `technology`, `education`, `tọa đàm`, `scholarship`...) $\rightarrow$ `"Academic_Workshop"` (Mục `1.9`, `+5đ`).

### Nhóm ưu tiên 5 — Hoạt động Trường / Khoa / CLB / Văn nghệ (Dòng `97–107`)
- **Dòng `98–99`**: Khám sức khỏe / `health` $\rightarrow$ `"School_Mobilization"` (Mục `3.3`, `+5đ`).
- **Dòng `100–101`**: Chào tân sinh viên / `orientation` $\rightarrow$ `"Class_Faculty_Activity"` (Mục `3.5`, `+5đ`).
- **Dòng `102–103`**: Tuyển thành viên CLB / `recruitment` $\rightarrow$ `"Academic_Club"` (Mục `1.8`, `+5đ`).
- **Dòng `104–107`**: Ngày hội, lễ kỷ niệm, triển lãm, văn hóa, cộng đồng...:
  - **Dòng `105–106`**: Nếu có `"truyền thống"`, `"nhà giáo"`, `"văn hóa"` $\rightarrow$ `"School_History_Event"` (Mục `3.9`, `+5đ`).
  - **Dòng `107`**: Còn lại $\rightarrow$ `"Class_Faculty_Activity"` (Mục `3.5`, `+5đ`).

### Nhóm ưu tiên 6 — Fallback qua `raw_category_aliases` (Dòng `109–115`)
- **Dòng `110–113`**: Nếu tất cả các bước trên chưa khớp, duyệt từng nhãn trong `cat_tokens` để tra bảng `raw_category_aliases` trong `self.rules`.
- **Dòng `115`**: Nếu vẫn không khớp $\rightarrow$ trả về `None`.

---

## 4. Hàm `map_event_to_drl_criteria(self, event_category)` (Dòng `117–184`)

Hàm chính số 1 của Module 6: đối chiếu đầu vào bất kỳ vào đúng Điều/Khoản và Tiểu mục.

- **Dòng `117–124`**: Khai báo hàm và docstring mô tả 3 dạng đầu vào được hỗ trợ (`str`, `list`, `dict`).
- **Dòng `125–126`**: Lấy bảng `criteria_mapping` và bảng `raw_category_aliases` từ `self.rules`.
- **Dòng `129–147`** *(Xử lý khi đầu vào là `dict`)*:
  - **Dòng `130–134`**: Kiểm tra xem dict có sẵn khóa `"event_category"` khớp trực tiếp trong `mapping` không. Nếu có, sao chép dict tiêu chí (`dict(...)`), gắn thêm `"matched_key"` và trả về ngay.
  - **Dòng `136–140`**: Nếu không có `"event_category"` chuẩn, gọi `_infer_canonical_key_from_dict(event_category)` để suy luận từ dữ liệu thô (`scrape_1311.json`). Nếu ra key hợp lệ thì trả về tiêu chí tương ứng.
  - **Dòng `142–147`**: Nếu có `"event_category"` nhưng là tên thô/chữ thường, thử tra thêm trong `aliases`.
- **Dòng `150–160`** *(Xử lý khi đầu vào là `str`)*:
  - **Dòng `151–154`**: Nếu khớp trực tiếp trong `mapping` $\rightarrow$ trả về ngay.
  - **Dòng `155–160`**: Nếu không, chuyển về chữ thường và tra trong `aliases`.
- **Dòng `163–175`** *(Xử lý khi đầu vào là `list`, ví dụ `["Seminar", "Academic"]`)*:
  - Duyệt từng chuỗi phần tử trong list, kiểm tra trong `mapping` rồi tới `aliases`; gặp phần tử đầu tiên khớp thì trả về ngay.
- **Dòng `177–184`**: Nếu không khớp bất kỳ trường hợp nào $\rightarrow$ trả về đối tượng mặc định `"Unmapped"` với `default_points: 0`.

---

## 5. Hàm `validate_max_cap_limit(self, drl_category, current_category_points)` (Dòng `186–200`)

Hàm chính số 2 của Module 6: kiểm tra giới hạn điểm tối đa Lớp 1 cho từng Mục (Khoản 2 Điều 4).

- **Dòng `186–189`**: Khai báo hàm và docstring.
- **Dòng `190–191`**: Lấy thông tin mục `drl_category` (ví dụ `"Muc_3"`) và lấy giá trị `"max_cap"` (mức tối đa).
- **Dòng `194–195`**: Nếu `max_cap is None` (tức `Muc_6` — Điểm trừ không giới hạn) $\rightarrow$ trả về nguyên điểm hiện tại, `None`, và `is_capped = False`.
- **Dòng `197`**: Kiểm tra `is_capped = current_category_points > max_cap` (có vượt mức tối đa hay không).
- **Dòng `199`**: Tính `valid_points = max(0, min(current_category_points, max_cap))` — vừa giữ mức tối đa ở `max_cap`, vừa chặn sàn `0` để các mục điểm cộng (`Muc_1`–`Muc_5`) không bị âm.
- **Dòng `200`**: Trả về bộ 3 giá trị `(valid_points, max_cap, is_capped)`.

---

## 6. Hàm `_classify_rank(self, final_score)` (Dòng `202–209`)

Hàm nội bộ phân loại kết quả rèn luyện theo **Điều 7** Quy chế 1028:

- **Dòng `204`**: `>= 90` $\rightarrow$ `"Xuất sắc"`.
- **Dòng `205`**: `>= 80` $\rightarrow$ `"Tốt"`.
- **Dòng `206`**: `>= 65` $\rightarrow$ `"Khá"`.
- **Dòng `207`**: `>= 50` $\rightarrow$ `"Trung bình"`.
- **Dòng `208`**: `>= 35` $\rightarrow$ `"Yếu"`.
- **Dòng `209`**: Dưới `35` $\rightarrow$ `"Kém"`.

---

## 7. Hàm `calculate_earned_points(self, completed_events_list)` (Dòng `211–285`)

Hàm chính số 3 của Module 6: chạy toàn bộ quy trình 3 bước tính điểm và xuất báo cáo.

- **Dòng `211–218`**: Khai báo hàm, in tiêu đề workflow ra console.
- **Dòng `221–224`**: Khởi tạo dictionary `raw_points` với điểm cơ bản (`base_points`) của từng Mục (`Muc_1`: 15, `Muc_2`: 15, `Muc_3`: 10, `Muc_4`: 10, `Muc_5`: 0, `Muc_6`: 0 $\rightarrow$ Tổng sàn `50đ`).
- **Dòng `225`**: Tạo danh sách `unmapped_events = []` để ghi nhận các sự kiện chưa ánh xạ được.

### Bước 1: Ánh xạ & cộng dồn điểm thô (Dòng `227–244`)
- **Dòng `228`**: Duyệt từng phần tử `ev` trong `completed_events_list`.
- **Dòng `230`**: Gọi `self.map_event_to_drl_criteria(...)` (nếu `ev` là `dict` thì truyền nguyên `dict`, ngược lại bọc thành `{"event_category": ev}`).
- **Dòng `231–233`**: Lấy `cat_id`, điểm `pts` (ưu tiên `ev["points"]` nếu có, không thì lấy `mapped["default_points"]`), và `title`.
- **Dòng `235–241`**: Nếu `cat_id` hợp lệ (thuộc `Muc_1`–`Muc_6`), cộng `pts` vào `raw_points[cat_id]` và in log chi tiết (`[sub_code | article_ref] title -> cat_id`).
- **Dòng `242–244`**: Nếu là `Unmapped`, lưu `title` vào `unmapped_events` và in cảnh báo `⚠️ [Unmapped]`.

### Bước 2: Giới hạn tối đa Lớp 1 cho từng Mục (Dòng `246–262`)
- **Dòng `247–248`**: Khởi tạo `capped_points = {}` và danh sách cảnh báo `alerts = []`.
- **Dòng `250–253`**: Duyệt từng `cat_id` và điểm thô `raw_val`, gọi `self.validate_max_cap_limit(cat_id, raw_val)` để lấy `valid_val, max_cap, is_capped`.
- **Dòng `255–262`**:
  - Nếu `max_cap is None` (`Muc_6`): in thông báo không giới hạn.
  - Nếu `is_capped == True`: tạo chuỗi cảnh báo `"Muc_X đạt mức tối đa..."`, thêm vào `alerts` và in log.
  - Ngược lại: in log `✅ Hợp lệ`.

### Bước 3: Giới hạn Lớp 2 & Xuất Payload (Dòng `264–285`)
- **Dòng `265`**: `subtotal = sum(capped_points.values())` — Tổng điểm sau khi đã giới hạn Lớp 1.
- **Dòng `266`**: Lấy `total_max_cap` (mặc định `100`).
- **Dòng `267`**: `final_score = max(0, min(subtotal, total_max_cap))` — Giới hạn Lớp 2 trong khoảng `[0, 100]` theo Khoản 3, 4 Điều 4.
- **Dòng `269–270`**: Nếu `subtotal > 100`, thêm cảnh báo quy về `100đ` vào `alerts`.
- **Dòng `272–280`**: Đóng gói kết quả chuẩn hóa vào dict `payload` gồm 7 trường (`raw_by_category`, `capped_by_category`, `subtotal_points`, `total_earned_points`, `classification`, `max_cap_alerts`, `unmapped_events`).
- **Dòng `282–285`**: In `payload` dạng JSON đẹp ra console và `return payload`.

---

## 8. Hàm `load_and_map_scraped_events(self, json_path)` (Dòng `287–311`)

Hàm tiện ích để đọc toàn bộ danh sách sự kiện từ file JSON crawl (như `scrape_1311.json`) và ánh xạ sẵn sang chuẩn ĐRL.

- **Dòng `289–290`**: Mở file JSON với `encoding="utf-8"` và đọc thành list `raw_events`.
- **Dòng `292–310`**: Duyệt từng sự kiện `ev`, gọi `self.map_event_to_drl_criteria(ev)`, rồi đóng gói các thông tin cần thiết (`post_id`, `title`, `date`, `organizer`, `category_id`, `sub_code`, `article_ref`, `points`, `source_event`...) vào `mapped_list`.
- **Dòng `311`**: Trả về `mapped_list`.

---

## 9. Dữ liệu cấu hình `DRL_KHTN_RULES` & `DEFAULT_COMPLETED_EVENTS` (Dòng `317–422`)

- **Dòng `317–327`**: Định nghĩa `rule_version` (`1028/QĐ-KHTN-CTSV`), `total_max_cap` (`100`) và 6 mục `categories` (`Muc_1` đến `Muc_6`) kèm `max_cap`, `base_points`, `article_ref`.
- **Dòng `328–364`**: Bảng `criteria_mapping` ánh xạ các mã sự kiện chuẩn sang `category_id`, `sub_code`, `article_ref`, `description`, `default_points` theo Phụ lục Quy chế.
- **Dòng `366–409`**: Bảng `raw_category_aliases` ánh xạ toàn bộ 43 nhãn category thô từ `scrape_1311.json` về các mã chuẩn trong `criteria_mapping`.
- **Dòng `413–422`**: `DEFAULT_COMPLETED_EVENTS` — danh sách 8 sự kiện mẫu dùng để test nhanh module.

---

## 10. Khối chạy chính `if __name__ == "__main__":` (Dòng `424–432`)

Chỉ thực thi khi bạn chạy trực tiếp `python credits.py` (không chạy khi bị `server.py` import).

- **Dòng `425`**: Khởi tạo `engine = CreditCalculationModule(DRL_KHTN_RULES)`.
- **Dòng `426`**: Chạy tính điểm cho 8 sự kiện mẫu `DEFAULT_COMPLETED_EVENTS`.
- **Dòng `428–429`**: Kiểm tra xem file `scrape_1311.json` có nằm cùng thư mục với `credits.py` không.
- **Dòng `430–432`**: Nếu có, gọi `engine.load_and_map_scraped_events(scrape_file)`, đếm số sự kiện `Unmapped` và in thống kê kiểm tra ra màn hình.
