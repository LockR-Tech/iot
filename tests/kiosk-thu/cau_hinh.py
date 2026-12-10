"""Cấu hình bảng thử kiosk.

Lưu ở `~/.lockr-kiosk-thu.json` (thư mục người dùng, NGOÀI repo) — mật khẩu không bao giờ vào git.

Tài khoản: tài khoản demo (`…@demo.lockr.test`) hay tài khoản THẬT của người thử (email hoặc số điện thoại) đều
được — tủ là ảo nhưng người dùng như vận hành thật: thông báo, phiếu đi tới đúng người. Mỗi tài khoản có thể có
mật khẩu riêng; tài khoản để trống mật khẩu thì dùng "mật khẩu chung" (VD các tài khoản demo dùng chung một mật khẩu).

Biến môi trường ghi đè: LOCKR_API, LOCKR_MQTT, LOCKR_DEMO_PASSWORD (= mật khẩu chung), KIOSK_THU_FILE (file cấu
hình khác).
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

from cua_o import la_tu_that

API_MAC_DINH = "https://api.locker-drone.tech"
MQTT_MAC_DINH = "tcp://broker.hivemq.com:1883"

MAC_DINH = {
    "locker_id": 800011,  # tủ ảo có máy giả lập trên VM, KTV phụ trách là tài khoản demo
    "nguoi_gui": "khach.demo@demo.lockr.test",
    "nguoi_nhan": "an.dinh131@demo.lockr.test",
    "ktv": ["ktv.tu@demo.lockr.test", "ktv.tu2@demo.lockr.test",
            "ktv.tu3@demo.lockr.test", "ktv.tu4@demo.lockr.test"],
    "mat_khau": "",          # mật khẩu chung
    "mat_khau_rieng": {},    # tài khoản → mật khẩu riêng
    "chuan_bi_don": "tu-dat",  # tu-dat: người thử tự đặt đơn trên app · tao-giup: công cụ tạo đơn + thanh toán giả lập
}
CHUAN_BI_DON = ("tu-dat", "tao-giup")

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SDT = re.compile(r"^\+?\d{9,15}$")


def chuan_hoa(tk) -> str:
    """Email viết thường; số điện thoại bỏ khoảng trắng / dấu chấm / gạch."""
    v = str(tk or "").strip()
    if "@" in v:
        return v.lower()
    return re.sub(r"[\s.\-()]", "", v)


def tai_khoan_hop_le(tk: str) -> bool:
    return bool(_EMAIL.match(tk) or _SDT.match(tk))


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
        self._d["mat_khau_rieng"] = {}
        try:
            luu = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(luu, dict):
                for k in MAC_DINH:
                    if k in luu and luu[k] not in (None, ""):
                        self._d[k] = luu[k]
        except (OSError, ValueError):
            pass
        if not isinstance(self._d.get("mat_khau_rieng"), dict):
            self._d["mat_khau_rieng"] = {}
        if not isinstance(self._d.get("ktv"), list):
            self._d["ktv"] = []

    # ---- đọc ----
    def mat_khau(self, tai_khoan: str | None = None) -> str:
        """Mật khẩu riêng của `tai_khoan` nếu có, không thì mật khẩu chung."""
        if tai_khoan:
            rieng = self._d.get("mat_khau_rieng", {}).get(chuan_hoa(tai_khoan))
            if rieng:
                return rieng
        return os.environ.get("LOCKR_DEMO_PASSWORD") or self._d.get("mat_khau") or ""

    def get(self, k):
        with self._lock:
            v = self._d.get(k)
            return list(v) if isinstance(v, list) else v

    def cac_tai_khoan(self) -> list[str]:
        with self._lock:
            ds = [self._d["nguoi_gui"], self._d["nguoi_nhan"], *self._d["ktv"]]
        return list(dict.fromkeys(t for t in ds if t))

    def thieu_mat_khau(self, ds: list[str] | None = None) -> list[str]:
        """Tài khoản chưa có mật khẩu nào (riêng hay chung)."""
        return [t for t in (self.cac_tai_khoan() if ds is None else ds) if t and not self.mat_khau(t)]

    def cong_khai(self) -> dict:
        """Cấu hình gửi lên giao diện — KHÔNG có mật khẩu, chỉ cho biết tài khoản nào đã có."""
        with self._lock:
            rieng = sorted(self._d.get("mat_khau_rieng", {}))
            out = {
                "api": self.api, "mqtt": self.mqtt, "file": str(self.path),
                "locker_id": self._d["locker_id"], "nguoi_gui": self._d["nguoi_gui"],
                "nguoi_nhan": self._d["nguoi_nhan"], "ktv": list(self._d["ktv"]),
                "co_mat_khau": bool(os.environ.get("LOCKR_DEMO_PASSWORD") or self._d.get("mat_khau")),
                "mat_khau_tu_bien_moi_truong": bool(os.environ.get("LOCKR_DEMO_PASSWORD")),
                "co_mat_khau_rieng": rieng,
                "chuan_bi_don": self._d.get("chuan_bi_don") or "tu-dat",
            }
        out["thieu_mat_khau"] = self.thieu_mat_khau()
        return out

    # ---- ghi ----
    def cap_nhat(self, moi: dict) -> list[str]:
        """Kiểm rồi lưu; trả danh sách lỗi (rỗng = đã lưu).

        `mat_khau` = mật khẩu chung; `mat_khau_rieng` = {tài khoản: mật khẩu} (ô để trống = giữ như cũ);
        `xoa_mat_khau_rieng` = [tài khoản] thôi dùng mật khẩu riêng. Mật khẩu của tài khoản không còn trong cài
        đặt bị xoá khỏi file.
        """
        loi = []
        d = {}
        if "locker_id" in moi:
            try:
                d["locker_id"] = int(moi["locker_id"])
                if la_tu_that(d["locker_id"]):
                    loi.append(f"Tủ {d['locker_id']} là TỦ THẬT — công cụ chỉ dùng tủ ảo")
            except (TypeError, ValueError):
                loi.append("Mã tủ phải là số")
        if "chuan_bi_don" in moi:
            if moi["chuan_bi_don"] in CHUAN_BI_DON:
                d["chuan_bi_don"] = moi["chuan_bi_don"]
            else:
                loi.append("Cách chuẩn bị đơn không hợp lệ")
        for k, ten in (("nguoi_gui", "Người gửi / người thuê"), ("nguoi_nhan", "Người nhận")):
            if k in moi:
                v = chuan_hoa(moi[k])
                if not tai_khoan_hop_le(v):
                    loi.append(f"{ten}: nhập email hoặc số điện thoại của tài khoản Lock.R (đang là \"{v}\")")
                d[k] = v
        if "ktv" in moi:
            ds = moi["ktv"] if isinstance(moi["ktv"], list) else str(moi["ktv"]).replace(",", "\n").split()
            ds = list(dict.fromkeys(chuan_hoa(x) for x in ds if str(x).strip()))
            sai = [x for x in ds if not tai_khoan_hop_le(x)]
            if sai:
                loi.append("KTV: không phải email / số điện thoại: " + ", ".join(sai))
            d["ktv"] = ds
        if moi.get("mat_khau"):
            d["mat_khau"] = str(moi["mat_khau"])
        with self._lock:
            gop = {**self._d, **d}
            rieng = dict(self._d.get("mat_khau_rieng", {}))
        for tk, mk in (moi.get("mat_khau_rieng") or {}).items():
            if mk:
                rieng[chuan_hoa(tk)] = str(mk)
        for tk in moi.get("xoa_mat_khau_rieng") or []:
            rieng.pop(chuan_hoa(tk), None)
        con_dung = {gop["nguoi_gui"], gop["nguoi_nhan"], *gop["ktv"]}
        d["mat_khau_rieng"] = {tk: mk for tk, mk in rieng.items() if tk in con_dung}
        if gop.get("nguoi_gui") == gop.get("nguoi_nhan"):
            loi.append("Người gửi và người nhận phải là hai tài khoản khác nhau (hệ thống cấm tự gửi cho mình)")
        if loi:
            return loi
        with self._lock:
            self._d.update(d)
            luu = dict(self._d)
        self.path.write_text(json.dumps(luu, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(self.path, 0o600)  # chỉ chủ máy đọc được (macOS / Linux)
        except OSError:
            pass
        return []
