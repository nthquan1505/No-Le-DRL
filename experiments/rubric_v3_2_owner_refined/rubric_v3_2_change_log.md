# Rubric Change Log (`v3.1` -> `khtn-drl-rubric-v3.2-owner-refined`)

- **Generated (UTC):** `2026-12-13T15:07:56.408460+00:00`
- **Basis:** Project Owner answers to `Q-001..Q-014` (`12` resolved, `5` remaining open: `Q-005, Q-009, Q-015, Q-016, Q-017`).
- **Active Criteria Shift:** `18 true / 30 false / 3 null` (`v3.1`) -> **`12 true / 39 false / 0 null`** (`v3.2`).
- **Frozen Prototypes:** `125` (`v3.1`) -> **`107`** (`v3.2`: `4` group + `103` criterion prototypes).

## Summary of Applied Changes

| Question | Affected Criteria | Action Taken in `v3.2` |
|---|---|---|
| `Q-001` | `3.5, 1.6` | Hoạt động cấp Trường/Khoa là các kỳ thi lớn theo khoa/toàn trường (Olympic, ICPC...) thường lặp lại hằng năm; hoạt động cấp Lớp (3.5) là hoạt động ngắn gọn như minigame, workshop, talkshow, sinh hoạt CLB/lớp. Organizer (CLB/Lớp vs Đoàn khoa/LCH vs Trường) chỉ dùng để cân nhắc phụ — sự kiện thường niên của CLB vẫn là cấp lớp (3.5), không tính là cấp khoa/trường. |
| `Q-002` | `6.4` | Tuần sinh hoạt công dân là hoạt động bắt buộc, không phải event -> event_matchable: false. |
| `Q-003` | `3.6, 5.3` | Thành viên đội tuyển là kết quả khi tham gia cuộc thi, nằm ngoài phạm vi theo dõi của đồ án -> event_matchable: false (non-event). |
| `Q-004` | `3.11` | Xác định là non-event -> event_matchable: false. |
| `Q-006` | `1.5, 1.6` | Các cuộc thi học thuật lớn diễn ra hằng năm gắn với các khoa thuộc 1.6; 1.5 là tư cách tác giả đề tài (non-event) -> event_matchable: false. |
| `Q-007` | `1.9, 3.5, 3.8, 3.11, 3.12, 3.13` | 3.12/3.13 (và 3.11) là vai trò đặc thù (đại biểu/tác giả), còn 1.9, 3.5, 3.8 là tham gia thông thường -> tách 3.12/3.13 khỏi phân loại bài đăng thông thường. |
| `Q-008` | `3.12, 3.13` | Phân biệt đại biểu tuyển chọn (3.12) và tự ứng tuyển (3.13) cần input của người dùng, không có trong thông tin sự kiện -> cả hai chuyển sang event_matchable: false (requires_user_input: true). |
| `Q-010` | `1.7, 3.14, 4.4` | Vai trò thực sự của người dùng (BTC/CTV) cần được xác nhận riêng, không ghi nhận từ thông tin sự kiện -> giữ vững event_matchable: false. |
| `Q-011` | `4.3, 4.5` | Phân biệt dựa trên keyword & hình thức tham gia: 4.5 (quyên góp, gây quỹ) là chỉ đóng góp không tham gia trực tiếp; 4.3 (tình nguyện trực tiếp) có tham gia theo khoảng thời gian của sự kiện và bao gồm các chiến dịch nhiều ngày. |
| `Q-012` | `3.9, 3.10, 2.2, 3.13, 4.6` | 3.9 và 3.10 là non-event/rất hiếm thực tế -> event_matchable: false. Các hạng mục ngách rất ít mẫu thực tế (như 4.6) xem là edge case, tập trung ưu tiên các hoạt động phổ biến được truyền thông qua fanpage/email. |
| `Q-013` | `2.2, 6.1` | Đánh giá môn học là hoạt động bắt buộc nhưng là non-event -> 2.2 chuyển sang event_matchable: false. |
| `Q-014` | `3.8, 1.9` | Phân biệt 3.8 (tư vấn tuyển sinh, Ngày hội việc làm) và 1.9 (tư vấn hướng nghiệp) dựa vào keyword và tiêu đề trong thông tin sự kiện. |

## Remaining Open Questions (Kept Unchanged in `open_questions`)

- **`Q-005`** (`High`, `['1.5', '1.6', '3.1', '3.4', '3.5', '3.9', '4.6']`): Ranh giới phân loại các cuộc thi (thi thử ngoại ngữ, khởi nghiệp, pháp luật, lịch sử, e-sports, phong trào).
- **`Q-009`** (`High`, `['3.3']`): Định nghĩa và dấu hiệu nhận diện 'huy động lực lượng' trên thông báo sự kiện.
- **`Q-015`** (`Medium`, `['TC5', 'TC6', 'TC7', '3.14', '4.7', '4.8']`): Bất thường bố cục Phụ lục PDF (gộp TC5/TC6, đặt 3.14 dưới TC7, đặt 4.7/4.8 dưới TC10, Nhóm 6 không có Tiêu chí).
- **`Q-016`** (`Medium`, `['ALL']`): Quy chế không nêu trần lặp lại theo từng mục con và quy tắc không tính trùng giữa các mục.
- **`Q-017`** (`Low`, `['1.8', '3.4']`): Ranh giới CLB học thuật vs sở thích và bài tuyển thành viên CLB.
