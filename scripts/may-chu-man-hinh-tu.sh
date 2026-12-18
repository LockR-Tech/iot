#!/usr/bin/env bash
# Máy chủ Lock.R (VM production): mở link công khai https://$API_DOMAIN/man-hinh-tu01/ cho màn hình CHỈ XEM của tủ
# CAB-TU01 (F3-G28). Chạy một lần bằng sudo với khoá máy (host key ed25519) của Pi — có trong known_hosts của máy đã
# từng SSH vào Pi, hoặc dòng KHOA_PI=... mà scripts/pi-vnc-chi-xem.sh in ra. Không cần Pi đang bật:
#   ssh <admin>@<VM> 'sudo bash -s -- "ssh-ed25519 AAAA..."' < scripts/may-chu-man-hinh-tu.sh
#   ssh <admin>@<VM> 'sudo bash -s -- --tat' < scripts/may-chu-man-hinh-tu.sh          # gỡ hết
# Chạy lại nhiều lần không sao (Pi cài lại ⇒ chạy lại với khoá mới).
#
# Làm gì:
#   - user tu-man-hinh không shell; khoá của Pi chỉ được mở cổng 127.0.0.1:16080 trên máy chủ (SSH ngược), không gì khác
#     (authorized_keys restrict + permitlisten, thêm khối Match trong sshd_config; phiên chết bị cắt sau ~45 s);
#   - Nginx (vhost HTTPS certbot): /man-hinh-tu01/ → 127.0.0.1:16080 (noVNC trên Pi). Pi tắt ⇒ trang "Tủ đang tắt",
#     tự tải lại mỗi 10 giây. Công khai, không đăng nhập; màn hình chỉ xem, không ai bấm được vào tủ.
# Mọi file sửa đều được kiểm (sshd -t, nginx -t) — lỗi thì trả lại bản cũ.
set -euo pipefail

API_DOMAIN="${API_DOMAIN:-api.locker-drone.tech}"
SITE="/etc/nginx/sites-available/${API_DOMAIN}"
SNIPPET="/etc/nginx/snippets/lockr-man-hinh-tu.conf"
INCLUDE="include ${SNIPPET};"
U=tu-man-hinh
CONG=16080
SSHD=/etc/ssh/sshd_config
BAT_DAU='# >>> Lock.R F3-G28 man-hinh-tu (scripts/may-chu-man-hinh-tu.sh)'
KET_THUC='# <<< Lock.R F3-G28 man-hinh-tu'

[ "$(id -u)" -eq 0 ] || { echo "Chạy bằng sudo." >&2; exit 1; }
[ -f "$SITE" ] || { echo "Không thấy $SITE." >&2; exit 1; }

nap_lai_ssh() { systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || true; }

go_khoi_sshd() {
  if grep -qF "$BAT_DAU" "$SSHD"; then
    local bak="${SSHD}.bak-$(date +%Y%m%d%H%M%S)"
    cp "$SSHD" "$bak"
    awk -v a="$BAT_DAU" -v b="$KET_THUC" '$0 == a {skip = 1} !skip {print} $0 == b {skip = 0}' "$bak" > "$SSHD"
    if ! sshd -t; then cp "$bak" "$SSHD"; echo "sshd -t lỗi — đã trả lại $SSHD" >&2; exit 1; fi
  fi
}

if [ "${1:-}" = "--tat" ]; then
  if grep -qF "$INCLUDE" "$SITE"; then
    bak="${SITE}.bak-$(date +%Y%m%d%H%M%S)"; cp "$SITE" "$bak"
    grep -vF "$INCLUDE" "$bak" > "$SITE"
    if ! nginx -t; then cp "$bak" "$SITE"; echo "nginx -t lỗi — đã trả lại $SITE" >&2; exit 1; fi
  fi
  rm -f "$SNIPPET"
  systemctl reload nginx
  go_khoi_sshd
  nap_lai_ssh
  pkill -KILL -u "$U" 2>/dev/null || true
  id -u "$U" >/dev/null 2>&1 && userdel -r "$U" 2>/dev/null || true
  echo "Đã gỡ /man-hinh-tu01/, user $U và khối sshd."
  exit 0
fi

KHOA_PI="${1:-}"
[[ "$KHOA_PI" =~ ^ssh-ed25519\ [A-Za-z0-9+/]+=*(\ [A-Za-z0-9._@-]+)?$ ]] \
  || { echo "Cần khoá công khai ed25519 của Pi làm tham số (dòng KHOA_PI=... mà pi-vnc-chi-xem.sh in ra)." >&2; exit 1; }
grep -Eq 'listen[[:space:]]+443[[:space:]]+ssl' "$SITE" \
  || { echo "Vhost chưa có TLS — chạy: sudo certbot --nginx -d ${API_DOMAIN}" >&2; exit 1; }
if sshd -T 2>/dev/null | grep -Eqi '^(allowusers|allowgroups) '; then
  echo "sshd đang giới hạn AllowUsers/AllowGroups — thêm $U vào đó trước rồi chạy lại." >&2; exit 1
fi

# 1. user chỉ để mở đường SSH ngược
if ! id -u "$U" >/dev/null 2>&1; then
  useradd --system --create-home --home-dir "/home/$U" --shell /usr/sbin/nologin "$U"
fi
usermod -p '*' "$U"   # không mật khẩu, không bị coi là khoá tài khoản (vẫn vào được bằng khoá SSH)
install -d -m 700 -o "$U" -g "$U" "/home/$U/.ssh"
printf 'restrict,port-forwarding,permitlisten="127.0.0.1:%s",command="/bin/false" %s\n' "$CONG" "$KHOA_PI" \
  > "/home/$U/.ssh/authorized_keys"
chown "$U:$U" "/home/$U/.ssh/authorized_keys"; chmod 600 "/home/$U/.ssh/authorized_keys"
echo "-- user $U: chỉ được mở 127.0.0.1:$CONG"

# 2. sshd: chỉ SSH ngược, đúng cổng; phiên chết bị cắt nhanh để Pi nối lại được ngay
go_khoi_sshd
bak="${SSHD}.bak-$(date +%Y%m%d%H%M%S)"; cp "$SSHD" "$bak"
# Khối Match để CUỐI file chính (không để trong sshd_config.d: Match trong file Include có thể kéo theo phần còn lại).
[ -z "$(tail -c1 "$SSHD")" ] || echo >> "$SSHD"
cat >> "$SSHD" <<EOF
$BAT_DAU
Match User $U
    AllowTcpForwarding remote
    PermitListen 127.0.0.1:$CONG
    PermitTTY no
    X11Forwarding no
    AllowAgentForwarding no
    ForceCommand /bin/false
    ClientAliveInterval 15
    ClientAliveCountMax 3
$KET_THUC
EOF
if ! sshd -t; then cp "$bak" "$SSHD"; echo "sshd -t lỗi — đã trả lại $SSHD" >&2; exit 1; fi
nap_lai_ssh
echo "-- sshd: khối Match User $U"

# 3. Nginx
install -d /etc/nginx/snippets
cat > "$SNIPPET" <<'EOF'
# Lock.R F3-G28: màn hình CHỈ XEM của tủ CAB-TU01 — noVNC trên Pi qua SSH ngược 127.0.0.1:16080.
# Công khai, không đăng nhập; Pi chặn mọi thao tác từ xa. Gỡ: iot/scripts/may-chu-man-hinh-tu.sh --tat
location = /man-hinh-tu01 { return 301 /man-hinh-tu01/; }
location = /man-hinh-tu01/ {
    return 302 /man-hinh-tu01/vnc.html?autoconnect=1&view_only=1&resize=scale&reconnect=1&reconnect_delay=3000&path=man-hinh-tu01/websockify;
}
location ^~ /man-hinh-tu01/ {
    proxy_pass http://127.0.0.1:16080/;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_connect_timeout 3s;
    proxy_read_timeout 1h;
    proxy_send_timeout 1h;
    proxy_buffering off;
    add_header X-Robots-Tag "noindex, nofollow" always;
    proxy_intercept_errors on;
    error_page 502 503 504 = @lockr_tu_tat;
}
location @lockr_tu_tat {
    default_type "text/html; charset=utf-8";
    add_header Cache-Control "no-store" always;
    add_header X-Robots-Tag "noindex, nofollow" always;
    return 503 '<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta http-equiv="refresh" content="10"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Màn hình tủ CAB-TU01</title></head><body style="font-family:system-ui,sans-serif;background:#111;color:#eee;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center"><div><h2>Tủ CAB-TU01 đang tắt hoặc mất mạng</h2><p>Trang tự tải lại mỗi 10 giây — tủ bật xong (khoảng 3 phút) là màn hình hiện ra.</p></div></body></html>';
}
EOF
if ! grep -qF "$INCLUDE" "$SITE"; then
  bak="${SITE}.bak-$(date +%Y%m%d%H%M%S)"; cp "$SITE" "$bak"
  # Chèn ngay sau dòng `listen 443 ssl` đầu tiên — nằm trong server block HTTPS của certbot.
  awk -v inc="    ${INCLUDE}" '
    !done && $0 ~ /listen[[:space:]]+443[[:space:]]+ssl/ { print; print inc; done = 1; next }
    { print }' "$bak" > "$SITE"
  if ! grep -qF "$INCLUDE" "$SITE" || ! nginx -t; then
    cp "$bak" "$SITE"; echo "Không chèn được cấu hình Nginx — đã trả lại $SITE." >&2; exit 1
  fi
fi
nginx -t
systemctl reload nginx
echo "-- Nginx: /man-hinh-tu01/ → 127.0.0.1:$CONG"

sleep 2
ma=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "https://${API_DOMAIN}/man-hinh-tu01/vnc.html" || echo 000)
if [ "$ma" = 200 ]; then echo "== XONG: https://${API_DOMAIN}/man-hinh-tu01/ đang phát màn hình tủ"
else echo "== Máy chủ đã sẵn sàng (HTTP $ma). Pi nối lại trong ≤ 15 giây (dịch vụ lockr-man-hinh-relay) là link lên."; fi
