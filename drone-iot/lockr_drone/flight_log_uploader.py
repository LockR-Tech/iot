"""Tải hộp đen chuyến bay (F1-G29) từ outbox/ lên backend khi drone đã đáp và có mạng.

    POST {BLACKBOX_UPLOAD_URL}   multipart/form-data
        manifest  application/json   manifest.json của phiên + `signedAt` (lúc gửi)
        tlog      flight.tlog.gz
        events    events.jsonl.gz
        track     track.jsonl.gz
    X-Drone-Id:        mã drone
    X-Drone-Signature: hex(HMAC-SHA256(DEVICE_KEY, "lockr/drones/{droneId}/flight-log" + "\\n" + manifest))

Cùng công thức ký với telemetry (signing.py). Backend kiểm chữ ký, kiểm SHA-256 từng file khớp manifest, rồi
lưu file lên ổ đĩa máy chủ và tóm tắt vào DB. Gửi lại cùng phiên ⇒ backend trả lại bản đã lưu (idempotent).

Không tải khi đang ghi phiên (đang bay): nhường băng thông cho telemetry và camera.
Kết quả:  2xx ⇒ uploaded/ · 400/413/415/422 ⇒ rejected/ (kèm reason.txt, không gửi lại) ·
          còn lại (mất mạng, 401/403 sai khoá, 5xx) ⇒ để nguyên, thử lại giãn dần 1 → 30 phút.
Dọn ổ: bản đã tải giữ BLACKBOX_KEEP_DAYS ngày; tổng uploaded + rejected vượt BLACKBOX_MAX_DISK_MB thì xoá bản
cũ nhất trước. Không bao giờ xoá active/ hay outbox/ (chưa lên máy chủ).
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from lockr_drone import signing
from lockr_drone.blackbox import FILES, MANIFEST, OUTBOX, REJECTED, UPLOADED

log = logging.getLogger("blackbox-upload")

SIGNATURE_HEADER = "X-Drone-Signature"
DRONE_HEADER = "X-Drone-Id"
PERMANENT_REJECTIONS = (400, 413, 415, 422)
BACKOFF_S = (60, 120, 300, 600, 1800)


def signing_topic(drone_id: str) -> str:
    return f"lockr/drones/{drone_id}/flight-log"


def build_multipart(manifest_json: str, files: dict[str, Path]) -> tuple[bytes, str]:
    boundary = "lockr-" + uuid.uuid4().hex
    chunks: list[bytes] = []

    def part(headers: str, body: bytes) -> None:
        chunks.append(f"--{boundary}\r\n{headers}\r\n\r\n".encode("utf-8"))
        chunks.append(body)
        chunks.append(b"\r\n")

    part('Content-Disposition: form-data; name="manifest"\r\nContent-Type: application/json; charset=utf-8',
         manifest_json.encode("utf-8"))
    for field, path in files.items():
        part(f'Content-Disposition: form-data; name="{field}"; filename="{path.name}"\r\n'
             f"Content-Type: application/gzip", path.read_bytes())
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), boundary


class FlightLogUploader(threading.Thread):
    def __init__(self, root: Path | str, drone_id: str, device_key: str, url: str,
                 is_busy: Callable[[], bool], interval_s: float = 30.0, timeout_s: float = 120.0,
                 keep_days: float = 30.0, max_disk_mb: float = 2048.0,
                 clock: Callable[[], float] = time.time,
                 opener: Callable = urllib.request.urlopen):
        super().__init__(name="blackbox-upload", daemon=True)
        self.root = Path(root)
        self.drone_id = drone_id
        self.device_key = device_key
        self.url = url
        self.is_busy = is_busy
        self.interval_s = interval_s
        self.timeout_s = timeout_s
        self.keep_days = keep_days
        self.max_disk_bytes = int(max_disk_mb * 1024 * 1024)
        self._clock = clock
        self._opener = opener
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self._failures: dict[str, int] = {}
        self._next_try: dict[str, float] = {}

    def stop(self) -> None:
        self._stop_event.set()
        self._wake.set()

    def wake(self, *_args) -> None:
        """Gọi khi vừa đóng một phiên: thử tải ngay thay vì đợi nhịp kế."""
        self._wake.set()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.run_once()
            except Exception:
                log.exception("Lỗi vòng tải hộp đen")
            self._wake.wait(self.interval_s)
            self._wake.clear()

    def pending(self) -> list[Path]:
        outbox = self.root / OUTBOX
        if not outbox.is_dir():
            return []
        return sorted(p for p in outbox.iterdir() if p.is_dir() and not p.name.endswith(".tmp")
                      and (p / MANIFEST).is_file())

    def run_once(self) -> None:
        for directory in self.pending():
            if self._stop_event.is_set() or self.is_busy():
                break
            if self._clock() < self._next_try.get(directory.name, 0):
                continue
            self.upload(directory)
        self.prune()

    def upload(self, directory: Path) -> str:
        """Gửi một phiên. Trả 'uploaded' | 'rejected' | 'retry'."""
        manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
        manifest["signedAt"] = datetime.fromtimestamp(self._clock(), timezone.utc) \
            .isoformat(timespec="milliseconds").replace("+00:00", "Z")
        # ASCII thuần (\uXXXX): máy chủ ký trên đúng byte, không phụ thuộc bảng mã của phần multipart.
        manifest_json = json.dumps(manifest, ensure_ascii=True, separators=(",", ":"))
        files = {key: directory / (name + ".gz") for key, name in FILES.items()}
        body, boundary = build_multipart(manifest_json, files)
        request = urllib.request.Request(self.url, data=body, method="POST", headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            DRONE_HEADER: self.drone_id,
            SIGNATURE_HEADER: signing.sign(self.device_key, signing_topic(self.drone_id), manifest_json),
            "User-Agent": "lockr-drone-blackbox/1",
        })
        session = directory.name
        try:
            with self._opener(request, timeout=self.timeout_s) as response:
                status = response.status
                text = response.read(2000).decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            status = error.code
            text = error.read(2000).decode("utf-8", "replace") if error.fp else str(error)
        except (urllib.error.URLError, OSError, TimeoutError) as error:
            return self._retry(session, f"mạng: {error}")
        if 200 <= status < 300:
            self._move(directory, UPLOADED)
            self._failures.pop(session, None)
            self._next_try.pop(session, None)
            log.info("Đã tải hộp đen phiên %s lên máy chủ (%d byte)", session, len(body))
            return "uploaded"
        if status in PERMANENT_REJECTIONS:
            target = self._move(directory, REJECTED)
            (target / "reason.txt").write_text(f"HTTP {status}\n{text}\n", encoding="utf-8")
            log.error("Máy chủ từ chối hộp đen phiên %s (HTTP %d): %s", session, status, text[:300])
            return "rejected"
        return self._retry(session, f"HTTP {status}: {text[:300]}")

    def _retry(self, session: str, why: str) -> str:
        failures = self._failures.get(session, 0)
        delay = BACKOFF_S[min(failures, len(BACKOFF_S) - 1)]
        self._failures[session] = failures + 1
        self._next_try[session] = self._clock() + delay
        log.warning("Chưa tải được hộp đen phiên %s (%s) — thử lại sau %d giây", session, why, delay)
        return "retry"

    def _move(self, directory: Path, bucket: str) -> Path:
        target = self.root / bucket / directory.name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            shutil.rmtree(target)
        os.replace(directory, target)
        return target

    def prune(self) -> None:
        now = self._clock()
        kept: list[tuple[float, int, Path]] = []
        for bucket in (UPLOADED, REJECTED):
            folder = self.root / bucket
            if not folder.is_dir():
                continue
            for directory in folder.iterdir():
                if not directory.is_dir():
                    continue
                mtime = directory.stat().st_mtime
                if bucket == UPLOADED and now - mtime > self.keep_days * 86400:
                    shutil.rmtree(directory, ignore_errors=True)
                    continue
                size = sum(f.stat().st_size for f in directory.rglob("*") if f.is_file())
                kept.append((mtime, size, directory))
        total = sum(size for _, size, _ in kept)
        for _mtime, size, directory in sorted(kept, key=lambda item: item[0]):
            if total <= self.max_disk_bytes:
                break
            shutil.rmtree(directory, ignore_errors=True)
            total -= size
            log.info("Dọn hộp đen cũ %s để giữ dưới %d MB", directory.name, self.max_disk_bytes // (1024 * 1024))
