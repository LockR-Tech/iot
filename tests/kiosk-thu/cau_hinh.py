"""Cấu hình bảng thử kiosk: chỉ nhớ tủ đang thử.

Lưu ở `~/.lockr-kiosk-thu.json` (thư mục người dùng, NGOÀI repo). Công cụ không dùng tài khoản hay mật khẩu nào —
người thử đặt đơn trên app bằng tài khoản của mình. File cấu hình của bản cũ có tài khoản / mật khẩu thì được ghi lại
chỉ còn tủ đang thử.

Biến môi trường ghi đè: LOCKR_API, LOCKR_MQTT, KIOSK_THU_FILE (file cấu hình khác).
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from cua_o import la_tu_that

API_MAC_DINH = "https://api.locker-drone.tech"
MQTT_MAC_DINH = "tcp://broker.hivemq.com:1883"
KHOA = ("locker_id",)


def duong_dan() -> Path:
    return Path(os.environ.get("KIOSK_THU_FILE") or (Path.home() / ".lockr-kiosk-thu.json"))


class CauHinh:
    def __init__(self, path: Path | None = None):
        self.path = path or duong_dan()
        self._lock = threading.Lock()
        self.api = (os.environ.get("LOCKR_API") or API_MAC_DINH).rstrip("/")
        self.mqtt = os.environ.get("LOCKR_MQTT") or MQTT_MAC_DINH
        self._d: dict = {"locker_id": None}
        luu = None
        try:
            luu = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if isinstance(luu, dict):
            try:
                so = int(luu.get("locker_id"))
                if so > 0 and not la_tu_that(so):
                    self._d["locker_id"] = so
            except (TypeError, ValueError):
                pass
            if set(luu) - set(KHOA):
                self._ghi()  # bỏ tài khoản / mật khẩu của bản cũ khỏi máy

    def get(self, k):
        with self._lock:
            return self._d.get(k)

    def cong_khai(self) -> dict:
        with self._lock:
            return {"api": self.api, "mqtt": self.mqtt, "file": str(self.path), "locker_id": self._d["locker_id"]}

    def dat_tu(self, locker_id) -> int:
        """Lưu tủ đang thử; tủ thật hay id sai ⇒ ValueError."""
        try:
            so = int(locker_id)
        except (TypeError, ValueError):
            raise ValueError("Mã tủ phải là số") from None
        if so <= 0:
            raise ValueError(f"Mã tủ không hợp lệ: {so}")
        if la_tu_that(so):
            raise ValueError(f"Tủ {so} là TỦ THẬT — công cụ chỉ dùng tủ ảo")
        with self._lock:
            self._d["locker_id"] = so
        self._ghi()
        return so

    def _ghi(self):
        with self._lock:
            luu = {k: self._d.get(k) for k in KHOA}
        try:
            self.path.write_text(json.dumps(luu, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass


class CauHinhTu:
    """Cấu hình CỐ ĐỊNH một tủ — trạm thử trên VM: mỗi tủ một phiên thử, không ghi file, không đổi tủ."""

    def __init__(self, locker_id, api: str | None = None, mqtt: str | None = None):
        so = int(locker_id)
        if so <= 0 or la_tu_that(so):
            raise ValueError(f"Tủ {so} không dùng được cho trạm thử")
        self.path = None
        self.api = (api or os.environ.get("LOCKR_API") or API_MAC_DINH).rstrip("/")
        self.mqtt = mqtt or os.environ.get("LOCKR_MQTT") or MQTT_MAC_DINH
        self._id = so

    def get(self, k):
        return self._id if k == "locker_id" else None

    def cong_khai(self) -> dict:
        return {"api": self.api, "mqtt": self.mqtt, "file": "", "locker_id": self._id}

    def dat_tu(self, locker_id) -> int:
        if str(locker_id) != str(self._id):
            raise ValueError("Phiên thử này gắn cố định với một tủ")
        return self._id
