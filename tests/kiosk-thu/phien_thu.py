"""Một lượt thử kiosk: dựng dữ liệu, giữ / thả cửa ô, theo dõi đơn – ô – phiếu – thông báo và tự chấm kết quả.

Chỉ một lượt chạy tại một thời điểm. Mọi gọi API nằm ngoài khoá để giao diện luôn đọc được trạng thái.
"""
from __future__ import annotations

import random
import threading
import time
import traceback

from cau_hinh import CauHinh, chuan_hoa
from cua_o import TU_DONG_SAU_GIAY, CuaO, kiem_tu, la_tu_that
from kich_ban import KICH_BAN, KichBan, kiem_hop_le, tim
from lockr_api import Api, ApiError, TaiKhoan
from tu_ao import vua_tat_gan_day

TB_CUA = "Cửa ô chưa đóng"
KHOA_MOC = "app.iot.door-left-open-alert-seconds"
KHOA_GIA_LAP_TT = "app.payment.simulation-enabled"
QUET_GIAY = 30           # iot-service quét cửa ô mở mỗi 30 giây
TRE_PHIEU_GIAY = 60      # phiếu thường có trong khoảng mốc → mốc + 1 phút (đo thật: ~mốc + 40 giây)
GIU_DON_PHUT = 30        # thôi theo dõi một lượt sau 30 phút

TEN_DON = {
    "INITIALIZED": "Chờ bỏ hàng / cất đồ", "STORING": "Đang trong tủ", "COMPLETED": "Hoàn tất",
    "CANCELLED": "Đã huỷ", "EXPIRED": "Quá hạn", "READY": "Sẵn sàng", "RETURNED": "Đã trả",
}
TEN_O = {
    "AVAILABLE": "Trống", "RESERVED": "Đã giữ chỗ", "OCCUPIED": "Đang dùng", "PENDING_CHECK": "Chờ KTV kiểm tra",
    "FAULT": "Hỏng", "OUT_OF_SERVICE": "Ngưng dùng", "MAINTENANCE": "Bảo trì",
}
LY_DO_KHONG_NHAN_DON = {"MAINTENANCE": "đang bảo trì / ngừng hoạt động", "INSTALLING": "đang lắp đặt",
                       "NO_TECHNICIAN": "chưa có KTV phụ trách"}
GOI_Y_TU_NHIN_PHIEU = ("KTV phụ trách tủ chưa có tài khoản trong ⚙ Cài đặt nên công cụ không thấy phiếu: xem trên app "
                       "KTV / web admin rồi bấm Đúng / Sai.")
TEN_PHIEU = {"OPEN": "Chờ KTV nhận", "IN_PROGRESS": "KTV đang xử lý", "RESOLVED": "Đã hoàn tất",
             "CLOSED": "Đã đóng", "REJECTED": "Từ chối"}


class LoiChuanBi(Exception):
    pass


def _gia_tri(cai_dat: dict, khoa: str, mac_dinh):
    if isinstance(cai_dat, dict) and khoa in cai_dat and cai_dat[khoa] is not None:
        return cai_dat[khoa]
    return mac_dinh


def _so(v, mac_dinh: int) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return mac_dinh


def _dung(v) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes", "on")


def dinh_dang_giay(giay: float | None) -> str:
    if giay is None:
        return "—"
    giay = max(0, int(giay))
    phut, s = divmod(giay, 60)
    if phut and s:
        return f"{phut} phút {s} giây"
    return f"{phut} phút" if phut else f"{s} giây"


class Nhin:
    """Ảnh chụp trạng thái một lượt — đầu vào cho các hàm kiểm trong kich_ban.py."""

    def __init__(self, **kw):
        self.bay_gio = time.time()
        self.don = kw.get("don")
        self.o = kw.get("o")
        self.cua_mo = bool(kw.get("cua_mo"))
        self.mo_luc = kw.get("mo_luc")
        self.dong_luc = kw.get("dong_luc")
        self.da_mo = self.mo_luc is not None
        self.phieu = kw.get("phieu")
        self.phieu_xong = bool(kw.get("phieu_xong"))
        self.kh_tb = kw.get("kh_tb") or []
        self.ktv_tb = kw.get("ktv_tb") or []
        self.chan_khi_cua_mo = kw.get("chan_khi_cua_mo")
        self.ma_nhan = kw.get("ma_nhan")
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
    """Từ chuỗi tin cửa (cũ → mới) của một ô: (lúc mở lần đầu, lúc đóng gần nhất nếu đang đóng, đang mở?).

    Tin "đã đóng" của máy giả lập lọt qua lúc công cụ giữ cửa (ngay sau đó có tin "mở" lại) không tính là đóng.
    """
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
    def __init__(self, kb: KichBan, so: int):
        self.id = so
        self.kb = kb
        self.giai_doan = "chuan-bi"     # chuan-bi → san-sang | loi ; dung khi người thử bấm dừng / chạy lượt khác
        self.loi = ""
        self.bat_dau = time.time()
        self.san_sang_luc: float | None = None
        self.tien_do: list[str] = []
        self.locker_id: int | None = None
        self.locker_code = ""
        self.box_id: int | None = None
        self.so_o: int | None = None
        self.order_id: int | None = None
        self.order_code = ""
        self.loai = ""                  # gui | thue | ""
        self.ma = {"ma_gui": "", "ma_nhan": "", "ma_thue": "", "ma_sai": ""}
        self.moc = 120
        self.don = None
        self.o = None
        self.o_ly_do = ""
        self.cua_layout = None
        self.phieu: dict | None = None
        self.phieu_ktv = ""             # email KTV thấy phiếu
        self.luu_y: list[str] = []      # điều người thử cần biết trước khi làm
        self.huong_dan_dat: list[str] = []  # chế độ "tự đặt trên app": người thử làm gì để có đơn
        self.ktv_ngoai = False          # KTV phụ trách tủ không có tài khoản trong cài đặt ⇒ phiếu "tự nhìn"
        self.ktv_ten = ""               # tên KTV phụ trách tủ (đọc từ API)
        self.phieu_xong = False
        self.phieu_ids_truoc: set | None = None
        self.tb_truoc: dict[str, set] = {}  # id thông báo đã có lúc bắt đầu (id dữ liệu demo seed cao hơn id mới)
        self.kh_tb: list = []
        self.ktv_tb: list = []
        self.chan_khi_cua_mo = None
        self.co_o_nao_mo = False
        self.kiem: list[dict] = [{"kq": None, "luc": None} for _ in kb.mong_doi]
        self._cua_cu = None
        self.dong_thoi_gian: list[dict] = []
        self.dang_dung = threading.Event()

    @property
    def slot(self) -> int | None:
        return None if self.so_o is None else self.so_o - 1


class PhienThu:
    def __init__(self, cfg: CauHinh | None = None, cua: CuaO | None = None, api: Api | None = None):
        self.cfg = cfg or CauHinh()
        self.api = api or Api(self.cfg.api)
        self._lock = threading.RLock()
        self.nhat_ky: list[dict] = []
        self.cua = cua or CuaO(self.cfg.mqtt, self.ghi, self.cfg.api)
        self._tk: dict[str, TaiKhoan] = {}
        self._so_luot = 0
        self.luot: Luot | None = None
        self.don_da_tao: list[dict] = []   # {order_id, loai, chu, ma, nguoi_nhan, locker_id, box_id, kb}
        self.phieu_da_tao: list[dict] = []  # {id, ktv} — phiếu "Cửa ô quên đóng" các lượt thử đã gây ra
        self._o_vua_don: dict = {}          # box_id → lúc công cụ vừa mở ô đó để dọn (cửa còn đang đóng dần)
        self.o_ket: list[dict] = []        # ô tủ đang chọn kẹt "cửa mở" lúc mở công cụ
        self._ma_tu: dict[int, str] = {}   # id tủ → mã tủ (đọc từ API)
        self.ds_tu: list[dict] = []        # tủ ảo cho ⚙ Cài đặt (mọi tủ trừ tủ thật), đọc từ API
        self._id_ktv: set[int] = set()     # mã người dùng của các tài khoản KTV trong cài đặt
        self._dn_hong: dict[str, str] = {}  # tài khoản đăng nhập hỏng → lý do (không thử lại tới khi đổi cài đặt)
        self.tu_ao_gan: bool | None = None  # tủ ảo đang chạy đã được admin gán (tủ "Hoạt động") chưa; None = chưa biết
        self._kiem_gan_lan = 0
        loi = kiem_hop_le()
        if loi:
            self.ghi("Khai báo tình huống lỗi: " + "; ".join(loi), "loi")
        try:
            self.cua.chon_tu(self.cfg.get("locker_id"))
        except ValueError as e:
            self.ghi(str(e), "loi")

    # ------------------------------------------------------------------ nhật ký
    def ghi(self, text: str, muc: str = "thong-tin"):
        with self._lock:
            self.nhat_ky.append({"luc": time.time(), "muc": muc, "text": text})
            del self.nhat_ky[:-400]

    def _moc_thoi_gian(self, luot: Luot, text: str, loai: str = "su-kien"):
        with self._lock:
            luot.dong_thoi_gian.append({"luc": time.time(), "text": text, "loai": loai})
        self.ghi(text, "thanh-cong" if loai == "dat" else "thong-tin")

    def _tien_do(self, luot: Luot, text: str):
        with self._lock:
            luot.tien_do.append(text)
        self.ghi(text)

    # ------------------------------------------------------------------ tài khoản
    def tai_khoan(self, email: str) -> TaiKhoan:
        """Tài khoản đã đăng nhập. Đăng nhập hỏng (sai mật khẩu…) thì nhớ lại, KHÔNG thử lại tới khi đổi cài đặt —
        vòng theo dõi gọi vài giây một lần, thử lại liên tục có thể làm tài khoản thật bị khoá."""
        email = chuan_hoa(email)
        with self._lock:
            hong = self._dn_hong.get(email)
            tk = self._tk.get(email)
            if tk is None:
                tk = TaiKhoan(self.api, email, lambda e=email: self.cfg.mat_khau(e))
                self._tk[email] = tk
        if hong:
            raise ApiError(0, "LOGIN_SKIPPED", hong)
        if not tk.token:
            try:
                tk.dang_nhap()
            except ApiError as e:
                if e.status == 0 and e.code != "NO_PASSWORD":
                    raise  # mất mạng: lần sau thử lại
                with self._lock:
                    self._dn_hong[email] = e.message
                self.ghi(f"Không đăng nhập được {email}: {e.message} — bỏ qua tài khoản này tới khi sửa ⚙ Cài đặt.",
                         "canh-bao")
                raise
        return tk

    def doi_cau_hinh(self, moi: dict) -> list[str]:
        doi_tu = "locker_id" in moi and str(moi["locker_id"]) != str(self.cfg.get("locker_id"))
        if doi_tu:
            try:
                kiem_tu(moi["locker_id"], next((t["code"] for t in self.ds_tu
                                                if str(t["id"]) == str(moi["locker_id"])), None))
            except ValueError as e:
                return [str(e)]
            if self.don_da_tao or self.phieu_da_tao:
                # Dọn ở tủ cũ trước khi đổi: tủ ảo của tủ cũ sắp tắt, đơn dở ở đó không ai mở cửa được nữa.
                self.ghi("Đổi tủ — dọn đơn / phiếu thử còn dở ở tủ cũ trước.")
                for k in self.don_dep():
                    self.ghi(k)
        loi = self.cfg.cap_nhat(moi)
        if loi:
            return loi
        with self._lock:
            self._tk.clear()  # mật khẩu / tài khoản có thể đã đổi
            self._dn_hong.clear()
            self._id_ktv = set()
        if "locker_id" in moi:
            try:
                self.chon_tu_theo_api(self.cfg.get("locker_id"))
            except ValueError as e:
                return [str(e)]
        self.ghi("Đã lưu cài đặt.", "thanh-cong")
        if moi.get("mat_khau") or moi.get("mat_khau_rieng") or "ktv" in moi:
            threading.Thread(target=self.doc_cac_tu, daemon=True).start()  # "KTV có trong cài đặt" cần đăng nhập KTV
        return []

    def thu_dang_nhap(self) -> list[dict]:
        """Đăng nhập thử mọi tài khoản trong cài đặt (nút "Kiểm tra tài khoản")."""
        kq = []
        with self._lock:
            self._tk.clear()
            self._dn_hong.clear()
            self._id_ktv = set()
        for email in self.cfg.cac_tai_khoan():
            try:
                tk = self.tai_khoan(email)
                try:
                    hs = tk.ho_so()
                except ApiError:
                    hs = {}
                kq.append({"email": email, "ok": True, "user_id": tk.user_id, "ten": hs.get("fullName") or "",
                           "vai_tro": sorted(hs.get("roles") or [])})
            except ApiError as e:
                kq.append({"email": email, "ok": False, "loi": e.message})
        threading.Thread(target=self.doc_cac_tu, daemon=True).start()
        return kq

    # ------------------------------------------------------------------ chạy / dừng
    def chay(self, kich_ban_id: str) -> Luot:
        kb = tim(kich_ban_id)
        if kb is None:
            raise ValueError(f"Không có tình huống {kich_ban_id}")
        cu = self.luot
        if cu is not None:
            self._dung_luot(cu, ly_do="Chạy tình huống khác")
        with self._lock:
            self._so_luot += 1
            luot = Luot(kb, self._so_luot)
            self.luot = luot
        self.ghi(f"▶ Bắt đầu: {kb.ten}", "tieu-de")
        threading.Thread(target=self._chay_luot, args=(luot, cu), daemon=True, name=f"luot-{luot.id}").start()
        return luot

    def dung(self):
        luot = self.luot
        if luot is not None:
            self._dung_luot(luot, ly_do="Người thử bấm dừng")

    def _dung_luot(self, luot: Luot, ly_do: str):
        if luot.dang_dung.is_set():
            return
        luot.dang_dung.set()
        if self.cua.dang_giu():
            self.cua.tha(dong=True)
        self.cua.dat_tu_dong(None)   # hết lượt: cửa tủ ảo chờ người thử tự bấm Đóng cửa
        with self._lock:
            if luot.giai_doan in ("chuan-bi", "san-sang"):
                luot.giai_doan = "dung"
        self.ghi(f"■ Dừng lượt \"{luot.kb.ten}\" — {ly_do}.")

    def _chay_luot(self, luot: Luot, cu: Luot | None):
        try:
            if cu is not None:
                self._don_luot_cu(cu)
            self.cua.dat_tu_dong(TU_DONG_SAU_GIAY)   # trong lượt: cửa tự đóng như khách (trừ ô công cụ giữ mở)
            self._chuan_bi(luot)
            if luot.dang_dung.is_set():
                return
            self._bat_dau_theo_doi(luot)
        except (LoiChuanBi, ApiError, ValueError) as e:
            msg = e.message if isinstance(e, ApiError) else str(e)
            if isinstance(e, ApiError) and e.code and e.code not in msg:
                msg = f"{msg} ({e.code})"
            with self._lock:
                luot.giai_doan = "loi"
                luot.loi = msg
            self.cua.dat_tu_dong(None)
            self.ghi(f"Không dựng được dữ liệu: {msg}", "loi")
        except Exception as e:  # lỗi lập trình — ghi đủ để sửa
            with self._lock:
                luot.giai_doan = "loi"
                luot.loi = f"Lỗi công cụ: {e}"
            self.ghi("Lỗi công cụ:\n" + traceback.format_exc(), "loi")

    # ------------------------------------------------------------------ dựng dữ liệu
    def _doc_moc(self) -> int:
        try:
            return max(30, _so(_gia_tri(self.api.cai_dat_cong_khai("iot"), KHOA_MOC, 120), 120))
        except ApiError:
            return 120

    @staticmethod
    def ma_sai() -> str:
        return "".join(random.choice("0123456789") for _ in range(6))

    def _chon_o(self, so_do: dict) -> dict:
        cells = so_do.get("cells") or []
        vua_don = {k for k, luc in self._o_vua_don.items() if time.time() - luc < 20}
        ung_vien = [c for c in cells
                    if c.get("id") not in vua_don
                    and str(c.get("cellType") or "").upper() == "STANDARD"
                    and str(c.get("status") or "").upper() == "AVAILABLE"
                    and c.get("active") is not False
                    and not c.get("doorOpen")
                    and str(c.get("hwState") or "").upper() != "OPEN"]
        if not any(str(c.get("cellType") or "").upper() == "STANDARD" for c in cells):
            raise LoiChuanBi("Tủ này không có ô THƯỜNG nào (chỉ có ô drone / ô lớn) — chọn tủ khác trong ⚙ Cài đặt.")
        if not ung_vien:
            raise LoiChuanBi("Tủ không còn ô THƯỜNG nào trống và đang đóng cửa. Bấm \"Dọn đơn thử\", hoặc nhờ KTV "
                             "hoàn tất các phiếu \"Cửa ô quên đóng\" còn mở, rồi chạy lại.")
        return sorted(ung_vien, key=lambda c: c.get("boxNumber") or 0)[0]

    def _chuan_bi(self, luot: Luot):
        kb = luot.kb
        try:
            luot.locker_id = kiem_tu(self.cfg.get("locker_id"))
            so_do = self.chon_tu_theo_api(luot.locker_id)
        except ValueError as e:
            raise LoiChuanBi(str(e)) from None
        luot.locker_code = so_do.get("code") or self.ma_tu(luot.locker_id)
        ten_tu = luot.locker_code or str(luot.locker_id)
        if self.cua.che_do == "xem":
            raise LoiChuanBi(f"Tủ {ten_tu} đang được MÁY KHÁC chạy tủ ảo — mỗi tủ chỉ một người thử một lúc. Chọn tủ "
                             "khác trong ⚙ Cài đặt.")
        if self.cua.che_do == "tu-ao":
            if not self.cua.tu_ao_chay:
                raise LoiChuanBi("Bộ điều khiển tủ ảo chưa chạy — bấm \"Bật lại tủ ảo\" rồi chạy lại.")
            self._tien_do(luot, f"Tủ {ten_tu}: tủ ảo đang chạy phần mềm bộ điều khiển thật (chỉ phần cứng giả).")
        else:
            self._tien_do(luot, f"Tủ {ten_tu} đang có bộ điều khiển khác (máy giả lập trên VM) — công cụ chỉ giữ cửa "
                                "khi cần.")
        luot.moc = self._doc_moc()
        self._tien_do(luot, f"Mốc \"Báo cửa ô quên đóng sau\" hiện là {dinh_dang_giay(luot.moc)}.")
        luot.ktv_ngoai = self.ktv_tu_trong_cai_dat(luot.locker_id) is not True
        luot.ktv_ten = (self._tu(luot.locker_id) or {}).get("ktv_ten") or ""
        if luot.ktv_ngoai and any(k.ve_phieu for k in kb.mong_doi):
            self._them_luu_y(luot, f"KTV phụ trách tủ{' (' + luot.ktv_ten + ')' if luot.ktv_ten else ''} chưa có tài "
                                   "khoản trong ⚙ Cài đặt. Phiếu \"Cửa ô quên đóng\" và thông báo vẫn tới KTV đó như "
                                   "vận hành thật, họ xử lý trên app KTV. Công cụ không thấy phiếu nên các mục kiểm về "
                                   "phiếu chuyển sang Tự nhìn. Muốn công cụ tự theo dõi và hoàn tất phiếu: thêm tài "
                                   "khoản KTV đó vào ⚙ Cài đặt.")
        if kb.chuan_bi != "khong" and so_do.get("acceptingOrders") is False:
            ly_do = LY_DO_KHONG_NHAN_DON.get(str(so_do.get("orderPauseReason") or "").upper(), "không nhận đơn mới")
            raise LoiChuanBi(f"Tủ {ten_tu} {ly_do} nên không tạo được đơn thử — chọn tủ khác trong ⚙ Cài đặt.")

        if kb.chuan_bi == "khong":
            luot.ma["ma_sai"] = self.ma_sai()
            self._tien_do(luot, "Không cần dựng dữ liệu.")
            return

        can = [self.cfg.get("nguoi_gui")] + ([self.cfg.get("nguoi_nhan")] if kb.chuan_bi.startswith("gui") else [])
        thieu = self.cfg.thieu_mat_khau(can)
        if thieu:
            raise LoiChuanBi("Chưa có mật khẩu cho " + ", ".join(thieu) + " — bấm ⚙ Cài đặt để nhập (chỉ lưu trên "
                             "máy này).")
        if self.cfg.get("chuan_bi_don") != "tao-giup":
            self._chuan_bi_tu_dat(luot, so_do)
            return
        if not _dung(_gia_tri(self.api.cai_dat_cong_khai("payment"), KHOA_GIA_LAP_TT, False)):
            raise LoiChuanBi("Admin đang TẮT \"giả lập thanh toán\" nên công cụ không tự thanh toán đơn được.")

        o = self._chon_o(so_do)
        luot.box_id, luot.so_o = o["id"], o["boxNumber"]
        self._tien_do(luot, f"Chọn ô #{luot.so_o} (ô thường, đang trống, cửa đóng).")

        chu = self.tai_khoan(self.cfg.get("nguoi_gui"))
        ghi_chu = f"[Thử kiosk] {kb.ten}"
        gui = kb.chuan_bi.startswith("gui")
        luot.loai = "gui" if gui else "thue"
        nguoi_nhan = None
        if gui:
            nguoi_nhan = self.tai_khoan(self.cfg.get("nguoi_nhan"))
            if nguoi_nhan.user_id is not None and nguoi_nhan.user_id == chu.user_id:
                raise LoiChuanBi("Người gửi và người nhận đang là CÙNG một tài khoản — hệ thống cấm tự gửi cho mình. "
                                 "Đổi người nhận trong ⚙ Cài đặt.")
            hs = nguoi_nhan.ho_so()
            email_nhan = hs.get("email") or (nguoi_nhan.email if "@" in nguoi_nhan.email else "")
            if not email_nhan:
                raise LoiChuanBi(f"Tài khoản người nhận {nguoi_nhan.email} chưa có email — Lock.R gửi mã lấy hàng qua "
                                 "email nên cần email người nhận. Thêm email cho tài khoản đó hoặc chọn người nhận khác.")
            don = chu.tao_don_gui(luot.locker_id, luot.box_id, email_nhan, ghi_chu,
                                  hs.get("phoneNumber"), hs.get("fullName")) or {}
        else:
            try:
                so_gio = max(1, _so(_gia_tri(self.api.cai_dat_cong_khai("order"), "app.order.rental-min-hours", 1), 1))
            except ApiError:
                so_gio = 1
            don = chu.tao_don_thue(luot.locker_id, luot.box_id, so_gio, ghi_chu) or {}
        luot.order_id = don.get("id")
        luot.order_code = don.get("orderCode") or ""
        if luot.order_id is None:
            raise LoiChuanBi("Tạo đơn không trả mã đơn.")
        ban_ghi = {"order_id": luot.order_id, "loai": luot.loai, "chu": chu.email,
                   "nguoi_nhan": nguoi_nhan.email if nguoi_nhan else "", "locker_id": luot.locker_id,
                   "box_id": luot.box_id, "kb": kb.ten, "ma": ""}
        with self._lock:
            self.don_da_tao.append(ban_ghi)
        self._tien_do(luot, f"Tạo đơn {'gửi hàng' if gui else 'thuê ô'} {luot.order_code or luot.order_id}.")
        try:
            chu.thanh_toan_gia_lap(luot.order_id)
        except ApiError as e:
            if e.code != "PAYMENT_SIMULATION_NOT_ALLOWED":
                raise
            raise LoiChuanBi(f"{e.message}. Tài khoản {chu.email} cần được admin thêm vào danh sách đó — hoặc dùng "
                             "tài khoản demo làm người gửi / người thuê. Đơn vừa tạo sẽ được huỷ khi dọn.") from e
        pin = ""
        for _ in range(8):
            don = chu.don(luot.order_id)
            pin = don.get("pinCode") or ""
            if pin and str(don.get("paymentStatus") or "").upper() in ("PAID", ""):
                break
            time.sleep(1)
        if not pin:
            raise LoiChuanBi("Đơn đã thanh toán giả lập nhưng chưa có mã mở ô.")
        luot.don = don.get("status")
        ban_ghi["ma"] = pin
        luot.ma["ma_gui" if gui else "ma_thue"] = pin
        self._tien_do(luot, "Thanh toán giả lập xong — đã có mã mở ô.")

        if kb.chuan_bi in ("gui-trong-tu", "thue-dang-thue"):
            self._tu_bo_hang(luot, pin)
            if gui:
                ma_nhan = self._doc_ma_nhan(luot, nguoi_nhan)
                if not ma_nhan:
                    raise LoiChuanBi("Người nhận chưa thấy mã lấy hàng.")
                ban_ghi["ma"] = ma_nhan

    def _chuan_bi_tu_dat(self, luot: Luot, so_do: dict):
        """Người thử tự đặt đơn trên app / web như khách thật; công cụ chỉ tìm đơn mới đó rồi theo dõi."""
        kb = luot.kb
        gui = kb.chuan_bi.startswith("gui")
        luot.loai = "gui" if gui else "thue"
        bo_vao = kb.chuan_bi in ("gui-trong-tu", "thue-dang-thue")
        chu = self.tai_khoan(self.cfg.get("nguoi_gui"))
        nguoi_nhan = self.tai_khoan(self.cfg.get("nguoi_nhan")) if gui else None
        ten_tu = luot.locker_code or str(luot.locker_id)
        hd = [f"Mở app Lock.R (hoặc web), đăng nhập **{chu.email}**."]
        if gui:
            hd.append(f"**Gửi hàng** → chọn tủ **{ten_tu}** → người nhận **{nguoi_nhan.email}** → thanh toán.")
        else:
            hd.append(f"**Thuê ô** → chọn tủ **{ten_tu}** → thanh toán.")
        if bo_vao:
            hd.append("Trên kiosk bên cạnh gõ mã " + ("gửi hàng" if gui else "thuê") + " trong app, "
                      + ("bỏ hàng" if gui else "cất đồ") + " rồi đóng cửa (cửa tự đóng sau vài giây, hoặc bấm "
                      "**Đóng cửa** ở mục Cửa ô).")
        with self._lock:
            luot.huong_dan_dat = hd
        try:
            truoc = {d.get("id") for d in chu.don_cua_toi()}
        except ApiError as e:
            raise LoiChuanBi(f"Không đọc được đơn của {chu.email}: {e.message}") from None
        self._tien_do(luot, "Chờ bạn tự đặt đơn trên app (công cụ không tạo đơn, không thanh toán thay).")
        loai = "SEND" if gui else "RENTAL"
        han = time.time() + 30 * 60
        don = None
        while don is None:
            if luot.dang_dung.wait(3):
                return
            if time.time() > han:
                raise LoiChuanBi("Quá 30 phút chưa thấy đơn mới ở tủ này — bấm chạy lại khi sẵn sàng.")
            try:
                ds = chu.don_cua_toi()
            except ApiError:
                continue
            moi = [d for d in ds if d.get("id") not in truoc and str(d.get("type") or "").upper() == loai
                   and str(d.get("lockerId")) == str(luot.locker_id)]
            if moi:
                don = max(moi, key=lambda d: d.get("id") or 0)
        luot.order_id = don.get("id")
        luot.order_code = don.get("orderCode") or ""
        luot.box_id = don.get("sendBoxId") or don.get("receiveBoxId")
        o = next((c for c in so_do.get("cells") or [] if c.get("id") == luot.box_id), None)
        luot.so_o = (o or {}).get("boxNumber")
        ban_ghi = {"order_id": luot.order_id, "loai": luot.loai, "chu": chu.email,
                   "nguoi_nhan": nguoi_nhan.email if nguoi_nhan else "", "locker_id": luot.locker_id,
                   "box_id": luot.box_id, "kb": kb.ten, "ma": "", "tu_dat": True}
        with self._lock:
            self.don_da_tao.append(ban_ghi)
        self._tien_do(luot, f"Thấy đơn {luot.order_code or luot.order_id} ở ô #{luot.so_o or '?'} — chờ "
                            + ("bỏ hàng vào tủ." if bo_vao else "thanh toán xong."))
        pin, st = "", ""
        while True:
            if luot.dang_dung.wait(3):
                return
            if time.time() > han:
                raise LoiChuanBi("Quá 30 phút đơn chưa tới bước cần — bấm chạy lại khi sẵn sàng.")
            try:
                d = chu.don(luot.order_id)
            except ApiError:
                continue
            st = str(d.get("status") or "").upper()
            pin = d.get("pinCode") or pin
            if st in ("CANCELLED", "CANCELED", "EXPIRED", "REFUNDED"):
                raise LoiChuanBi(f"Đơn {luot.order_code or luot.order_id} đã {st} — đặt đơn khác rồi chạy lại.")
            if (st == "STORING") if bo_vao else (pin and st != "STORING"):
                break
        luot.don = st
        if pin:
            luot.ma["ma_gui" if gui else "ma_thue"] = pin
            ban_ghi["ma"] = pin
        if bo_vao and gui:
            ma_nhan = self._doc_ma_nhan(luot, nguoi_nhan)
            if not ma_nhan:
                raise LoiChuanBi("Người nhận chưa thấy mã lấy hàng.")
            ban_ghi["ma"] = ma_nhan
        self._tien_do(luot, "Đơn đã sẵn sàng cho tình huống này.")

    def _tu_bo_hang(self, luot: Luot, pin: str):
        self._tien_do(luot, f"Công cụ tự mở ô #{luot.so_o} và {'bỏ hàng' if luot.loai == 'gui' else 'cất đồ'} giúp…")
        t0 = time.time()
        res = self.api.mo_bang_ma(luot.locker_id, pin)
        if not res.get("accepted"):
            raise LoiChuanBi(f"Mở ô bằng mã không được: {res.get('message') or res}")
        res = self.api.xac_nhan_bo_hang_bang_ma(luot.locker_id, pin)
        if not res.get("accepted"):
            raise LoiChuanBi(f"Xác nhận bỏ hàng không được: {res.get('message') or res}")
        if self.cua.tu_ao_chay and luot.slot is not None:
            time.sleep(1.5)
            self.cua.dong_o(luot.slot, luot.box_id)   # bỏ hàng xong thì đóng cửa như khách
        # Chờ máy giả lập đóng cửa (≈ 6 giây) để lượt thử bắt đầu với cửa đóng.
        han = time.time() + 25
        while time.time() < han and not luot.dang_dung.is_set():
            mo, dong, dang_mo = tinh_mo_dong(self.cua.su_kien(luot.slot, t0), False)
            if mo is not None and not dang_mo:
                break
            time.sleep(0.5)
        else:
            self.ghi("Chưa thấy tin \"cửa đã đóng\" sau khi tự bỏ hàng — vẫn tiếp tục.", "canh-bao")
        self._tien_do(luot, f"Ô #{luot.so_o} đã có đồ, cửa đã đóng.")

    def _doc_ma_nhan(self, luot: Luot, nguoi_nhan: TaiKhoan | None) -> str:
        if nguoi_nhan is None:
            return ""
        for _ in range(8):
            try:
                ma = (nguoi_nhan.don_nhan(luot.order_id) or {}).get("pickupPin") or ""
            except ApiError:
                ma = ""
            if ma:
                with self._lock:
                    luot.ma["ma_nhan"] = ma
                return ma
            time.sleep(1)
        return ""

    # ------------------------------------------------------------------ bắt đầu theo dõi
    def _bat_dau_theo_doi(self, luot: Luot):
        kb = luot.kb
        # Mốc so sánh: phiếu và thông báo CÓ SẴN trước lượt này không tính.
        luot.phieu_ids_truoc = self._ds_phieu_hien_co()
        for email in self._tk_theo_doi_tb(luot):
            luot.tb_truoc[email] = self._tb_hien_co(email)
        self._doc_dau(luot)
        if kb.cua in ("giu", "dong-sau") and luot.slot is not None:
            self.cua.giu(luot.slot, luot.box_id,
                         dong_sau=kb.dong_sau if kb.cua == "dong-sau" else None,
                         ly_do_het_gio=(f"Đủ {kb.dong_sau} giây — khách quay lại đóng cửa ô #{luot.so_o}."
                                        if kb.cua == "dong-sau" else None))
        with self._lock:
            luot.san_sang_luc = time.time()
            luot.giai_doan = "san-sang"
        self._moc_thoi_gian(luot, "Dữ liệu đã sẵn sàng — làm theo các bước trên kiosk.", "moc")
        threading.Thread(target=self._theo_doi, args=(luot,), daemon=True, name=f"theo-doi-{luot.id}").start()

    def _doc_dau(self, luot: Luot):
        """Đọc trạng thái đơn / ô lúc sẵn sàng (không ghi vào diễn biến) — diễn biến chỉ có thay đổi do người thử."""
        try:
            if luot.order_id is not None:
                luot.don = (self.tai_khoan(self.cfg.get("nguoi_gui")).don(luot.order_id) or {}).get("status") or luot.don
            if luot.box_id is not None:
                o = next((c for c in self.api.so_do_tu(luot.locker_id).get("cells") or [] if c.get("id") == luot.box_id), None)
                if o:
                    luot.o, luot.o_ly_do = o.get("status"), o.get("faultReason") or ""
        except ApiError:
            pass

    def _ten_don(self, luot: Luot) -> str:
        if luot.loai == "thue" and luot.don == "STORING":
            return "Đang thuê"
        if luot.loai == "thue" and luot.don == "INITIALIZED":
            return "Chờ cất đồ lần đầu"
        if luot.loai == "gui" and luot.don == "INITIALIZED":
            return "Chờ người gửi bỏ hàng"
        return TEN_DON.get(luot.don, luot.don or "—")

    def _tk_theo_doi_tb(self, luot: Luot) -> list[str]:
        ds = list(self.cfg.get("ktv"))
        if luot.loai:
            ds.insert(0, self.cfg.get("nguoi_gui"))
        return ds

    def _tb_hien_co(self, email: str) -> set:
        try:
            ds = self.tai_khoan(email).thong_bao() or []
        except ApiError:
            return set()
        return {t.get("id") for t in ds if isinstance(t, dict)}

    def _ds_phieu_hien_co(self) -> set:
        ids = set()
        for email in self.cfg.get("ktv"):
            try:
                for p in self.tai_khoan(email).phieu_ktv() or []:
                    ids.add(p.get("id"))
            except ApiError as e:
                self.ghi(f"{email}: chưa đọc được phiếu ({e.message}).", "canh-bao")
        return ids

    # ------------------------------------------------------------------ vòng theo dõi
    def _theo_doi(self, luot: Luot):
        vong = 0
        han = time.time() + GIU_DON_PHUT * 60
        while not luot.dang_dung.is_set() and time.time() < han:
            try:
                self._mot_vong(luot, vong)
            except ApiError as e:
                if vong % 5 == 0:
                    self.ghi(f"Đọc trạng thái lỗi: {e.message}", "canh-bao")
            except Exception:
                self.ghi("Lỗi theo dõi:\n" + traceback.format_exc(), "loi")
            vong += 1
            luot.dang_dung.wait(2)
        if not luot.dang_dung.is_set():
            self.ghi(f"Đã theo dõi {GIU_DON_PHUT} phút — thôi theo dõi lượt này.")
            self._dung_luot(luot, "Hết giờ theo dõi")

    def _mot_vong(self, luot: Luot, vong: int):
        kb = luot.kb
        # Đơn
        if luot.order_id is not None:
            don = self.tai_khoan(self.cfg.get("nguoi_gui")).don(luot.order_id) or {}
            trang_thai = don.get("status")
            if trang_thai and trang_thai != luot.don:
                luot.don = trang_thai
                self._moc_thoi_gian(luot, f"Đơn → {self._ten_don(luot)}")
            if luot.loai == "gui" and trang_thai == "STORING" and not luot.ma["ma_nhan"]:
                nhan = self.tai_khoan(self.cfg.get("nguoi_nhan"))
                if self._doc_ma_nhan(luot, nhan):
                    self._moc_thoi_gian(luot, "Người nhận đã có mã lấy hàng.")
        # Ô
        if luot.box_id is not None:
            so_do = self.api.so_do_tu(luot.locker_id)
            o = next((c for c in so_do.get("cells") or [] if c.get("id") == luot.box_id), None)
            if o:
                st = o.get("status")
                if st != luot.o:
                    ly_do = o.get("faultReason") or ""
                    self._moc_thoi_gian(luot, f"Ô #{luot.so_o} → {TEN_O.get(st, st)}" + (f" ({ly_do})" if ly_do else ""))
                    luot.o, luot.o_ly_do = st, ly_do
                luot.cua_layout = bool(o.get("doorOpen")) or str(o.get("hwState") or "").upper() == "OPEN"
        # Cửa: báo mốc mở / đóng
        self._cap_nhat_cua(luot)
        # Phiếu: tìm 4 giây một lần; có rồi thì đọc lại phiếu đó
        if luot.slot is not None and vong % 2 == 0:
            self._cap_nhat_phieu(luot)
        # Thông báo: 6 giây một lần
        if vong % 3 == 1:
            self._cap_nhat_tb(luot)
        if kb.chuan_bi == "khong" and luot.san_sang_luc:
            luot.co_o_nao_mo = self.cua.co_o_nao_mo(luot.san_sang_luc)
        self._bo_viec_da_xong(luot)
        self._cham(luot)

    def _bo_viec_da_xong(self, luot: Luot):
        """Đơn đã kết thúc / phiếu đã hoàn tất thì không còn gì để "Dọn đơn thử"."""
        with self._lock:
            if luot.don in ("COMPLETED", "CANCELLED"):
                self.don_da_tao = [d for d in self.don_da_tao if d["order_id"] != luot.order_id]
            if luot.phieu_xong and luot.phieu:
                self.phieu_da_tao = [p for p in self.phieu_da_tao if p["id"] != luot.phieu.get("id")]

    def _cap_nhat_cua(self, luot: Luot):
        if luot.slot is None or luot.san_sang_luc is None:
            return
        mo, dong, dang_mo = tinh_mo_dong(self.cua.su_kien(luot.slot, luot.san_sang_luc), self.cua.giu_o(luot.slot))
        cu = luot._cua_cu
        moi = (mo is not None, dang_mo)
        if moi != cu:
            if mo is not None and dang_mo and (cu is None or not cu[1]):
                self._moc_thoi_gian(luot, f"Cửa ô #{luot.so_o} MỞ")
            elif mo is not None and not dang_mo:
                self._moc_thoi_gian(luot, f"Cửa ô #{luot.so_o} ĐÓNG")
            luot._cua_cu = moi

    def _cap_nhat_phieu(self, luot: Luot):
        if luot.phieu is None:
            for email in self.cfg.get("ktv"):
                try:
                    ds = self.tai_khoan(email).phieu_ktv() or []
                except ApiError:
                    continue
                for p in ds:
                    if (p.get("boxId") == luot.box_id and p.get("id") not in (luot.phieu_ids_truoc or set())
                            and str(p.get("ticketType") or "").upper() == "DOOR_LEFT_OPEN"):
                        luot.phieu, luot.phieu_ktv = p, email
                        with self._lock:
                            self.phieu_da_tao.append({"id": p.get("id"), "ktv": email})
                        self._moc_thoi_gian(luot, f"Phiếu RPT-{p.get('id')} \"{p.get('title')}\" được tạo — "
                                                  f"{TEN_PHIEU.get(p.get('status'), p.get('status'))} ({email})")
                        break
                if luot.phieu is not None:
                    break
            return
        try:
            p = self.tai_khoan(luot.phieu_ktv).phieu(luot.phieu["id"]) or {}
        except ApiError:
            return
        if p and p.get("status") != luot.phieu.get("status"):
            self._moc_thoi_gian(luot, f"Phiếu RPT-{p.get('id')} → {TEN_PHIEU.get(p.get('status'), p.get('status'))}")
        if p:
            luot.phieu = p
            if str(p.get("status") or "").upper() in ("RESOLVED", "CLOSED"):
                luot.phieu_xong = True

    def _cap_nhat_tb(self, luot: Luot):
        for email in self._tk_theo_doi_tb(luot):
            truoc = luot.tb_truoc.get(email, set())
            try:
                ds = self.tai_khoan(email).thong_bao() or []
            except ApiError:
                continue
            moi = [t for t in ds if isinstance(t, dict) and t.get("id") not in truoc
                   and (t.get("title") or "").strip() == TB_CUA]
            if not moi:
                continue
            la_khach = luot.loai and email == self.cfg.get("nguoi_gui")
            for t in moi:
                if la_khach and t.get("referenceId") == luot.order_id:
                    if not any(x["id"] == t["id"] for x in luot.kh_tb):
                        luot.kh_tb.append({"id": t["id"], "email": email, "message": t.get("message")})
                        self._moc_thoi_gian(luot, f"Khách ({email}) nhận thông báo \"{TB_CUA}\"")
                elif not la_khach and luot.phieu and t.get("referenceId") == luot.phieu.get("id"):
                    if not any(x["id"] == t["id"] for x in luot.ktv_tb):
                        luot.ktv_tb.append({"id": t["id"], "email": email, "message": t.get("message")})
                        self._moc_thoi_gian(luot, f"KTV ({email}) nhận thông báo \"{TB_CUA}\"")

    # ------------------------------------------------------------------ chấm
    def nhin(self, luot: Luot) -> Nhin:
        mo = dong = None
        dang_mo = False
        if luot.slot is not None and luot.san_sang_luc is not None:
            mo, dong, dang_mo = tinh_mo_dong(self.cua.su_kien(luot.slot, luot.san_sang_luc),
                                             self.cua.giu_o(luot.slot))
        return Nhin(don=luot.don, o=luot.o, cua_mo=dang_mo, mo_luc=mo, dong_luc=dong, phieu=luot.phieu,
                    phieu_xong=luot.phieu_xong, kh_tb=luot.kh_tb, ktv_tb=luot.ktv_tb,
                    chan_khi_cua_mo=luot.chan_khi_cua_mo, ma_nhan=luot.ma["ma_nhan"],
                    co_o_nao_mo=luot.co_o_nao_mo, san_sang_luc=luot.san_sang_luc, moc=luot.moc)

    def _cham(self, luot: Luot):
        if luot.giai_doan != "san-sang":
            return
        r = self.nhin(luot)
        for i, k in enumerate(luot.kb.mong_doi):
            st = luot.kiem[i]
            if not self.tu_dong(luot, k) or st["kq"] is not None:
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
        """Người thử đánh dấu một kết quả tự nhìn (Đúng / Sai / bỏ đánh dấu)."""
        luot = self.luot
        if luot is None or not (0 <= chi_so < len(luot.kiem)) or self.tu_dong(luot, luot.kb.mong_doi[chi_so]):
            raise ValueError("Không đánh dấu được mục này")
        st = luot.kiem[chi_so]
        st["kq"] = None if dung is None else ("dat" if dung else "truot")
        st["luc"] = time.time() if dung is not None else None

    # ------------------------------------------------------------------ cửa
    def thao_tac_cua(self, viec: str, so_o: int | None = None) -> str:
        luot = self.luot
        if viec == "dong":
            if not self.cua.tha(dong=True):
                return "Công cụ không giữ cửa nào."
            return "Đã báo đóng cửa."
        if viec in ("giu", "giu-mo"):
            if luot is None or luot.slot is None:
                raise ValueError("Lượt này không có ô nào")
            self.cua.giu(luot.slot, luot.box_id)
            return f"Lần mở tới của ô #{luot.so_o} sẽ được giữ MỞ."
        if viec == "dong-o":
            if so_o is None:
                raise ValueError("Thiếu số ô")
            self.cua.dong_o(int(so_o) - 1, (self.cua.trang_thai_o(int(so_o) - 1) or {}).get("box_id"))
            return f"Đóng cửa ô #{so_o}."
        if viec == "bat-tu-ao":
            self.chon_tu_theo_api(self.cfg.get("locker_id"), bat_lai=True)
            return "Đã bật lại tủ ảo." if self.cua.tu_ao_chay else "Tủ này không chạy tủ ảo (xem nhật ký)."
        if viec == "bao-dong":
            if so_o is None:
                raise ValueError("Thiếu số ô")
            box_id = next((c["box_id"] for c in self.o_ket if c["so_o"] == so_o), None)
            self.cua.bao_dong(so_o - 1, box_id)
            with self._lock:
                self.o_ket = [c for c in self.o_ket if c["so_o"] != so_o]
            return f"Đã báo đóng cửa ô #{so_o}."
        raise ValueError(f"Không rõ thao tác cửa {viec}")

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

    def chon_tu_theo_api(self, locker_id, bat_lai: bool = False) -> dict:
        """Theo dõi tủ `locker_id` và chọn chế độ, trả sơ đồ tủ vừa đọc. Tủ thật ⇒ ValueError.

        - Máy khác đang chạy tủ ảo của tủ này (tin "có mặt") ⇒ "xem": không chạy lượt thử.
        - Tủ "Hoạt động" vì bộ điều khiển KHÁC (máy giả lập trên VM) ⇒ "gan-vao": không chạy bộ điều khiển thứ hai.
        - Còn lại ⇒ "tu-ao": chạy phần mềm bộ điều khiển thật (main.py) với phần cứng giả, như một tủ thật.
        """
        locker_id = kiem_tu(locker_id)
        try:
            so_do = self.api.so_do_tu(locker_id) or {}
        except ApiError as e:
            raise ValueError(f"Không đọc được tủ {locker_id}: {e.message}") from None
        ma = so_do.get("code") or ""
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
        if khac:
            che_do = "xem"
            self.ghi(f"Tủ {ma or locker_id} đang được máy khác chạy tủ ảo — chỉ xem, không chạy lượt thử ở tủ này.",
                     "canh-bao")
        elif so_do.get("online") is True and not cua_minh:
            che_do = "gan-vao"
        else:
            che_do = "tu-ao"
        so_o = max([c.get("boxNumber") or 0 for c in so_do.get("cells") or []] + [1])
        try:
            self.cua.dat_che_do(che_do, so_o)
        except ValueError as e:
            raise ValueError(str(e)) from None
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
                self.ghi(f"Tủ {ma or locker_id} đang \"Hoạt động\" trên hệ thống — app / web đặt đơn, mở ô như tủ thật.")
            elif online is False and self.tu_ao_gan is not False:
                self.tu_ao_gan = False
                if not da_bao:
                    da_bao = True
                    self.ghi(f"Tủ {ma or locker_id} chưa gán bộ điều khiển ảo (MAC {self.cua.tu_ao.mac}) nên vẫn "
                             "\"Mất kết nối\": app không cho đặt đơn ở tủ này. Admin gán MỘT lần: web admin › Thiết bị "
                             f"→ bộ điều khiển {self.cua.tu_ao.mac} → Gán vào tủ {ma or locker_id}, bỏ chọn thử mở từng "
                             "ô. Trong lúc chờ: chọn \"Công cụ tạo đơn giúp\" — mở ô bằng mã vẫn chạy.", "canh-bao")
            time.sleep(15 if self.tu_ao_gan is None else 60)

    def _ids_ktv(self) -> set[int]:
        """Mã người dùng các tài khoản KTV trong cài đặt đăng nhập được (rỗng khi chưa có mật khẩu)."""
        if self._id_ktv:
            return set(self._id_ktv)
        ids = set()
        for email in self.cfg.get("ktv"):
            if not self.cfg.mat_khau(email):
                continue
            try:
                uid = self.tai_khoan(email).user_id
            except ApiError:
                continue
            if uid is not None:
                ids.add(int(uid))
        with self._lock:
            self._id_ktv = ids
        return set(ids)

    def _tu(self, locker_id) -> dict | None:
        return next((t for t in self.ds_tu if str(t["id"]) == str(locker_id)), None)

    def ktv_tu_trong_cai_dat(self, locker_id) -> bool | None:
        """KTV phụ trách tủ có tài khoản trong cài đặt (công cụ thấy và hoàn tất được phiếu) không; None = không biết."""
        tu = self._tu(locker_id)
        if tu is None or tu.get("ktv_co") is None:
            self.doc_cac_tu()
            tu = self._tu(locker_id)
        return None if tu is None else tu.get("ktv_co")

    def _them_luu_y(self, luot: Luot, text: str):
        with self._lock:
            luot.luu_y.append(text)
        self.ghi("ℹ " + text)

    def tu_dong(self, luot: Luot, k) -> bool:
        """Mục kiểm do công cụ tự chấm trong lượt này: mục về phiếu thành tự nhìn khi công cụ không thấy phiếu."""
        return k.tu_dong and not (luot.ktv_ngoai and k.ve_phieu)

    def doc_cac_tu(self) -> list[dict]:
        """Danh sách tủ cho ⚙ Cài đặt: mọi tủ trừ tủ thật, kèm trạng thái để người thử chọn."""
        try:
            ds = self.api.ds_tu()
        except ApiError as e:
            self.ghi(f"Chưa đọc được danh sách tủ ({e.message}).", "canh-bao")
            return list(self.ds_tu)
        if not isinstance(ds, list):
            return list(self.ds_tu)
        ktv = self._ids_ktv()
        out = []
        for t in ds:
            if not isinstance(t, dict) or t.get("id") is None or la_tu_that(t.get("id"), t.get("code")):
                continue
            ktv_tu = t.get("assignedTechnicianId")
            out.append({
                "id": int(t["id"]), "code": t.get("code") or "", "name": t.get("name") or "",
                "status": t.get("status") or "", "nhan_don": t.get("acceptingOrders") is not False,
                "ly_do": LY_DO_KHONG_NHAN_DON.get(str(t.get("orderPauseReason") or "").upper(), ""),
                "online": t.get("online") is True,
                "ktv_ten": t.get("assignedTechnicianName") or "",
                "ktv_co": (int(ktv_tu) in ktv) if (ktv and ktv_tu is not None) else None,
            })
            if t.get("code"):
                self._ma_tu[int(t["id"])] = t["code"]
        out.sort(key=lambda x: (not x["nhan_don"], str(x["code"] or x["id"]).lower()))
        with self._lock:
            self.ds_tu = out
        return list(out)

    def tim_o_ket(self) -> list[dict]:
        """Ô của tủ đang chọn mà máy chủ còn ghi "cửa mở" trong khi công cụ không giữ — thường do lần trước tắt ngang."""
        locker_id = self.cfg.get("locker_id")
        try:
            so_do = self.api.so_do_tu(locker_id)
        except ApiError:
            return []
        ket = [{"so_o": c.get("boxNumber"), "box_id": c.get("id"), "trang_thai": c.get("status")}
               for c in so_do.get("cells") or []
               if (c.get("doorOpen") or str(c.get("hwState") or "").upper() == "OPEN")
               and str(c.get("cellType") or "").upper() != "DRONE"]
        with self._lock:
            self.o_ket = ket
        return ket

    # ------------------------------------------------------------------ KTV
    def _ktv_cua_phieu(self, p: dict, email_thay: str) -> tuple[TaiKhoan, dict]:
        """Tài khoản KTV hoàn tất được phiếu `p`: người đang được giao; phiếu chưa giao ⇒ KTV thấy phiếu nhận phiếu."""
        giao_cho = p.get("assignedToUserId")
        if giao_cho is not None:
            for email in self.cfg.get("ktv"):
                tk = self.tai_khoan(email)
                if tk.user_id == giao_cho:
                    return tk, p
            raise ValueError(f"Phiếu đang giao cho KTV phụ trách tủ (mã người dùng {giao_cho}) — tài khoản này chưa có "
                             "trong ⚙ Cài đặt nên công cụ không hoàn tất thay được. KTV đó xử lý trên app KTV như "
                             "bình thường, hoặc thêm tài khoản của họ vào ⚙ Cài đặt.")
        if not (email_thay or self.cfg.get("ktv")):
            raise ValueError("Chưa có tài khoản KTV nào trong ⚙ Cài đặt.")
        tk = self.tai_khoan(email_thay or self.cfg.get("ktv")[0])
        return tk, (tk.nhan_phieu(p["id"]) or p)

    def _ktv_giu_phieu(self, luot: Luot) -> TaiKhoan:
        p = luot.phieu or {}
        chua_giao = p.get("assignedToUserId") is None
        tk, luot.phieu = self._ktv_cua_phieu(p, luot.phieu_ktv)
        if chua_giao:
            self._moc_thoi_gian(luot, f"KTV ({tk.email}) nhận phiếu RPT-{p['id']}.")
        return tk

    def ktv(self, viec: str) -> str:
        luot = self.luot
        if luot is None or luot.phieu is None:
            raise ValueError("Chưa có phiếu \"Cửa ô quên đóng\" của lượt này — chờ qua mốc rồi bấm lại.")
        if luot.phieu_xong:
            return "Phiếu đã hoàn tất rồi."
        tk = self._ktv_giu_phieu(luot)
        pid = luot.phieu["id"]
        if viec == "thu-khi-mo":
            if not self.cua.giu_o(luot.slot):
                raise ValueError("Cửa đang ĐÓNG — nút này chỉ dùng khi công cụ còn giữ cửa mở.")
            try:
                tk.hoan_tat_phieu(pid, "Thử kiosk: KTV thử hoàn tất khi cửa còn mở")
            except ApiError as e:
                if e.code == "BOX_DOOR_STILL_OPEN":
                    luot.chan_khi_cua_mo = True
                    self._moc_thoi_gian(luot, "Máy chủ từ chối hoàn tất vì cửa còn mở (đúng).")
                    self._cham(luot)
                    return "Đúng: máy chủ từ chối — " + e.message
                raise
            luot.chan_khi_cua_mo = False
            luot.phieu_xong = True
            self._moc_thoi_gian(luot, "LỖI: máy chủ cho hoàn tất phiếu dù cửa còn mở.", "truot")
            self._cham(luot)
            return "SAI: máy chủ cho hoàn tất phiếu dù cửa còn mở."
        if viec == "hoan-tat":
            try:
                p = tk.hoan_tat_phieu(pid, "Thử kiosk: KTV đã đóng cửa và kiểm tra ô")
            except ApiError as e:
                if e.code == "BOX_DOOR_STILL_OPEN":
                    raise ValueError("Cửa còn mở — bấm \"Đóng cửa\" trước rồi hoàn tất.") from None
                raise
            luot.phieu = p or luot.phieu
            luot.phieu_xong = True
            self._moc_thoi_gian(luot, f"KTV ({tk.email}) hoàn tất phiếu RPT-{pid}.")
            self._bo_viec_da_xong(luot)
            self._cham(luot)
            return "Đã hoàn tất phiếu."
        raise ValueError(f"Không rõ thao tác KTV {viec}")

    # ------------------------------------------------------------------ dọn
    def _don_luot_cu(self, cu: Luot):
        """Trả ô của lượt trước nếu đơn còn dở (để ô không bị chiếm dần)."""
        ban_ghi = next((d for d in self.don_da_tao if d["order_id"] == cu.order_id), None)
        if ban_ghi is not None:
            self._don_mot(ban_ghi)

    def don_dep(self) -> list[str]:
        """Huỷ / lấy ra / kết thúc mọi đơn thử còn dở do công cụ tạo trong lần chạy này."""
        luot = self.luot
        if luot is not None and luot.giai_doan in ("chuan-bi", "san-sang"):
            self._dung_luot(luot, "Dọn đơn thử")
        kq = [self._don_mot(d) for d in list(self.don_da_tao)]
        kq += [self._xong_phieu(p) for p in list(self.phieu_da_tao)]
        return [k for k in kq if k]

    def _xong_phieu(self, ghi: dict) -> str:
        """KTV hoàn tất phiếu "Cửa ô quên đóng" còn mở của lượt thử (cửa phải đã đóng)."""
        try:
            p = self.tai_khoan(ghi["ktv"]).phieu(ghi["id"]) or {}
            if str(p.get("status") or "").upper() not in ("OPEN", "IN_PROGRESS"):
                msg = ""
            else:
                tk, p = self._ktv_cua_phieu(p, ghi["ktv"])
                tk.hoan_tat_phieu(ghi["id"], "Thử kiosk: dọn phiếu sau lượt thử")
                msg = f"KTV đã hoàn tất phiếu RPT-{ghi['id']}."
        except (ApiError, ValueError) as e:
            return f"Phiếu RPT-{ghi['id']}: chưa hoàn tất được ({getattr(e, 'message', e)})"
        with self._lock:
            self.phieu_da_tao = [x for x in self.phieu_da_tao if x is not ghi]
        if msg:
            self.ghi(msg)
        return msg

    def _don_mot(self, d: dict) -> str:
        try:
            chu = self.tai_khoan(d["chu"])
            don = chu.don(d["order_id"]) or {}
        except ApiError as e:
            return f"Đơn {d['order_id']}: không đọc được ({e.message})"
        st = str(don.get("status") or "").upper()
        ten = don.get("orderCode") or d["order_id"]
        try:
            if st == "INITIALIZED":
                chu.huy_don(d["order_id"])
                msg = f"Đã huỷ đơn {ten}."
            elif st == "STORING" and d["loai"] == "gui":
                ma = d.get("ma")
                if d.get("nguoi_nhan"):
                    ma = (self.tai_khoan(d["nguoi_nhan"]).don_nhan(d["order_id"]) or {}).get("pickupPin") or ma
                self.api.mo_bang_ma(d["locker_id"], ma)
                self._o_vua_don[d.get("box_id")] = time.time()
                msg = f"Đã lấy hàng ra khỏi ô (đơn {ten})."
            elif st == "STORING" and d["loai"] == "thue":
                ma = (chu.don(d["order_id"]) or {}).get("pinCode") or d.get("ma")
                self.api.mo_bang_ma(d["locker_id"], ma)
                self._o_vua_don[d.get("box_id")] = time.time()
                self.api.ket_thuc_thue_bang_ma(d["locker_id"], ma)
                msg = f"Đã kết thúc thuê (đơn {ten})."
            else:
                with self._lock:
                    self.don_da_tao = [x for x in self.don_da_tao if x is not d]
                return ""
        except ApiError as e:
            return f"Đơn {ten}: chưa dọn được ({e.message})"
        with self._lock:
            self.don_da_tao = [x for x in self.don_da_tao if x is not d]
        self.ghi(msg)
        return msg

    # ------------------------------------------------------------------ trạng thái cho giao diện
    def dien(self, luot: Luot, text: str) -> str:
        ma_cho = "(chờ người gửi bỏ hàng)"
        thay = {
            "{o}": str(luot.so_o) if luot.so_o is not None else "?",
            "{ma_gui}": luot.ma["ma_gui"] or "—",
            "{ma_nhan}": luot.ma["ma_nhan"] or ma_cho,
            "{ma_thue}": luot.ma["ma_thue"] or "—",
            "{ma_sai}": luot.ma["ma_sai"] or "—",
            "{moc}": dinh_dang_giay(luot.moc),
            "{ktv}": luot.phieu_ktv or "KTV phụ trách tủ",
        }
        for k, v in thay.items():
            text = text.replace(k, v)
        return text

    def trang_thai(self) -> dict:
        luot = self.luot
        with self._lock:
            nhat_ky = list(self.nhat_ky[-150:])
            con_do = len(self.don_da_tao) + len(self.phieu_da_tao)
        cfg = self.cfg.cong_khai()
        out = {
            "cau_hinh": cfg, "mqtt": self.cua.ket_noi, "nhat_ky": nhat_ky, "don_con_do": con_do,
            "kiosk_url": None, "o_ket": list(self.o_ket), "luot": None, "bay_gio": time.time(),
            "kich_ban": [self._kb_json(k) for k in KICH_BAN],
        }
        locker_id = cfg["locker_id"]
        ma = self._ma_tu.get(locker_id) if isinstance(locker_id, int) else None
        if isinstance(locker_id, int) and not la_tu_that(locker_id, ma):
            if ma:
                out["kiosk_url"] = f"http://127.0.0.1:3002/?lockerId={locker_id}&lockerCode={ma}"
            else:
                threading.Thread(target=self.ma_tu, args=(locker_id,), daemon=True).start()
        out["tu"] = list(self.ds_tu)
        tu_ao = self.cua.tu_ao
        out["tu_ao"] = {
            "che_do": self.cua.che_do, "chay": self.cua.tu_ao_chay, "mac": tu_ao.mac if self.cua.tu_ao_chay else "",
            "gan": self.tu_ao_gan, "noi": bool(self.cua.hb_minh_luc) and self.cua.tu_ao_chay,
            "cua_mo": self.cua.cua_dang_mo(), "tu_dong_sau": self.cua.phan_cung.get("tu_dong_sau"),
            "so_o": self.cua.phan_cung.get("so_o") or 0,
            "log": str(tu_ao.file_log()) if tu_ao.locker_id is not None else "",
        }
        if luot is None:
            return out
        r = self.nhin(luot)
        giu = self.cua.thong_tin_giu()
        kb = luot.kb
        phieu = luot.phieu or {}
        cua = {
            "mo": r.cua_mo, "mo_luc": r.mo_luc, "dong_luc": r.dong_luc, "giu": giu,
            "che_do": kb.cua, "dong_sau": kb.dong_sau,
            "phieu_tu": (r.mo_luc + luot.moc) if r.mo_luc else None,
            "phieu_den": (r.mo_luc + luot.moc + TRE_PHIEU_GIAY) if r.mo_luc else None,
        }
        out["luot"] = {
            "id": luot.id, "kb": kb.id, "giai_doan": luot.giai_doan, "loi": luot.loi, "tien_do": list(luot.tien_do),
            "bat_dau": luot.bat_dau, "san_sang_luc": luot.san_sang_luc,
            "locker_id": luot.locker_id, "locker_code": luot.locker_code, "so_o": luot.so_o,
            "order_id": luot.order_id, "order_code": luot.order_code, "loai": luot.loai,
            "ma": dict(luot.ma), "moc": luot.moc,
            "don": luot.don, "ten_don": self._ten_don(luot),
            "o": luot.o, "ten_o": TEN_O.get(luot.o, luot.o or "—"), "o_ly_do": luot.o_ly_do,
            "cua": cua,
            "phieu": ({"id": phieu.get("id"), "title": phieu.get("title"), "status": phieu.get("status"),
                       "ten_status": TEN_PHIEU.get(phieu.get("status"), phieu.get("status")),
                       "ktv": luot.phieu_ktv} if phieu else None),
            "phieu_xong": luot.phieu_xong, "kh_tb": len(luot.kh_tb), "ktv_tb": len(luot.ktv_tb),
            "luu_y": list(luot.luu_y), "ktv_ngoai": luot.ktv_ngoai, "ktv_ten": luot.ktv_ten,
            "huong_dan_dat": list(luot.huong_dan_dat),
            "chan_khi_cua_mo": luot.chan_khi_cua_mo,
            "buoc": [self.dien(luot, b) for b in kb.buoc],
            "nut_ktv": kb.nut_ktv,
            "kiem": [{"ten": self.dien(luot, k.ten), "tu_dong": self.tu_dong(luot, k),
                      "goi_y": self.dien(luot, k.goi_y if self.tu_dong(luot, k) or not k.tu_dong
                                         else GOI_Y_TU_NHIN_PHIEU),
                      "kq": luot.kiem[i]["kq"], "luc": luot.kiem[i]["luc"]} for i, k in enumerate(kb.mong_doi)],
            "dong_thoi_gian": list(luot.dong_thoi_gian),
        }
        return out

    @staticmethod
    def _kb_json(k: KichBan) -> dict:
        return {"id": k.id, "nhom": k.nhom, "ten": k.ten, "tom_tat": k.tom_tat, "thoi_gian": k.thoi_gian,
                "nhan": k.nhan, "cua": k.cua, "chuan_bi": k.chuan_bi, "nut_ktv": k.nut_ktv, "so_kiem": len(k.mong_doi)}

    def tat(self):
        luot = self.luot
        if luot is not None:
            self._dung_luot(luot, "Tắt công cụ")
        self.cua.dong_tat_ca()
