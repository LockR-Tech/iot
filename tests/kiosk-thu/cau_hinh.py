"""Cấu hình bảng thử kiosk.

Lưu ở `~/.lockr-kiosk-thu.json` (thư mục người dùng, NGOÀI repo) — mật khẩu tài khoản demo không bao giờ vào git.
Biến môi trường ghi đè: LOCKR_API, LOCKR_MQTT, LOCKR_DEMO_PASSWORD, KIOSK_THU_FILE (đường dẫn file cấu hình khác).
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from cua_o import la_tu_that
from lockr_api import la_tai_khoan_demo

API_MAC_DINH = "https://api.locker-drone.tech"
MQTT_MAC_DINH = "tcp://broker.hivemq.com:1883"

MAC_DINH = {
    "locker_id": 800011,  # tủ ảo có máy giả lập trên VM và KTV demo phụ trách (phiếu giao thẳng người đó)
    "nguoi_gui": "khach.demo@demo.lockr.test",
    "nguoi_nhan": "an.dinh131@demo.lockr.test",
    "ktv": ["ktv.tu@demo.lockr.test", "ktv.tu2@demo.lockr.test",
            "ktv.tu3@demo.lockr.test", "ktv.tu4@demo.lockr.test"],
    "mat_khau": "",
}


def duong_dan() -> Path:
    return Path(os.environ.get("KIOSK_THU_FILE") or (Path.home() / ".lockr-kiosk-thu.json"))


class CauHinh:
    def __init__(self, path: Path | None = None):
        self.path = path or duong_dan()
        self._lock = threading.Lock()
        self.api = (os.environ.get("LOCKR_API") or API_MAC_DINH).rstrip("/")
        self.mqtt = os.environ.get("LOCKR_MQTT") or MQTT_MAC_DINH
        self._d = dict(MAC_DINH)
        self._d["ktv"] = list(MAC_DINH["ktv"])
        try:
            luu = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(luu, dict):
                for k in MAC_DINH:
                    if k in luu and luu[k] not in (None, ""):
                        self._d[k] = luu[k]
        except (OSError, ValueError):
            pass

    # ---- đọc ----
    def mat_khau(self) -> str:
        return os.environ.get("LOCKR_DEMO_PASSWORD") or self._d.get("mat_khau") or ""

    def get(self, k):
        with self._lock:
            v = self._d.get(k)
            return list(v) if isinstance(v, list) else v

    def cong_khai(self) -> dict:
        """Cấu hình gửi lên giao diện — KHÔNG có mật khẩu."""
        with self._lock:
            return {
                "api": self.api, "mqtt": self.mqtt, "file": str(self.path),
                "locker_id": self._d["locker_id"], "nguoi_gui": self._d["nguoi_gui"],
                "nguoi_nhan": self._d["nguoi_nhan"], "ktv": list(self._d["ktv"]),
                "co_mat_khau": bool(self.mat_khau()),
                "mat_khau_tu_bien_moi_truong": bool(os.environ.get("LOCKR_DEMO_PASSWORD")),
            }

    # ---- ghi ----
    def cap_nhat(self, moi: dict) -> list[str]:
        """Kiểm rồi lưu; trả danh sách lỗi (rỗng = đã lưu)."""
        loi = []
        d = {}
        if "locker_id" in moi:
            try:
                d["locker_id"] = int(moi["locker_id"])
                if la_tu_that(d["locker_id"]):
                    loi.append(f"Tủ {d['locker_id']} là TỦ THẬT — công cụ chỉ dùng tủ ảo")
            except (TypeError, ValueError):
                loi.append("Mã tủ phải là số")
        for k in ("nguoi_gui", "nguoi_nhan"):
            if k in moi:
                v = str(moi[k] or "").strip().lower()
                if not la_tai_khoan_demo(v):
                    loi.append(f"{v or '(trống)'}: chỉ dùng tài khoản …@demo.lockr.test")
                d[k] = v
        if "ktv" in moi:
            ds = moi["ktv"] if isinstance(moi["ktv"], list) else str(moi["ktv"]).replace(",", "\n").split()
            ds = [str(x).strip().lower() for x in ds if str(x).strip()]
            sai = [x for x in ds if not la_tai_khoan_demo(x)]
            if sai:
                loi.append("KTV chỉ dùng tài khoản …@demo.lockr.test: " + ", ".join(sai))
            if not ds:
                loi.append("Cần ít nhất một tài khoản KTV tủ")
            d["ktv"] = ds
        if moi.get("mat_khau"):
            d["mat_khau"] = str(moi["mat_khau"])
        with self._lock:
            gop = {**self._d, **d}
        if gop.get("nguoi_gui") == gop.get("nguoi_nhan"):
            loi.append("Người gửi và người nhận phải là hai tài khoản khác nhau (hệ thống cấm tự gửi cho mình)")
        if loi:
            return loi
        with self._lock:
            self._d.update(d)
            luu = dict(self._d)
        self.path.write_text(json.dumps(luu, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        return []
