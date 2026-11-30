"""Mở camera ra Internet bằng Cloudflare Tunnel (F1-G16).

Hai cách, chọn bằng `.env`:
- **Tunnel có tên** (khuyến nghị, tên miền cố định): chạy `cloudflared` bằng service riêng
  (`deploy/cloudflared-camera.service`), đặt `CAMERA_PUBLIC_URL=https://drone-cam.locker-drone.tech`. Backend đặt
  `DRONE_CAMERA_STREAM_URL_TEMPLATE=https://drone-cam.locker-drone.tech/stream.mjpg`.
- **Quick tunnel** (thử nhanh, không cần tài khoản): `CAMERA_TUNNEL=quick` ⇒ bridge tự chạy
  `cloudflared tunnel --url http://127.0.0.1:<cổng camera>` và lấy địa chỉ `https://….trycloudflare.com`; địa chỉ
  đổi mỗi lần chạy lại, nên Pi báo nó qua telemetry (`pi.cameraPublicUrl`) để backend dùng.
"""
import logging
import re
import shutil
import subprocess
import threading

log = logging.getLogger("lockr_drone.tunnel")

_QUICK_URL = re.compile(r"https://[-a-z0-9]+\.trycloudflare\.com", re.IGNORECASE)


def parse_quick_url(line: str) -> str | None:
    match = _QUICK_URL.search(line or "")
    return match.group(0) if match else None


class QuickTunnel:
    """Chạy `cloudflared` quick tunnel trỏ vào camera, tự chạy lại khi tiến trình thoát."""

    def __init__(self, port: int, binary: str = "cloudflared"):
        self.port = port
        self.binary = binary
        self.public_url: str | None = None
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        if shutil.which(self.binary) is None:
            log.warning("CAMERA_TUNNEL=quick nhưng chưa cài cloudflared — camera chỉ xem được trong LAN")
            return False
        self._thread = threading.Thread(target=self._run, name="camera-tunnel", daemon=True)
        self._thread.start()
        return True

    def _run(self):
        backoff = 5
        while not self._stop.is_set():
            try:
                self._proc = subprocess.Popen(
                    [self.binary, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                )
                for line in self._proc.stderr:
                    url = parse_quick_url(line)
                    if url and url != self.public_url:
                        self.public_url = url
                        log.info("Camera mở ra Internet tại %s/stream.mjpg (cần link ký từ backend)", url)
                    if self._stop.is_set():
                        break
                self._proc.wait()
            except Exception as exc:  # noqa: BLE001 — tunnel chết không được làm chết bridge
                log.warning("cloudflared lỗi: %s", exc)
            self.public_url = None
            if self._stop.wait(backoff):
                break
            backoff = min(backoff * 2, 60)

    def stop(self):
        self._stop.set()
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()


_quick: QuickTunnel | None = None
_fixed_url: str = ""


def configure(public_url: str = "", quick: QuickTunnel | None = None):
    global _fixed_url, _quick
    _fixed_url = (public_url or "").strip().rstrip("/")
    _quick = quick


def public_camera_url() -> str | None:
    """Địa chỉ https của luồng camera qua tunnel, hoặc None khi chưa mở ra Internet."""
    base = _fixed_url or (_quick.public_url if _quick else None)
    return f"{base}/stream.mjpg" if base else None

