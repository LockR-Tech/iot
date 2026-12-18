# drone-iot — Pi trên drone gửi telemetry về Lock.R

Chạy trên Raspberry Pi gắn trên drone: đọc MAVLink từ autopilot (ArduPilot) qua USB, gửi telemetry lên broker MQTT cho order-service. Thuộc luồng drone (L1); **tách khỏi code tủ** ở phần còn lại của repo này — không dùng chung module, cấu hình hay dịch vụ nào.

Hợp đồng topic/payload/chữ ký: `../../docs/01-overview/drone-telemetry-contract.md`.

**Chỉ đọc với autopilot.** Thứ duy nhất gửi xuống autopilot là yêu cầu tần suất message. Không arm, không đổi mode.
Servo nhả hàng nối thẳng vào GPIO của Pi (không qua autopilot) — xem § Servo nhả hàng.

**Giao hàng ArUco (`lockr/drone/delivery/events` ↔ `…/commands`) bắt buộc `DEVICE_KEY`.** Sự kiện gửi lên
(`MARKER_DETECTED`, `DROP_PHASE_COMPLETED`, `PARCEL_RELEASE_FAILED`) được ký như telemetry; backend bỏ bản tin không ký, ký sai drone,
lệch giờ quá 120 giây (Pi phải đồng bộ NTP) hoặc trùng `messageId`. Ngược lại Pi chỉ làm theo lệnh backend ký
bằng khoá của chính drone này; thiếu `DEVICE_KEY` thì mọi lệnh giao hàng bị bỏ.

## Thành phần

| File | Việc |
|---|---|
| `main.py` | vòng lặp chính: mỗi giây dựng một bản tin và gửi (hoặc in với `--print`) |
| `lockr_drone/mavlink_reader.py` | luồng đọc MAVLink; tự mở lại cổng, tự xin lại tần suất message |
| `lockr_drone/state.py` | gom message, đổi đơn vị, ghi thời điểm từng nhóm số đo |
| `lockr_drone/battery.py` | ước tính % pin theo điện áp khi Pixhawk không báo % (F1-G25) |
| `lockr_drone/telemetry.py` | dựng payload schemaVersion 1 |
| `lockr_drone/mqtt_publisher.py` | MQTT 5 + TLS, Last Will, ký bản tin |
| `lockr_drone/signing.py` | chữ ký HMAC |
| `lockr_drone/delivery.py` | nhiệm vụ giao hàng + quyết định khi nào xin mở nắp (ổn định, một lần, có hạn gửi lại) |
| `lockr_drone/camera.py` | camera + dò ArUco + HUD + `/api/status` (trường `arucoVision.delivery`) |
| `lockr_drone/blackbox.py` | hộp đen: ghi mỗi chuyến bay (arm → disarm) xuống thẻ nhớ — .tlog, sự kiện, đường bay (F1-G29) |
| `lockr_drone/flight_log_uploader.py` | tải hộp đen đã đóng lên máy chủ khi drone đã đáp và có mạng |
| `watch.py` | nghe lại từ broker và kiểm chữ ký (nghiệm thu) |
| `deploy/lockr-drone.service` | dịch vụ systemd |

## Cài trên Pi

```bash
mkdir -p ~/lockr-drone && cd ~/lockr-drone        # chép nội dung thư mục này vào đây
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
ls -l /dev/serial/by-id/                            # tìm cổng autopilot (…-if00)
cp .env.example .env && chmod 600 .env && nano .env
```

User chạy bridge phải thuộc nhóm `dialout` (`id -nG`). Tháo cánh quạt trước khi thử trên bàn.

## Chạy thử

```bash
.venv/bin/python -m unittest discover tests   # không cần drone
.venv/bin/python main.py --print              # chỉ in telemetry, không cần MQTT
.venv/bin/python main.py                      # gửi lên broker
.venv/bin/python watch.py --seconds 15        # ở cửa sổ khác: nghe lại + kiểm chữ ký
```

## Pin: % do Pixhawk báo hay Pi ước tính

Pixhawk chỉ báo % pin khi đã đặt `BATT_MONITOR` + `BATT_CAPACITY` (và ArduPilot coi pin đầy lúc khởi động). Không có số đó thì Pi tự ước tính % theo điện áp pack: mỗi cell 4,2 V = đầy, 3,5 V = cạn, nội suy theo đường xả LiPo. Đặt số cell bằng `BATTERY_CELLS` trong `.env` (S550-07: pin 4S ⇒ `BATTERY_CELLS=4`, 16,8 V → 14,0 V).

- Bản tin ghi `battery.percentSource`: `AUTOPILOT` (Pixhawk báo) · `VOLTAGE_ESTIMATE` (Pi ước tính) · `null` (không biết). Admin hiện số ước tính kèm "≈".
- Chỉ cắm USB (điện áp ~0 V) hoặc điện áp vô lý với số cell (đặt sai `BATTERY_CELLS`) ⇒ không đoán, `percent = null`.
- Lúc bay dòng lớn làm điện áp tụt ⇒ số ước tính thấp hơn thực tế; đo lúc drone đứng yên mới sát. Kiểm nhanh: `main.py --print` rồi so `voltageV` với đồng hồ đo pin.
## Tự chạy khi Pi bật

```bash
sudo cp deploy/lockr-drone.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now lockr-drone
```

| Việc | Lệnh |
|---|---|
| Xem trạng thái | `systemctl status lockr-drone` |
| Xem log trực tiếp | `journalctl -u lockr-drone -f` |
| Khởi động lại | `sudo systemctl restart lockr-drone` |
| Dừng | `sudo systemctl stop lockr-drone` |
| Tắt tự chạy | `sudo systemctl disable --now lockr-drone` |

File dịch vụ ghi sẵn user `lockr` và đường dẫn `/home/lockr/lockr-drone`; Pi khác thì sửa cho khớp.

## Đọc log

- `Đã mở cổng …` / `Mất cổng MAVLink …` — dây USB tới autopilot.
- `Autopilot sysid=… — xin tần suất message` — đã nghe được heartbeat.
- `Đã kết nối broker …` / `Mất kết nối broker …` — mạng của Pi.
- Mỗi phút một dòng tổng kết: `mqtt=… mavlink=… · đã gửi N, bỏ M`.
- `Bắt đầu ghi hộp đen phiên …` / `Đã đóng hộp đen phiên … (DISARMED): … giây bay, … m, … sự kiện` / `Đã tải hộp đen phiên … lên máy chủ` — hộp đen (§ Hộp đen chuyến bay).

## Hộp đen chuyến bay (F1-G29)

Giống hộp đen máy bay: ghi **ngay trên drone**, không cần mạng. Mỗi lần autopilot arm là một phiên; phiên đóng 10 giây sau khi disarm (`BLACKBOX_POST_ROLL_S`). Có cả 30 giây trước lúc arm (`BLACKBOX_PRE_ROLL_S`) để thấy tình trạng ngay trước khi cất cánh. Chuyến bay không gắn đơn (bay thử, bay tay) cũng được ghi.

| File (trong phiên) | Nội dung |
|---|---|
| `flight.tlog` | mọi bản tin MAVLink từ Pixhawk, nguyên byte + mốc thời gian (định dạng .tlog chuẩn) — mở bằng Mission Planner hoặc [UAV Log Viewer](https://plot.ardupilot.org) |
| `events.jsonl` | arm/disarm, đổi chế độ, cất/hạ cánh, GPS mất/có lại, pin dưới 30/20/10 %, cảnh báo autopilot (STATUSTEXT), nghiêng > 60°, mất/có lại autopilot, mất/có lại MQTT, nhận/bỏ nhiệm vụ, trạng thái giao hàng (kèm độ cao tới mã ArUco), chờ / đạt độ cao nhả hàng, servo nhả hàng |
| `track.jsonl` | đường bay rút gọn mỗi giây một điểm để vẽ lại trên bản đồ |
| `manifest.json` | tóm tắt (thời gian bay, quãng đường, độ cao / tốc độ lớn nhất, pin đầu–cuối–thấp nhất, nghiêng lớn nhất, chế độ đã dùng, số cảnh báo) + SHA-256 từng file |

Thư mục `~/lockr-drone/blackbox/`: `active/` (đang ghi) → `outbox/` (đã đóng, chờ tải) → `uploaded/` (đã lên máy chủ, giữ `BLACKBOX_KEEP_DAYS` ngày) hoặc `rejected/` (máy chủ từ chối, lý do trong `reason.txt`).

- Ghi liên tục, fsync mỗi 5 giây: mất mạng không mất gì; mất điện chỉ mất vài giây cuối. Bridge khởi động lại giữa chuyến ⇒ lần chạy sau đóng phiên dở là `INTERRUPTED`, tóm tắt dựng lại từ chính file .tlog. Mất autopilot quá 120 giây ⇒ đóng phiên `AUTOPILOT_LOST`.
- Hộp đen xin thêm autopilot `ATTITUDE`, `EKF_STATUS_REPORT`, `VIBRATION`, `SERVO_OUTPUT_RAW`, `RC_CHANNELS`, `BATTERY_STATUS`, `NAV_CONTROLLER_OUTPUT`, `MISSION_CURRENT` và tăng nhịp vị trí / tốc độ lên `BLACKBOX_RATE_HZ` (mặc định 5 Hz) — vẫn chỉ là yêu cầu tần suất, không gửi lệnh điều khiển nào. Khoảng 1–2 MB mỗi 10 phút bay, nén còn khoảng một phần ba.
- Tải lên: đáp xong (không còn phiên đang ghi) và có mạng ⇒ `POST https://api.locker-drone.tech/api/drone-flight-logs`, ký bằng `DEVICE_KEY` như telemetry (hợp đồng § 7). Lỗi mạng / máy chủ ⇒ giữ trong `outbox/`, thử lại giãn dần 1 → 30 phút. Không có `DEVICE_KEY` ⇒ chỉ lưu trên Pi.
- Admin xem ở web: *Drone › Hộp đen chuyến bay* (danh sách chuyến, dòng thời gian sự kiện, đường bay trên bản đồ, tải file gốc).
- File `.bin` của Pixhawk (thẻ SD của autopilot, đủ cảm biến tần số cao) vẫn do ArduPilot tự ghi; cần thì rút thẻ hoặc tải bằng Mission Planner — Pi chưa tự kéo về.
- Xem nhanh trên Pi: `ls ~/lockr-drone/blackbox/*/` · `zcat ~/lockr-drone/blackbox/uploaded/<phiên>/events.jsonl.gz`.

## Nhận diện ArUco → mở nắp trượt tủ

Kiến trúc dùng lại kênh có sẵn: **Pi drone → backend → MQTT → Pi tủ** (Pi drone không gửi thẳng lệnh cho tủ).
Backend kiểm drone đã ký, đúng nhiệm vụ, đúng chặng (`EN_ROUTE`/`APPROACHING`/`ARRIVED`), đúng mã ô đích rồi
mới gửi lệnh mở **nắp trượt** — không phải lệnh mở cửa ô (relay cửa trước cho khách lấy hàng).

| Bước | Topic | Payload chính |
|---|---|---|
| Pi hỏi nhiệm vụ (khởi động, kết nối lại, mỗi `TARGET_POLL_S`) | `lockr/drone/delivery/events` | `eventType=TARGET_REQUEST, droneId, messageId, timestamp` |
| Backend trả mục tiêu | `lockr/drone/delivery/commands` | `DELIVERY_TARGET: missionId, orderId, lockerId, compartmentId, arucoMarkerId, arucoDictionary, mode` hoặc `NO_TARGET` |
| Camera thấy đúng mã ổn định | `lockr/drone/delivery/events` | `MARKER_DETECTED: missionId, orderId, lockerId, compartmentId, arucoMarkerId, sessionId, stableFrames, stableSeconds, distanceM` |
| Backend → tủ | `cabinet/{lockerId}/command/open` (QoS 1, **không retained**) | `commandId, boxId, lid: true, action: OPEN, source: DRONE_DELIVERY, issuedAt, expiresAt` |
| Tủ trả lời (2 lần) | `cabinet/{lockerId}/command/open/result` | `ACCEPTED, hwState=MOVING` → `SUCCESS/FAILED, hwState, errorCode, lidConfirmation` |
| Backend → Pi | `lockr/drone/delivery/commands` | `MARKER_VALIDATED` → `LID_OPENING` → `LID_OPENED (lidConfirmation, parcelRelease, releaseMaxHeightM, releaseHeightTimeoutS, dropSimulationSeconds chỉ đơn DEMO)` hoặc `LID_OPEN_FAILED` / `MARKER_REJECTED` / `SAFETY_ABORT` |
| Pi chờ hạ độ cao (chỉ ghi nhật ký) | `lockr/drone/delivery/events` | `RELEASE_HEIGHT_WAITING: sessionId, heightM, releaseMaxHeightM, timeoutSeconds` → `RELEASE_HEIGHT_REACHED: heightM, heightFrames, waitedSeconds` |
| Pi nhả hàng xong | `lockr/drone/delivery/events` | `DROP_PHASE_COMPLETED: sessionId, releaseMethod (SERVO \| SIMULATION), releaseAttempts, releaseHeightM, releaseMaxHeightM` |
| Servo không nhả được | `lockr/drone/delivery/events` | `PARCEL_RELEASE_FAILED: sessionId, errorCode (SERVO_ERROR \| SERVO_TIMEOUT \| SERVO_DISABLED \| RELEASE_HEIGHT_NOT_REACHED), errorMessage, lastHeightM` |
| Backend → Pi | `lockr/drone/delivery/commands` | `LID_CLOSING` (đã nhận báo cáo, tủ đang đóng nắp) → `DELIVERY_READY`, hoặc `PARCEL_RELEASE_FAILED` khi servo lỗi |

Trạng thái trên HUD và `/api/status → arucoVision.delivery.state`:
`NO_TARGET` (không có nhiệm vụ — không gửi gì) → `SCANNING` → `STABILIZING` → `REQUEST_SENT` (đã gửi) →
`VALIDATED` (backend đã gửi lệnh cho tủ) → `LID_OPENING` (**tủ đã nhận lệnh**) → `DESCENDING` (**nắp đã mở, chờ camera đo
độ cao tới mã ArUco ô đích ≤ ngưỡng**) → `RELEASING` (**servo nhả hàng**;
Pi chưa bật servo thì `DROPPING` giả lập cho đơn DEMO) → `DROP_REPORTED` → `LID_CLOSING` → `COMPLETED`; lỗi thì
`FAILED` rồi quét lại sau 5 giây (hết lượt gửi vì không có phản hồi: sau 120 giây). Servo lỗi thì `RELEASE_FAILED`
và **không** tự quét lại: kiện còn trên drone, KTV drone xử lý đơn.

Quy tắc an toàn:

- Mã cần tìm lấy từ nhiệm vụ (cấu hình ô đích ở locker-service), không có mã cứng. Không có nhiệm vụ ⇒ không gửi.
- Nhiều marker trong khung hình: chỉ marker đúng ID của ô đích được xét.
- Phải thấy ổn định `ARUCO_STABLE_FRAMES` frame **và** `ARUCO_STABLE_SECONDS` giây; một frame không bao giờ đủ.
- Mỗi lần tiếp cận gửi một `MARKER_DETECTED`; gửi lại chỉ khi backend im lặng quá `DELIVERY_RESPONSE_TIMEOUT_S`,
  tối đa `DELIVERY_MAX_REQUESTS` lần, cùng `sessionId`. Backend giữ nguyên phiên nên không mở nắp hai lần.
- Lệnh mở nắp của backend có `commandId` duy nhất; gửi lại dùng **đúng** `commandId` đó và giữ nguyên `expiresAt`.
  Pi tủ nhớ `commandId` đã chạy nên không chạy motor lần hai, bỏ lệnh quá hạn, và không chạy motor khi nắp đã mở.
- `lidConfirmation`: `LIMIT_SWITCH` = công tắc hành trình xác nhận mở hoàn toàn; `STEP_COUNT` = nắp đã chạy hết số
  bước nhưng **chưa có cảm biến xác nhận** (tủ hiện tại chưa nối công tắc). Pi tủ bật `LID_BYPASS_PHYSICAL_MOTION`
  (giả lập) thì backend **không** coi là đã mở.
- Nhận diện marker và mở nắp **không** điều khiển drone đáp. Pi chỉ nhả hàng khi backend gửi lệnh nhả kèm
  `LID_OPENED` (tủ đã báo nắp mở); lệnh lặp không làm servo quay lần hai.
- **Độ cao nhả hàng:** nắp đã mở nhưng Pi **chưa nhả ngay** — chỉ quay servo (hoặc giả lập đơn DEMO) khi camera đo độ cao tới
  mã ArUco của ô đích (mã in 8 cm, `ARUCO_MARKER_SIZE_M=0.08`; độ cao = thành phần z của `solvePnP`, camera nhìn thẳng xuống)
  ≤ ngưỡng `RELEASE_HEIGHT_FRAMES` (3) frame liên tiếp; mất mã hoặc đo trên ngưỡng thì đếm lại. Ngưỡng do admin cấu hình
  (*Giao hàng drone › Độ cao tối đa để drone nhả hàng vào ô*, mặc định 50 cm, 0 = tắt), backend gửi `releaseMaxHeightM` kèm
  `DELIVERY_TARGET` / `LID_OPENED`; `RELEASE_MAX_HEIGHT_M` trong `.env` chỉ là số mặc định. Không đổi ngưỡng giữa lúc đang
  chờ. Quá thời gian chờ (admin cấu hình *Thời gian chờ drone hạ độ cao để nhả hàng*, mặc định 180 giây, 0 = chờ mãi;
  backend gửi `releaseHeightTimeoutS`, `RELEASE_HEIGHT_TIMEOUT_S` chỉ là số mặc định) ⇒ `PARCEL_RELEASE_FAILED` (`RELEASE_HEIGHT_NOT_REACHED`), tủ đóng
  nắp, kiện còn trên drone. Chạy `--no-camera` ⇒ bỏ điều kiện. HUD video hiện `HEIGHT` tới mã (xanh = dưới ngưỡng, vàng =
  còn cao); telemetry gửi nhóm `aruco` để web / app hiện độ cao; hộp đen ghi `RELEASE_HEIGHT_WAITING` / `RELEASE_HEIGHT_REACHED`
  và độ cao ở mỗi lần đổi trạng thái giao.
- Pi chưa bật servo (`SERVO_RELEASE_ENABLED=false`): đơn DEMO giả lập nhả hàng trong số giây admin đặt ở
  *Thời gian giả lập drone nhả hàng (giây)*; đơn giao thật báo `PARCEL_RELEASE_FAILED` (`SERVO_DISABLED`) để tủ
  đóng nắp thay vì để nắp mở mãi.

## Servo nhả hàng

Servo MG996R giữ chốt kiện dưới bụng drone, đấu vào chân 12 (GPIO18) — sơ đồ ở đầu `servo.py`. Tủ báo nắp đã mở ⇒
backend gửi `LID_OPENED` kèm `parcelRelease` ⇒ Pi quay servo tới `SERVO_OPEN_ANGLE`, giữ `SERVO_HOLD_S` giây cho kiện
rơi, quay về `SERVO_LOCK_ANGLE` ⇒ báo `DROP_PHASE_COMPLETED` ⇒ backend ra lệnh tủ đóng nắp ⇒ đơn sẵn sàng lấy hàng.
Servo chạy ở luồng riêng (`lockr_drone/release.py`), không chặn camera hay MQTT.

- Không quay được servo trước khi chốt mở (thiếu thư viện GPIO, chân bị chiếm…) ⇒ thử lại, tổng
  `SERVO_RELEASE_ATTEMPTS` lần, rồi báo `PARCEL_RELEASE_FAILED`. Backend đóng nắp cho an toàn, phiên kết thúc ở
  `PARCEL_RELEASE_FAILED`, đơn **không** được coi là đã vào ô và không được tự giao lại; KTV drone báo thất bại hoặc
  đưa kiện về như các sự cố khác.
- Chốt đã mở nhưng không đóng lại được ⇒ kiện đã rơi: vẫn báo nhả xong, kèm `warning` để KTV kiểm tra chốt.
- Không có cảm biến xác nhận kiện đã rời móc: "nhả xong" = servo đã mở rồi đóng không lỗi.

Bật trên Pi (`.env`): `SERVO_RELEASE_ENABLED=true`, chỉnh góc theo cơ khí thật bằng `python3 servo.py open|close|90`
trước. Dịch vụ chạy bằng `.venv/bin/python`, nên venv phải thấy thư viện GPIO của hệ thống — log lúc khởi động báo
`Servo nhả hàng: GPIO18 … (thư viện lgpio)`; nếu báo thiếu thư viện:

```bash
sudo apt install -y python3-lgpio
python3 -m venv --system-site-packages .venv && .venv/bin/pip install -r requirements.txt
sudo usermod -aG gpio lockr      # user của dịch vụ được dùng GPIO
```

Chạy thử không cần phần cứng:

```bash
.venv/bin/python -m unittest tests.test_delivery_tracker tests.test_servo_release tests.test_camera_aruco_pipeline -v
```

`test_camera_aruco_pipeline` dựng ảnh ArUco bằng OpenCV và chạy đúng hàm xử lý frame của camera
(cần `opencv-contrib-python`, OpenCV 4 hoặc 5).

Kiểm trên phần cứng (chưa làm — cần làm khi lắp):

1. Pi drone và Pi tủ đồng bộ NTP (`timedatectl`): lệch giờ làm backend bỏ sự kiện (> 120 s) và tủ bỏ lệnh theo `expiresAt`.
2. In marker đúng ID/từ điển của ô đích (xem admin → ô tủ), đo lại `ARUCO_MARKER_SIZE_M`; kiểm khoảng cách trên HUD.
3. Có nhiệm vụ ở chặng `APPROACHING` (hoặc demo trong nhà có đúng một đơn DEMO): HUD phải hiện `SCANNING #<mã>`;
   đưa marker ô khác vào khung hình → không có gì gửi đi; đưa đúng marker → một dòng `Đã gửi MARKER_DETECTED` trong log.
4. Trên Pi tủ: `LID_BYPASS_PHYSICAL_MOTION` **không** bật; nắp phải trượt thật; log `DRONE LID OPEN ACCEPTED/SUCCESS`.
5. Rút mạng Pi tủ trước khi drone tới, cắm lại sau khi quá `expiresAt` → tủ báo `COMMAND_EXPIRED`, nắp không mở.
6. Nếu đã nối công tắc hành trình: kiểm `lidConfirmation=LIMIT_SWITCH`, rồi bật `LID_REQUIRE_LIMIT_SWITCH=true` trên Pi tủ.

## Camera qua Internet (Cloudflare Tunnel)

Camera phát tại `http://<ip Pi>:8080/stream.mjpg` chỉ xem được khi cùng Wi-Fi với Pi. Để khách, KTV, admin xem ở
mạng khác, Pi mở camera ra Internet qua **Cloudflare Tunnel** (đi ra từ Pi, không cần mở cổng router / IP tĩnh), và
mọi lượt xem qua tunnel phải mang **link ký có hạn** do backend cấp cho đúng người được xem đơn đó:

- link: `…/stream.mjpg?drone=<DRONE_ID>&exp=<giây Unix>&sig=<HMAC-SHA256 hex của "<DRONE_ID>|<exp>">`
  (`lockr_drone/camera_token.py`, khớp `DroneCameraLinkSigner` ở order-service);
- thiếu / sai / hết hạn ⇒ `403`; luồng đang phát tự đóng khi tới hạn (app / web xin link mới trước 60 giây);
- trang `/status` không mở ra tunnel; xem trong LAN giữ như cũ (trang phần cứng của admin).

**Cách 1 — tunnel có tên (khuyến nghị, tên miền cố định):**

1. Cài `cloudflared` trên Pi: <https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/>.
2. Cloudflare Zero Trust → Networks → Tunnels → *Create tunnel* (Cloudflared) → đặt tên `lockr-drone-cam` → chép
   **token**. Tab *Public Hostname*: `drone-cam.locker-drone.tech` → `http://localhost:8080`.
3. Trên Pi: cài `deploy/cloudflared-camera.service` (hướng dẫn ở đầu file, token đặt bằng `systemctl edit`).
4. `.env` của Pi: `DRONE_CAMERA_STREAM_SECRET=<khoá ngẫu nhiên>` và `CAMERA_PUBLIC_URL=https://drone-cam.locker-drone.tech`,
   rồi `sudo systemctl restart lockr-drone`.
5. Backend (VM, `.env` của docker compose): `DRONE_CAMERA_STREAM_URL_TEMPLATE=https://drone-cam.locker-drone.tech/stream.mjpg`
   và `DRONE_CAMERA_STREAM_SECRET=<cùng khoá>`, rồi khởi động lại order-service.

**Cách 2 — quick tunnel (thử nhanh, không cần tài khoản):** cài `cloudflared`, đặt `CAMERA_TUNNEL=quick` và
`DRONE_CAMERA_STREAM_SECRET` trên Pi. Bridge tự chạy `cloudflared` và lấy địa chỉ `https://….trycloudflare.com` (đổi
mỗi lần chạy lại); Pi báo địa chỉ này trong telemetry (`pi.cameraPublicUrl`) nên backend chỉ dùng được khi telemetry
đang bật (`APP_DRONE_TELEMETRY_ENABLED=true`). Backend để trống `DRONE_CAMERA_STREAM_URL_TEMPLATE`.

Kiểm nhanh từ máy khác mạng: mở link camera không có `sig` ⇒ phải thấy `camera link missing`; mở link do app / web
cấp ⇒ thấy hình.
