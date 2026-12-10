# Bảng thử kiosk ảo

Thử kiosk Lock.R trên laptop, không cần Pi hay tủ thật. Bạn chọn một tình huống, công cụ tự làm phần chuẩn bị:

- tạo đơn và thanh toán giả lập;
- cấp mã mở ô;
- điều khiển cửa ô: đóng ngay, hoặc giữ mở như khách quên đóng.

Bạn chỉ việc gõ mã và bấm nút trên kiosk như khách thật. Công cụ theo dõi đơn, ô, phiếu sự cố và thông báo, rồi tự chấm kết quả.

**Chỉ tủ là ảo, còn lại như vận hành thật.** Đơn, mã, phiếu, thông báo trong app, email đều chạy trên production và tới đúng người: người gửi, người nhận, người thuê, KTV phụ trách tủ, admin. Dùng tài khoản của chính bạn thì điện thoại bạn nhận thông báo như khách thật.

## Chạy

| Máy | Cách chạy |
|---|---|
| Windows | Bấm đúp **`Chay-thu-kiosk.cmd`** trong thư mục này. |
| macOS / Linux | `./tests/kiosk-thu/chay-thu-kiosk.sh` (chạy trong thư mục `iot`). |
| Mọi máy | `uv run python tests/kiosk-thu/bang_dieu_khien.py` (trong thư mục `iot`). |

Cần cài sẵn:

- **Node.js** bản LTS, để chạy kiosk;
- **uv** (khuyên dùng), hoặc **Python 3.10+**.

Lần đầu chạy, công cụ tự cài thư viện (`uv sync` / `npm install`, mất 1–3 phút). Sau đó trình duyệt tự mở `http://127.0.0.1:3010`.

Lần đầu mở, bảng **Cài đặt** hiện ra để bạn chọn tài khoản dùng để thử và nhập mật khẩu (xem [Tài khoản](#tài-khoản)). Mật khẩu chỉ lưu trong `~/.lockr-kiosk-thu.json` trên máy bạn, ngoài repo, và chỉ gửi tới API đăng nhập Lock.R. Có thể dùng biến môi trường `LOCKR_DEMO_PASSWORD` thay cho mật khẩu chung.

Muốn tắt: đóng cửa sổ dòng lệnh hoặc bấm `Ctrl+C`. Cửa ô đang giữ sẽ được báo đóng, kiosk tắt theo.

## An toàn

- Kiosk và công cụ gọi **API production**. Thông báo và phiếu là thật: tới người thật nếu tài khoản trong lượt thử là người thật.
- Mọi tủ trên hệ thống là **tủ ảo**, trừ **tủ thật CAB-TU01**. Công cụ **từ chối** tủ thật (theo cả id lẫn mã tủ). Mở ô ở tủ ảo là giả lập, không có cửa thật nào bật ra. Lắp thêm tủ thật ⇒ thêm vào `TU_THAT` trong `cua_o.py`.
- Không bao giờ đặt `LOCKER_ID=1` trên Pi.
- Đơn thử có ghi chú `[Thử kiosk] …`.
- Bảng điều khiển chỉ nghe trên `127.0.0.1`, máy khác trong mạng không vào được.

## Tài khoản

Trong **Cài đặt › Tài khoản dùng để thử** có ba vai:

| Vai | Dùng cho | Ghi chú |
|---|---|---|
| **Người gửi / người thuê** | Tạo và thanh toán đơn thử | Nhận nhắc "quay lại đóng cửa" khi quên đóng. |
| **Người nhận** | Tình huống gửi hàng | Nhận mã lấy hàng (email, thông báo). Phải khác người gửi và có email. |
| **KTV tủ** (một hoặc nhiều, có thể để trống) | Theo dõi và hoàn tất phiếu "Cửa ô quên đóng" | Thêm tài khoản KTV phụ trách tủ thì công cụ tự chấm các mục về phiếu. |

- Nhập **email hoặc số điện thoại**. Dùng được tài khoản demo `…@demo.lockr.test` hay tài khoản thật của bạn.
- Mỗi dòng có ô **mật khẩu riêng**. Để trống thì dùng **mật khẩu chung** (VD mật khẩu chung của tài khoản demo, hỏi trưởng nhóm).
- Tài khoản tạo bằng Google hoặc mã OTP điện thoại thường **chưa có mật khẩu**: đặt mật khẩu trong app (Tài khoản) rồi nhập lại.
- Admin đặt danh sách **"Tài khoản được giả lập thanh toán"** thì tài khoản người gửi / người thuê phải có trong đó (Admin → Cài đặt → Thanh toán).
- Bấm **Kiểm tra đăng nhập** để thử từng tài khoản: hiện tên và vai trò.

## Chọn tủ

Ô chọn tủ trong **Cài đặt** chia hai nhóm:

| Nhóm | Ý nghĩa |
|---|---|
| **Nhận đơn mới** | Thử được mọi tình huống. Mặc định: tủ id 800011. |
| **Không nhận đơn mới** | Tủ đang bảo trì, đang lắp hoặc chưa có KTV: chỉ chạy được "Nhập mã sai". |

Dưới ô chọn ghi **KTV phụ trách** tủ và người đó có tài khoản trong Cài đặt chưa:

- **Có**: công cụ thấy phiếu "Cửa ô quên đóng", tự chấm các mục về phiếu, và nút **Kỹ thuật viên tủ** hoàn tất phiếu được.
- **Chưa có**: phiếu và thông báo vẫn tới KTV đó như vận hành thật. Các mục về phiếu chuyển sang **TỰ NHÌN**: xem trên app KTV hoặc web admin rồi bấm Đúng / Sai. Phiếu do KTV đó tự hoàn tất.

Ai trả lời lệnh "mở ô" của tủ:

- **Tủ "Hoạt động"** (có bộ điều khiển đăng ký, VD tủ 800001–800012 có máy giả lập trên VM): máy đó trả lời. Công cụ chỉ giữ cửa khi cần.
- **Tủ chưa có bộ điều khiển đăng ký** (VD tủ id 1, 2, 6, 8, 9): **công cụ đóng vai bộ điều khiển**. Nó trả lời lệnh mở ô, báo cửa mở, rồi 6 giây sau báo đóng; khi đang giữ cửa thì không báo đóng. Chip trên thanh đầu ghi "công cụ làm bộ điều khiển".
- Nếu ai đó đang chạy máy giả lập khác cho tủ đó (VD `simulate_demo_cabinet.py`, gửi heartbeat không MAC nên máy chủ vẫn ghi tủ "mất kết nối"), công cụ **nhường**: thấy heartbeat hay câu trả lời lệnh mở không phải của mình thì thôi trả lời. Máy kia im quá 150 giây thì công cụ trả lời lại.

## Bố cục

- **Trái — Tình huống.** Bấm một thẻ là chạy. Đang chạy mà bấm thẻ khác thì công cụ hỏi lại, rồi tự dọn đơn của lượt cũ.
- **Giữa — Kiosk ảo.** Đây là màn 1024×600 chạy đúng bản `ui/` trong repo. Dưới kiosk có:
  - **Mã để gõ trên kiosk**, kèm nút *Chép*: chép rồi bấm vào ô nhập trên kiosk và `Ctrl+V`, hoặc gõ tay.
  - **Cửa ô**: trạng thái MỞ / ĐÓNG, đồng hồ, thanh đếm tới mốc "Báo cửa ô quên đóng sau", nút **Đóng cửa**.
  - **Kỹ thuật viên tủ**: dùng thay cho app KTV.
  - **Dải trạng thái**: đơn, ô, phiếu, thông báo.
- **Phải — Các bước và Kết quả mong đợi.**
  - Mục **TỰ KIỂM** được công cụ chấm theo dữ liệu máy chủ: ✓ đạt, ✕ sai.
  - Mục **TỰ NHÌN** (chữ trên kiosk, web admin) bạn tự xem rồi bấm **Đúng** hoặc **Sai**.
  - **Diễn biến** ghi lại mọi thay đổi theo giây, tính từ lúc sẵn sàng.

## Các tình huống

| Nhóm | Tình huống | Công cụ chuẩn bị | Cửa ô | Phải thấy |
|---|---|---|---|---|
| Lấy hàng | Lấy hàng rồi đóng cửa ngay | Đơn gửi đã nằm trong tủ, có mã lấy hàng | Tự đóng sau ~6 giây | Đơn **Hoàn tất** ngay khi ô mở. Ô **Trống**. Không có phiếu. Gõ lại mã cũ thì bị từ chối. |
| Lấy hàng | Lấy hàng rồi **quên đóng cửa** | như trên | Giữ **mở** tới khi bạn bấm *Đóng cửa* | Kiosk nhắc đóng cửa và kêu bíp. Qua mốc thì có phiếu "Cửa ô #N quên đóng" giao KTV tủ, KTV và admin được báo, ô **Chờ KTV kiểm tra**. KTV không hoàn tất được khi cửa còn mở. Đóng cửa rồi KTV hoàn tất (không cần ảnh) thì ô **Trống**. |
| Lấy hàng | Quên đóng rồi quay lại đóng trước mốc | như trên | Mở 45 giây rồi tự đóng | Kiosk nhắc, rồi báo đã đóng. Qua mốc vẫn **không** có phiếu. |
| Gửi hàng | Bỏ hàng rồi đóng cửa ngay | Đơn gửi đã thanh toán, có mã gửi | Tự đóng | Đơn **Đang trong tủ**, ô **Đang dùng**, người nhận có mã lấy hàng. |
| Gửi hàng | Bỏ hàng rồi **quên đóng cửa** | như trên | Giữ mở | Có phiếu cho KTV, **người gửi** được nhắc. Ô vẫn **Đang dùng** nên người nhận vẫn lấy được. Lấy xong thì ô **Chờ KTV kiểm tra**; KTV hoàn tất thì ô **Trống**. |
| Thuê ô | Cất đồ lần đầu rồi đóng cửa | Đơn thuê đã thanh toán, có mã thuê | Tự đóng | Lượt thuê bắt đầu, ô **Đang dùng**. |
| Thuê ô | Mở lại lấy đồ rồi **quên đóng cửa** | Đơn đang thuê | Giữ mở | Mở lại **không** kết thúc thuê. Có phiếu cho KTV, **người thuê** được nhắc, ô vẫn **Đang dùng**. |
| Thuê ô | Kết thúc thuê tại kiosk | Đơn đang thuê | Tự đóng | Kiosk hỏi lại trước khi kết thúc. Đơn **Hoàn tất**, ô **Trống**. |
| Mã mở tủ | Nhập mã sai | — | — | Kiosk báo "Mã không hợp lệ hoặc đã hết hạn", không ô nào mở. Chỉ thử 1–2 lần: sai 5 lần liền thì kiosk tạm khoá nhập mã. |

### Khách quên đóng cửa: chuyện gì xảy ra sau đó

1. **Ngay khi ô mở**, kiosk theo dõi cảm biến cửa:
   - hiện "Vui lòng đóng cửa ô #N";
   - kêu bíp 4 giây một lần;
   - không tự về màn chính khi cửa còn mở.
   
   Nếu là lấy hàng, đơn đã **Hoàn tất** từ lúc ô mở.
2. **Qua mốc "Báo cửa ô quên đóng sau"** (admin đặt, hiện là 2 phút; phiếu thường có trong khoảng 1 phút sau mốc vì hệ thống quét 30 giây một lần):
   - Hệ thống tạo phiếu "Cửa ô #N quên đóng" và giao thẳng KTV phụ trách tủ. Tủ chưa có người phụ trách thì phiếu chờ mọi KTV tủ nhận.
   - KTV và mọi admin nhận thông báo "Cửa ô chưa đóng".
   - Người có đơn đang giữ ô (người gửi / người thuê) được nhắc quay lại đóng cửa.
   - Kiosk đổi sang "Cửa ô #N vẫn đang mở — Đã báo kỹ thuật viên".
3. **Trạng thái ô:**
   - Ô **trống** (đã lấy hàng xong) chuyển **Chờ KTV kiểm tra**: không giao cho khách mới.
   - Ô **đang có đồ** giữ nguyên **Đang dùng**: khách vẫn lấy được. Khi đơn trả ô, ô mới chuyển Chờ KTV kiểm tra.
4. **KTV tới tủ:**
   - Cảm biến còn báo mở thì KTV **không** hoàn tất phiếu được.
   - Đóng cửa xong, KTV hoàn tất phiếu (ảnh không bắt buộc) và ô hoạt động lại.

## Mẹo và xử lý sự cố

- **Kiosk hiện "đã đóng cửa" dù công cụ đang giữ cửa mở.** Hiếm, khoảng 1 lần trong 15. Máy giả lập của tủ tự báo đóng sau vài giây; công cụ báo mở lại ngay nhưng đôi khi kiosk kịp thấy. Bấm **Chạy lại từ đầu**.
- **Dải vàng "Máy chủ đang ghi cửa #N là MỞ".** Thường do lần trước công cụ bị tắt ngang khi đang giữ cửa. Bấm **Báo đóng ô #N**. Kể cả khi không bấm, broker cũng tự báo đóng khoảng 20 giây sau khi công cụ mất kết nối.
- **"Tủ không còn ô thường nào trống".** Bấm **Dọn đơn thử** ở thanh trên. Công cụ sẽ:
  - huỷ đơn chưa bỏ hàng;
  - lấy hàng ra;
  - kết thúc thuê;
  - cho KTV hoàn tất phiếu thử còn mở.
  
  Nếu vẫn hết ô, có thể ô đang kẹt vì đơn hay phiếu do người khác tạo: nhờ admin xử lý, hoặc đổi tủ trong **Cài đặt**.
- **"Tủ này không có ô thường nào".** Tủ chỉ có ô drone / ô lớn (VD tủ id 5): chọn tủ khác.
- **"Tủ … không nhận đơn mới".** Tủ đang bảo trì / lắp đặt / chưa có KTV: chọn tủ trong nhóm nhận đơn.
- **Phiếu "đang giao cho KTV phụ trách tủ".** KTV đó chưa có tài khoản trong **Cài đặt**: người đó tự xử lý phiếu trong app KTV. Có tài khoản KTV đó thì thêm vào danh sách KTV.
- **"Sai tài khoản hoặc mật khẩu".** Tài khoản Google / OTP chưa có mật khẩu: đặt trong app rồi nhập lại. Công cụ không thử đăng nhập lại tài khoản hỏng cho tới khi bạn sửa Cài đặt.
- **"chưa có trong danh sách Tài khoản được giả lập thanh toán".** Nhờ admin thêm tài khoản, hoặc dùng tài khoản demo làm người gửi / người thuê. Đơn vừa tạo được huỷ khi dọn.
- **Đổi tủ khi còn đơn thử dở.** Công cụ dọn đơn / phiếu ở tủ cũ trước rồi mới đổi.
- **Cổng 3002 đã có kiosk chạy sẵn** (VD từ `npm run dev`). Công cụ dùng luôn bản đó.
- **Đổi máy chủ cho công cụ:** đặt `LOCKR_API` hoặc `LOCKR_MQTT`. Proxy `/api` của kiosk vẫn trỏ production theo `ui/vite.config.js`.
- **Tuỳ chọn dòng lệnh:**
  - `--cong 3010`: đổi cổng bảng điều khiển;
  - `--khong-mo`: không tự mở trình duyệt;
  - `--khong-kiosk`: không bật kiosk.

## Thêm hoặc sửa tình huống

Mọi tình huống nằm trong danh sách `KICH_BAN` ở cuối [`kich_ban.py`](kich_ban.py). Thêm một `KichBan(...)` là xong, giao diện tự hiện. Đầu file giải thích từng trường:

- `chuan_bi`: dữ liệu công cụ dựng sẵn;
- `cua`: `tu-dong`, `giu` hoặc `dong-sau`;
- `buoc`: các bước, có chỗ trống `{o}`, `{ma_nhan}`, `{moc}`…;
- `mong_doi`: dùng `Tu(...)` cho mục công cụ tự kiểm, `Tay(...)` cho mục người thử tự nhìn.

Hàm kiểm nhận ảnh chụp trạng thái `r`, xem lớp `Nhin` trong [`phien_thu.py`](phien_thu.py). Ví dụ:

```python
Tu("Ô #{o} về Trống", lambda r: r.da_mo and not r.cua_mo and r.o == "AVAILABLE")
```

Kiosk hoặc luồng máy chủ đổi chữ hay đổi hành vi thì sửa `buoc` / `mong_doi` cho khớp. Sau khi sửa, chạy test:

```bash
uv run python -m unittest tests.test_kiosk_thu
```

Cần một loại dữ liệu chuẩn bị mới thì thêm vào `CHUAN_BI` (kich_ban.py) và `PhienThu._chuan_bi` (phien_thu.py).

## Các file

| File | Việc |
|---|---|
| `Chay-thu-kiosk.cmd`, `chay-thu-kiosk.sh` | Bấm để chạy: tìm Python, cài thư viện nếu thiếu, bật bảng điều khiển. |
| `bang_dieu_khien.py` | Máy chủ cục bộ (cổng 3010): bật kiosk (Vite, cổng 3002), phục vụ giao diện `web/`. |
| `kich_ban.py` | Danh sách tình huống: bước và kết quả mong đợi. |
| `phien_thu.py` | Chạy một lượt: dựng dữ liệu, theo dõi, chấm, thao tác KTV, dọn đơn. |
| `cua_o.py` | Theo dõi và giữ cửa ô qua MQTT, có "di chúc" tự đóng cửa khi công cụ chết. Đóng vai bộ điều khiển cho tủ chưa có bộ điều khiển đăng ký. Danh sách tủ thật `TU_THAT` nằm ở đây. |
| `lockr_api.py` | Gọi API Lock.R (thư viện chuẩn): đăng nhập bằng email / số điện thoại, đơn, thanh toán giả lập, phiếu KTV. |
| `cau_hinh.py` | Đọc / lưu `~/.lockr-kiosk-thu.json`: tủ, tài khoản, mật khẩu chung và mật khẩu riêng từng tài khoản. |
| `web/` | Giao diện bảng điều khiển (HTML/CSS/JS thuần, không cần build). |
| `../test_kiosk_thu.py` | Test offline: tình huống hợp lệ, hàm kiểm, giữ cửa, cấu hình, máy chủ cục bộ. |

Thư mục nằm trong `tests/` nên khi merge, `scripts/pi-auto-update.sh` **không** khởi động lại dịch vụ trên tủ thật.
