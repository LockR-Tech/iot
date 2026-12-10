#!/usr/bin/env bash
# Tự cập nhật code trên Pi (lockr-tu01) theo nhánh main của repo iot — chạy mỗi 5 phút bởi lockr-auto-update.timer
# (cài bằng scripts/install-pi-auto-update.sh). Log: journalctl -u lockr-auto-update
#
#  - Chỉ kéo fast-forward. Có thay đổi chưa commit, hoặc đang ở nhánh khác main ⇒ bỏ qua (không làm mất code sửa tay).
#  - ui/ đổi ⇒ build kiosk sang ui/dist.new; build lỗi thì giữ nguyên bản đang chạy. Build xong mới đổi thư mục,
#    khởi động lại lockr-kiosk và đóng Chromium để ~/kiosk.sh tự mở lại trang mới.
#  - Code Python / pyproject / uv.lock đổi ⇒ uv sync (nếu cần) và khởi động lại lockr-controller.
#    Thay đổi chỉ ở ui/ hay docs thì KHÔNG khởi động lại bộ điều khiển tủ.
#  - Cấu hình riêng của máy (ui/.env.local, .env) nằm ngoài git nên không bị ghi đè.
#  - Mọi lần chạy (kể cả khi không có code mới): scripts/pi-vnc-chi-xem.sh mới hoặc đổi ⇒ cài màn hình chỉ xem
#    từ xa (F3-G28). Lỗi ở bước này không chặn phần cập nhật code.
set -euo pipefail

USER_NAME="${LOCKR_USER:-lockr}"
REPO="${LOCKR_REPO:-/home/$USER_NAME/iot}"
BRANCH=main
LOCK=/run/lockr-auto-update.lock

as_user() { runuser -u "$USER_NAME" -- env HOME="/home/$USER_NAME" PATH="/home/$USER_NAME/.local/bin:/usr/local/bin:/usr/bin:/bin" "$@"; }
log() { echo "[auto-update] $*"; }

exec 9>"$LOCK"
flock -n 9 || { log "lần chạy trước chưa xong — bỏ qua"; exit 0; }

# ── Màn hình chỉ xem từ xa (F3-G28) ──────────────────────────────────────────────────────────────
# Cài theo scripts/pi-vnc-chi-xem.sh của bản code đang có; đã cài đúng bản này thì bỏ qua. Không có code mới vẫn
# chạy, nên Pi ở xa tự cài sau khi merge. Tắt hẳn: bash ~/iot/scripts/pi-vnc-chi-xem.sh --tat
man_hinh_chi_xem() {
  local s="$REPO/scripts/pi-vnc-chi-xem.sh" cfg="/home/$USER_NAME/.config/lockr"
  local mark="$cfg/pi-vnc-chi-xem.da-cai" h
  [ -f "$s" ] || return 0
  [ -f "$cfg/khong-phat-man-hinh" ] && return 0
  h="$(sha256sum "$s" | cut -d' ' -f1)"
  [ "$(cat "$mark" 2>/dev/null)" = "$h" ] && return 0
  log "màn hình chỉ xem: cài / cập nhật theo scripts/pi-vnc-chi-xem.sh"
  # chạy bằng root (không cần sudo của lockr); script tự tạo file trong nhà của $USER_NAME bằng đúng user đó
  if LOCKR_USER="$USER_NAME" bash "$s" 2>&1 | sed 's/^/[man-hinh] /'; then
    as_user mkdir -p "$cfg"
    echo "$h" | as_user tee "$mark" >/dev/null
    log "màn hình chỉ xem: xong"
  else
    log "màn hình chỉ xem: LỖI (xem các dòng [man-hinh]) — thử lại ở lần chạy sau"
  fi
}
man_hinh_chi_xem || true

cd "$REPO"
cur_branch="$(as_user git rev-parse --abbrev-ref HEAD)"
if [ "$cur_branch" != "$BRANCH" ]; then log "đang ở nhánh $cur_branch, không phải $BRANCH — bỏ qua"; exit 0; fi
if [ -n "$(as_user git status --porcelain --untracked-files=no)" ]; then
  log "~/iot có thay đổi chưa commit — bỏ qua để không mất code (xem: git status)"; exit 0
fi

as_user git fetch -q origin "$BRANCH"
old="$(as_user git rev-parse HEAD)"
new="$(as_user git rev-parse "origin/$BRANCH")"
[ "$old" = "$new" ] && exit 0
if ! as_user git merge-base --is-ancestor "$old" "$new"; then
  log "HEAD $old không nằm trên origin/$BRANCH (lịch sử bị viết lại?) — bỏ qua, cần xử lý tay"; exit 0
fi

changed="$(as_user git diff --name-only "$old" "$new")"
log "cập nhật ${old:0:7} → ${new:0:7} ($(echo "$changed" | wc -l) file)"
as_user git merge -q --ff-only "$new"

# ── Kiosk ────────────────────────────────────────────────────────────────────────────────────────
if echo "$changed" | grep -q '^ui/'; then
  cd "$REPO/ui"
  if echo "$changed" | grep -qE '^ui/(package\.json|package-lock\.json)$'; then
    log "package-lock đổi — npm ci"
    as_user npm ci --no-audit --no-fund --silent
  fi
  rm -rf dist.new
  if as_user npx vite build --outDir dist.new --emptyOutDir --logLevel error; then
    rm -rf dist.old
    [ -d dist ] && mv dist dist.old
    mv dist.new dist
    sync
    systemctl restart lockr-kiosk
    # ~/kiosk.sh mở lại Chromium khi nó thoát ⇒ màn hình tải trang mới mà không phải khởi động lại phiên desktop
    sleep 3
    pkill -u "$USER_NAME" -f 'chromium.*--kiosk' || true
    rm -rf dist.old
    log "kiosk đã build và tải lại"
  else
    rm -rf dist.new
    log "LỖI build kiosk — giữ bản đang chạy"
  fi
  cd "$REPO"
fi

# ── Bộ điều khiển tủ (Python) ────────────────────────────────────────────────────────────────────
if echo "$changed" | grep -qvE '^(ui/|docs?/|.*\.md$|tests/|arduino/|drone-iot/|\.github/|scripts/[^/]*\.sh$|tools/|\.gitattributes$|(debug|simulate|test)_[^/]*\.py$)'; then
  if echo "$changed" | grep -qE '^(pyproject\.toml|uv\.lock)$'; then
    log "phụ thuộc Python đổi — uv sync"
    as_user uv sync -q
  fi
  systemctl restart lockr-controller
  log "đã khởi động lại lockr-controller"
fi

sync
log "xong: $(as_user git log --oneline -1)"
