#!/usr/bin/env bash
# Lock.R — Bảng thử kiosk ảo (macOS / Linux). Chạy: ./tests/kiosk-thu/chay-thu-kiosk.sh  — hướng dẫn: README.md cùng thư mục.
set -euo pipefail
cd "$(dirname "$0")/../.."
BANG="tests/kiosk-thu/bang_dieu_khien.py"
export PYTHONUTF8=1

command -v node >/dev/null 2>&1 || echo "[!] Chưa cài Node.js — kiosk sẽ không chạy. Tải bản LTS: https://nodejs.org"

if [ -x .venv/bin/python ] && .venv/bin/python -c "import paho.mqtt, fastapi, uvicorn, dotenv, cryptography" >/dev/null 2>&1; then
  exec .venv/bin/python "$BANG" "$@"
fi
if command -v uv >/dev/null 2>&1; then
  echo "Lần đầu: chuẩn bị môi trường Python bằng uv sync…"
  uv sync
  exec .venv/bin/python "$BANG" "$@"
fi
if command -v python3 >/dev/null 2>&1; then
  python3 -c "import paho.mqtt, fastapi, uvicorn, dotenv, cryptography" >/dev/null 2>&1 || python3 -m pip install --user --quiet "paho-mqtt>=2,<3" fastapi uvicorn python-dotenv cryptography pyserial
  exec python3 "$BANG" "$@"
fi
echo "[!] Không thấy Python. Cài uv (https://docs.astral.sh/uv/) hoặc Python 3.10+."
exit 1
