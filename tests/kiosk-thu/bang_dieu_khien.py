"""Bảng thử kiosk ảo: bật kiosk (iot/ui, cổng 3002) + bảng điều khiển chọn tình huống (cổng 3010).

Chạy: bấm đúp `Chay-thu-kiosk.cmd` (Windows) / `./chay-thu-kiosk.sh` (macOS, Linux),
hoặc `uv run python tests/kiosk-thu/bang_dieu_khien.py` trong thư mục iot.

Tuỳ chọn: --cong 3010 (cổng bảng điều khiển) · --khong-mo (không tự mở trình duyệt) · --khong-kiosk (không bật kiosk).
Chỉ nghe trên 127.0.0.1 — máy khác trong mạng không vào được.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

THU_MUC = Path(__file__).resolve().parent
sys.path.insert(0, str(THU_MUC))

from lockr_api import ApiError  # noqa: E402
from phien_thu import PhienThu  # noqa: E402

UI = THU_MUC.parents[1] / "ui"
WEB = THU_MUC / "web"
CONG_KIOSK = 3002
ENV_KIOSK = UI / ".env.kiosk-thu.local"  # *.local đã nằm trong ui/.gitignore
NOI_DUNG_ENV = (
    "# Tự tạo bởi tests/kiosk-thu (bảng thử kiosk ảo). Kiosk gọi API production qua proxy /api của Vite.\n"
    "# VITE_API_URL phải là chuỗi RỖNG. Tủ được chọn bằng ?lockerId=… trên địa chỉ, không đặt ở đây.\n"
    "VITE_API_URL=\n"
    "VITE_LOCKER_SELECTABLE=false\n"
    "VITE_LOCAL_API_URL=http://localhost:8000\n"
)
KIEU = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}


def khoi_dong_phien(phien):
    """Đọc danh sách tủ, bật tủ ảo (hoặc gắn vào bộ điều khiển đang có) cho tủ đang cài, tìm ô kẹt "cửa mở"."""
    phien.doc_cac_tu()
    try:
        phien.chon_tu_theo_api(phien.cfg.get("locker_id"))
    except ValueError as e:
        phien.ghi(f"{e} — bấm ⚙ Cài đặt để chọn tủ khác.", "loi")
        return
    if phien.cua.che_do == "gan-vao":
        phien.ghi("Tủ đang chọn đã có bộ điều khiển khác chạy (máy giả lập trên VM) — công cụ không chạy thêm bộ "
                  "điều khiển, chỉ giữ cửa khi tình huống cần.")
    time.sleep(3)
    phien.tim_o_ket()


def cong_mo(cong: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, cong), timeout=0.5):
            return True
    except OSError:
        return False


class Kiosk:
    """Bật Vite dev server của kiosk nếu cổng 3002 chưa có ai chạy."""

    def __init__(self, ghi):
        self._ghi = ghi
        self.proc: subprocess.Popen | None = None
        self.loi = ""
        self.dang_bat = False

    def dang_chay(self) -> bool:
        return cong_mo(CONG_KIOSK)

    def bat(self):
        if self.dang_chay():
            self._ghi("Kiosk đã chạy sẵn ở cổng 3002 — dùng luôn bản đó.")
            return
        node = shutil.which("node")
        if not node:
            self.loi = "Chưa cài Node.js (cần để chạy kiosk). Cài bản LTS ở https://nodejs.org rồi mở lại."
            self._ghi(self.loi, "loi")
            return
        self.dang_bat = True
        try:
            vite = UI / "node_modules" / "vite" / "bin" / "vite.js"
            if not vite.exists():
                npm = shutil.which("npm")
                if not npm:
                    raise RuntimeError("Không thấy npm (đi kèm Node.js).")
                self._ghi("Lần đầu: đang cài thư viện kiosk (npm install, 1–3 phút)…")
                kq = subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=UI,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace")
                if kq.returncode != 0 or not vite.exists():
                    raise RuntimeError("npm install lỗi:\n" + (kq.stderr or kq.stdout)[-1500:])
                self._ghi("Đã cài xong thư viện kiosk.", "thanh-cong")
            ENV_KIOSK.write_text(NOI_DUNG_ENV, encoding="utf-8")
            flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            self.proc = subprocess.Popen(
                [node, str(vite), "--mode", "kiosk-thu", "--host", "127.0.0.1", "--port", str(CONG_KIOSK),
                 "--strictPort"],
                cwd=UI, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", creationflags=flags)
            threading.Thread(target=self._doc_log, daemon=True).start()
            for _ in range(60):
                if self.dang_chay():
                    self._ghi("Kiosk ảo đã chạy: http://127.0.0.1:3002", "thanh-cong")
                    break
                if self.proc.poll() is not None:
                    raise RuntimeError("Kiosk (Vite) tắt ngay khi bật — xem nhật ký.")
                time.sleep(0.5)
        except Exception as e:
            self.loi = str(e)
            self._ghi(f"Không bật được kiosk: {e}", "loi")
        finally:
            self.dang_bat = False

    def _doc_log(self):
        proc = self.proc
        for dong in proc.stdout:
            dong = dong.rstrip()
            if dong and any(k in dong.lower() for k in ("error", "lỗi", "failed")):
                self._ghi("Kiosk: " + dong[-300:], "canh-bao")

    def tat(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass


def tao_handler(phien: PhienThu, kiosk: Kiosk, cong: int):
    host_hop_le = {f"127.0.0.1:{cong}", f"localhost:{cong}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "LockrKioskThu/1"

        def log_message(self, fmt, *args):  # yên lặng — nhật ký đã có trên giao diện
            pass

        def _host_ok(self) -> bool:
            return (self.headers.get("Host") or "") in host_hop_le

        def _json(self, data, status: int = 200):
            raw = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if not self._host_ok():
                return self._json({"loi": "Host không hợp lệ"}, 403)
            duong = self.path.split("?", 1)[0]
            if duong == "/api/trang-thai":
                tt = phien.trang_thai()
                tt["kiosk"] = {"chay": kiosk.dang_chay(), "dang_bat": kiosk.dang_bat, "loi": kiosk.loi}
                return self._json(tt)
            ten = "index.html" if duong in ("/", "") else duong.lstrip("/")
            tep = (WEB / ten).resolve()
            if WEB.resolve() not in tep.parents or not tep.is_file():
                self.send_error(404)
                return
            raw = tep.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", KIEU.get(tep.suffix, "application/octet-stream"))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            # Đọc hết thân yêu cầu TRƯỚC khi trả lời (kể cả khi từ chối): trả lời lúc còn dữ liệu chưa đọc thì
            # Windows ngắt kết nối (WinError 10053) thay vì gửi trả lời.
            try:
                do_dai = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                do_dai = -1
            if not 0 <= do_dai <= 1_000_000:
                self.close_connection = True
                return self._json({"loi": "Yêu cầu không hợp lệ"}, 400)
            raw = self.rfile.read(do_dai) if do_dai else b""
            # Chỉ nhận JSON từ chính trang này: trang web khác không gửi được (chặn CSRF / DNS rebinding).
            if not self._host_ok() or "application/json" not in (self.headers.get("Content-Type") or ""):
                return self._json({"loi": "Yêu cầu không hợp lệ"}, 403)
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                return self._json({"loi": "JSON hỏng"}, 400)
            if not isinstance(body, dict):
                return self._json({"loi": "Thân yêu cầu phải là một đối tượng JSON"}, 400)
            try:
                return self._json(self._xu_ly(self.path.split("?", 1)[0], body))
            except (ValueError, ApiError) as e:
                return self._json({"loi": getattr(e, "message", None) or str(e)}, 400)

        def _xu_ly(self, duong: str, b: dict):
            if duong == "/api/chay":
                luot = phien.chay(str(b.get("id") or ""))
                return {"ok": True, "luot": luot.id}
            if duong == "/api/dung":
                phien.dung()
                return {"ok": True}
            if duong == "/api/cua":
                return {"ok": True, "tin": phien.thao_tac_cua(str(b.get("viec") or ""), b.get("so_o"))}
            if duong == "/api/ktv":
                return {"ok": True, "tin": phien.ktv(str(b.get("viec") or ""))}
            if duong == "/api/danh-dau":
                phien.danh_dau(int(b.get("i", -1)), b.get("dung"))
                return {"ok": True}
            if duong == "/api/cai-dat":
                loi = phien.doi_cau_hinh(b)
                return {"ok": not loi, "loi_ds": loi}
            if duong == "/api/kiem-tai-khoan":
                return {"ok": True, "ds": phien.thu_dang_nhap()}
            if duong == "/api/don-dep":
                return {"ok": True, "ds": phien.don_dep()}
            if duong == "/api/tim-o-ket":
                return {"ok": True, "ds": phien.tim_o_ket()}
            if duong == "/api/bat-kiosk":
                if not kiosk.dang_chay() and not kiosk.dang_bat:
                    kiosk.loi = ""
                    threading.Thread(target=kiosk.bat, daemon=True).start()
                return {"ok": True}
            raise ValueError(f"Không có {duong}")

    return Handler


def main():
    ap = argparse.ArgumentParser(description="Bảng thử kiosk ảo Lock.R")
    ap.add_argument("--cong", type=int, default=3010)
    ap.add_argument("--khong-mo", action="store_true", help="không tự mở trình duyệt")
    ap.add_argument("--khong-kiosk", action="store_true", help="không bật kiosk (đã chạy sẵn ở nơi khác)")
    args = ap.parse_args()

    phien = PhienThu()
    kiosk = Kiosk(phien.ghi)

    server = None
    for cong in range(args.cong, args.cong + 10):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", cong), tao_handler(phien, kiosk, cong))
            break
        except OSError:
            continue
    if server is None:
        print(f"Không mở được cổng {args.cong}–{args.cong + 9}.")
        sys.exit(1)
    cong = server.server_address[1]
    server.daemon_threads = True
    url = f"http://127.0.0.1:{cong}/"

    if not args.khong_kiosk:
        threading.Thread(target=kiosk.bat, daemon=True).start()
    threading.Thread(target=khoi_dong_phien, args=(phien,), daemon=True).start()

    print()
    print("  ┌──────────────────────────────────────────────────────────┐")
    print("  │  Lock.R · Bảng thử kiosk ảo                               │")
    print(f"  │  Mở trình duyệt: {url:<40}│")
    print("  │  Tắt: đóng cửa sổ này hoặc bấm Ctrl+C                     │")
    print("  └──────────────────────────────────────────────────────────┘")
    print()
    if not args.khong_mo:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        print("Đang tắt: báo đóng cửa ô đang giữ, tắt kiosk…")
        phien.tat()
        kiosk.tat()
        server.server_close()


if __name__ == "__main__":
    main()
