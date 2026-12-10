"""Trạm thử kiosk ảo trên VM: MỌI tủ ảo (trừ tủ thật) chạy thường trực, mỗi tủ một phiên thử.

Ai mở link chung cũng chọn tủ của mình ở thanh trên rồi thử như bảng thử trên máy cá nhân; hai người chọn cùng tủ thì
thấy cùng một phiên (bấm chạy tình huống khác sẽ dừng lượt của người kia — giao diện báo trước).

- Các tủ dùng chung MỘT kết nối MQTT theo dõi (`XemChung`) và một client API; mỗi tủ ảo vẫn là một tiến trình con
  `main.py` thật (khoảng 50–60 MB RAM mỗi tủ).
- Tủ chưa chạy được (máy chủ còn ghi "Hoạt động" do bộ điều khiển cũ, bảng thử trên máy cá nhân đang giữ tủ, tiến trình
  con chết) ⇒ vòng giữ chạy thử lại mỗi phút, trừ khi tủ đang có lượt thử.
- `KIOSK_THU_CHI_TU=3,4,800011` (tuỳ chọn): chỉ chạy các tủ này (VM ít RAM).
"""
from __future__ import annotations

import os
import threading
import time

from cau_hinh import API_MAC_DINH, MQTT_MAC_DINH, CauHinhTu
from cua_o import XemChung, kiem_tu, la_tu_that
from lockr_api import Api, ApiError
from phien_thu import PhienThu, loc_ds_tu

GIU_CHAY_GIAY = 60          # vòng giữ chạy: bật lại tủ ảo chưa chạy
DOC_DS_GIAY = 300           # đọc lại danh sách tủ (tủ mới thêm ⇒ bật thêm)
GIAN_CACH_BAT_GIAY = 1.5    # bật lần lượt, không dồn mọi tiến trình con cùng lúc


def chi_tu_tu_env(gia_tri: str | None = None) -> set[int] | None:
    raw = os.environ.get("KIOSK_THU_CHI_TU", "") if gia_tri is None else gia_tri
    out = set()
    for phan in raw.replace(";", ",").split(","):
        phan = phan.strip()
        if phan.isdigit() and not la_tu_that(int(phan)):
            out.add(int(phan))
    return out or None


def tinh_trang(p: PhienThu) -> str:
    """Một chữ cho ô chọn tủ: dang-bat | hoat-dong | chua-gan | ban | tat."""
    cua = p.cua
    if p.dang_doi_tu:
        return "dang-bat"
    if cua.che_do == "ban":
        return "ban"
    if cua.tu_ao_chay:
        return "hoat-dong" if p.tu_ao_gan else "chua-gan" if p.tu_ao_gan is False else "dang-bat"
    return "tat"


class TramThu:
    def __init__(self, api_url: str | None = None, mqtt_url: str | None = None, chi_tu: set[int] | None = None,
                 api: Api | None = None, xem: XemChung | None = None, tao_phien=None):
        self.api_url = (api_url or os.environ.get("LOCKR_API") or API_MAC_DINH).rstrip("/")
        self.mqtt_url = mqtt_url or os.environ.get("LOCKR_MQTT") or MQTT_MAC_DINH
        self.api = api or Api(self.api_url)
        self.xem = xem or XemChung(self.mqtt_url)
        self.chi_tu = chi_tu
        self._tao_phien = tao_phien or self._phien_moi
        self._lock = threading.RLock()
        self.phien: dict[int, PhienThu] = {}
        self.ds_tu: list[dict] = []
        self.doc_ds_luc = 0.0
        self.da_doc_ds = False
        self._dung = threading.Event()
        self.bat_dau_luc = time.time()

    # ------------------------------------------------------------------ tủ
    def _phien_moi(self, locker_id: int) -> PhienThu:
        cfg = CauHinhTu(locker_id, self.api_url, self.mqtt_url)
        return PhienThu(cfg, api=self.api, xem=self.xem, tram=True)

    def doc_cac_tu(self) -> list[dict]:
        """Đọc danh sách tủ, tạo phiên cho tủ mới. Trả danh sách đã lọc (mọi tủ trừ tủ thật, theo `chi_tu`)."""
        try:
            ds = loc_ds_tu(self.api.ds_tu())
        except ApiError as e:
            print(f"Chưa đọc được danh sách tủ: {e.message}", flush=True)
            return list(self.ds_tu)
        if self.chi_tu:
            ds = [t for t in ds if t["id"] in self.chi_tu]
        moi = []
        with self._lock:
            self.ds_tu = ds
            self.doc_ds_luc = time.time()
            self.da_doc_ds = True
            for t in ds:
                if t["id"] not in self.phien:
                    try:
                        self.phien[t["id"]] = self._tao_phien(t["id"])
                        moi.append(t["id"])
                    except ValueError as e:
                        print(f"Bỏ qua tủ {t['id']}: {e}", flush=True)
            ds_phien = list(self.phien.values())
        for p in ds_phien:
            p.dat_ds_tu(ds)
        if moi:
            print(f"Trạm thử: thêm {len(moi)} tủ: {', '.join(map(str, moi))}", flush=True)
        return list(ds)

    def phien_cua(self, tu) -> PhienThu:
        try:
            so = kiem_tu(int(tu))
        except (TypeError, ValueError) as e:
            raise ValueError(str(e) if "THẬT" in str(e) else "Chọn tủ ở thanh trên cùng") from None
        with self._lock:
            p = self.phien.get(so)
        if p is None:
            raise ValueError(f"Tủ {so} không có trên trạm thử")
        return p

    def _bat(self, p: PhienThu):
        with p._lock:
            if p.dang_doi_tu:
                return
            p.dang_doi_tu = True
            p.ly_do_ban = ""
        p._chon_tu_nen(p.cfg.get("locker_id"))

    def _ranh(self, p: PhienThu) -> bool:
        luot = p.luot
        return luot is None or luot.giai_doan in ("dung", "loi")

    # ------------------------------------------------------------------ chạy
    def khoi_dong(self):
        """Đọc danh sách tủ (thử tới khi được), bật lần lượt mọi tủ ảo, rồi giữ chúng chạy."""
        while not self._dung.is_set() and not self.da_doc_ds:
            self.doc_cac_tu()
            if not self.da_doc_ds:
                self._dung.wait(15)
        self.xem_cho_ket_noi(15)
        with self._lock:
            ds = list(self.phien.values())
        print(f"Trạm thử: bật {len(ds)} tủ ảo…", flush=True)
        for p in ds:
            if self._dung.is_set():
                return
            threading.Thread(target=self._bat, args=(p,), daemon=True, name=f"bat-{p.cfg.get('locker_id')}").start()
            self._dung.wait(GIAN_CACH_BAT_GIAY)
        threading.Thread(target=self._giu_chay, daemon=True, name="giu-chay").start()

    def xem_cho_ket_noi(self, giay: float) -> bool:
        han = time.time() + giay
        while not self.xem.ket_noi and time.time() < han and not self._dung.is_set():
            time.sleep(0.2)
        return self.xem.ket_noi

    def _giu_chay(self):
        while not self._dung.wait(GIU_CHAY_GIAY):
            self.mot_vong_giu_chay()

    def mot_vong_giu_chay(self):
        if time.time() - self.doc_ds_luc >= DOC_DS_GIAY:
            self.doc_cac_tu()
        with self._lock:
            ds = list(self.phien.values())
        for p in ds:
            if self._dung.is_set():
                return
            if not p.cua.tu_ao_chay and not p.dang_doi_tu and self._ranh(p):
                threading.Thread(target=self._bat, args=(p,), daemon=True).start()
                self._dung.wait(GIAN_CACH_BAT_GIAY)

    # ------------------------------------------------------------------ giao diện
    def ds_tinh_trang(self) -> list[dict]:
        with self._lock:
            ds = [dict(t) for t in self.ds_tu]
            phien = dict(self.phien)
        for t in ds:
            p = phien.get(t["id"])
            t["tinh_trang"] = tinh_trang(p) if p else "tat"
            t["dang_thu"] = bool(p and not self._ranh(p))
        return ds

    def trang_thai(self, tu=None) -> dict:
        ds = self.ds_tinh_trang()
        p = None
        if tu not in (None, ""):
            try:
                p = self.phien_cua(tu)
            except ValueError:
                p = None
        if p is not None:
            out = p.trang_thai()
        else:
            out = {"cau_hinh": {"api": self.api_url, "mqtt": self.mqtt_url, "file": "", "locker_id": None},
                   "mqtt": self.xem.ket_noi, "nhat_ky": [], "kiosk_url": None, "o_ket": [], "luot": None,
                   "bay_gio": time.time(), "kich_ban": PhienThu._kb_tat_ca(), "ly_do_ban": "", "dang_doi_tu": False,
                   "tu_ao": {}}
        out["tu"] = ds
        out["tram"] = {"che_do": "vm", "dang_doc": not self.da_doc_ds, "so_tu": len(ds),
                       "hoat_dong": sum(1 for t in ds if t["tinh_trang"] == "hoat-dong")}
        return out

    def tat(self):
        """Tắt mọi tủ ảo song song (mỗi tủ ghi "vừa tắt" để lần chạy sau nhận lại ngay), rồi ngắt MQTT."""
        self._dung.set()
        with self._lock:
            ds = list(self.phien.values())
        luong = [threading.Thread(target=p.tat, daemon=True) for p in ds]
        for t in luong:
            t.start()
        han = time.time() + 20
        for t in luong:
            t.join(max(0.1, han - time.time()))
        self.xem.tat()
