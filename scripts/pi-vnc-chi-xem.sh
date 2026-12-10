#!/usr/bin/env bash
# Phát màn hình kiosk CHỈ XEM ra link công khai https://api.locker-drone.tech/man-hinh-tu01/ (F3-G28) — ai có
# link, ở đâu cũng xem được khi Pi đang bật; không ai bấm được vào tủ.
#
#   Pi (3 dịch vụ hệ thống, tự chạy lại, không phụ thuộc phiên đăng nhập):
#     lockr-man-hinh-vnc    wayvnc riêng 127.0.0.1:5901, không mật khẩu, -d/--disable-input (không nhận chuột /
#                           phím / cảm ứng); đợi desktop (labwc) lên mới chạy, desktop khởi động lại thì nối lại
#     lockr-man-hinh-web    noVNC + websockify 127.0.0.1:6080 → 5901; trang noVNC chép sang
#                           ~/.local/share/lockr-novnc và chèn CSS để chuột của người xem luôn hiện trên màn tủ
#                           (wayvnc không gửi hình con trỏ ⇒ noVNC gốc đặt cursor: none, chuột biến mất)
#     lockr-man-hinh-relay  SSH ngược ra máy chủ bằng khoá máy của Pi (/etc/ssh/ssh_host_ed25519_key), user
#                           tu-man-hinh chỉ được mở 127.0.0.1:16080 trên máy chủ
#   Máy chủ: Nginx /man-hinh-tu01/ → 127.0.0.1:16080 — scripts/may-chu-man-hinh-tu.sh với dòng KHOA_PI= in ra ở đây.
#
# Không phải chạy tay: scripts/pi-auto-update.sh (mỗi 5 phút) tự chạy script này khi nó mới hoặc đổi.
# Chạy tay:  bash ~/iot/scripts/pi-vnc-chi-xem.sh [--kiem-tra | --tat]
#            ssh lockr@lockr-tu01.local 'bash -s' < scripts/pi-vnc-chi-xem.sh
# Chạy bằng root (như pi-auto-update.sh) thì không cần sudo; dịch vụ vẫn chạy bằng user kiosk (LOCKR_USER, mặc định lockr).
# --tat còn tạo ~/.config/lockr/khong-phat-man-hinh để tự cập nhật không bật lại; bật lại = chạy không tham số.
# Không đụng kiosk, lockr-controller, lockr-kiosk, VNC của raspi-config (5900).
set -uo pipefail

MODE="${1:-bat}"
if [ "$(id -u)" = 0 ]; then
  U="${LOCKR_USER:-lockr}"
  NHA="$(getent passwd "$U" | cut -d: -f6)"
  [ -n "$NHA" ] || { echo "== DỪNG: không có user $U trên máy"; exit 1; }
  SUDO=""
  la_user() { runuser -u "$U" -- env HOME="$NHA" "$@"; }
else
  U="$(id -un)"; NHA="$HOME"; SUDO="sudo"
  la_user() { "$@"; }
fi
UID_SO="$(id -u "$U")"
MAY_CHU="api.locker-drone.tech"
USER_MAY_CHU="tu-man-hinh"
LINK="https://$MAY_CHU/man-hinh-tu01/"
CONG_VNC=5901
CONG_WEB=6080
CONG_MAY_CHU=16080
KHOA_MAY=/etc/ssh/ssh_host_ed25519_key
BIN="$NHA/.local/bin/lockr-vnc-chi-xem"
BIN_WEB="$NHA/.local/bin/lockr-novnc-chi-xem"
WEB="$NHA/.local/share/lockr-novnc"
KHONG_PHAT="$NHA/.config/lockr/khong-phat-man-hinh"
NOVNC=/usr/share/novnc
DV=(lockr-man-hinh-vnc lockr-man-hinh-web lockr-man-hinh-relay)

dang_nghe() { ss -ltn 2>/dev/null | awk -v p="127.0.0.1:$1" '$4 == p' | grep -q .; }
ma_link() { curl -s -o /dev/null -m 10 -w '%{http_code}' "${LINK}vnc.html" 2>/dev/null || echo 000; }

trang_thai() {
  echo "== Màn hình chỉ xem trên $(hostname)"
  echo "-- wayvnc: $(command -v wayvnc >/dev/null && wayvnc --version 2>&1 | head -1 || echo 'CHƯA CÀI')"
  echo "-- Desktop (labwc): $(pgrep -u "$UID_SO" -x labwc >/dev/null && echo 'đang chạy' || echo 'KHÔNG chạy — Pi chưa vào desktop?')"
  for d in "${DV[@]}"; do echo "-- $d: $(systemctl is-active "$d" 2>/dev/null)"; done
  echo "-- Cổng: VNC $CONG_VNC $(dang_nghe $CONG_VNC && echo 'có' || echo 'KHÔNG') · noVNC $CONG_WEB $(dang_nghe $CONG_WEB && echo 'có' || echo 'KHÔNG')"
  echo "-- Chuột người xem luôn hiện: $(grep -qs lockr-con-tro "$WEB/vnc.html" && echo 'có' || echo 'KHÔNG (đang phát noVNC gốc)')"
  echo "-- Log đường ra máy chủ:"
  journalctl -u lockr-man-hinh-relay -n 3 --no-pager -o cat 2>/dev/null | sed 's/^/     /'
  echo "-- Log VNC:"
  journalctl -u lockr-man-hinh-vnc -n 3 --no-pager -o cat 2>/dev/null | sed 's/^/     /'
  echo "-- Link $LINK: HTTP $(ma_link) (200 = xem được)"
  [ -f "$KHOA_MAY.pub" ] && echo "KHOA_PI=$(cut -d' ' -f1,2 "$KHOA_MAY.pub")"
}

case "$MODE" in
  --kiem-tra)
    trang_thai
    ;;
  --tat)
    echo "== Tắt màn hình chỉ xem"
    $SUDO systemctl disable --now "${DV[@]}" 2>/dev/null
    for d in "${DV[@]}"; do $SUDO rm -f "/etc/systemd/system/$d.service"; done
    $SUDO systemctl daemon-reload
    la_user rm -f "$BIN" "$BIN_WEB"
    la_user rm -rf "$WEB"
    la_user mkdir -p "${KHONG_PHAT%/*}" && la_user touch "$KHONG_PHAT"
    echo "-- Tự cập nhật sẽ không bật lại (xoá $KHONG_PHAT hoặc chạy script không tham số để bật lại)"
    trang_thai
    ;;
  bat|--bat)
    la_user rm -f "$KHONG_PHAT"
    echo "== Bật màn hình chỉ xem trên $(hostname) ($(. /etc/os-release; echo "$PRETTY_NAME"))"
    can=()
    command -v wayvnc >/dev/null || can+=(wayvnc)
    command -v websockify >/dev/null || can+=(websockify)
    [ -f "$NOVNC/vnc.html" ] || can+=(novnc)
    if [ "${#can[@]}" -gt 0 ]; then
      echo "-- Cài ${can[*]}"
      cai() { $SUDO env DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 install -y --no-install-recommends "${can[@]}"; }
      # Pi tắt lâu ⇒ danh sách gói cũ, tải 404 ⇒ cập nhật danh sách rồi cài lại
      cai || { $SUDO apt-get -o DPkg::Lock::Timeout=300 update -q && cai; } \
        || { echo "Không cài được ${can[*]}"; exit 1; }
    fi
    [ -f "$NOVNC/vnc.html" ] || { echo "== DỪNG: không thấy $NOVNC/vnc.html sau khi cài novnc"; exit 1; }
    if ! wayvnc --help 2>&1 | grep -q -- '--disable-input'; then
      echo "== DỪNG: wayvnc bản này không có --disable-input — không phát màn hình không mật khẩu khi người xem bấm được"
      exit 1
    fi
    $SUDO test -f "$KHOA_MAY" || { echo "== DỪNG: không thấy khoá máy $KHOA_MAY"; exit 1; }

    # wayvnc chỉ xem — chạy bằng dịch vụ hệ thống (user kiosk), gắn vào desktop đang chạy
    la_user mkdir -p "${BIN%/*}"
    la_user tee "$BIN" >/dev/null <<'EOF'
#!/bin/bash
# Lock.R: VNC CHỈ XEM màn hình kiosk, 127.0.0.1:5901, không mật khẩu, không nhận chuột / phím (-d = --disable-input).
# Chạy bởi lockr-man-hinh-vnc.service (cài bởi iot/scripts/pi-vnc-chi-xem.sh). Desktop chưa lên ⇒ thoát, systemd
# chạy lại sau 5 giây; desktop khởi động lại ⇒ wayvnc mất kết nối, thoát, systemd chạy lại.
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
pgrep -u "$(id -u)" -x labwc >/dev/null || { echo "đợi desktop (labwc)"; exit 1; }
WAYLAND_DISPLAY=""
for s in "$XDG_RUNTIME_DIR"/wayland-[0-9]; do
  if [ -S "$s" ]; then WAYLAND_DISPLAY="${s##*/}"; break; fi
done
[ -n "$WAYLAND_DISPLAY" ] || { echo "chưa thấy socket Wayland trong $XDG_RUNTIME_DIR"; exit 1; }
export WAYLAND_DISPLAY
HELP=$(wayvnc --help 2>&1)
case "$HELP" in
  *--disable-input*) ;;
  *) echo "wayvnc không có --disable-input — không chạy"; exit 1 ;;
esac
CONF="$HOME/.config/lockr/wayvnc-chi-xem.conf"
mkdir -p "${CONF%/*}"
printf 'enable_auth=false\n' >"$CONF"
EXTRA=()
case "$HELP" in *--socket*) EXTRA=(-S "$XDG_RUNTIME_DIR/wayvncctl-lockr-chi-xem") ;; esac
exec wayvnc -C "$CONF" -d "${EXTRA[@]}" 127.0.0.1 5901
EOF
    la_user chmod 755 "$BIN"

    # noVNC chỉ xem — mỗi lần chạy chép lại trang từ gói novnc (gói lên bản mới vẫn khớp) rồi chèn CSS con trỏ
    la_user tee "$BIN_WEB" >/dev/null <<'EOF'
#!/bin/bash
# Lock.R: noVNC chỉ xem cho link màn hình tủ, 127.0.0.1:6080 → VNC 127.0.0.1:5901.
# Chạy bởi lockr-man-hinh-web.service (cài bởi iot/scripts/pi-vnc-chi-xem.sh). wayvnc không gửi hình con trỏ nên
# noVNC gốc đặt cursor: none trên màn tủ — chuột của người xem biến mất khi rê lên. Chép /usr/share/novnc sang
# ~/.local/share/lockr-novnc và chèn CSS giữ con trỏ thường. Chèn không được ⇒ phát bản gốc, vẫn xem được.
NOVNC=/usr/share/novnc
WEB="$HOME/.local/share/lockr-novnc"
CSS='<style id="lockr-con-tro">#noVNC_container canvas{cursor:default!important}</style>'
PHAT="$NOVNC"
rm -rf "$WEB.moi"
if mkdir -p "${WEB%/*}" && cp -rL "$NOVNC" "$WEB.moi" \
   && sed -i "s|</head>|$CSS</head>|" "$WEB.moi/vnc.html" && grep -q lockr-con-tro "$WEB.moi/vnc.html"; then
  rm -rf "$WEB" && mv "$WEB.moi" "$WEB" && PHAT="$WEB"
else
  echo "không chèn được CSS con trỏ — phát noVNC gốc"
  rm -rf "$WEB.moi"
fi
exec websockify --web "$PHAT" 127.0.0.1:6080 127.0.0.1:5901
EOF
    la_user chmod 755 "$BIN_WEB"

    $SUDO tee /etc/systemd/system/lockr-man-hinh-vnc.service >/dev/null <<EOF
[Unit]
Description=Lock.R: VNC chỉ xem màn hình kiosk (127.0.0.1:$CONG_VNC, --disable-input)
After=graphical.target
StartLimitIntervalSec=0

[Service]
User=$U
Environment=XDG_RUNTIME_DIR=/run/user/$UID_SO
Environment=HOME=$NHA
ExecStart=$BIN
Restart=always
RestartSec=5

[Install]
WantedBy=graphical.target
EOF
    $SUDO tee /etc/systemd/system/lockr-man-hinh-web.service >/dev/null <<EOF
[Unit]
Description=Lock.R: noVNC chỉ xem màn hình kiosk (127.0.0.1:$CONG_WEB -> VNC 127.0.0.1:$CONG_VNC)
After=network.target
StartLimitIntervalSec=0

[Service]
User=$U
Environment=HOME=$NHA
ExecStart=$BIN_WEB
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
    # Chạy bằng root để dùng khoá máy của Pi — khoá này đã được đăng ký sẵn trên máy chủ, không phải trao khoá mới.
    $SUDO tee /etc/systemd/system/lockr-man-hinh-relay.service >/dev/null <<EOF
[Unit]
Description=Lock.R: đưa màn hình chỉ xem ra $LINK (SSH ngược, chỉ mở 127.0.0.1:$CONG_MAY_CHU trên máy chủ)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
ExecStart=/usr/bin/ssh -N -T -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 -o ServerAliveCountMax=3 -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new -o IdentitiesOnly=yes -i $KHOA_MAY -R 127.0.0.1:$CONG_MAY_CHU:127.0.0.1:$CONG_WEB $USER_MAY_CHU@$MAY_CHU
Restart=always
RestartSec=15

[Install]
WantedBy=multi-user.target
EOF
    $SUDO systemctl daemon-reload
    $SUDO systemctl enable "${DV[@]}" >/dev/null 2>&1
    $SUDO systemctl restart "${DV[@]}"
    for _ in $(seq 1 15); do dang_nghe $CONG_VNC && dang_nghe $CONG_WEB && break; sleep 1; done
    sleep 3
    trang_thai
    if ! dang_nghe $CONG_WEB; then echo "== CHƯA XONG trên Pi — xem trạng thái ở trên"; exit 2; fi
    if ! dang_nghe $CONG_VNC; then echo "== noVNC đã chạy; VNC đợi desktop lên (tự nối, không cần làm gì)"; fi
    if [ "$(ma_link)" = 200 ]; then
      echo "== XONG: xem ở $LINK"
    else
      echo "== Pi đã sẵn sàng. Link chưa lên: máy chủ chưa nhận khoá của Pi (scripts/may-chu-man-hinh-tu.sh với dòng KHOA_PI) hoặc mạng chặn SSH ra ngoài."
    fi
    ;;
  *)
    echo "Dùng: pi-vnc-chi-xem.sh [--kiem-tra | --tat]"; exit 1 ;;
esac
