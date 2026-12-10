# AGENTS.md — iot

Repo này thuộc hệ thống **Lock.R** (org [LockR-Tech](https://github.com/LockR-Tech)). File này chỉ là **con trỏ** — tiến độ, luật và sơ đồ nằm ở repo [**docs**](https://github.com/LockR-Tech/docs). Không ghi tiến độ vào đây.

## Trước khi làm bất cứ việc gì

1. Repo docs phải nằm cạnh repo này (`../docs`). Chưa có: `git clone https://github.com/LockR-Tech/docs.git ../docs`. Có rồi: `git -C ../docs pull --ff-only`.
2. Đọc `../docs/AGENTS.md` — giao thức bắt đầu/kết thúc phiên.
3. Đọc `../docs/STATUS.md` — tiến độ, rủi ro, việc đang làm, việc tiếp theo.
4. Đọc file luồng liên quan trong `../docs/02-flows/` (L1, L2, L3 đều đi qua tủ).

## Luật bắt buộc

- Không push thẳng `main` — nhánh + PR + review + squash merge.
- Nhánh `<type>/<gap-id>-<mo-ta>`; commit và tiêu đề PR theo Conventional Commits; footer `Refs: F2-G09`.
- Không commit secret, `.env` thật, file build. Không thêm trailer `Co-Authored-By` của công cụ AI.
- Việc chỉ xong khi tài liệu ở `../docs` đã cập nhật.

## Riêng repo này

- **Không có CI/CD.** Cập nhật tủ thật = SSH vào Raspberry Pi, `git pull`, khởi động lại dịch vụ. Cần phần cứng thật (Pi + Arduino RS485) để thử đường mở khoá vật lý.
- **Tủ vật lý:** sơ đồ đấu nối của nhà cung cấp + đối chiếu chân Arduino trong firmware ở `../docs/03-hardware/cabinet-wiring-spec.md`; chuẩn bị Pi, thứ tự nối dây, bring-up và kiosk trên Pi ở `../docs/03-hardware/controller-wiring-guide.md`. Hai cách điều khiển, chọn bằng `HARDWARE_BACKEND` trong `.env`: `gpio` — Pi nối thẳng relay, dây tín hiệu khoá, TB6600 + công tắc hành trình như sơ đồ nhà cung cấp (`hardware/gpio_locker.py`, `hardware/lid_controller.py`, kiểm tra bằng `debug_gpio.py`; ADR-0007 trong repo docs) · `rs485` (mặc định) — qua Arduino, firmware 7 ngăn, `SLAVE_ID = 1`.
- **Thành phần:** `main.py` (Pi controller: GPIO hoặc serial RS485, MQTT, heartbeat, FastAPI :8000 — kèm bảng điều khiển kỹ thuật `/service`, chỉ nhận từ chính Pi/SSH tunnel; chạy thử không cần Pi: `uv run python debug_service_panel.py`) · `hardware/` (GPIO: khoá, cảm biến cửa, nắp trượt) · `arduino/locker_controller/` (sketch cho cách RS485, `SLAVE_ID` đặt riêng từng board) · `ui/` (kiosk React, gọi thẳng API production) · `simulate_demo_cabinet.py` (giả lập tủ khớp hợp đồng MQTT của backend) · `simulate_ble_cabinet.py` (tủ giả mở ô qua Bluetooth trên laptop, để thử app bằng điện thoại thật — `ble-open-contract.md` § 6) · `tests/kiosk-thu/` (bảng thử kiosk ảo: link công khai `https://api.locker-drone.tech/thu-kiosk/` — trạm thử trên VM chạy sẵn mọi tủ ảo, container `lockr-thu-kiosk`, cài bằng `tests/kiosk-thu/vm/cai-tren-vm.sh`, thay máy giả lập demo cũ; `Chay-thu-kiosk.cmd cuc-bo` = chạy trên máy mình; chọn tủ ở thanh trên, chọn tình huống lấy / gửi / thuê, đóng cửa ngay hay quên đóng; chỉ giả lập phần cứng: tủ ảo = `main.py` thật chạy trong tiến trình con với khoá / cảm biến cửa giả (`tu_ao.py`), MAC cố định (`02:4C:4B…` admin gán vào tủ một lần; tủ demo dùng MAC demo đã gán); mọi tủ trừ tủ thật CAB-TU01 (danh sách `TU_THAT` trong `cua_o.py`); công cụ không đăng nhập, không tạo đơn — người thử đặt đơn trên app bằng tài khoản đang có, đơn / phiếu / thông báo đi như vận hành thật; tình huống quên đóng chỉ giữ cửa đúng loại lần mở (theo trạng thái ô trước lúc mở: lấy hàng = ô Đang dùng, bỏ hàng = ô Đã giữ chỗ), quên bấm Bắt đầu thì tự bắt đầu, mỗi lần mở khớp sau là một vòng mới; tự chấm theo cửa và trạng thái ô, phần còn lại người thử bấm Đúng / Sai — thêm tình huống trong `kich_ban.py`, xem README cùng thư mục).
- **Lệnh:** `uv sync` · `docker compose -f docker-compose.postgres.yml up -d` · `SIMULATION=true LOCKER_ID=1 uv run python main.py` (không cần phần cứng) · `SIM_CABINETS=<id tủ> uv run python simulate_demo_cabinet.py` (chỉ trả lời tủ liệt kê; tủ đã gán Pi / trạm thử thì backend bỏ qua tin không khớp MAC) · test: `uv run python -m unittest tests.test_mqtt_contract tests.test_gpio_hardware tests.test_service_panel tests.test_ble_open tests.test_kiosk_thu` · kiosk: `cd ui && npm install && npm run dev`.
- **Pi tự cập nhật:** `scripts/pi-auto-update.sh` (timer `lockr-auto-update`, mỗi 5 phút) kéo fast-forward `main`; `ui/` đổi ⇒ build `ui/dist.new` rồi mới thay bản chạy và tải lại Chromium; code Python đổi ⇒ khởi động lại `lockr-controller`. Cài một lần: `sudo bash ~/iot/scripts/install-pi-auto-update.sh`. Merge vào `main` là lên tủ thật trong ≤ 5 phút — chỉ merge code đã chạy thử.
- **Xem màn hình tủ thật từ xa** (chia sẻ trong buổi họp/demo): link công khai `https://api.locker-drone.tech/man-hinh-tu01/` hoặc bấm đúp `tools/xem-man-hinh-tu/Xem-man-hinh-tu.cmd` — chỉ xem, không mật khẩu. Pi: wayvnc riêng `--disable-input` → noVNC → SSH ngược ra VM bằng khoá máy (`scripts/pi-vnc-chi-xem.sh`, **`pi-auto-update.sh` tự cài** khi script mới / đổi); VM: Nginx `/man-hinh-tu01/` (`scripts/may-chu-man-hinh-tu.sh`, chạy một lần). Chi tiết: `tools/xem-man-hinh-tu/README.md`.
- **Hợp đồng MQTT** với backend: `../docs/01-overview/mqtt-contract.md` (ADR-0008). Topic vận hành `cabinet/{lockerId}/…`, ô theo `slotIndex = boxNumber − 1`; admin gán Pi vào tủ bằng lệnh setup qua `iot/{MAC}/…`, `LOCKER_ID` trong `.env` chỉ là dự phòng. Đổi payload ⇒ sửa `tests/test_mqtt_contract.py` **và** test bên backend.
- ⚠ Broker mặc định là `broker.hivemq.com` công khai (SEC-04) cho tới khi bật broker riêng (`MQTT_TRANSPORT=websockets`, tài khoản theo MAC — xem hợp đồng § 6).
- Kiosk chỉ mở cửa khi nhập mã, **không hoàn tất đơn** — gap F2-G01.
