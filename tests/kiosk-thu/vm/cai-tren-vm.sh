#!/usr/bin/env bash
# Máy chủ Lock.R (VM production): cài / cập nhật TRẠM THỬ KIOSK ẢO — link công khai https://$API_DOMAIN/thu-kiosk/
# (bảng thử + kiosk ảo trên cùng một trang; mọi tủ ảo trừ tủ thật chạy thường trực trong container lockr-thu-kiosk).
# Chạy bằng sudo; gói cài do script trên máy dev tạo (git archive của iot + .kiosk-dist/ — xem README § Trạm thử):
#   ssh <admin>@<VM> 'sudo bash -s -- /tmp/lockr-thu-kiosk.tar.gz' < tests/kiosk-thu/vm/cai-tren-vm.sh
#   ssh <admin>@<VM> 'sudo bash -s -- --trang-thai' < tests/kiosk-thu/vm/cai-tren-vm.sh
#   ssh <admin>@<VM> 'sudo bash -s -- --tat' < tests/kiosk-thu/vm/cai-tren-vm.sh      # gỡ, trả lại máy giả lập cũ
# Chạy lại nhiều lần không sao (= cập nhật).
#
# Làm gì:
#   - kiểm RAM còn trống (mỗi tủ ảo là một tiến trình main.py, khoảng 50–60 MB);
#   - build image lockr-thu-kiosk từ gói; DỪNG container máy giả lập demo cũ (lockr-demo-sim, --restart no) vì trạm thử
#     chạy luôn các tủ demo bằng đúng MAC đã gán; chạy container mới --restart unless-stopped, chỉ nghe 127.0.0.1:3011;
#   - Nginx (vhost HTTPS certbot): /thu-kiosk/ → 127.0.0.1:3011/ (kiosk gọi /api/... cùng tên miền như web admin);
#   - trạm thử không lên ⇒ tự gỡ và bật lại máy giả lập cũ.
# Biến: BO_NHO (giới hạn RAM container, mặc định 1600m) · CPU (mặc định 1) · KIOSK_THU_CHI_TU=3,4,800011 (chỉ chạy các
# tủ này — VM ít RAM) · API_DOMAIN.
set -euo pipefail

API_DOMAIN="${API_DOMAIN:-api.locker-drone.tech}"
SITE="/etc/nginx/sites-available/${API_DOMAIN}"
SNIPPET="/etc/nginx/snippets/lockr-thu-kiosk.conf"
INCLUDE="include ${SNIPPET};"
TEN=lockr-thu-kiosk
ANH=lockr-thu-kiosk:latest
GOC=/opt/lockr-thu-kiosk
DU_LIEU=/var/lib/lockr-thu-kiosk
CONG=3011
SIM_CU=lockr-demo-sim
BO_NHO="${BO_NHO:-1600m}"
CPU="${CPU:-1}"
CHI_TU="${KIOSK_THU_CHI_TU:-}"

[ "$(id -u)" -eq 0 ] || { echo "Chạy bằng sudo." >&2; exit 1; }
command -v docker >/dev/null || { echo "Không thấy docker." >&2; exit 1; }
[ -f "$SITE" ] || { echo "Không thấy $SITE." >&2; exit 1; }

co_container() { docker inspect "$1" >/dev/null 2>&1; }
dang_chay() { [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null || echo false)" = true ]; }

bat_lai_sim_cu() {
  if co_container "$SIM_CU"; then
    docker update --restart unless-stopped "$SIM_CU" >/dev/null
    docker start "$SIM_CU" >/dev/null && echo "-- Đã bật lại máy giả lập demo cũ ($SIM_CU)."
  fi
}

go_nginx() {
  if grep -qF "$INCLUDE" "$SITE"; then
    local bak="${SITE}.bak-$(date +%Y%m%d%H%M%S)"; cp "$SITE" "$bak"
    grep -vF "$INCLUDE" "$bak" > "$SITE"
    if ! nginx -t; then cp "$bak" "$SITE"; echo "nginx -t lỗi — đã trả lại $SITE" >&2; exit 1; fi
  fi
  rm -f "$SNIPPET"
  systemctl reload nginx
}

trang_thai() {
  docker ps -a --filter "name=^/${TEN}$" --filter "name=^/${SIM_CU}$" --format '{{.Names}}\t{{.Status}}'
  if dang_chay "$TEN"; then
    docker stats --no-stream --format '{{.Name}}: RAM {{.MemUsage}} · CPU {{.CPUPerc}}' "$TEN"
    curl -s -m 5 "http://127.0.0.1:${CONG}/api/trang-thai" | grep -o '"tram": {[^}]*}' || echo "(chưa trả lời)"
  fi
  grep -qF "$INCLUDE" "$SITE" && echo "Nginx: /thu-kiosk/ đang bật" || echo "Nginx: /thu-kiosk/ chưa bật"
  awk '/MemAvailable/ {printf "RAM còn trống trên VM: %d MB\n", $2/1024}' /proc/meminfo
}

case "${1:-}" in
  --trang-thai) trang_thai; exit 0 ;;
  --tat)
    docker rm -f "$TEN" >/dev/null 2>&1 && echo "-- Đã gỡ container $TEN." || true
    go_nginx
    bat_lai_sim_cu
    echo "Đã gỡ /thu-kiosk/ (image $ANH và $GOC vẫn giữ — xoá tay nếu muốn: docker rmi $ANH; rm -rf $GOC)."
    exit 0 ;;
esac

GOI="${1:-}"
[ -f "$GOI" ] || { echo "Cần đường dẫn gói cài (.tar.gz) làm tham số." >&2; exit 1; }
[[ "$BO_NHO" =~ ^[0-9]+m$ ]] || { echo "BO_NHO phải dạng 1600m." >&2; exit 1; }
[[ -z "$CHI_TU" || "$CHI_TU" =~ ^[0-9]+(,[0-9]+)*$ ]] || { echo "KIOSK_THU_CHI_TU phải dạng 3,4,800011." >&2; exit 1; }
grep -Eq 'listen[[:space:]]+443[[:space:]]+ssl' "$SITE" \
  || { echo "Vhost chưa có TLS — chạy: sudo certbot --nginx -d ${API_DOMAIN}" >&2; exit 1; }

# 1. RAM: cài mới thì cần còn trống ít nhất giới hạn container + 512 MB cho backend (cập nhật thì container cũ đang
#    giữ phần RAM đó rồi).
co_mb=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
can_mb=$(( ${BO_NHO%m} + 512 ))
if ! dang_chay "$TEN" && [ "$co_mb" -lt "$can_mb" ]; then
  echo "RAM còn trống ${co_mb} MB < ${can_mb} MB cần. Chạy ít tủ hơn: KIOSK_THU_CHI_TU=3,4,800011 BO_NHO=600m." >&2
  exit 1
fi
echo "-- RAM còn trống ${co_mb} MB, giới hạn container ${BO_NHO}."

# 2. Giải nén + build image (lỗi ở đây thì chưa đụng gì đang chạy)
rm -rf "${GOC}.moi"; install -d "${GOC}.moi"
tar -xzf "$GOI" -C "${GOC}.moi"
[ -f "${GOC}.moi/iot/main.py" ] && [ -f "${GOC}.moi/iot/.kiosk-dist/index.html" ] \
  || { echo "Gói cài thiếu iot/main.py hoặc iot/.kiosk-dist/ — tạo lại gói." >&2; exit 1; }
docker build -q -t "$ANH" -f "${GOC}.moi/iot/tests/kiosk-thu/vm/Dockerfile" "${GOC}.moi/iot" >/dev/null
rm -rf "${GOC}.cu"; [ -d "$GOC" ] && mv "$GOC" "${GOC}.cu"; mv "${GOC}.moi" "$GOC"
rm -f "$GOI"
echo "-- Image $ANH đã build."

# 3. Dừng máy giả lập demo cũ, chạy trạm thử
if co_container "$SIM_CU"; then
  docker update --restart no "$SIM_CU" >/dev/null
  dang_chay "$SIM_CU" && docker stop "$SIM_CU" >/dev/null
  echo "-- Đã dừng máy giả lập demo cũ ($SIM_CU, không tự bật lại). Các tủ demo do trạm thử chạy từ giờ."
fi
install -d -m 750 -o 10001 -g 10001 "$DU_LIEU"
docker rm -f "$TEN" >/dev/null 2>&1 || true
chay=(docker run -d --name "$TEN" --init --restart unless-stopped --memory "$BO_NHO" --cpus "$CPU"
      --pids-limit 2048 --stop-timeout 30 --log-opt max-size=10m --log-opt max-file=3
      -p "127.0.0.1:${CONG}:3011" -v "${DU_LIEU}:/data" -e "LOCKR_API=https://${API_DOMAIN}")
[ -n "$CHI_TU" ] && chay+=(-e "KIOSK_THU_CHI_TU=${CHI_TU}")
chay+=("$ANH" python tests/kiosk-thu/bang_dieu_khien.py --tram --nghe 0.0.0.0 --cong 3011
       --ten-mien "$API_DOMAIN" --kiosk-dist /app/.kiosk-dist)
"${chay[@]}" >/dev/null

len=0
for _ in $(seq 1 45); do
  if curl -fs -m 3 -o /dev/null "http://127.0.0.1:${CONG}/api/trang-thai"; then len=1; break; fi
  sleep 2
done
if [ "$len" != 1 ]; then
  echo "Trạm thử không trả lời sau 90 giây — nhật ký:" >&2
  docker logs --tail 40 "$TEN" >&2 || true
  docker rm -f "$TEN" >/dev/null 2>&1 || true
  bat_lai_sim_cu
  exit 1
fi
echo "-- Container $TEN đang chạy (127.0.0.1:${CONG})."

# 4. Nginx
install -d /etc/nginx/snippets
cat > "$SNIPPET" <<EOF
# Lock.R F3-G27: trạm thử kiosk ảo (iot/tests/kiosk-thu) — công khai, không đăng nhập; chỉ tủ ảo, không đụng tủ thật.
# Gỡ: iot/tests/kiosk-thu/vm/cai-tren-vm.sh --tat
location = /thu-kiosk { return 301 /thu-kiosk/; }
location ^~ /thu-kiosk/ {
    proxy_pass http://127.0.0.1:${CONG}/;
    proxy_http_version 1.1;
    proxy_set_header Host \$host;
    proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto \$scheme;
    proxy_connect_timeout 3s;
    proxy_read_timeout 60s;
    client_max_body_size 100k;
    add_header X-Robots-Tag "noindex, nofollow" always;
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
echo "-- Nginx: /thu-kiosk/ → 127.0.0.1:${CONG}"

sleep 2
trang=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "https://${API_DOMAIN}/thu-kiosk/" || echo 000)
kiosk=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "https://${API_DOMAIN}/thu-kiosk/kiosk/" || echo 000)
echo "-- Kiểm qua tên miền: trang HTTP ${trang}, kiosk HTTP ${kiosk}"
# Kiosk gọi /api cùng tên miền ⇒ trình duyệt gửi Origin https://$API_DOMAIN với mọi POST (nhập mã, gửi OTP…):
# gateway chỉ nhận khi origin này có trong APP_CORS_ALLOWED_ORIGINS (.env backend), thiếu thì trả 403.
if ! curl -s -m 10 -D - -o /dev/null -X OPTIONS -H "Origin: https://${API_DOMAIN}" \
     -H 'Access-Control-Request-Method: POST' "https://${API_DOMAIN}/api/iot/unlock-with-code" \
     | grep -qi "^access-control-allow-origin: https://${API_DOMAIN}"; then
  echo "⚠ Backend CHƯA nhận origin https://${API_DOMAIN}: kiosk của trạm thử không nhập mã / gửi OTP được (403)." >&2
  echo "  Thêm nó vào APP_CORS_ALLOWED_ORIGINS trong .env backend rồi tạo lại container api-gateway." >&2
fi
echo "-- Chờ 60 giây cho các tủ ảo khởi động…"
sleep 60
trang_thai
echo "== XONG: https://${API_DOMAIN}/thu-kiosk/  (tủ demo vừa thôi chạy bằng máy giả lập cũ có thể \"đang bận\""
echo "   thêm ≤ 3 phút — trạm thử tự nhận lại mỗi phút)"
