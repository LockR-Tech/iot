# Bảng thử kiosk ảo

Thử kiosk Lock.R không cần Pi hay tủ thật: mở **https://api.locker-drone.tech/thu-kiosk/**, chọn tủ, chọn tình huống. Không cài gì, không đăng nhập.

**Bảng thử chỉ là phần cứng của tủ.** Mỗi tủ ảo chạy **đúng bộ điều khiển của Pi** (`main.py`); chỉ khoá và cảm biến cửa là giả (xem [Tủ ảo](#tủ-ảo)). Trạm thử trên VM chạy sẵn mọi tủ ảo, ngày đêm; bảng thử và kiosk ảo nằm chung một trang. Bảng thử không đăng nhập, không tạo đơn, không lưu mật khẩu: bạn đặt đơn trên app bằng **tài khoản đang có trên production**, gõ mã trên kiosk ảo như khách. Đơn, mã, thông báo, phiếu sự cố, email đi qua production như tủ thật và tới đúng người.

Việc của bảng thử: đóng cửa ô ngay hoặc giữ cửa mở (khách quên đóng) đúng tình huống, rồi chấm những gì nhìn được từ tủ (cửa, trạng thái ô). Phần còn lại (đơn, phiếu, thông báo) bạn xem trên app / web và bấm Đúng / Sai.

## Chạy

Mở **https://api.locker-drone.tech/thu-kiosk/** (hoặc bấm đúp `Chay-thu-kiosk.cmd` / chạy `./tests/kiosk-thu/chay-thu-kiosk.sh` — chỉ mở link này). Link công khai, không mật khẩu. Trang nhớ tủ bạn chọn (`?tu=<id>` trên địa chỉ, gửi link đó cho người khác là mở đúng tủ).

**Nhiều người cùng thử:** mỗi người chọn một tủ. Hai người chọn cùng tủ thì thấy chung một lượt; lượt do người khác bắt đầu có dòng 👥 báo, và chạy tình huống mới sẽ hỏi trước vì nó dừng lượt của người kia.

**Chạy trên chính máy mình** (sửa công cụ, hoặc khi trạm thử chưa cài): `Chay-thu-kiosk.cmd cuc-bo`, `./tests/kiosk-thu/chay-thu-kiosk.sh cuc-bo` hoặc `uv run python tests/kiosk-thu/bang_dieu_khien.py` trong thư mục `iot`. Cần **Node.js** LTS (kiosk, cổng 3002) và **uv** hoặc **Python 3.10+**; trình duyệt tự mở `http://127.0.0.1:3010`. Một tủ ảo chạy trên máy bạn; tủ nào trạm thử đang chạy thì báo **Tủ đang bận** (không chạy bộ điều khiển thứ hai). Tắt: đóng cửa sổ hoặc `Ctrl+C`.

## Thử một tình huống

1. **Chọn tủ** ở ô **Tủ** trên thanh đầu. Chờ chip **Tủ ảo Hoạt động** (vài giây). Bảng thử nhớ tủ cho lần sau.
2. **Chọn tình huống** ở cột trái.
3. **Chuẩn bị** (nếu tình huống có): làm trên app và kiosk như cột phải ghi, ví dụ gửi một đơn vào tủ để có đơn lấy hàng. Lúc này cửa ô tự đóng như thường.
4. Bấm **▶ Bắt đầu**. Tình huống không có phần chuẩn bị thì bắt đầu ngay khi chọn.
5. Làm theo **Các bước**.
   - Tình huống **đóng cửa ngay**: ô đầu tiên mở trên kiosk sau khi bắt đầu là ô của tình huống, cửa tự đóng sau khoảng 6 giây.
   - Tình huống **quên đóng cửa**: bảng thử chỉ giữ cửa của đúng loại lần mở trong tình huống, nhận ra theo trạng thái ô trên máy chủ trước lúc mở: lấy hàng / mở lại ô thuê = ô **Đang dùng**, bỏ hàng = ô **Đã giữ chỗ**. Cửa được giữ mở tới khi bạn bấm **Đóng cửa**, hoặc giữ một lúc rồi tự đóng, tuỳ tình huống. Mở ô vì việc khác (VD bỏ hàng lúc chuẩn bị) thì cửa tự đóng như khách bình thường.
   - Quên bấm **Bắt đầu** mà đã làm lần mở đó: tình huống tự bắt đầu.
   - Đóng cửa xong mà làm lại lần mở đó (đơn khác, ô khác cũng được): bảng thử lại giữ cửa, tính là **vòng mới**, chấm lại từ đầu trên ô mới.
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

Mỗi tủ ảo là **bộ điều khiển của tủ đó** (trên trạm thử: một tiến trình con trong container; chạy cục bộ: trên máy bạn):

- Chạy đúng `main.py` của Pi (cùng MQTT, heartbeat, lệnh mở / đồng bộ / khởi động lại, nhật ký lệnh) với `SIMULATION=true`. Chỉ phần cứng là giả: lớp `PhanCungAo` trong [`tu_ao.py`](tu_ao.py) thay khoá và cảm biến cửa; PostgreSQL thay bằng kho trong bộ nhớ.
- Mỗi tủ có **MAC cố định** (`mac_tu`), nên máy chủ coi là cùng một bộ điều khiển dù chạy ở đâu: MAC ảo `02:4C:4B` + 3 byte id tủ (VD tủ 4 → `02:4C:4B:00:00:04`); riêng các tủ demo (id 800001–800013) dùng đúng MAC demo mà dữ liệu demo đã gán sẵn. Tủ dùng MAC ảo thì admin gán MAC đó vào tủ **một lần** (web admin › Thiết bị → bộ điều khiển → Gán vào tủ, bỏ chọn thử mở từng ô). Chưa gán thì tủ vẫn "Mất kết nối", app không cho đặt đơn: bảng thử hiện dải vàng kèm đúng MAC cần gán.
- Chip trên thanh đầu: **Tủ ảo Hoạt động** · **chưa gán** · **đang kiểm…** · **đã dừng** (bấm **Bật lại tủ ảo** ở thẻ Cửa ô). Ô chọn tủ của trạm thử ghi kèm tình trạng từng tủ (chưa gán, đang bận, đang khởi động, có người đang thử).
- **Mỗi tủ một bộ điều khiển.** Tủ đang có bộ điều khiển khác trả lời (bảng thử cục bộ của ai đó, hay máy giả lập cũ vừa tắt — máy chủ còn ghi "Hoạt động" tới 150 giây) thì chip báo **Tủ đang bận**; trạm thử tự nhận lại tủ mỗi phút.

Ô chọn tủ chia hai nhóm: **Nhận đơn mới** (thử được mọi tình huống) và **Không nhận đơn mới** (tủ đang bảo trì / đang lắp / chưa có KTV: app không cho đặt đơn, chỉ thử được "Nhập mã sai").

## An toàn

- Kiosk gọi **API production**. Đơn, thông báo và phiếu là thật, tới người thật.
- Mọi tủ trên hệ thống là **tủ ảo**, trừ **tủ thật CAB-TU01**. Công cụ **từ chối** tủ thật (theo cả id lẫn mã tủ), bộ điều khiển ảo cũng tự từ chối. Mở ô ở tủ ảo là giả lập, không có cửa thật nào bật ra. Lắp thêm tủ thật ⇒ thêm vào `TU_THAT` trong `cua_o.py`.
- Bộ điều khiển ảo dùng MAC `02:4C:4B:…` (bit "quản trị cục bộ" — không trùng Pi thật nào) hoặc MAC demo đã gán sẵn, và tự từ chối MAC khác; dữ liệu riêng ở `~/.lockr-kiosk-thu/tu-ao/tu-<id>/` (ngoài repo; trạm thử: volume `/var/lib/lockr-thu-kiosk`), không đọc `.env` của repo; API cấu hình của nó chỉ nghe `127.0.0.1` ở cổng trống bất kỳ.
- Bảng thử chỉ đọc API công khai (danh sách tủ, sơ đồ ô), không cần và không lưu tài khoản. Chạy cục bộ thì `~/.lockr-kiosk-thu.json` chỉ nhớ tủ đã chọn.
- Trạm thử là **link công khai, không mật khẩu** (chủ dự án chọn): ai có link đều mở / đóng được cửa ô **ảo** và chạy tình huống; không làm được gì với tủ thật, tài khoản hay đơn. Thao tác tốn tài nguyên (đọc lại danh sách tủ, bật lại tủ ảo) bị giới hạn vài chục giây một lần mỗi tủ. Chỉ nhận yêu cầu JSON có Host đúng tên miền.
- Chạy cục bộ thì bảng điều khiển chỉ nghe trên `127.0.0.1`, máy khác trong mạng không vào được.
- Không bao giờ đặt `LOCKER_ID=1` trên Pi.

## Mẹo và xử lý sự cố

- **Dải vàng "Tủ ảo chạy rồi nhưng tủ vẫn Mất kết nối".** MAC ảo của tủ chưa được gán: nhờ admin gán một lần (xem [Tủ ảo](#tủ-ảo)). Trong lúc chờ, chọn tủ khác.
- **Chip "Tủ đang bận".** Người khác đang thử tủ này, hoặc tủ có bộ điều khiển khác đang chạy. Chọn tủ khác, hoặc chờ (tối đa ~2 phút sau khi máy kia tắt, kể cả tắt ngang).
- **"Bộ điều khiển tủ ảo dừng bất ngờ".** Trạm thử tự bật lại trong ≤ 1 phút (khi tủ không có lượt đang chạy), hoặc bấm **Bật lại tủ ảo**. Chạy cục bộ: xem `~/.lockr-kiosk-thu/tu-ao/tu-<id>/bo-dieu-khien.log`; thiếu thư viện thì chạy `uv sync` trong thư mục `iot`.
- **Bấm Bắt đầu rồi nhưng ô của tình huống là ô khác** (tình huống đóng cửa ngay). Bảng thử lấy ô mở **đầu tiên** sau khi bấm Bắt đầu. Làm xong phần chuẩn bị (cửa đã đóng) rồi mới bấm, hoặc bấm **↻ Làm lại từ đầu**.
- **Ô quên đóng mà kiosk / thẻ ô báo "Đã đóng cửa".** Bảng thử báo "Máy chủ ghi cửa ô #N ĐÓNG trong khi tủ ảo vẫn giữ MỞ" khi cửa giữ mở hơn 15 giây mà máy chủ vẫn ghi đóng: có nguồn khác (VD một máy chạy bộ giả lập tủ) gửi tin cửa cho tủ này. Máy chủ chỉ nhận tin cửa của bộ điều khiển đã gán vào tủ, nên thường do tủ chưa gán MAC ảo hoặc máy chủ chưa cập nhật. Tắt nguồn đó rồi chạy lại tình huống.
- **Dải vàng "Máy chủ đang ghi cửa #N là MỞ".** Thường do lần trước bảng thử bị tắt ngang khi đang giữ cửa. Bấm **Báo đóng ô #N**.
- **Tủ hết ô trống.** Lấy hàng ra / kết thúc thuê các đơn cũ trên app và kiosk, hoặc nhờ admin xử lý đơn kẹt, hoặc chọn tủ khác.
- **Cổng 3002 đã có kiosk chạy sẵn** (VD từ `npm run dev`). Công cụ dùng luôn bản đó.
- **Đổi máy chủ:** đặt `LOCKR_API` hoặc `LOCKR_MQTT`. Proxy `/api` của kiosk vẫn trỏ production theo `ui/vite.config.js`.
- **Tuỳ chọn dòng lệnh** (chạy cục bộ): `--cong 3010` (đổi cổng bảng điều khiển) · `--khong-mo` (không tự mở trình duyệt) · `--khong-kiosk` (không bật kiosk). Trạm thử dùng thêm `--tram --nghe --ten-mien --kiosk-dist` (xem [Trạm thử trên VM](#trạm-thử-trên-vm)).
- **Đăng nhập bằng số điện thoại trên kiosk của trạm thử** chỉ gửi được SMS nếu tên miền `api.locker-drone.tech` có trong *Authorized domains* của Firebase Authentication; chưa có thì dùng tab Email hoặc nhập mã.

## Trạm thử trên VM

Container `lockr-thu-kiosk` trên VM production chạy `bang_dieu_khien.py --tram`: mọi tủ trừ tủ thật (hoặc chỉ các tủ trong `KIOSK_THU_CHI_TU=3,4,…`), mỗi tủ một tủ ảo (`tram_thu.py`), dùng chung một kết nối MQTT theo dõi. Kiosk là bản build của `iot/ui` (`vm/dung-kiosk.mjs`, base `/thu-kiosk/kiosk/`), gọi `/api/...` cùng tên miền như web admin. Nginx: `/thu-kiosk/` → `127.0.0.1:3011`. Trạm thử thay container máy giả lập demo cũ `lockr-demo-sim` (cài trạm thử thì dừng nó, gỡ thì bật lại).

- Cài / cập nhật: tạo gói (`git archive` của repo `iot` + bản build kiosk ở `.kiosk-dist/`), chép lên VM rồi `ssh <admin>@<VM> 'sudo bash -s -- /tmp/lockr-thu-kiosk.tar.gz' < tests/kiosk-thu/vm/cai-tren-vm.sh`. Script kiểm RAM (mỗi tủ ảo khoảng 50–60 MB; mặc định giới hạn container `BO_NHO=1600m`), build image ([`vm/Dockerfile`](vm/Dockerfile)), chạy container `--restart unless-stopped`, thêm Nginx; trạm thử không lên thì tự gỡ và bật lại máy giả lập cũ.
- Trạng thái: `… 'sudo bash -s -- --trang-thai' < tests/kiosk-thu/vm/cai-tren-vm.sh` · gỡ: `--tat`.
- Không tự cập nhật theo `main`: sửa công cụ xong thì chạy lại bước cài.
- **Backend phải nhận origin `https://api.locker-drone.tech`** (biến `APP_CORS_ALLOWED_ORIGINS` trong `.env` backend trên VM, đã thêm 10/12): kiosk gọi `/api` cùng tên miền nên trình duyệt gửi Origin với mọi POST; thiếu thì nhập mã, gửi OTP… đều bị 403 ("Lỗi kết nối server"). Script cài cảnh báo nếu thiếu.

## Thêm hoặc sửa tình huống

Mọi tình huống nằm trong danh sách `KICH_BAN` ở cuối [`kich_ban.py`](kich_ban.py); thêm một `KichBan(...)` là giao diện tự hiện. Đầu file giải thích từng trường:

- `chuan_bi`: việc làm trước khi bấm Bắt đầu (trống ⇒ bắt đầu ngay);
- `cua`: `tu-dong` (ô mở đầu tiên sau khi bắt đầu, tự đóng), `giu` hoặc `dong-sau`;
- `giu_o` + `viec_giu` (bắt buộc với `giu` / `dong-sau`): trạng thái ô trước lúc mở của lần mở cần giữ (`OCCUPIED`, `RESERVED`…) và tên việc đó;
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
| `Chay-thu-kiosk.cmd`, `chay-thu-kiosk.sh` | Mở link trạm thử; `cuc-bo` ⇒ tìm Python, cài thư viện nếu thiếu, bật bảng thử trên máy này. |
| `bang_dieu_khien.py` | Máy chủ: cục bộ (cổng 3010, bật kiosk Vite cổng 3002) hoặc trạm thử (`--tram`, phục vụ kiosk đã build ở `/kiosk/`); phục vụ giao diện `web/`. |
| `tram_thu.py` | Trạm thử: mỗi tủ một phiên thử, bật lần lượt mọi tủ ảo, giữ chúng chạy (thử lại mỗi phút), tắt song song. |
| `vm/` | `Dockerfile`, `cai-tren-vm.sh` (cài / gỡ trên VM), `dung-kiosk.mjs` (build kiosk cho `/thu-kiosk/kiosk/`). |
| `kich_ban.py` | Danh sách tình huống: chuẩn bị, bước, kết quả mong đợi. |
| `phien_thu.py` | Phiên thử của một tủ: chạy một lượt, buộc ô của tình huống, theo dõi cửa và trạng thái ô, chấm. |
| `cua_o.py` | Cửa ô của một tủ: bật / tắt tủ ảo, đóng / giữ cửa theo sự kiện phần cứng giả, báo "đang có người thử" (MQTT giữ lại + di chúc; chỉ khi chạy cục bộ), theo dõi heartbeat (`XemChung`: một kết nối cho mọi tủ của trạm thử). Danh sách tủ thật `TU_THAT` nằm ở đây. |
| `tu_ao.py` | Tủ ảo: chạy `main.py` thật trong tiến trình con với phần cứng giả (`PhanCungAo`), MAC cố định (`mac_tu`), kho dữ liệu trong bộ nhớ; nói chuyện với bảng thử qua stdin / stdout (JSON từng dòng). |
| `lockr_api.py` | Đọc API công khai Lock.R (thư viện chuẩn, chỉ GET): danh sách tủ, sơ đồ ô, cài đặt công khai. |
| `cau_hinh.py` | Cục bộ: đọc / lưu `~/.lockr-kiosk-thu.json` (chỉ tủ đã chọn); trạm thử: `CauHinhTu` gắn cố định một tủ. |
| `web/` | Giao diện bảng điều khiển (HTML/CSS/JS thuần, không cần build). |
| `../test_kiosk_thu.py` | Test offline: tình huống hợp lệ, hàm kiểm, tủ ảo (MAC, môi trường, phần cứng giả, lệnh mở qua `LockerService` thật), giữ cửa lần mở tới, cấu hình, máy chủ cục bộ, trạm thử (kết nối chung, bật lại tủ, trạng thái theo tủ, giới hạn thao tác, phục vụ kiosk). |

Thư mục nằm trong `tests/` nên khi merge, `scripts/pi-auto-update.sh` **không** khởi động lại dịch vụ trên tủ thật.
