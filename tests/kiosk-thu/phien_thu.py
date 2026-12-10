"""Phiên thử kiosk ảo: chọn tủ (bật tủ ảo trên máy này), chạy một tình huống — giữ / thả cửa ô theo tình huống, theo
dõi cửa và trạng thái ô (dữ liệu công khai của tủ), tự chấm những mục đọc được; mục còn lại người thử tự xem trên
kiosk / app / web rồi bấm Đúng / Sai.

Công cụ không đăng nhập tài khoản nào, không tạo đơn: người thử đặt đơn trên app bằng tài khoản của mình như khách.
Mỗi phiên một lượt thử tại một thời điểm. Mọi gọi API nằm ngoài khoá để giao diện luôn đọc được trạng thái.

Hai cách dùng:
- bảng thử trên máy cá nhân: MỘT phiên, người thử đổi tủ ở thanh trên (`chon_tu`), tủ ảo chạy trên máy đó;
- trạm thử trên VM (`tram_thu.py`): mỗi tủ một phiên gắn cố định (`CauHinhTu`, `tram=True`), tủ ảo chạy thường trực,
  ai mở link cũng thấy cùng phiên của tủ mình chọn.
"""
from __future__ import annotations

import random
import threading
import time
import traceback
from urllib.parse import quote

from cau_hinh import CauHinh
from cua_o import TU_DONG_SAU_GIAY, CuaO, XemChung, kiem_tu, la_tu_that
from kich_ban import KICH_BAN, KichBan, kiem_hop_le, tim
from lockr_api import Api, ApiError
from tu_ao import vua_tat_gan_day

KHOA_MOC = "app.iot.door-left-open-alert-seconds"
TRE_PHIEU_GIAY = 60      # phiếu thường có trong khoảng mốc → mốc + 1 phút (đo thật: ~mốc + 40 giây)
GIU_LUOT_PHUT = 30       # thôi theo dõi một lượt sau 30 phút
CHO_TIM_O_KET_GIAY = 3   # chờ tủ ảo báo trạng thái cửa lên máy chủ rồi mới tìm ô kẹt "cửa mở"

TEN_O = {
    "AVAILABLE": "Trống", "RESERVED": "Đã giữ chỗ", "OCCUPIED": "Đang dùng", "PENDING_CHECK": "Chờ KTV kiểm tra",
    "FAULT": "Hỏng", "OUT_OF_SERVICE": "Ngưng dùng", "MAINTENANCE": "Bảo trì",
}
LY_DO_KHONG_NHAN_DON = {"MAINTENANCE": "đang bảo trì / ngừng hoạt động", "INSTALLING": "đang lắp đặt",
                        "NO_TECHNICIAN": "chưa có KTV phụ trách"}


def _gia_tri(cai_dat: dict, khoa: str, mac_dinh):
    if isinstance(cai_dat, dict) and khoa in cai_dat and cai_dat[khoa] is not None:
        return cai_dat[khoa]
    return mac_dinh


def _so(v, mac_dinh: int) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return mac_dinh


def dinh_dang_giay(giay: float | None) -> str:
    if giay is None:
        return "—"
    giay = max(0, int(giay))
    phut, s = divmod(giay, 60)
    if phut and s:
        return f"{phut} phút {s} giây"
    return f"{phut} phút" if phut else f"{s} giây"


def loc_ds_tu(ds) -> list[dict]:
    """Danh sách tủ của API → danh sách cho ô chọn tủ: mọi tủ trừ tủ thật, tủ nhận đơn trước."""
    out = []
    for t in ds if isinstance(ds, list) else []:
        if not isinstance(t, dict) or t.get("id") is None or la_tu_that(t.get("id"), t.get("code")):
            continue
        try:
            so = int(t["id"])
        except (TypeError, ValueError):
            continue
        out.append({
            "id": so, "code": t.get("code") or "", "name": t.get("name") or "",
            "nhan_don": t.get("acceptingOrders") is not False,
            "ly_do": LY_DO_KHONG_NHAN_DON.get(str(t.get("orderPauseReason") or "").upper(), ""),
            "online": t.get("online") is True,
            "ktv_ten": t.get("assignedTechnicianName") or "",
        })
    out.sort(key=lambda x: (not x["nhan_don"], str(x["code"] or x["id"]).lower()))
    return out


def mo_ta_cua(kb: KichBan) -> str:
    if kb.cua == "giu":
        return "ô mở tới sẽ được GIỮ MỞ tới khi bạn bấm Đóng cửa (khách quên đóng)"
    if kb.cua == "dong-sau":
        return f"ô mở tới sẽ được giữ mở {kb.dong_sau} giây rồi tự đóng (khách quên rồi quay lại đóng)"
    return f"cửa tự đóng khoảng {TU_DONG_SAU_GIAY} giây sau khi mở (khách đóng cửa ngay)"


class Nhin:
    """Ảnh chụp trạng thái một lượt — đầu vào cho các hàm kiểm trong kich_ban.py."""

    def __init__(self, **kw):
        self.bay_gio = time.time()
        self.o = kw.get("o")
        self.cua_mo = bool(kw.get("cua_mo"))
        self.mo_luc = kw.get("mo_luc")
        self.dong_luc = kw.get("dong_luc")
        self.da_mo = self.mo_luc is not None
        self.tung_cho_kiem = bool(kw.get("tung_cho_kiem"))
        self.co_o_nao_mo = bool(kw.get("co_o_nao_mo"))
        self.san_sang_luc = kw.get("san_sang_luc") or self.bay_gio
        self.moc = kw.get("moc") or 120

    def qua(self, giay: float) -> bool:
        """Cửa đã mở (lần đầu) được ít nhất `giay` giây."""
        return self.da_mo and self.bay_gio - self.mo_luc >= giay

    def qua_moc(self, them: float = 0) -> bool:
        return self.qua(self.moc + them)

    def dong_lau(self, giay: float) -> bool:
        """Cửa đã mở rồi đóng lại, và đóng yên ít nhất `giay` giây."""
        return (self.da_mo and not self.cua_mo and self.dong_luc is not None
                and self.bay_gio - self.dong_luc >= giay)

    def da_cho(self, giay: float) -> bool:
        return self.bay_gio - self.san_sang_luc >= giay


def tinh_mo_dong(su_kien: list[dict], dang_giu: bool) -> tuple[float | None, float | None, bool]:
    """Từ chuỗi tin cửa (cũ → mới) của một ô: (lúc mở lần đầu, lúc đóng gần nhất nếu đang đóng, đang mở?)."""
    mo_luc = dong_luc = None
    mo = False
    for ev in su_kien:
        if ev["hw"] == "OPEN":
            if mo_luc is None:
                mo_luc = ev["luc"]
            mo = True
            dong_luc = None
        elif mo_luc is not None and mo:
            mo = False
            dong_luc = ev["luc"]
    if dang_giu and mo_luc is not None:
        return mo_luc, None, True
    return mo_luc, dong_luc, mo


class Luot:
    def __init__(self, kb: KichBan, so: int, chu: str = ""):
        self.id = so
        self.kb = kb
        self.chu = chu                  # mã trình duyệt đã bấm chạy (trạm thử: nhiều người cùng xem một tủ)
        self.giai_doan = "chuan-bi"     # chuan-bi (chờ bấm Bắt đầu) → san-sang (đang theo dõi) ; dung | loi
        self.chuan_bi_xong = False      # đã đọc xong tủ / mốc — bấm Bắt đầu được
        self.loi = ""
        self.bat_dau = time.time()
        self.san_sang_luc: float | None = None
        self.locker_id: int | None = None
        self.locker_code = ""
        self.ktv_ten = ""
        self.so_o: int | None = None
        self.moc = 120
        self.o = None
        self.o_ly_do = ""
        self.tung_cho_kiem = False      # ô từng ở "Chờ KTV kiểm tra" trong lượt này (= có phiếu cửa quên đóng)
        self.bao_o_drone = False        # đã báo "ô drone không có phiếu cửa quên đóng" cho lượt này
        self.co_o_nao_mo = False
        self.ma_sai = "".join(random.choice("0123456789") for _ in range(6))
        self.luu_y: list[str] = []
        self.kiem: list[dict] = [{"kq": None, "luc": None} for _ in kb.mong_doi]
        self._cua_cu = None
        self.dong_thoi_gian: list[dict] = []
        self.dang_dung = threading.Event()

    @property
    def slot(self) -> int | None:
        return None if self.so_o is None else self.so_o - 1


class PhienThu:
    def __init__(self, cfg: CauHinh | None = None, cua: CuaO | None = None, api: Api | None = None,
                 xem: XemChung | None = None, tram: bool = False):
        self.cfg = cfg or CauHinh()
        self.api = api or Api(self.cfg.api)
        self.tram = tram                   # True = một tủ của trạm thử trên VM
        self.kiosk_goc = "kiosk/" if tram else "http://127.0.0.1:3002/"
        self._lock = threading.RLock()
        self.nhat_ky: list[dict] = []
        self.cua = cua or CuaO(self.cfg.mqtt, self.ghi, self.cfg.api, xem=xem, bao_co_mat=not tram)
        self._so_luot = 0
        self.luot: Luot | None = None
        self.o_ket: list[dict] = []        # ô tủ đang chọn kẹt "cửa mở" lúc mở công cụ
        self._ma_tu: dict[int, str] = {}   # id tủ → mã tủ (đọc từ API)
        self.ds_tu: list[dict] = []        # mọi tủ trừ tủ thật, cho ô chọn tủ
        self.tu_ao_gan: bool | None = None  # tủ ảo đang chạy đã được admin gán (tủ "Hoạt động") chưa; None = chưa biết
        self.ly_do_ban = ""                # tủ đang chọn không chạy được tủ ảo vì sao
        self.dang_doi_tu = False
        self._kiem_gan_lan = 0
        loi = kiem_hop_le()
        if loi:
            self.ghi("Khai báo tình huống lỗi: " + "; ".join(loi), "loi")
        locker_id = self.cfg.get("locker_id")
        if locker_id is not None:
            try:
                self.cua.chon_tu(locker_id)
            except ValueError as e:
                self.ghi(str(e), "loi")

    # ------------------------------------------------------------------ nhật ký
    def ghi(self, text: str, muc: str = "thong-tin"):
        with self._lock:
            self.nhat_ky.append({"luc": time.time(), "muc": muc, "text": text})
            del self.nhat_ky[:-400]
        if self.tram and muc in ("loi", "canh-bao", "thanh-cong"):
            ma = self.cfg.get("locker_id")
            print(f"[tủ {ma}] {text}", flush=True)  # docker logs

    def _moc_thoi_gian(self, luot: Luot, text: str, loai: str = "su-kien"):
        with self._lock:
            luot.dong_thoi_gian.append({"luc": time.time(), "text": text, "loai": loai})
        self.ghi(text, "thanh-cong" if loai == "dat" else "thong-tin")

    # ------------------------------------------------------------------ chọn tủ
    def chon_tu(self, locker_id) -> str:
        """Người thử chọn tủ ở thanh trên: lưu, dừng lượt đang chạy, bật tủ ảo cho tủ mới (chạy nền)."""
        ma = next((t["code"] for t in self.ds_tu if str(t["id"]) == str(locker_id)), None)
        so = kiem_tu(locker_id, ma)
        if self.luot is not None:
            self._dung_luot(self.luot, "Đổi tủ")
        self.cfg.dat_tu(so)
        with self._lock:
            self.dang_doi_tu = True
            self.ly_do_ban = ""
            self.o_ket = []
        threading.Thread(target=self._chon_tu_nen, args=(so,), daemon=True, name="doi-tu").start()
        return f"Đang chuyển sang tủ {ma or so}…"

    def _chon_tu_nen(self, so: int):
        try:
            self.chon_tu_theo_api(so)
            time.sleep(CHO_TIM_O_KET_GIAY)
            self.tim_o_ket()
        except ValueError as e:
            with self._lock:
                self.ly_do_ban = str(e)
            self.ghi(str(e), "loi")
        finally:
            with self._lock:
                self.dang_doi_tu = False

    def chon_tu_theo_api(self, locker_id, bat_lai: bool = False) -> dict:
        """Theo dõi tủ `locker_id` và chọn chế độ, trả sơ đồ tủ vừa đọc. Tủ thật ⇒ ValueError.

        - Máy khác đang chạy tủ ảo của tủ này (tin "có mặt"), hoặc tủ "Hoạt động" vì bộ điều khiển KHÁC (VD máy giả
          lập demo trên VM) ⇒ "ban": không chạy bộ điều khiển thứ hai.
        - Còn lại ⇒ "tu-ao": chạy phần mềm bộ điều khiển thật (main.py) với phần cứng giả, như một tủ thật.
        """
        locker_id = kiem_tu(locker_id)
        try:
            so_do = self.api.so_do_tu(locker_id) or {}
        except ApiError as e:
            raise ValueError(f"Không đọc được tủ {locker_id}: {e.message}") from None
        ma = so_do.get("code") or ""
        kiem_tu(locker_id, ma)
        if ma:
            self._ma_tu[locker_id] = ma
        self.cua.chon_tu(locker_id, ma)
        if bat_lai:
            self.cua.tu_ao.tat()
        self.cua.cho_ket_noi(8)
        khac = self.cua.co_mat_khac(locker_id)
        # "Hoạt động" có thể chỉ là heartbeat cuối của chính MAC ảo (máy này hay máy khác vừa tắt tủ ảo, máy chủ giữ 150 s)
        cua_minh = ((self.cua.tu_ao.dang_chay and self.cua.tu_ao.locker_id == locker_id)
                    or vua_tat_gan_day(locker_id) or self.cua.tu_ao_vua_tat(locker_id))
        ten = ma or str(locker_id)
        if khac and self.tram:
            che_do = "ban"
            ly_do = (f"Tủ {ten} đang được bảng thử trên một máy cá nhân chạy tủ ảo — trạm thử tự nhận lại tủ khi máy "
                     "đó tắt bảng thử (thử lại mỗi phút).")
        elif khac:
            che_do = "ban"
            ly_do = (f"Tủ {ten} đang được MÁY KHÁC chạy tủ ảo — mỗi tủ chỉ một người thử một lúc. Chọn tủ khác, hoặc "
                     "chờ người kia đóng bảng thử.")
        elif so_do.get("online") is True and not cua_minh and self.tram:
            che_do = "ban"
            ly_do = (f"Tủ {ten} đang có bộ điều khiển khác trả lời (VD máy giả lập cũ vừa tắt — máy chủ còn ghi "
                     "\"Hoạt động\" tới 150 giây). Trạm thử tự thử lại mỗi phút.")
        elif so_do.get("online") is True and not cua_minh:
            che_do = "ban"
            ly_do = (f"Tủ {ten} đang có bộ điều khiển khác trả lời (VD trạm thử kiosk ảo trên VM) — công cụ không "
                     "chạy thêm bộ điều khiển thứ hai. Chọn tủ khác, hoặc thử trên link chung của trạm thử.")
        else:
            che_do, ly_do = "tu-ao", ""
        so_o = max([c.get("boxNumber") or 0 for c in so_do.get("cells") or []] + [1])
        self.cua.dat_che_do(che_do, so_o)
        with self._lock:
            self.ly_do_ban = ly_do
        if ly_do:
            self.ghi(ly_do, "canh-bao")
        if che_do == "tu-ao":
            self._kiem_gan_lan += 1
            threading.Thread(target=self._kiem_gan, args=(locker_id, ma, self._kiem_gan_lan), daemon=True,
                             name="kiem-gan").start()
        else:
            self.tu_ao_gan = None
        return so_do

    def _kiem_gan(self, locker_id: int, ma: str, lan: int):
        """Tủ ảo chạy rồi mà tủ vẫn "Mất kết nối" ⇒ MAC ảo chưa được admin gán vào tủ: báo cách gán."""
        self.tu_ao_gan = None
        han = time.time() + 30
        while time.time() < han and self.cua.hb_minh_luc == 0 and lan == self._kiem_gan_lan:
            time.sleep(1)
        da_bao = False
        while lan == self._kiem_gan_lan and self.cua.tu_ao_chay:
            try:
                online = (self.api.so_do_tu(locker_id) or {}).get("online") is True
            except ApiError:
                online = None
            if online is True and self.tu_ao_gan is not True:
                self.tu_ao_gan = True
                self.ghi(f"Tủ {ma or locker_id} đang \"Hoạt động\" — app đặt đơn, mở ô ở tủ này như tủ thật.",
                         "thanh-cong")
            elif online is False and self.tu_ao_gan is not False:
                self.tu_ao_gan = False
                if not da_bao:
                    da_bao = True
                    self.ghi(f"Tủ {ma or locker_id} chưa gán bộ điều khiển ảo (MAC {self.cua.tu_ao.mac}) nên vẫn "
                             "\"Mất kết nối\": app không cho đặt đơn ở tủ này. Admin gán MỘT lần: web admin › Thiết bị "
                             f"→ bộ điều khiển {self.cua.tu_ao.mac} → Gán vào tủ {ma or locker_id}, bỏ chọn thử mở từng "
                             "ô.", "canh-bao")
            time.sleep(15 if self.tu_ao_gan is None else 60)

    def ma_tu(self, locker_id: int) -> str:
        """Mã tủ (in trên tủ, hiện trên kiosk) — đọc sơ đồ tủ một lần rồi nhớ."""
        locker_id = int(locker_id)
        if locker_id not in self._ma_tu:
            try:
                ma = (self.api.so_do_tu(locker_id) or {}).get("code") or ""
            except ApiError:
                return ""
            if ma:
                self._ma_tu[locker_id] = ma
        return self._ma_tu.get(locker_id, "")

    def _tu(self, locker_id) -> dict | None:
        return next((t for t in self.ds_tu if str(t["id"]) == str(locker_id)), None)

    def doc_cac_tu(self) -> list[dict]:
        """Danh sách tủ cho ô chọn tủ: mọi tủ trừ tủ thật, kèm trạng thái để người thử chọn."""
        try:
            ds = self.api.ds_tu()
        except ApiError as e:
            self.ghi(f"Chưa đọc được danh sách tủ ({e.message}).", "canh-bao")
            return list(self.ds_tu)
        if not isinstance(ds, list):
            return list(self.ds_tu)
        out = loc_ds_tu(ds)
        self.dat_ds_tu(out)
        return list(out)

    def dat_ds_tu(self, ds: list[dict]):
        with self._lock:
            self.ds_tu = list(ds)
            for t in ds:
                if t.get("code"):
                    self._ma_tu[int(t["id"])] = t["code"]

    def tim_o_ket(self) -> list[dict]:
        """Ô mà máy chủ còn ghi "cửa mở" trong khi tủ ảo đang đóng — thường do lần trước công cụ bị tắt ngang."""
        locker_id = self.cfg.get("locker_id")
        if locker_id is None:
            return []
        try:
            so_do = self.api.so_do_tu(locker_id)
        except ApiError:
            return []
        dang_mo = set(self.cua.cua_dang_mo())
        ket = [{"so_o": c.get("boxNumber"), "trang_thai": c.get("status")}
               for c in so_do.get("cells") or []
               if (c.get("doorOpen") or str(c.get("hwState") or "").upper() == "OPEN")
               and str(c.get("cellType") or "").upper() != "DRONE" and c.get("boxNumber") not in dang_mo]
        with self._lock:
            self.o_ket = ket
        return ket

    # ------------------------------------------------------------------ chạy / bắt đầu / dừng
    def chay(self, kich_ban_id: str, chu: str = "") -> Luot:
        kb = tim(kich_ban_id)
        if kb is None:
            raise ValueError(f"Không có tình huống {kich_ban_id}")
        cu = self.luot
        if cu is not None:
            self._dung_luot(cu, ly_do="Chạy tình huống khác")
        with self._lock:
            self._so_luot += 1
            luot = Luot(kb, self._so_luot, str(chu or "")[:40])
            self.luot = luot
        self.ghi(f"▶ {kb.ten}", "tieu-de")
        threading.Thread(target=self._chuan_bi, args=(luot,), daemon=True, name=f"luot-{luot.id}").start()
        return luot

    def _doc_moc(self) -> int:
        try:
            return max(30, _so(_gia_tri(self.api.cai_dat_cong_khai("iot"), KHOA_MOC, 120), 120))
        except ApiError:
            return 120

    def _chuan_bi(self, luot: Luot):
        try:
            locker_id = self.cfg.get("locker_id")
            if locker_id is None:
                raise ValueError("Chưa chọn tủ — chọn tủ ở thanh trên cùng.")
            luot.locker_id = kiem_tu(locker_id)
            luot.locker_code = self.ma_tu(luot.locker_id) or str(luot.locker_id)
            tu = self._tu(luot.locker_id) or {}
            luot.ktv_ten = tu.get("ktv_ten") or ""
            luot.moc = self._doc_moc()
            if self.dang_doi_tu:
                raise ValueError("Tủ đang khởi động — chờ vài giây rồi bấm lại tình huống.")
            if not self.cua.tu_ao_chay:
                raise ValueError(self.ly_do_ban or "Tủ ảo chưa chạy — bấm \"Bật lại tủ ảo\" ở thẻ Cửa ô rồi chạy lại.")
            if tu and not tu.get("nhan_don") and luot.kb.id != "ma-sai":
                luot.luu_y.append(f"Tủ {luot.locker_code} {tu.get('ly_do') or 'không nhận đơn mới'}: app không cho "
                                  "đặt đơn mới ở tủ này — chọn tủ khác (chỉ \"Nhập mã sai\" chạy được ở đây).")
            if self.tu_ao_gan is False:
                luot.luu_y.append("Tủ chưa gán bộ điều khiển ảo nên app ghi \"Mất kết nối\" và không cho đặt đơn — "
                                  "xem dải vàng phía trên.")
        except ValueError as e:
            with self._lock:
                luot.giai_doan = "loi"
                luot.loi = str(e)
            self.ghi(str(e), "loi")
            return
        luot.chuan_bi_xong = True
        if luot.dang_dung.is_set():
            return
        if not luot.kb.chuan_bi:
            self._bat_dau_theo_doi(luot)
        else:
            self.ghi("Làm phần Chuẩn bị (cửa tự đóng như thường) rồi bấm ▶ Bắt đầu.")

    def bat_dau(self) -> str:
        """Người thử đã làm xong phần chuẩn bị: từ giờ ô mở tới là ô của tình huống."""
        luot = self.luot
        if luot is None or luot.giai_doan != "chuan-bi":
            raise ValueError("Không có tình huống nào đang chờ bắt đầu.")
        if not luot.chuan_bi_xong:
            raise ValueError("Đang đọc thông tin tủ — thử lại sau vài giây.")
        self._bat_dau_theo_doi(luot)
        return "Đã bắt đầu — " + mo_ta_cua(luot.kb) + "."

    def _bat_dau_theo_doi(self, luot: Luot):
        kb = luot.kb
        if kb.cua == "giu":
            self.cua.hen_giu()
        elif kb.cua == "dong-sau":
            self.cua.hen_giu(dong_sau=kb.dong_sau, ly_do=f"Đủ {kb.dong_sau} giây — khách quay lại đóng cửa.")
        else:
            self.cua.huy_hen()
        with self._lock:
            luot.san_sang_luc = time.time()
            luot.giai_doan = "san-sang"
        self._moc_thoi_gian(luot, "Bắt đầu: " + mo_ta_cua(kb) + ".", "moc")
        threading.Thread(target=self._theo_doi, args=(luot,), daemon=True, name=f"theo-doi-{luot.id}").start()

    def dung(self):
        luot = self.luot
        if luot is not None:
            self._dung_luot(luot, ly_do="Người thử bấm dừng")

    def _dung_luot(self, luot: Luot, ly_do: str):
        if luot.dang_dung.is_set():
            return
        luot.dang_dung.set()
        self.cua.huy_hen()
        if self.cua.dang_giu():
            self.cua.tha(dong=True)
        with self._lock:
            if luot.giai_doan in ("chuan-bi", "san-sang"):
                luot.giai_doan = "dung"
        self.ghi(f"■ Dừng \"{luot.kb.ten}\" — {ly_do}.")

    # ------------------------------------------------------------------ theo dõi
    def _theo_doi(self, luot: Luot):
        vong = 0
        han = time.time() + GIU_LUOT_PHUT * 60
        while not luot.dang_dung.is_set() and time.time() < han:
            try:
                self._mot_vong(luot)
            except ApiError as e:
                if vong % 5 == 0:
                    self.ghi(f"Đọc trạng thái ô lỗi: {e.message}", "canh-bao")
            except Exception:
                self.ghi("Lỗi theo dõi:\n" + traceback.format_exc(), "loi")
            vong += 1
            luot.dang_dung.wait(2)
        if not luot.dang_dung.is_set():
            self.ghi(f"Đã theo dõi {GIU_LUOT_PHUT} phút — thôi theo dõi lượt này.")
            self._dung_luot(luot, "Hết giờ theo dõi")

    def _mot_vong(self, luot: Luot):
        if luot.so_o is None:
            lan = self.cua.lan_mo_dau(luot.san_sang_luc)
            if lan is not None:
                luot.so_o = lan[0] + 1
                self._moc_thoi_gian(luot, f"Ô #{luot.so_o} mở — tình huống theo dõi ô này.")
        luot.co_o_nao_mo = self.cua.co_o_nao_mo(luot.san_sang_luc)
        if luot.so_o is not None:
            so_do = self.api.so_do_tu(luot.locker_id)
            o = next((c for c in so_do.get("cells") or [] if c.get("boxNumber") == luot.so_o), None)
            if o:
                self._bao_neu_o_drone(luot, o)
                st = o.get("status")
                if st != luot.o:
                    ly_do = o.get("faultReason") or ""
                    self._moc_thoi_gian(luot, f"Ô #{luot.so_o} → {TEN_O.get(st, st)}" + (f" ({ly_do})" if ly_do else ""))
                    luot.o, luot.o_ly_do = st, ly_do
                if st == "PENDING_CHECK":
                    luot.tung_cho_kiem = True
        self._cap_nhat_cua(luot)
        self._cham(luot)

    def _bao_neu_o_drone(self, luot: Luot, o: dict):
        """Máy chủ không mở phiếu "Cửa ô quên đóng" cho ô drone (nắp ô drone do luồng drone tự đóng mở) ⇒ lượt
        "quên đóng" trúng ô drone sẽ không bao giờ có phiếu. Báo ngay một lần để người thử đổi sang ô thường."""
        if luot.kb.cua != "giu" or luot.bao_o_drone or str(o.get("cellType") or "").upper() != "DRONE":
            return
        luot.bao_o_drone = True
        msg = (f"Ô #{luot.so_o} là ô DRONE: máy chủ không mở phiếu \"Cửa ô quên đóng\" cho ô drone (nắp ô drone do "
               "luồng drone tự đóng mở) nên lượt này sẽ không có phiếu. Bấm Đóng cửa rồi Dừng, đặt đơn vào ô "
               "thường (không phải ô drone) và chạy lại.")
        with self._lock:
            luot.luu_y.append(msg)
            luot.dong_thoi_gian.append({"luc": time.time(), "text": msg, "loai": "su-kien"})
        self.ghi(msg, "canh-bao")

    def _cap_nhat_cua(self, luot: Luot):
        if luot.slot is None or luot.san_sang_luc is None:
            return
        mo, _dong, dang_mo = tinh_mo_dong(self.cua.su_kien(luot.slot, luot.san_sang_luc), self.cua.giu_o(luot.slot))
        cu = luot._cua_cu
        moi = (mo is not None, dang_mo)
        if moi != cu:
            if mo is not None and dang_mo and (cu is None or not cu[1]):
                self._moc_thoi_gian(luot, f"Cửa ô #{luot.so_o} MỞ")
            elif mo is not None and not dang_mo:
                self._moc_thoi_gian(luot, f"Cửa ô #{luot.so_o} ĐÓNG")
            luot._cua_cu = moi

    # ------------------------------------------------------------------ chấm
    def nhin(self, luot: Luot) -> Nhin:
        mo = dong = None
        dang_mo = False
        if luot.slot is not None and luot.san_sang_luc is not None:
            mo, dong, dang_mo = tinh_mo_dong(self.cua.su_kien(luot.slot, luot.san_sang_luc),
                                             self.cua.giu_o(luot.slot))
        return Nhin(o=luot.o, cua_mo=dang_mo, mo_luc=mo, dong_luc=dong, tung_cho_kiem=luot.tung_cho_kiem,
                    co_o_nao_mo=luot.co_o_nao_mo, san_sang_luc=luot.san_sang_luc, moc=luot.moc)

    def _cham(self, luot: Luot):
        if luot.giai_doan != "san-sang":
            return
        r = self.nhin(luot)
        for i, k in enumerate(luot.kb.mong_doi):
            st = luot.kiem[i]
            if not k.tu_dong or st["kq"] is not None:
                continue
            try:
                if k.dat(r):
                    st["kq"], st["luc"] = "dat", time.time()
                    self._moc_thoi_gian(luot, "✔ " + self.dien(luot, k.ten), "dat")
                elif k.hong is not None and k.hong(r):
                    st["kq"], st["luc"] = "truot", time.time()
                    self._moc_thoi_gian(luot, "✘ " + self.dien(luot, k.ten), "truot")
                    self.ghi("Kết quả SAI: " + self.dien(luot, k.ten), "loi")
            except Exception:
                self.ghi("Hàm kiểm lỗi:\n" + traceback.format_exc(), "loi")

    def danh_dau(self, chi_so: int, dung: bool | None):
        """Người thử đánh dấu một kết quả tự xem (Đúng / Sai / bỏ đánh dấu)."""
        luot = self.luot
        if luot is None or not (0 <= chi_so < len(luot.kiem)) or luot.kb.mong_doi[chi_so].tu_dong:
            raise ValueError("Không đánh dấu được mục này")
        st = luot.kiem[chi_so]
        st["kq"] = None if dung is None else ("dat" if dung else "truot")
        st["luc"] = time.time() if dung is not None else None

    # ------------------------------------------------------------------ cửa
    def thao_tac_cua(self, viec: str, so_o: int | None = None) -> str:
        if viec == "dong":
            return "Đã đóng cửa." if self.cua.tha(dong=True) else "Không có cửa nào đang được giữ."
        if viec == "dong-o":
            if so_o is None:
                raise ValueError("Thiếu số ô")
            self.cua.dong_o(int(so_o) - 1)
            return f"Đóng cửa ô #{so_o}."
        if viec == "giu":
            if not self.cua.tu_ao_chay:
                raise ValueError("Tủ ảo chưa chạy.")
            self.cua.hen_giu()
            return "Ô nào mở tiếp theo sẽ được GIỮ MỞ tới khi bạn bấm Đóng cửa."
        if viec == "huy-giu":
            self.cua.huy_hen()
            return "Đã huỷ — cửa tự đóng như thường."
        if viec == "bat-tu-ao":
            locker_id = self.cfg.get("locker_id")
            if locker_id is None:
                raise ValueError("Chưa chọn tủ")
            self.chon_tu_theo_api(locker_id, bat_lai=True)
            return "Đã bật lại tủ ảo." if self.cua.tu_ao_chay else (self.ly_do_ban or "Tủ này không chạy tủ ảo được.")
        if viec == "bao-dong":
            if so_o is None:
                raise ValueError("Thiếu số ô")
            self.cua.bao_dong(int(so_o) - 1)
            with self._lock:
                self.o_ket = [c for c in self.o_ket if c["so_o"] != int(so_o)]
            return f"Đã báo đóng cửa ô #{so_o}."
        raise ValueError(f"Không rõ thao tác cửa {viec}")

    # ------------------------------------------------------------------ trạng thái cho giao diện
    def dien(self, luot: Luot, text: str) -> str:
        thay = {
            "{tu}": luot.locker_code or "đang chọn",
            "{o}": str(luot.so_o) if luot.so_o is not None else "?",
            "{moc}": dinh_dang_giay(luot.moc),
            "{ktv}": "KTV phụ trách tủ" + (f" ({luot.ktv_ten})" if luot.ktv_ten else ""),
            "{ma_sai}": luot.ma_sai,
        }
        for k, v in thay.items():
            text = text.replace(k, v)
        return text

    def trang_thai(self) -> dict:
        luot = self.luot
        with self._lock:
            nhat_ky = list(self.nhat_ky[-150:])
        cfg = self.cfg.cong_khai()
        out = {
            "cau_hinh": cfg, "mqtt": self.cua.ket_noi, "nhat_ky": nhat_ky, "kiosk_url": None,
            "o_ket": list(self.o_ket), "luot": None, "bay_gio": time.time(), "tu": list(self.ds_tu),
            "kich_ban": self._kb_tat_ca(), "ly_do_ban": self.ly_do_ban,
            "dang_doi_tu": self.dang_doi_tu,
        }
        locker_id = cfg["locker_id"]
        ma = self._ma_tu.get(locker_id) if isinstance(locker_id, int) else None
        if isinstance(locker_id, int) and not la_tu_that(locker_id, ma):
            if ma:
                out["kiosk_url"] = f"{self.kiosk_goc}?lockerId={locker_id}&lockerCode={quote(ma)}"
            else:
                threading.Thread(target=self.ma_tu, args=(locker_id,), daemon=True).start()
        tu_ao = self.cua.tu_ao
        out["tu_ao"] = {
            "che_do": self.cua.che_do, "chay": self.cua.tu_ao_chay, "mac": tu_ao.mac if self.cua.tu_ao_chay else "",
            "gan": self.tu_ao_gan, "noi": bool(self.cua.hb_minh_luc) and self.cua.tu_ao_chay,
            "cua_mo": self.cua.cua_dang_mo(), "so_o": self.cua.phan_cung.get("so_o") or 0,
            "hen_giu": self.cua.co_hen() is not None, "giu": self.cua.thong_tin_giu(),
            "tu_dong_sau": TU_DONG_SAU_GIAY,
            "log": str(tu_ao.file_log()) if tu_ao.locker_id is not None and not self.tram else "",
        }
        if luot is None:
            return out
        r = self.nhin(luot)
        kb = luot.kb
        out["luot"] = {
            "id": luot.id, "kb": kb.id, "chu": luot.chu, "giai_doan": luot.giai_doan, "loi": luot.loi,
            "chuan_bi_xong": luot.chuan_bi_xong, "bat_dau": luot.bat_dau, "san_sang_luc": luot.san_sang_luc,
            "locker_code": luot.locker_code, "so_o": luot.so_o, "moc": luot.moc, "ktv_ten": luot.ktv_ten,
            "o": luot.o, "ten_o": TEN_O.get(luot.o, luot.o or "—"), "o_ly_do": luot.o_ly_do,
            "cua": {
                "mo": r.cua_mo, "mo_luc": r.mo_luc, "dong_luc": r.dong_luc, "che_do": kb.cua, "dong_sau": kb.dong_sau,
                "mo_ta": mo_ta_cua(kb),
                "phieu_den": (r.mo_luc + luot.moc + TRE_PHIEU_GIAY) if r.mo_luc else None,
            },
            "luu_y": list(luot.luu_y),
            "chuan_bi": [self.dien(luot, b) for b in kb.chuan_bi],
            "buoc": [self.dien(luot, b) for b in kb.buoc],
            "kiem": [{"ten": self.dien(luot, k.ten), "tu_dong": k.tu_dong, "goi_y": self.dien(luot, k.goi_y),
                      "kq": luot.kiem[i]["kq"], "luc": luot.kiem[i]["luc"]} for i, k in enumerate(kb.mong_doi)],
            "dong_thoi_gian": list(luot.dong_thoi_gian),
        }
        return out

    @staticmethod
    def _kb_tat_ca() -> list[dict]:
        return [PhienThu._kb_json(k) for k in KICH_BAN]

    @staticmethod
    def _kb_json(k: KichBan) -> dict:
        return {"id": k.id, "nhom": k.nhom, "ten": k.ten, "tom_tat": k.tom_tat, "thoi_gian": k.thoi_gian,
                "nhan": k.nhan, "cua": k.cua, "co_chuan_bi": bool(k.chuan_bi), "so_kiem": len(k.mong_doi)}

    def tat(self):
        luot = self.luot
        if luot is not None:
            self._dung_luot(luot, "Tắt công cụ")
        self.cua.dong_tat_ca()
