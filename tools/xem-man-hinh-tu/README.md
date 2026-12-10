# Xem màn hình tủ thật từ xa

Màn hình kiosk của tủ `CAB-TU01` được phát trực tiếp lên một trang web. Ở đâu cũng xem được, miễn là Pi đang bật và có mạng. Dùng để chia sẻ trong Meet, Zoom hoặc Teams khi demo hay hỗ trợ từ xa.

**Link:** <https://api.locker-drone.tech/man-hinh-tu01/>

## Dùng

- Mở link trên bằng trình duyệt bất kỳ, kể cả trên điện thoại. Hoặc bấm đúp **`Xem-man-hinh-tu.cmd`**: lần đầu, công cụ này tạo lối tắt **Màn hình tủ CAB-TU01** trên Desktop, lần sau bấm lối tắt là mở link.
- Không mật khẩu, không cài gì, không phải đăng nhập.
- Trang chỉ để **xem**: Pi chặn mọi chuột, phím và cảm ứng từ xa, nên không ai bấm được vào tủ.
- Rê chuột lên màn tủ vẫn thấy con trỏ của mình, để chỉ vào chỗ cần nói khi chia sẻ trong buổi họp.
- Khi tủ tắt hoặc mất mạng, trang báo *"Tủ CAB-TU01 đang tắt"* và tự tải lại mỗi 10 giây. Tủ bật xong (khoảng 3 phút) là màn hình hiện ra.
- Trong cuộc họp, chia sẻ tab trình duyệt đó.

**Lưu ý:** đây là link công khai. Ai có link cũng xem được màn kiosk, kể cả số điện thoại hay mã khách đang nhập trên màn, nhưng không ai bấm được gì.

## Cách chạy

```
Màn hình kiosk (Pi)
  → wayvnc riêng, 127.0.0.1:5901, không mật khẩu, --disable-input   (dịch vụ lockr-man-hinh-vnc)
  → noVNC + websockify, 127.0.0.1:6080, trang noVNC chép sang
    ~/.local/share/lockr-novnc + CSS giữ chuột người xem            (dịch vụ lockr-man-hinh-web)
  → SSH ngược ra máy chủ bằng khoá máy của Pi, user tu-man-hinh     (dịch vụ lockr-man-hinh-relay)
  → máy chủ: Nginx https://api.locker-drone.tech/man-hinh-tu01/ → 127.0.0.1:16080
```

- **Pi** — [`scripts/pi-vnc-chi-xem.sh`](../../scripts/pi-vnc-chi-xem.sh). **Không ai phải chạy:** bộ tự cập nhật của Pi ([`scripts/pi-auto-update.sh`](../../scripts/pi-auto-update.sh), mỗi 5 phút) tự cài khi script này mới hoặc đổi, kể cả khi Pi ở xa. Pi khởi động lại vẫn giữ. Laptop có khoá SSH vào Pi, bấm `Xem-man-hinh-tu.cmd` trong cùng mạng với tủ, cũng cài được ngay.
  - Chạy tay trên Pi: `bash ~/iot/scripts/pi-vnc-chi-xem.sh`. Có thêm `--kiem-tra` (xem trạng thái) và `--tat` (tắt hẳn; tự cập nhật không bật lại).
  - wayvnc bản nào không có `--disable-input` thì script không phát.
  - wayvnc không gửi hình con trỏ cho trang xem, nên noVNC gốc giấu chuột của người xem trên màn tủ. Dịch vụ web mỗi lần chạy chép trang noVNC từ gói `novnc` rồi chèn CSS giữ con trỏ thường; chèn không được thì phát bản gốc (vẫn xem được, chỉ mất chuột).
  - Không đụng kiosk, `lockr-controller`, `lockr-kiosk`.
- **Máy chủ** — [`scripts/may-chu-man-hinh-tu.sh`](../../scripts/may-chu-man-hinh-tu.sh), chạy một lần bằng sudo trên VM, với khoá máy (host key ed25519) của Pi. Khoá này có trong `known_hosts` của máy đã từng SSH vào Pi, nên không cần Pi đang bật.
  - Khoá của Pi chỉ được mở đúng cổng `127.0.0.1:16080` trên máy chủ: không shell, không chuyển tiếp gì khác.
  - Gỡ hết: chạy lại với `--tat`.

## Lỗi hay gặp

| Thấy | Cách xử lý |
|---|---|
| Trang "Tủ CAB-TU01 đang tắt" | Pi tắt, mất mạng, hoặc chưa cài phía Pi. Bật Pi và đợi. Nếu vẫn vậy, người có khoá SSH vào Pi bấm `Xem-man-hinh-tu.cmd` khi đang ở cùng mạng với tủ |
| Lỗi 404 | Máy chủ chưa chạy `may-chu-man-hinh-tu.sh` |
| Trang đen hoặc báo mất kết nối | Desktop của Pi chưa lên, hoặc kiosk đang khởi động lại. noVNC tự nối lại |
