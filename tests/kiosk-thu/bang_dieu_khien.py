"""Bảng thử kiosk ảo — hai cách chạy:

1. Trạm thử trên VM (`--tram`, xem `vm/`): MỌI tủ ảo chạy thường trực, kiosk (bản build của iot/ui) phục vụ ở
   `/kiosk/` cùng trang; người thử chỉ mở link chung https://api.locker-drone.tech/thu-kiosk/ và chọn tủ.
2. Trên máy cá nhân: bật kiosk (iot/ui, cổng 3002) + bảng điều khiển (cổng 3010), MỘT tủ ảo chạy trên máy đó.
   `uv run python tests/kiosk-thu/bang_dieu_khien.py` trong thư mục iot (hoặc `Chay-thu-kiosk.cmd cuc-bo`).

Tuỳ chọn: --cong 3010 · --khong-mo (không tự mở trình duyệt) · --khong-kiosk (không bật kiosk) ·
--tram (chế độ trạm thử) · --nghe 127.0.0.1 (địa chỉ nghe; trong container: 0.0.0.0) ·
--ten-mien api.locker-drone.tech (Host được nhận, ngoài 127.0.0.1 / localhost) · --kiosk-dist DIR (bản build kiosk).
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

THU_MUC = Path(__file__).resolve().parent
sys.path.insert(0, str(THU_MUC))

from lockr_api import ApiError  # noqa: E402
from phien_thu import PhienThu  # noqa: E402
from tram_thu import TramThu, chi_tu_tu_env  # noqa: E402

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
        ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
        ".json": "application/json", ".woff2": "font/woff2", ".woff": "font/woff", ".webp": "image/webp",
        ".mp3": "audio/mpeg", ".wav": "audio/wav", ".webmanifest": "application/manifest+json"}
# Trạm thử công khai: thao tác tốn API / khởi động lại tủ ảo chỉ nhận mỗi chừng này giây (theo tủ).
GIOI_HAN_GIAY = {"/api/doc-tu": 20, "/api/tim-o-ket": 5, "bat-tu-ao": 20}


def kieu_tep(tep: Path) -> str:
    return KIEU.get(tep.suffix.lower()) or mimetypes.guess_type(tep.name)[0] or "application/octet-stream"


class GioiHan:
    def __init__(self):
        self._lock = threading.Lock()
        self._luc: dict[str, float] = {}

    def cho_phep(self, khoa: str, giay: float) -> bool:
        bay_gio = time.time()
        with self._lock:
            if bay_gio - self._luc.get(khoa, 0) < giay:
                return False
            self._luc[khoa] = bay_gio
            return True


def khoi_dong_phien(phien):
    """Đọc danh sách tủ; đã chọn tủ từ lần trước thì bật tủ ảo cho tủ đó và tìm ô kẹt "cửa mở"."""
    phien.doc_cac_tu()
    locker_id = phien.cfg.get("locker_id")
    if locker_id is None:
        phien.ghi("Chọn tủ ảo để thử ở thanh trên cùng.")
        return
    with phien._lock:
        phien.dang_doi_tu = True
    phien._chon_tu_nen(locker_id)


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


def tao_handler(phien: PhienThu | None, kiosk: Kiosk | None, cong: int, tram: TramThu | None = None,
                ten_mien: tuple[str, ...] = (), kiosk_dist: Path | None = None):
    """`tram` ⇒ chế độ trạm thử (mọi yêu cầu mang `tu`); không ⇒ một phiên trên máy cá nhân."""
    host_hop_le = {f"127.0.0.1:{cong}", f"localhost:{cong}"} | {h.lower() for h in ten_mien}
    gioi_han = GioiHan()
    dist = kiosk_dist.resolve() if kiosk_dist else None

    def lay_phien(tu) -> PhienThu:
        return tram.phien_cua(tu) if tram is not None else phien

    def thong_tin_kiosk() -> dict:
        if tram is not None:
            co = bool(dist and (dist / "index.html").is_file())
            return {"chay": co, "dang_bat": False, "loi": "" if co else "Trạm thử chưa có bản build kiosk."}
        return {"chay": kiosk.dang_chay(), "dang_bat": kiosk.dang_bat, "loi": kiosk.loi}

    class Handler(BaseHTTPRequestHandler):
        server_version = "LockrKioskThu/2"

        def log_message(self, fmt, *args):  # yên lặng — nhật ký đã có trên giao diện
            pass

        def _host_ok(self) -> bool:
            return (self.headers.get("Host") or "").lower() in host_hop_le

        def _gui(self, status: int, kieu: str, raw: bytes, cache: str = "no-store"):
            self.send_response(status)
            self.send_header("Content-Type", kieu)
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _json(self, data, status: int = 200):
            raw = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
            self._gui(status, "application/json; charset=utf-8", raw)

        def _tep(self, goc: Path, ten: str, cache: str = "no-store") -> bool:
            tep = (goc / ten).resolve()
            if goc not in tep.parents or not tep.is_file():
                return False
            self._gui(200, kieu_tep(tep), tep.read_bytes(), cache)
            return True

        def do_GET(self):
            if not self._host_ok():
                return self._json({"loi": "Host không hợp lệ"}, 403)
            duong, _, truy_van = self.path.partition("?")
            if duong == "/api/trang-thai":
                if tram is not None:
                    tu = (parse_qs(truy_van).get("tu") or [""])[0]
                    tt = tram.trang_thai(tu)
                else:
                    tt = phien.trang_thai()
                    tt["tram"] = {"che_do": "cuc-bo"}
                tt["kiosk"] = thong_tin_kiosk()
                return self._json(tt)
            if duong.startswith("/api/"):
                return self._json({"loi": "Không có"}, 404)
            if dist is not None and (duong == "/kiosk" or duong.startswith("/kiosk/")):
                ten = duong[len("/kiosk"):].lstrip("/")
                if ten.startswith("assets/") and self._tep(dist, ten, "public, max-age=604800, immutable"):
                    return
                if ten and self._tep(dist, ten):
                    return
                if ten.startswith("assets/") or not self._tep(dist, "index.html"):  # trang đơn: về index.html
                    self.send_error(404)
                return
            ten = "index.html" if duong in ("/", "") else duong.lstrip("/")
            if not self._tep(WEB.resolve(), ten):
                self.send_error(404)

        def do_POST(self):
            # Đọc hết thân yêu cầu TRƯỚC khi trả lời (kể cả khi từ chối): trả lời lúc còn dữ liệu chưa đọc thì
            # Windows ngắt kết nối (WinError 10053) thay vì gửi trả lời.
            try:
                do_dai = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                do_dai = -1
            if not 0 <= do_dai <= 100_000:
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

        def _cham(self, viec: str, tu) -> None:
            if tram is not None and viec in GIOI_HAN_GIAY and not gioi_han.cho_phep(f"{viec}:{tu}", GIOI_HAN_GIAY[viec]):
                raise ValueError("Vừa làm việc này rồi — chờ ít giây rồi thử lại.")

        def _xu_ly(self, duong: str, b: dict):
            tu = b.get("tu")
            if duong == "/api/doc-tu":
                if tram is not None:
                    if not gioi_han.cho_phep("doc-tu", GIOI_HAN_GIAY["/api/doc-tu"]):
                        return {"ok": True, "ds": tram.ds_tinh_trang()}
                    tram.doc_cac_tu()
                    return {"ok": True, "ds": tram.ds_tinh_trang()}
                return {"ok": True, "ds": phien.doc_cac_tu()}
            if duong == "/api/chon-tu":
                if tram is not None:
                    tram.phien_cua(b.get("locker_id"))
                    return {"ok": True}
                return {"ok": True, "tin": phien.chon_tu(b.get("locker_id"))}
            if duong == "/api/bat-kiosk":
                if kiosk is not None and not kiosk.dang_chay() and not kiosk.dang_bat:
                    kiosk.loi = ""
                    threading.Thread(target=kiosk.bat, daemon=True).start()
                return {"ok": True}
            p = lay_phien(tu)
            if duong == "/api/chay":
                luot = p.chay(str(b.get("id") or ""), chu=str(b.get("ai") or ""))
                return {"ok": True, "luot": luot.id}
            if duong == "/api/bat-dau":
                return {"ok": True, "tin": p.bat_dau()}
            if duong == "/api/dung":
                p.dung()
                return {"ok": True}
            if duong == "/api/cua":
                viec = str(b.get("viec") or "")
                self._cham(viec, tu)
                return {"ok": True, "tin": p.thao_tac_cua(viec, b.get("so_o"))}
            if duong == "/api/danh-dau":
                p.danh_dau(int(b.get("i", -1)), b.get("dung"))
                return {"ok": True}
            if duong == "/api/tim-o-ket":
                self._cham(duong, tu)
                return {"ok": True, "ds": p.tim_o_ket()}
            raise ValueError(f"Không có {duong}")

    return Handler


def _dung_khi_sigterm(*_a):
    raise KeyboardInterrupt  # docker stop ⇒ tắt êm: đóng cửa ô đang giữ, tắt tủ ảo


def chay_tram(args):
    """Trạm thử trên VM: không mở trình duyệt, không bật Vite — kiosk là bản build ở `--kiosk-dist`."""
    tram = TramThu(chi_tu=chi_tu_tu_env())
    dist = Path(args.kiosk_dist) if args.kiosk_dist else None
    server = ThreadingHTTPServer((args.nghe, args.cong),
                                 tao_handler(None, None, args.cong, tram, tuple(args.ten_mien or ()), dist))
    server.daemon_threads = True
    threading.Thread(target=tram.khoi_dong, daemon=True, name="khoi-dong").start()
    print(f"Trạm thử kiosk ảo: nghe {args.nghe}:{args.cong}, Host nhận: {', '.join(args.ten_mien or []) or '—'}, "
          f"kiosk: {dist or 'không có'}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        print("Trạm thử đang tắt: đóng cửa ô đang giữ, tắt các tủ ảo…", flush=True)
        tram.tat()
        server.server_close()


def main():
    ap = argparse.ArgumentParser(description="Bảng thử kiosk ảo Lock.R")
    ap.add_argument("--cong", type=int, default=3010)
    ap.add_argument("--khong-mo", action="store_true", help="không tự mở trình duyệt")
    ap.add_argument("--khong-kiosk", action="store_true", help="không bật kiosk (đã chạy sẵn ở nơi khác)")
    ap.add_argument("--tram", action="store_true", help="trạm thử trên VM: chạy mọi tủ ảo, kiosk ở /kiosk/")
    ap.add_argument("--nghe", default="127.0.0.1", help="địa chỉ nghe (trong container: 0.0.0.0)")
    ap.add_argument("--ten-mien", action="append", help="Host được nhận thêm, VD api.locker-drone.tech")
    ap.add_argument("--kiosk-dist", help="thư mục bản build kiosk (trạm thử)")
    args = ap.parse_args()
    signal.signal(signal.SIGTERM, _dung_khi_sigterm)
    if args.tram:
        return chay_tram(args)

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
