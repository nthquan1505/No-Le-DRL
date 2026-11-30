# Định tuyến OSRM và đồng bộ Calendar

## Mặc định: dùng OSRM công cộng

Module 4 gọi `https://router.project-osrm.org` khi không đặt `MODULE4_OSRM_URL`. Không cần cài Docker, WSL, OSRM hay tải bản đồ. Cần Internet. Nếu trước đó đã đặt URL local, đặt lại trước khi khởi động backend:

```powershell
$env:MODULE4_OSRM_URL = "https://router.project-osrm.org"
python server/osrm.py check --url https://router.project-osrm.org
```

OSRM nhận tọa độ và trả thời gian đi ô tô, làm tròn lên phút. Danh mục địa điểm và tọa độ dạng `latitude,longitude` dùng được ngay. Địa chỉ chữ chưa có tọa độ vẫn cần cấu hình geocoder hoặc danh mục địa điểm; thay OSRM không tự bật Nominatim công cộng cho địa chỉ Calendar. Quy tắc thời gian cố định giữa các cơ sở vẫn được ưu tiên trong engine.

Dịch vụ demo không bảo đảm luôn sẵn sàng và không có giao thông trực tiếp. Khi lỗi, Module 4 giữ luồng dự phòng hiện tại, không coi lỗi là 0 phút. Dữ liệu © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), định tuyến bởi [OSRM](https://project-osrm.org/). Xem [điều kiện dịch vụ](https://github.com/Project-OSRM/osrm-backend/wiki/Api-usage-policy). Tọa độ hai đầu chặng được gửi tới máy chủ công cộng.

## Tùy chọn: máy chủ OSRM cục bộ

Thư mục này chạy OSRM cho tuyến ô tô bằng Docker Compose và dữ liệu OpenStreetMap Việt Nam. Module 4 gọi OSRM qua HTTP trên `127.0.0.1:5000`. Lần đầu cần kết nối mạng để tải image và bản đồ. Chuẩn bị bản đồ có thể mất một lúc và tạo thêm các tệp dữ liệu trên đĩa. [Hướng dẫn Docker của OSRM](https://github.com/Project-OSRM/osrm-backend#using-docker) · [Dữ liệu Việt Nam](https://download.geofabrik.de/asia/vietnam.html)

## Chạy trên máy hiện tại

Sau khi Docker với Compose đã chạy ở chế độ Linux containers, dùng PowerShell từ thư mục gốc repo.

```powershell
python server/osrm.py up
python server/osrm.py check
$env:MODULE4_OSRM_URL = "http://127.0.0.1:5000"
```

`up` tải bản đồ Việt Nam vào `server/data/` nếu chưa có, chuẩn bị dữ liệu tuyến cho ô tô rồi chạy máy chủ. Lần chạy sau dùng lại dữ liệu đã chuẩn bị. `check` gọi một tuyến mẫu ở TP.HCM. Nếu container vẫn đang nạp bản đồ, chạy lại `check` sau khi nó khởi động. Chạy backend Module 4 từ cùng cửa sổ PowerShell để nhận biến môi trường.

Nếu đã có file bản đồ OSM phù hợp, dùng `python server/osrm.py up --osm-file "D:/maps/vietnam.osm.pbf"`. Đặt `OSRM_DATA_DIR` sang thư mục mới khi muốn chuẩn bị bộ bản đồ khác. Có thể đổi cổng bằng `OSRM_PORT` và cập nhật `MODULE4_OSRM_URL` theo cổng đó.

```powershell
docker compose -f server/compose.yaml logs osrm
python server/osrm.py down
```

`down` dừng máy chủ và giữ lại dữ liệu bản đồ.

## Khi chuyển sang máy chủ riêng

Dùng cùng thư mục `server/` trên máy chủ mới. Cấu hình mặc định chỉ nhận kết nối từ máy đó. Nếu Module 4 chạy cùng máy chủ, tiếp tục dùng URL loopback. Nếu Module 4 chạy từ máy khác, trỏ `MODULE4_OSRM_URL` tới endpoint riêng qua mạng nội bộ, đường hầm hoặc reverse proxy.

OSRM nhận tọa độ hai đầu chặng. Với địa chỉ chữ chưa có tọa độ trong danh mục Module 4, có thể cấu hình thêm Nominatim riêng qua `MODULE4_NOMINATIM_URL`.

## Đồng bộ Google Calendar cho f_slack

Cài phụ thuộc và đăng nhập Google một lần cho từng tài khoản của ứng dụng. Ví dụ với tài khoản có ID `U001`, lưu token tại `U001.json` trong thư mục ngoài repo.

```powershell
python -m pip install -r requirements-calendar.txt
$env:MODULE4_CALENDAR_TOKEN_DIR = "D:/private/drl-calendar"
python -m src.schedule.oauth --client-secrets "D:/private/client_secret.json" --token "$env:MODULE4_CALENDAR_TOKEN_DIR/U001.json"
```

Chạy backend từ cùng cửa sổ PowerShell. Khi tài khoản đó đăng nhập và yêu cầu đề xuất cho chính mình, backend đọc Calendar chính rồi đưa các mục Busy vào lịch dùng để tính xung đột và `f_slack`. Các mục Free chỉ dùng để giải thích lịch linh hoạt. Kiểm tra `demo_module4_state.calendar_status` trong JSON đề xuất. `synced` là đã đọc lịch, `unavailable` là đọc thất bại và đang dùng lịch cục bộ, còn `local` là lượt đề xuất dùng lịch cục bộ. Lịch cá nhân được xử lý trong bộ nhớ.
