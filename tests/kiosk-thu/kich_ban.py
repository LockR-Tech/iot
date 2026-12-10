"""Các tình huống thử kiosk. Thêm / sửa tình huống: chỉ sửa danh sách KICH_BAN ở cuối file.

Mỗi tình huống gồm:
- `chuan_bi`: dữ liệu công cụ tự dựng trước khi bạn thao tác trên kiosk
    "khong"          — không tạo gì (thử mã sai);
    "gui-cho-bo"     — đơn gửi hàng đã thanh toán, chờ người gửi bỏ hàng ⇒ có MÃ GỬI HÀNG;
    "gui-trong-tu"   — như trên và công cụ tự bỏ hàng giúp ⇒ đơn "Đang trong tủ", có MÃ LẤY HÀNG của người nhận;
    "thue-cho-cat"   — đơn thuê ô đã thanh toán, chờ cất đồ lần đầu ⇒ có MÃ THUÊ Ô;
    "thue-dang-thue" — như trên và công cụ tự cất đồ giúp ⇒ đơn đang thuê.
- `cua`: công cụ làm gì với cửa ô sau khi ô mở
    "tu-dong"  — để máy giả lập tự đóng cửa (khoảng 6 giây sau khi mở) = khách đóng cửa ngay;
    "giu"      — giữ cửa MỞ tới khi bạn bấm "Đóng cửa" (tối đa 15 phút) = khách quên đóng;
    "dong-sau" — giữ cửa mở `dong_sau` giây rồi tự đóng = khách quên rồi quay lại đóng.
- `buoc`: việc người thử làm, theo thứ tự. Chữ trong ngoặc nhọn được thay khi chạy:
    {o} số ô · {ma_gui} {ma_nhan} {ma_thue} {ma_sai} các mã · {moc} mốc "Báo cửa ô quên đóng sau" · {ktv} KTV giữ phiếu.
    **chữ đậm** = tên nút trên kiosk / bảng điều khiển.
- `mong_doi`: kết quả cần thấy. `Tu(...)` công cụ tự kiểm theo dữ liệu máy chủ; `Tay(...)` bạn tự nhìn rồi bấm
  Đúng / Sai. Hàm kiểm nhận `r` (xem lớp `Nhin` trong phien_thu.py): r.don, r.o, r.cua_mo, r.da_mo, r.phieu,
  r.phieu_xong, r.kh_tb, r.ktv_tb, r.chan_khi_cua_mo, r.ma_nhan, r.qua_moc(), r.dong_lau(giay), r.co_o_nao_mo…
- `nut_ktv`: hiện các nút "KTV thử hoàn tất khi cửa còn mở" / "KTV hoàn tất phiếu" (thay cho app KTV).

Phiếu chỉ thấy được qua tài khoản KTV phụ trách tủ. Tủ có KTV chưa nằm trong ⚙ Cài đặt thì mục `Tu(...)` nào đọc
r.phieu / r.phieu_xong / r.ktv_tb / r.chan_khi_cua_mo tự chuyển thành tự nhìn (xem `Kiem.ve_phieu`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


# Thuộc tính của `r` (lớp Nhin) chỉ thấy được qua tài khoản KTV (phiếu, thông báo của KTV).
THUOC_TINH_PHIEU = {"phieu", "phieu_xong", "ktv_tb", "chan_khi_cua_mo"}


@dataclass
class Kiem:
    ten: str
    dat: Callable | None = None     # None ⇒ người thử tự đánh dấu
    hong: Callable | None = None    # điều kiện chắc chắn SAI (đánh trượt ngay)
    goi_y: str = ""

    @property
    def tu_dong(self) -> bool:
        return self.dat is not None

    @property
    def ve_phieu(self) -> bool:
        """Hàm kiểm đọc phiếu / thông báo của KTV — chỉ tự chấm được khi công cụ có tài khoản KTV phụ trách tủ."""
        ten = set()
        for ham in (self.dat, self.hong):
            if ham is not None:
                ten.update(ham.__code__.co_names)
        return bool(ten & THUOC_TINH_PHIEU)


def Tu(ten: str, dat: Callable, hong: Callable | None = None, goi_y: str = "") -> Kiem:
    return Kiem(ten, dat, hong, goi_y)


def Tay(ten: str, goi_y: str = "") -> Kiem:
    return Kiem(ten, None, None, goi_y)


@dataclass
class KichBan:
    id: str
    nhom: str
    ten: str
    tom_tat: str
    chuan_bi: str
    cua: str
    buoc: list[str]
    mong_doi: list[Kiem]
    dong_sau: int = 0
    nut_ktv: bool = False
    thoi_gian: str = ""
    nhan: list[str] = field(default_factory=list)


CHUAN_BI = {"khong", "gui-cho-bo", "gui-trong-tu", "thue-cho-cat", "thue-dang-thue"}
CUA = {"tu-dong", "giu", "dong-sau"}

# ---------------------------------------------------------------- kiểm dùng chung
KHONG_PHIEU_SAU_DONG = Tu(
    "Không tạo phiếu sự cố (cửa đóng trước mốc)",
    lambda r: r.da_mo and r.dong_lau(45) and not r.phieu,
    lambda r: bool(r.phieu),
    "Tự đạt sau khi cửa đã đóng 45 giây mà không có phiếu \"Cửa ô quên đóng\".")

PHIEU_TAO = Tu(
    "Hệ thống tạo phiếu \"Cửa ô #{o} quên đóng\"",
    lambda r: bool(r.phieu),
    goi_y="Thường có sau khi cửa mở {moc} tới {moc} + 1 phút (hệ thống quét 30 giây một lần).")

KTV_DUOC_BAO = Tu(
    "KTV tủ nhận thông báo \"Cửa ô chưa đóng\" gắn với phiếu",
    lambda r: bool(r.ktv_tb),
    goi_y="Trên app KTV, bấm thông báo là mở thẳng bảng \"Nghiệm thu hoàn tất sửa chữa\".")

ADMIN_THAY = Tay(
    "Admin thấy thông báo \"Cửa ô chưa đóng\" và phiếu ở web › Bảo trì & sự cố tủ",
    "Bấm chuông thông báo trên web admin ⇒ mở đúng phiếu.")

CHAN_KHI_MO = Tu(
    "KTV KHÔNG hoàn tất được khi cảm biến còn báo cửa mở",
    lambda r: r.chan_khi_cua_mo is True,
    lambda r: r.chan_khi_cua_mo is False,
    "Bấm \"KTV thử hoàn tất (cửa còn mở)\" lúc công cụ còn giữ cửa — máy chủ phải từ chối.")

PHIEU_XONG = Tu(
    "KTV hoàn tất phiếu, không cần ảnh",
    lambda r: r.phieu_xong,
    goi_y="Trên app KTV hoặc nút \"KTV hoàn tất phiếu\" — sau khi đã đóng cửa.")

KIOSK_NHAC = Tay(
    "Kiosk hiện \"Vui lòng đóng cửa ô #{o}\", kêu bíp, không tự về màn chính khi cửa còn mở")

KIOSK_QUA_MOC = Tay(
    "Qua mốc: kiosk đổi sang \"Cửa ô #{o} vẫn đang mở\" + \"Đã báo kỹ thuật viên tới kiểm tra\"")

# ---------------------------------------------------------------- danh sách tình huống
KICH_BAN: list[KichBan] = [
    # ======================= LẤY HÀNG =======================
    KichBan(
        id="lay-dong-ngay", nhom="Lấy hàng", thoi_gian="≈ 1 phút", nhan=["Đóng cửa ngay"],
        ten="Lấy hàng rồi đóng cửa ngay",
        tom_tat="Người nhận nhập mã, lấy hàng và đóng cửa như bình thường.",
        chuan_bi="gui-trong-tu", cua="tu-dong",
        buoc=[
            "Trên kiosk bấm **Mở tủ** rồi gõ mã lấy hàng **{ma_nhan}**.",
            "Ô #{o} mở; máy giả lập tự đóng cửa sau khoảng 6 giây (= khách đóng cửa).",
            "Đợi kiosk báo cửa đã đóng và tự về màn chính.",
            "Bấm **Mở tủ** và gõ lại đúng mã **{ma_nhan}** một lần nữa.",
        ],
        mong_doi=[
            Tay("Kiosk hiện \"Đã mở khóa!\" kèm ô #{o}"),
            Tu("Đơn chuyển Hoàn tất ngay khi ô mở", lambda r: r.da_mo and r.don == "COMPLETED",
               lambda r: r.dong_lau(20) and r.don == "STORING",
               "Nếu đơn vẫn \"Đang trong tủ\" là lỗi chốt đơn sau khi lấy ở tủ."),
            Tu("Ô #{o} về Trống", lambda r: r.da_mo and not r.cua_mo and r.o == "AVAILABLE"),
            Tay("Kiosk báo \"Đã đóng cửa ô #{o}. Cảm ơn bạn!\" rồi về màn chính sau vài giây"),
            Tay("Gõ lại mã cũ: kiosk báo \"Mã không hợp lệ hoặc đã hết hạn\", không ô nào mở"),
            KHONG_PHIEU_SAU_DONG,
        ],
    ),
    KichBan(
        id="lay-quen-dong", nhom="Lấy hàng", thoi_gian="≈ 4 phút", nhan=["Quên đóng cửa", "Phiếu KTV"],
        ten="Lấy hàng rồi QUÊN đóng cửa",
        tom_tat="Cửa ô mở quá mốc ⇒ kiosk nhắc, hệ thống tạo phiếu cho KTV tủ, ô chờ KTV kiểm tra rồi mới dùng lại.",
        chuan_bi="gui-trong-tu", cua="giu", nut_ktv=True,
        buoc=[
            "Trên kiosk bấm **Mở tủ** rồi gõ mã lấy hàng **{ma_nhan}**.",
            "Đừng làm gì thêm: công cụ giữ cửa ô #{o} ở trạng thái MỞ (khách quên đóng).",
            "Chờ qua mốc {moc} (phiếu thường có trong khoảng 1 phút sau mốc) — theo dõi thanh đếm giờ ở thẻ Cửa ô.",
            "Khi đã có phiếu: bấm **KTV thử hoàn tất (cửa còn mở)** — máy chủ phải từ chối.",
            "Bấm **Đóng cửa** (coi như KTV tới đóng cửa ô).",
            "KTV hoàn tất phiếu trên app (tài khoản {ktv}, không cần ảnh) hoặc bấm **KTV hoàn tất phiếu**.",
        ],
        mong_doi=[
            KIOSK_NHAC,
            Tu("Đơn chuyển Hoàn tất ngay khi ô mở (khách đã lấy hàng)", lambda r: r.da_mo and r.don == "COMPLETED",
               lambda r: r.qua(30) and r.don == "STORING"),
            KIOSK_QUA_MOC,
            PHIEU_TAO,
            KTV_DUOC_BAO,
            ADMIN_THAY,
            Tu("Ô #{o} chuyển Chờ kiểm tra — không giao cho khách mới", lambda r: bool(r.phieu) and r.o == "PENDING_CHECK"),
            CHAN_KHI_MO,
            PHIEU_XONG,
            Tu("Ô #{o} hoạt động lại (Trống) sau khi KTV hoàn tất",
               lambda r: r.phieu_xong and r.o == "AVAILABLE"),
        ],
    ),
    KichBan(
        id="lay-quen-quay-lai", nhom="Lấy hàng", thoi_gian="≈ 4 phút", nhan=["Quên rồi đóng trước mốc"],
        ten="Lấy hàng, quên đóng rồi quay lại đóng trước mốc",
        tom_tat="Cửa mở 45 giây rồi mới đóng (trước mốc) ⇒ kiosk nhắc rồi thôi, không có phiếu.",
        chuan_bi="gui-trong-tu", cua="dong-sau", dong_sau=45,
        buoc=[
            "Trên kiosk bấm **Mở tủ** rồi gõ mã lấy hàng **{ma_nhan}**.",
            "Công cụ giữ cửa ô #{o} mở 45 giây rồi tự đóng (khách quay lại đóng).",
            "Xem kiosk: nhắc đóng cửa trong lúc mở, báo đã đóng khi cửa đóng.",
            "Chờ qua mốc {moc} để chắc chắn không có phiếu.",
        ],
        mong_doi=[
            KIOSK_NHAC,
            Tay("Khi cửa đóng: kiosk báo \"Đã đóng cửa ô #{o}. Cảm ơn bạn!\" rồi về màn chính"),
            Tu("Đơn chuyển Hoàn tất", lambda r: r.da_mo and r.don == "COMPLETED"),
            Tu("Ô #{o} về Trống", lambda r: r.da_mo and not r.cua_mo and r.o == "AVAILABLE"),
            Tu("Không tạo phiếu sự cố (đã qua mốc)", lambda r: r.da_mo and r.qua_moc(60) and not r.phieu,
               lambda r: bool(r.phieu), "Tự đạt khi đã qua mốc + 1 phút mà không có phiếu."),
        ],
    ),
    # ======================= GỬI HÀNG =======================
    KichBan(
        id="gui-dong-ngay", nhom="Gửi hàng", thoi_gian="≈ 1 phút", nhan=["Đóng cửa ngay"],
        ten="Bỏ hàng rồi đóng cửa ngay",
        tom_tat="Người gửi nhập mã gửi hàng, bỏ hàng, xác nhận, đóng cửa ⇒ người nhận có mã lấy hàng.",
        chuan_bi="gui-cho-bo", cua="tu-dong",
        buoc=[
            "Trên kiosk bấm **Mở tủ** rồi gõ mã gửi hàng **{ma_gui}**.",
            "Ô #{o} mở ⇒ bấm **Đã bỏ hàng xong**.",
            "Máy giả lập tự đóng cửa sau khoảng 6 giây.",
            "Muốn thử tiếp phần lấy hàng: gõ mã lấy hàng **{ma_nhan}** khi mã hiện ra.",
        ],
        mong_doi=[
            Tay("Kiosk hiện màn \"Ô Tủ #{o}\" với nút \"Đã bỏ hàng xong\""),
            Tu("Đơn chuyển Đang trong tủ", lambda r: r.don == "STORING"),
            Tu("Ô #{o} Đang dùng", lambda r: r.don == "STORING" and r.o == "OCCUPIED"),
            Tu("Người nhận có mã lấy hàng (người gửi không còn thấy mã)", lambda r: bool(r.ma_nhan)),
            KHONG_PHIEU_SAU_DONG,
        ],
    ),
    KichBan(
        id="gui-quen-dong", nhom="Gửi hàng", thoi_gian="≈ 5 phút", nhan=["Quên đóng cửa", "Ô có đồ", "Phiếu KTV"],
        ten="Bỏ hàng rồi QUÊN đóng cửa",
        tom_tat="Ô đang có đồ mà cửa mở quá mốc ⇒ phiếu cho KTV, người gửi được nhắc, người nhận vẫn lấy được; "
                "lấy xong ô chờ KTV kiểm tra.",
        chuan_bi="gui-cho-bo", cua="giu", nut_ktv=True,
        buoc=[
            "Trên kiosk bấm **Mở tủ**, gõ mã gửi hàng **{ma_gui}**, rồi bấm **Đã bỏ hàng xong**.",
            "Đừng đóng cửa: công cụ giữ cửa ô #{o} MỞ.",
            "Chờ qua mốc {moc} (phiếu thường có trong khoảng 1 phút sau mốc).",
            "Bấm **Đóng cửa**.",
            "Người nhận lấy hàng: **Mở tủ** → gõ **{ma_nhan}** (lần này cửa tự đóng).",
            "KTV hoàn tất phiếu trên app (tài khoản {ktv}) hoặc bấm **KTV hoàn tất phiếu**.",
        ],
        mong_doi=[
            Tu("Đơn chuyển Đang trong tủ", lambda r: r.don in ("STORING", "COMPLETED")),
            KIOSK_NHAC,
            PHIEU_TAO,
            Tu("Người gửi nhận thông báo \"Cửa ô chưa đóng\"", lambda r: bool(r.kh_tb)),
            KTV_DUOC_BAO,
            ADMIN_THAY,
            Tu("Ô #{o} vẫn Đang dùng khi có phiếu (người nhận vẫn lấy được)",
               lambda r: bool(r.phieu) and r.don == "STORING" and r.o == "OCCUPIED"),
            Tu("Người nhận lấy hàng xong: đơn Hoàn tất", lambda r: r.don == "COMPLETED"),
            Tu("Lấy xong: ô #{o} chuyển Chờ kiểm tra (chưa giao khách mới)",
               lambda r: r.don == "COMPLETED" and bool(r.phieu) and r.o == "PENDING_CHECK",
               goi_y="Chỉ đúng nếu người nhận lấy hàng TRƯỚC khi KTV hoàn tất phiếu."),
            PHIEU_XONG,
            Tu("Ô #{o} hoạt động lại (Trống) sau khi KTV hoàn tất",
               lambda r: r.phieu_xong and r.don == "COMPLETED" and r.o == "AVAILABLE"),
        ],
    ),
    # ======================= THUÊ Ô =======================
    KichBan(
        id="thue-cat-do", nhom="Thuê ô", thoi_gian="≈ 1 phút", nhan=["Đóng cửa ngay"],
        ten="Thuê ô: cất đồ lần đầu rồi đóng cửa",
        tom_tat="Người thuê nhập mã thuê, cất đồ, xác nhận ⇒ lượt thuê bắt đầu.",
        chuan_bi="thue-cho-cat", cua="tu-dong",
        buoc=[
            "Trên kiosk bấm **Mở tủ** rồi gõ mã thuê ô **{ma_thue}**.",
            "Ô #{o} mở ⇒ bấm **Đã bỏ hàng xong** (cất đồ xong).",
            "Máy giả lập tự đóng cửa sau khoảng 6 giây.",
        ],
        mong_doi=[
            Tay("Kiosk hiện màn \"Ô Tủ #{o}\" với nút \"Đã bỏ hàng xong\""),
            Tu("Lượt thuê bắt đầu (đơn Đang thuê)", lambda r: r.don == "STORING"),
            Tu("Ô #{o} Đang dùng", lambda r: r.don == "STORING" and r.o == "OCCUPIED"),
            KHONG_PHIEU_SAU_DONG,
        ],
    ),
    KichBan(
        id="thue-quen-dong", nhom="Thuê ô", thoi_gian="≈ 4 phút", nhan=["Quên đóng cửa", "Ô có đồ", "Phiếu KTV"],
        ten="Thuê ô: mở lại lấy đồ rồi QUÊN đóng cửa",
        tom_tat="Mở lại ô thuê không kết thúc lượt thuê; cửa mở quá mốc ⇒ phiếu cho KTV, người thuê được nhắc.",
        chuan_bi="thue-dang-thue", cua="giu", nut_ktv=True,
        buoc=[
            "Trên kiosk bấm **Mở tủ** rồi gõ mã thuê ô **{ma_thue}**.",
            "Kiosk hỏi kết thúc hay dùng tiếp ⇒ bấm **Chỉ lấy/cất đồ — tiếp tục thuê** (nút dưới).",
            "Đừng đóng cửa: công cụ giữ cửa ô #{o} MỞ. Chờ qua mốc {moc}.",
            "Bấm **Đóng cửa**.",
            "KTV hoàn tất phiếu trên app (tài khoản {ktv}) hoặc bấm **KTV hoàn tất phiếu**.",
        ],
        mong_doi=[
            Tu("Mở lại ô KHÔNG kết thúc lượt thuê", lambda r: r.da_mo and r.dong_lau(5) and r.don == "STORING",
               lambda r: r.da_mo and r.don == "COMPLETED"),
            KIOSK_NHAC,
            PHIEU_TAO,
            Tu("Người thuê nhận thông báo \"Cửa ô chưa đóng\"", lambda r: bool(r.kh_tb)),
            KTV_DUOC_BAO,
            ADMIN_THAY,
            Tu("Ô #{o} vẫn Đang dùng (đồ của người thuê còn trong ô)",
               lambda r: bool(r.phieu) and r.o == "OCCUPIED"),
            PHIEU_XONG,
            Tu("KTV hoàn tất xong ô vẫn Đang dùng, lượt thuê vẫn chạy",
               lambda r: r.phieu_xong and r.o == "OCCUPIED" and r.don == "STORING"),
        ],
    ),
    KichBan(
        id="thue-ket-thuc", nhom="Thuê ô", thoi_gian="≈ 1 phút", nhan=["Kết thúc thuê"],
        ten="Thuê ô: kết thúc thuê tại kiosk",
        tom_tat="Người thuê mở ô, lấy hết đồ, bấm kết thúc thuê ⇒ đơn hoàn tất, ô trống.",
        chuan_bi="thue-dang-thue", cua="tu-dong",
        buoc=[
            "Trên kiosk bấm **Mở tủ** rồi gõ mã thuê ô **{ma_thue}**.",
            "Bấm **Lấy hết đồ & kết thúc thuê**, rồi bấm **Kết thúc thuê** ở hộp hỏi lại.",
            "Máy giả lập tự đóng cửa sau khoảng 6 giây.",
        ],
        mong_doi=[
            Tay("Kiosk hỏi lại trước khi kết thúc thuê"),
            Tu("Đơn thuê Hoàn tất", lambda r: r.don == "COMPLETED"),
            Tu("Ô #{o} về Trống", lambda r: r.don == "COMPLETED" and not r.cua_mo and r.o == "AVAILABLE"),
            KHONG_PHIEU_SAU_DONG,
        ],
    ),
    # ======================= MÃ =======================
    KichBan(
        id="ma-sai", nhom="Mã mở tủ", thoi_gian="≈ 30 giây", nhan=["Mã sai"],
        ten="Nhập mã sai",
        tom_tat="Mã không thuộc đơn nào ⇒ kiosk báo sai, không ô nào mở.",
        chuan_bi="khong", cua="tu-dong",
        buoc=[
            "Trên kiosk bấm **Mở tủ** rồi gõ mã **{ma_sai}**.",
            "Chỉ thử 1–2 lần: sai 5 lần liền thì kiosk tạm khoá nhập mã một lúc (chống dò mã).",
        ],
        mong_doi=[
            Tay("Kiosk báo \"Mã không hợp lệ hoặc đã hết hạn\""),
            Tu("Không ô nào mở trong 30 giây", lambda r: r.da_cho(30) and not r.co_o_nao_mo,
               lambda r: r.co_o_nao_mo),
        ],
    ),
]


def tim(kich_ban_id: str) -> KichBan | None:
    return next((k for k in KICH_BAN if k.id == kich_ban_id), None)


def kiem_hop_le():
    """Lỗi khai báo tình huống (dùng trong test và lúc khởi động)."""
    loi, ids = [], set()
    for k in KICH_BAN:
        if k.id in ids:
            loi.append(f"Trùng id {k.id}")
        ids.add(k.id)
        if k.chuan_bi not in CHUAN_BI:
            loi.append(f"{k.id}: chuan_bi lạ {k.chuan_bi}")
        if k.cua not in CUA:
            loi.append(f"{k.id}: cua lạ {k.cua}")
        if k.cua == "dong-sau" and k.dong_sau <= 0:
            loi.append(f"{k.id}: cua dong-sau cần dong_sau > 0")
        if not k.buoc or not k.mong_doi:
            loi.append(f"{k.id}: thiếu bước hoặc kết quả mong đợi")
    return loi
