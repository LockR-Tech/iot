# Bảng thử kiosk ảo

Thử kiosk Lock.R trên laptop, không cần Pi hay tủ thật.

**Bảng thử chỉ là phần cứng của tủ.** Máy bạn chạy **đúng bộ điều khiển của Pi** (`main.py`) cho tủ đang thử; chỉ khoá và cảm biến cửa là giả (xem [Tủ ảo](#tủ-ảo)). Bảng thử không đăng nhập, không tạo đơn, không lưu mật khẩu: bạn đặt đơn trên app bằng **tài khoản đang có trên production**, gõ mã trên kiosk ảo như khách. Đơn, mã, thông báo, phiếu sự cố, email đi qua production như tủ thật và tới đúng người.

Việc của bảng thử: đóng cửa ô ngay hoặc giữ cửa mở (khách quên đóng) đúng tình huống, rồi chấm những gì nhìn được từ tủ (cửa, trạng thái ô). Phần còn lại (đơn, phiếu, thông báo) bạn xem trên app / web và bấm Đúng / Sai.

## Chạy

| Máy | Cách chạy |
|---|---|
| Windows | Bấm đúp **`Chay-thu-kiosk.cmd`** trong thư mục này. |
| macOS / Linux | `./tests/kiosk-thu/chay-thu-kiosk.sh` (chạy trong thư mục `iot`). |
| Mọi máy | `uv run python tests/kiosk-thu/bang_dieu_khien.py` (trong thư mục `iot`). |

Cần cài sẵn **Node.js** bản LTS (chạy kiosk) và **uv** (khuyên dùng) hoặc **Python 3.10+**. Lần đầu chạy, công cụ tự cài thư viện (mất 1–3 phút), rồi trình duyệt tự mở `http://127.0.0.1:3010`.

Muốn tắt: đóng cửa sổ dòng lệnh hoặc bấm `Ctrl+C`. Cửa ô đang giữ được đóng, tủ ảo và kiosk tắt theo.

## Thử một tình huống

1. **Chọn tủ** ở ô **Tủ** trên thanh đầu. Chờ chip **Tủ ảo Hoạt động** (vài giây). Bảng thử nhớ tủ cho lần sau.
2. **Chọn tình huống** ở cột trái.
3. **Chuẩn bị** (nếu tình huống có): làm trên app và kiosk như cột phải ghi, ví dụ gửi một đơn vào tủ để có đơn lấy hàng. Lúc này cửa ô tự đóng như thường.
4. Bấm **▶ Bắt đầu**. Tình huống không có phần chuẩn bị thì bắt đầu ngay khi chọn.
5. Làm theo **Các bước**. Ô đầu tiên mở trên kiosk sau khi bắt đầu là ô của tình huống: bảng thử đóng cửa ô đó ngay, giữ mở (tới khi bạn bấm **Đóng cửa**) hoặc giữ một lúc rồi đóng, tuỳ tình huống. Các lần mở sau đều tự đóng như khách bình thường.
6. Xem **Kết quả mong đợi**:
   - mục **TỰ KIỂM**: bảng thử tự chấm theo cửa ô và trạng thái ô (✓ đạt, ✕ sai);
   - mục **TỰ XEM**: bạn xem trên kiosk / app / web admin rồi bấm **Đúng** hoặc **Sai**. Gợi ý dưới từng mục ghi xem ở đâu.

Thanh toán: màn VietQR trong app có nút **Giả lập thanh toán (test)** khi admin bật giả lập thanh toán.

Không chọn tình huống vẫn dùng được như tủ thật: ô mở thì cửa tự đóng sau khoảng 6 giây. Muốn ô mở tiếp theo bị "quên đóng", bấm **Giữ mở lần mở tới** ở thẻ **Cửa ô**.

## Các tình huống

| Nhóm | Tình huống | Chuẩn bị (trên app / kiosk) | Cửa ô | Phải thấy |
|---|---|---|---|---|
| Lấy hàng | Lấy hàng rồi đóng cửa ngay | Gửi một đơn vào tủ; người nhận có mã lấy hàng | Tự đóng sau ~6 giây | Đơn **Hoàn tất** ngay khi ô mở. Ô **Trống**. Không có phiếu. Gõ lại mã cũ thì bị từ chối. |
| Lấy hàng | Lấy hàng rồi **quên đóng cửa** | như trên | Giữ **mở** tới khi bạn bấm *Đóng cửa* | Kiosk nhắc đóng cửa và kêu bíp. Qua mốc thì có phiếu "Cửa ô #N quên đóng" giao KTV tủ; KTV và admin được báo; ô **Chờ KTV kiểm tra**. KTV không hoàn tất được khi cửa còn mở. Đóng cửa rồi KTV hoàn tất (không cần ảnh) thì ô **Trống**. |
| Lấy hàng | Quên đóng rồi quay lại đóng trước mốc | như trên | Mở 45 giây rồi tự đóng | Kiosk nhắc, rồi báo đã đóng. Qua mốc vẫn **không** có phiếu. |
| Gửi hàng | Bỏ hàng rồi đóng cửa ngay | — (đặt đơn là bước 1) | Tự đóng | Đơn **Đang trong tủ**, ô **Đang dùng**, người nhận có mã lấy hàng. |
| Gửi hàng | Bỏ hàng rồi **quên đóng cửa** | — | Giữ mở | Có phiếu cho KTV, **người gửi** được nhắc. Ô vẫn **Đang dùng** nên người nhận vẫn lấy được. Lấy xong thì ô **Chờ KTV kiểm tra**; KTV hoàn tất thì ô **Trống**. |
| Thuê ô | Cất đồ lần đầu rồi đóng cửa | — | Tự đóng | Lượt thuê bắt đầu, ô **Đang dùng**. |
| Thuê ô | Mở lại lấy đồ rồi **quên đóng cửa** | Thuê một ô và cất đồ | Giữ mở | Mở lại **không** kết thúc thuê. Có phiếu cho KTV, **người thuê** được nhắc, ô vẫn **Đang dùng**. |
| Thuê ô | Kết thúc thuê tại kiosk | Thuê một ô và cất đồ | Tự đóng | Kiosk hỏi lại trước khi kết thúc. Đơn **Hoàn tất**, ô **Trống**. |
| Mã mở tủ | Nhập mã sai | — | — | Kiosk báo "Mã không hợp lệ hoặc đã hết hạn", không ô nào mở. Chỉ thử 1–2 lần: sai 5 lần liền thì kiosk tạm khoá nhập mã. |

Người gửi và người nhận phải là **hai tài khoản khác nhau** (không tự gửi cho mình). Phiếu "Cửa ô quên đóng" tới **KTV phụ trách tủ** (tên hiện trong các bước) và mọi admin; xem ở app của KTV đó hoặc **web admin › Bảo trì & sự cố tủ**.

### Khách quên đóng cửa: chuyện gì xảy ra sau đó

1. **Ngay khi ô mở**, kiosk hiện "Vui lòng đóng cửa ô #N", kêu bíp 4 giây một lần và không tự về màn chính khi cửa còn mở. Nếu là lấy hàng, đơn đã **Hoàn tất** từ lúc ô mở.
2. **Qua mốc "Báo cửa ô quên đóng sau"** (admin đặt; phiếu thường có trong khoảng 1 phút sau mốc vì hệ thống quét 30 giây một lần):
   - hệ thống tạo phiếu "Cửa ô #N quên đóng" và giao thẳng KTV phụ trách tủ;
   - KTV và mọi admin nhận thông báo "Cửa ô chưa đóng";
   - người có đơn đang giữ ô (người gửi / người thuê) được nhắc quay lại đóng cửa;
   - kiosk đổi sang "Cửa ô #N vẫn đang mở — Đã báo kỹ thuật viên".
3. **Trạng thái ô:** ô **trống** (đã lấy hàng xong) chuyển **Chờ KTV kiểm tra**, không giao cho khách mới. Ô **đang có đồ** giữ **Đang dùng** để khách vẫn lấy được; khi đơn trả ô thì mới chuyển Chờ KTV kiểm tra.
4. **KTV tới tủ:** cảm biến còn báo mở thì KTV **không** hoàn tất phiếu được. Đóng cửa xong, KTV hoàn tất (ảnh không bắt buộc) và ô hoạt động lại.

## Tủ ảo

Chọn một tủ thì máy bạn **là bộ điều khiển của tủ đó**:

- Chạy đúng `main.py` của Pi (cùng MQTT, heartbeat, lệnh mở / đồng bộ / khởi động lại, nhật ký lệnh) với `SIMULATION=true`. Chỉ phần cứng là giả: lớp `PhanCungAo` trong [`tu_ao.py`](tu_ao.py) thay khoá và cảm biến cửa; PostgreSQL thay bằng kho trong bộ nhớ.
- Mỗi tủ có **MAC ảo cố định** `02:4C:4B` + 3 byte id tủ (VD tủ 4 → `02:4C:4B:00:00:04`), nên máy chủ coi là cùng một bộ điều khiển dù ai chạy, trên máy nào. Admin gán MAC đó vào tủ **một lần** (web admin › Thiết bị → bộ điều khiển → Gán vào tủ, bỏ chọn thử mở từng ô). Chưa gán thì tủ vẫn "Mất kết nối", app không cho đặt đơn: bảng thử hiện dải vàng kèm đúng MAC cần gán.
- Chip trên thanh đầu: **Tủ ảo Hoạt động** · **chưa gán** · **đang kiểm…** · **đã dừng** (bấm **Bật lại tủ ảo** ở thẻ Cửa ô). Nhật ký bộ điều khiển: `~/.lockr-kiosk-thu/tu-ao/tu-<id>/bo-dieu-khien.log`.
- **Mỗi tủ một người thử tại một thời điểm.** Máy khác đang chạy tủ ảo đó, hoặc tủ đang có bộ điều khiển khác trả lời (VD các tủ demo có máy giả lập trên VM), thì chip báo **Tủ đang bận**: chọn tủ khác.

Ô chọn tủ chia hai nhóm: **Nhận đơn mới** (thử được mọi tình huống) và **Không nhận đơn mới** (tủ đang bảo trì / đang lắp / chưa có KTV: app không cho đặt đơn, chỉ thử được "Nhập mã sai").

## An toàn

- Kiosk gọi **API production**. Đơn, thông báo và phiếu là thật, tới người thật.
- Mọi tủ trên hệ thống là **tủ ảo**, trừ **tủ thật CAB-TU01**. Công cụ **từ chối** tủ thật (theo cả id lẫn mã tủ), bộ điều khiển ảo cũng tự từ chối. Mở ô ở tủ ảo là giả lập, không có cửa thật nào bật ra. Lắp thêm tủ thật ⇒ thêm vào `TU_THAT` trong `cua_o.py`.
- Bộ điều khiển ảo dùng MAC `02:4C:4B:…` (bit "quản trị cục bộ" — không trùng Pi thật nào), dữ liệu riêng ở `~/.lockr-kiosk-thu/tu-ao/tu-<id>/` (ngoài repo), không đọc `.env` của repo; API cấu hình của nó chỉ nghe `127.0.0.1` ở cổng trống bất kỳ.
- Bảng thử chỉ đọc API công khai (danh sách tủ, sơ đồ ô), không cần và không lưu tài khoản. File `~/.lockr-kiosk-thu.json` chỉ nhớ tủ đã chọn; bản cũ có tài khoản / mật khẩu thì được viết lại chỉ còn tủ.
- Bảng điều khiển chỉ nghe trên `127.0.0.1`, máy khác trong mạng không vào được.
- Không bao giờ đặt `LOCKER_ID=1` trên Pi.

## Mẹo và xử lý sự cố

- **Dải vàng "Tủ ảo chạy rồi nhưng tủ vẫn Mất kết nối".** MAC ảo của tủ chưa được gán: nhờ admin gán một lần (xem [Tủ ảo](#tủ-ảo)). Trong lúc chờ, chọn tủ khác.
- **Chip "Tủ đang bận".** Người khác đang thử tủ này, hoặc tủ có bộ điều khiển khác đang chạy. Chọn tủ khác, hoặc chờ (tối đa ~2 phút sau khi máy kia tắt, kể cả tắt ngang).
- **"Bộ điều khiển tủ ảo dừng bất ngờ".** Xem `bo-dieu-khien.log`. Thiếu thư viện thì chạy `uv sync` trong thư mục `iot`. Xong bấm **Bật lại tủ ảo**.
- **Bấm Bắt đầu rồi nhưng ô của tình huống là ô khác.** Bảng thử lấy ô mở **đầu tiên** sau khi bấm Bắt đầu. Làm xong phần chuẩn bị (cửa đã đóng) rồi mới bấm, hoặc bấm **↻ Làm lại từ đầu**.
- **Dải vàng "Máy chủ đang ghi cửa #N là MỞ".** Thường do lần trước bảng thử bị tắt ngang khi đang giữ cửa. Bấm **Báo đóng ô #N**.
- **Tủ hết ô trống.** Lấy hàng ra / kết thúc thuê các đơn cũ trên app và kiosk, hoặc nhờ admin xử lý đơn kẹt, hoặc chọn tủ khác.
- **Cổng 3002 đã có kiosk chạy sẵn** (VD từ `npm run dev`). Công cụ dùng luôn bản đó.
- **Đổi máy chủ:** đặt `LOCKR_API` hoặc `LOCKR_MQTT`. Proxy `/api` của kiosk vẫn trỏ production theo `ui/vite.config.js`.
- **Tuỳ chọn dòng lệnh:** `--cong 3010` (đổi cổng bảng điều khiển) · `--khong-mo` (không tự mở trình duyệt) · `--khong-kiosk` (không bật kiosk).

## Thêm hoặc sửa tình huống

Mọi tình huống nằm trong danh sách `KICH_BAN` ở cuối [`kich_ban.py`](kich_ban.py); thêm một `KichBan(...)` là giao diện tự hiện. Đầu file giải thích từng trường:

- `chuan_bi`: việc làm trước khi bấm Bắt đầu (trống ⇒ bắt đầu ngay);
- `cua`: cửa của ô mở đầu tiên sau khi bắt đầu — `tu-dong`, `giu` hoặc `dong-sau`;
- `buoc`: các bước, có chỗ trống `{tu}`, `{o}`, `{moc}`, `{ktv}`, `{ma_sai}`;
- `mong_doi`: `Tu(...)` cho mục bảng thử tự chấm, `Tay(...)` cho mục người thử tự xem.

Hàm kiểm nhận ảnh chụp trạng thái `r` (lớp `Nhin` trong [`phien_thu.py`](phien_thu.py)): cửa ô và trạng thái ô theo sơ đồ công khai của tủ. Ví dụ:

```python
Tu("Ô #{o} về Trống", lambda r: r.da_mo and not r.cua_mo and r.o == "AVAILABLE")
```

Kiosk hoặc luồng máy chủ đổi chữ hay hành vi thì sửa `buoc` / `mong_doi` cho khớp, rồi chạy test:

```bash
uv run python -m unittest tests.test_kiosk_thu
```

## Các file

| File | Việc |
|---|---|
| `Chay-thu-kiosk.cmd`, `chay-thu-kiosk.sh` | Bấm để chạy: tìm Python, cài thư viện nếu thiếu, bật bảng điều khiển. |
| `bang_dieu_khien.py` | Máy chủ cục bộ (cổng 3010): bật kiosk (Vite, cổng 3002), phục vụ giao diện `web/`. |
| `kich_ban.py` | Danh sách tình huống: chuẩn bị, bước, kết quả mong đợi. |
| `phien_thu.py` | Chọn tủ, chạy một lượt: buộc ô của tình huống, theo dõi cửa và trạng thái ô, chấm. |
| `cua_o.py` | Cửa ô của tủ đang thử: bật / tắt tủ ảo, đóng / giữ cửa theo sự kiện phần cứng giả, báo "đang có người thử" (MQTT giữ lại + di chúc), theo dõi heartbeat. Danh sách tủ thật `TU_THAT` nằm ở đây. |
| `tu_ao.py` | Tủ ảo: chạy `main.py` thật trong tiến trình con với phần cứng giả (`PhanCungAo`), MAC ảo cố định, kho dữ liệu trong bộ nhớ; nói chuyện với bảng thử qua stdin / stdout (JSON từng dòng). |
| `lockr_api.py` | Đọc API công khai Lock.R (thư viện chuẩn, chỉ GET): danh sách tủ, sơ đồ ô, cài đặt công khai. |
| `cau_hinh.py` | Đọc / lưu `~/.lockr-kiosk-thu.json` (chỉ tủ đã chọn). |
| `web/` | Giao diện bảng điều khiển (HTML/CSS/JS thuần, không cần build). |
| `../test_kiosk_thu.py` | Test offline: tình huống hợp lệ, hàm kiểm, tủ ảo (MAC, môi trường, phần cứng giả, lệnh mở qua `LockerService` thật), giữ cửa lần mở tới, cấu hình, máy chủ cục bộ. |

Thư mục nằm trong `tests/` nên khi merge, `scripts/pi-auto-update.sh` **không** khởi động lại dịch vụ trên tủ thật.
