"""Các tình huống thử kiosk. Thêm / sửa tình huống: chỉ sửa danh sách KICH_BAN ở cuối file.

Công cụ KHÔNG đăng nhập, KHÔNG tạo đơn: người thử đặt đơn trên app bằng tài khoản đang có trên production, gõ mã trên
kiosk ảo như khách. Công cụ chỉ là phần cứng của tủ (khoá, cảm biến cửa). Bảng thử chỉ HIỆN HƯỚNG DẪN của tình huống
được bấm (chuẩn bị, các bước, kết quả cần thấy): cửa ô KHÔNG tự đóng, người thử tự bấm "Đóng cửa ô #N" đúng lúc
tình huống cần (đóng ngay / quên đóng / quay lại đóng) và tự đối chiếu kết quả. Viết bước theo cách đó.
(`cua`, `giu_o`, `Tu(...)` bên dưới vẫn dùng cho API chạy tình huống cũ — api/chay; giao diện không gọi nữa.)

Mỗi tình huống gồm:
- `chuan_bi`: việc làm TRƯỚC khi bấm "Bắt đầu" (lúc này cửa tự đóng như thường). Trống ⇒ bắt đầu ngay khi chọn.
- `cua`: cửa của ô mở trong tình huống:
    "tu-dong"  — tự đóng khoảng 6 giây sau khi mở = khách đóng cửa ngay (ô mở ĐẦU TIÊN sau khi bắt đầu là ô của
                 tình huống);
    "giu"      — giữ MỞ tới khi người thử bấm "Đóng cửa" (tối đa 15 phút) = khách quên đóng;
    "dong-sau" — giữ mở `dong_sau` giây rồi tự đóng = khách quên rồi quay lại đóng.
- `giu_o` (bắt buộc với "giu" / "dong-sau"): trạng thái ô TRƯỚC khi mở của lần mở cần giữ — "OCCUPIED" = mở ô có đồ
  (lấy hàng, mở lại ô thuê), "RESERVED" = mở ô đã giữ chỗ (bỏ hàng). Mở ô vì việc khác (VD bỏ hàng lúc chuẩn bị) thì
  cửa tự đóng như thường. Lần mở khớp lúc còn chuẩn bị ⇒ tự bắt đầu; mỗi lần mở khớp sau khi cửa đã đóng ⇒ một vòng
  mới trên ô đó. `viec_giu`: tên việc đó cho người thử đọc ("mở ô lấy hàng").
- `buoc`: việc làm sau khi bắt đầu, theo thứ tự.
- `mong_doi`: kết quả cần thấy. `Tu(...)` công cụ tự chấm theo cửa ô và trạng thái ô (dữ liệu công khai của tủ);
  `Tay(...)` người thử tự xem trên kiosk / app / web admin rồi bấm Đúng / Sai. Hàm kiểm nhận `r` (lớp `Nhin` trong
  phien_thu.py): r.o (trạng thái ô), r.cua_mo, r.da_mo, r.tung_cho_kiem, r.co_o_nao_mo, r.qua_moc(), r.dong_lau(giay)…

Chữ trong ngoặc nhọn được thay khi chạy: {tu} mã tủ · {o} số ô · {moc} mốc "Báo cửa ô quên đóng sau" · {ktv} KTV
phụ trách tủ · {ma_sai} một mã sai. **chữ đậm** = tên nút trên kiosk / app / bảng thử.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


@dataclass
class Kiem:
    ten: str
    dat: Callable | None = None     # None ⇒ người thử tự đánh dấu
    hong: Callable | None = None    # điều kiện chắc chắn SAI (đánh trượt ngay)
    goi_y: str = ""

    @property
    def tu_dong(self) -> bool:
        return self.dat is not None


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
    cua: str
    buoc: list[str]
    mong_doi: list[Kiem]
    chuan_bi: list[str] = field(default_factory=list)
    dong_sau: int = 0
    thoi_gian: str = ""
    nhan: list[str] = field(default_factory=list)
    giu_o: tuple[str, ...] = ()
    viec_giu: str = ""


CUA = {"tu-dong", "giu", "dong-sau"}
TRANG_THAI_O = {"AVAILABLE", "RESERVED", "OCCUPIED", "PENDING_CHECK", "FAULT", "OUT_OF_SERVICE", "MAINTENANCE"}
LAY = {"giu_o": ("OCCUPIED",), "viec_giu": "mở ô lấy hàng"}
BO = {"giu_o": ("RESERVED",), "viec_giu": "mở ô bỏ hàng"}
MO_LAI_THUE = {"giu_o": ("OCCUPIED",), "viec_giu": "mở lại ô đang thuê"}

# ---------------------------------------------------------------- việc làm trên app (tài khoản thật / demo)
APP_GUI = ("App, tài khoản **người gửi**: **Gửi hàng** → tủ **{tu}** → người nhận là một tài khoản KHÁC → thanh toán "
           "(màn VietQR có nút **Giả lập thanh toán (test)**).")
KIOSK_BO = ("Kiosk: **Mở tủ** → gõ **mã gửi hàng** (trong app người gửi) → **Đã bỏ hàng xong** → bấm **Đóng cửa ô "
            "#N** ở thẻ Cửa ô của bảng thử.")
APP_THUE = ("App, tài khoản **người thuê**: **Thuê tủ** → tủ **{tu}** → thanh toán (màn VietQR có nút **Giả lập thanh "
            "toán (test)**).")
KIOSK_CAT = ("Kiosk: **Mở tủ** → gõ **mã thuê** (trong app) → **Đã bỏ hàng xong** → bấm **Đóng cửa ô #N** ở thẻ Cửa ô "
             "của bảng thử.")
CHUAN_BI_LAY = [APP_GUI, KIOSK_BO, "App, tài khoản **người nhận**: đơn nhận có **mã lấy hàng**."]
CHUAN_BI_DANG_THUE = [APP_THUE, KIOSK_CAT]

# ---------------------------------------------------------------- kiểm dùng chung
def _o_trong_khong_phieu(r) -> bool:
    return r.da_mo and not r.cua_mo and r.o == "AVAILABLE" and not r.tung_cho_kiem


KHONG_PHIEU_O_TRONG = Tu(
    "Không có phiếu sự cố — ô #{o} không chuyển \"Chờ kiểm tra\"",
    lambda r: _o_trong_khong_phieu(r) and r.dong_lau(45),
    lambda r: r.tung_cho_kiem,
    "Ô trống mà có phiếu \"Cửa ô quên đóng\" thì máy chủ chuyển ô sang Chờ kiểm tra. Xem thẻ Ô của tủ khoảng 45 giây sau "
    "khi đóng cửa.")

KHONG_PHIEU_O_CO_DO = Tay(
    "Không có phiếu \"Cửa ô #{o} quên đóng\"",
    "Xem web admin › Bảo trì & sự cố tủ, hoặc app của {ktv}, sau mốc {moc}.")

DON_TRONG_TU = Tay("Đơn chuyển \"Đang trong tủ\"", "Xem trong app người gửi.")

KIOSK_MAN_O = Tay("Kiosk hiện màn \"Ô Tủ #{o}\" với nút \"Đã bỏ hàng xong\"")

KIOSK_NHAC = Tay("Kiosk hiện \"Vui lòng đóng cửa ô #{o}\", kêu bíp, không tự về màn chính khi cửa còn mở")

KIOSK_QUA_MOC = Tay("Qua mốc: kiosk đổi sang \"Cửa ô #{o} vẫn đang mở\" + \"Đã báo kỹ thuật viên tới kiểm tra\"")

CO_PHIEU = Tay(
    "Có phiếu \"Cửa ô #{o} quên đóng\"",
    "Thường có sau khi cửa mở {moc} tới {moc} + 1 phút (hệ thống quét 30 giây một lần). Xem web admin › Bảo trì & "
    "sự cố tủ hoặc app của {ktv}.")

KTV_DUOC_BAO = Tay(
    "KTV phụ trách tủ nhận thông báo \"Cửa ô chưa đóng\"",
    "App của {ktv}: bấm thông báo là mở thẳng bảng \"Nghiệm thu hoàn tất sửa chữa\".")

ADMIN_THAY = Tay(
    "Admin thấy thông báo \"Cửa ô chưa đóng\" và phiếu ở web › Bảo trì & sự cố tủ",
    "Bấm chuông thông báo trên web admin ⇒ mở đúng phiếu.")

CHAN_KHI_MO = Tay(
    "KTV KHÔNG hoàn tất được phiếu khi cửa còn mở",
    "Trên app {ktv}, bấm hoàn tất lúc cửa ô còn mở (chưa bấm Đóng cửa) — app phải báo cửa chưa đóng.")

PHIEU_XONG = Tay("KTV hoàn tất phiếu sau khi đóng cửa, không cần ảnh", "Trên app của {ktv}.")


def _o_dang_dung_khi_qua_moc(r) -> bool:
    return r.qua_moc(30) and r.o == "OCCUPIED"


# ---------------------------------------------------------------- danh sách tình huống
KICH_BAN: list[KichBan] = [
    # ======================= LẤY HÀNG =======================
    KichBan(
        id="lay-dong-ngay", nhom="Lấy hàng", thoi_gian="≈ 1 phút", nhan=["Đóng cửa ngay"],
        ten="Lấy hàng rồi đóng cửa ngay",
        tom_tat="Người nhận nhập mã, lấy hàng và đóng cửa như bình thường.",
        chuan_bi=CHUAN_BI_LAY, cua="tu-dong",
        buoc=[
            "Kiosk: **Mở tủ** → gõ **mã lấy hàng** (app người nhận).",
            "Ô mở ⇒ bấm **Đóng cửa ô #{o}** ở thẻ Cửa ô ngay (= khách lấy hàng rồi đóng cửa).",
            "Đợi kiosk báo cửa đã đóng và tự về màn chính.",
            "Bấm **Mở tủ** và gõ lại đúng mã đó một lần nữa.",
        ],
        mong_doi=[
            Tay("Kiosk hiện \"Đã mở khóa!\" kèm ô #{o}"),
            Tay("Đơn chuyển \"Hoàn tất\" ngay khi ô mở", "Xem trong app người nhận hoặc người gửi. Nếu vẫn \"Đang "
                "trong tủ\" là lỗi chốt đơn sau khi lấy ở tủ."),
            Tu("Ô #{o} về Trống", lambda r: r.da_mo and not r.cua_mo and r.o == "AVAILABLE"),
            Tay("Kiosk báo \"Đã đóng cửa ô #{o}. Cảm ơn bạn!\" rồi về màn chính sau vài giây"),
            Tay("Gõ lại mã cũ: kiosk báo \"Mã không hợp lệ hoặc đã hết hạn\", không ô nào mở"),
            KHONG_PHIEU_O_TRONG,
        ],
    ),
    KichBan(
        id="lay-quen-dong", nhom="Lấy hàng", thoi_gian="≈ 4 phút", nhan=["Quên đóng cửa", "Phiếu KTV"],
        ten="Lấy hàng rồi QUÊN đóng cửa",
        tom_tat="Cửa ô mở quá mốc ⇒ kiosk nhắc, hệ thống tạo phiếu cho KTV tủ, ô chờ KTV kiểm tra rồi mới dùng lại.",
        chuan_bi=CHUAN_BI_LAY, cua="giu", **LAY,
        buoc=[
            "Kiosk: **Mở tủ** → gõ **mã lấy hàng** (app người nhận).",
            "Ô mở ⇒ KHÔNG bấm Đóng cửa: để cửa ô MỞ (khách quên đóng).",
            "Chờ qua mốc {moc} tính từ lúc ô mở (phiếu thường có trong khoảng 1 phút sau mốc) — xem đồng hồ \"mở được\" "
            "cạnh nút Đóng cửa ở thẻ Cửa ô.",
            "App {ktv}: mở phiếu, thử hoàn tất lúc cửa còn mở — phải bị từ chối.",
            "Bấm **Đóng cửa ô #{o}** ở thẻ Cửa ô (= KTV tới đóng cửa ô).",
            "App {ktv}: hoàn tất phiếu (không cần ảnh).",
        ],
        mong_doi=[
            KIOSK_NHAC,
            Tay("Đơn chuyển \"Hoàn tất\" ngay khi ô mở (khách đã lấy hàng)", "Xem trong app người nhận / người gửi."),
            KIOSK_QUA_MOC,
            CO_PHIEU,
            Tu("Ô #{o} chuyển \"Chờ kiểm tra\" — không giao cho khách mới", lambda r: r.tung_cho_kiem,
               goi_y="Máy chủ chuyển ô trống sang Chờ kiểm tra khi có phiếu \"Cửa ô quên đóng\"."),
            KTV_DUOC_BAO,
            ADMIN_THAY,
            CHAN_KHI_MO,
            PHIEU_XONG,
            Tu("Ô #{o} hoạt động lại (Trống) sau khi KTV hoàn tất",
               lambda r: r.tung_cho_kiem and not r.cua_mo and r.o == "AVAILABLE"),
        ],
    ),
    KichBan(
        id="lay-quen-quay-lai", nhom="Lấy hàng", thoi_gian="≈ 4 phút", nhan=["Quên rồi đóng trước mốc"],
        ten="Lấy hàng, quên đóng rồi quay lại đóng trước mốc",
        tom_tat="Cửa mở 45 giây rồi mới đóng (trước mốc) ⇒ kiosk nhắc rồi thôi, không có phiếu.",
        chuan_bi=CHUAN_BI_LAY, cua="dong-sau", dong_sau=45, **LAY,
        buoc=[
            "Kiosk: **Mở tủ** → gõ **mã lấy hàng** (app người nhận).",
            "Ô mở ⇒ để cửa mở khoảng 45 giây (đồng hồ \"mở được\" ở thẻ Cửa ô), rồi bấm **Đóng cửa ô #{o}** — phải TRƯỚC "
            "mốc {moc} (khách quên rồi quay lại đóng).",
            "Xem kiosk: nhắc đóng cửa trong lúc mở, báo đã đóng khi cửa đóng.",
            "Chờ qua mốc {moc} để chắc chắn không có phiếu.",
        ],
        mong_doi=[
            KIOSK_NHAC,
            Tay("Khi cửa đóng: kiosk báo \"Đã đóng cửa ô #{o}. Cảm ơn bạn!\" rồi về màn chính"),
            Tay("Đơn chuyển \"Hoàn tất\"", "Xem trong app người nhận / người gửi."),
            Tu("Ô #{o} về Trống", lambda r: r.da_mo and not r.cua_mo and r.o == "AVAILABLE"),
            Tu("Không tạo phiếu (đã qua mốc) — ô không chuyển \"Chờ kiểm tra\"",
               lambda r: _o_trong_khong_phieu(r) and r.qua_moc(60), lambda r: r.tung_cho_kiem,
               "Qua mốc + 1 phút mà ô vẫn Trống (xem thẻ Ô của tủ)."),
        ],
    ),
    # ======================= GỬI HÀNG =======================
    KichBan(
        id="gui-dong-ngay", nhom="Gửi hàng", thoi_gian="≈ 1 phút", nhan=["Đóng cửa ngay"],
        ten="Bỏ hàng rồi đóng cửa ngay",
        tom_tat="Người gửi nhập mã gửi hàng, bỏ hàng, xác nhận, đóng cửa ⇒ người nhận có mã lấy hàng.",
        cua="tu-dong",
        buoc=[
            APP_GUI,
            "Kiosk: **Mở tủ** → gõ **mã gửi hàng** (trong app người gửi).",
            "Ô mở ⇒ bấm **Đã bỏ hàng xong** trên kiosk, rồi bấm **Đóng cửa ô #{o}** ở thẻ Cửa ô.",
        ],
        mong_doi=[
            KIOSK_MAN_O,
            DON_TRONG_TU,
            Tu("Ô #{o} Đang dùng", lambda r: r.da_mo and r.o == "OCCUPIED"),
            Tay("Người nhận có mã lấy hàng; người gửi không còn thấy mã", "Xem app người nhận và app người gửi."),
            KHONG_PHIEU_O_CO_DO,
        ],
    ),
    KichBan(
        id="gui-quen-dong", nhom="Gửi hàng", thoi_gian="≈ 5 phút", nhan=["Quên đóng cửa", "Ô có đồ", "Phiếu KTV"],
        ten="Bỏ hàng rồi QUÊN đóng cửa",
        tom_tat="Ô đang có đồ mà cửa mở quá mốc ⇒ phiếu cho KTV, người gửi được nhắc, người nhận vẫn lấy được; "
                "lấy xong ô chờ KTV kiểm tra.",
        cua="giu", **BO,
        buoc=[
            APP_GUI,
            "Kiosk: **Mở tủ** → gõ **mã gửi hàng** → **Đã bỏ hàng xong**.",
            "KHÔNG bấm Đóng cửa: để cửa ô MỞ.",
            "Chờ qua mốc {moc} tính từ lúc ô mở (phiếu thường có trong khoảng 1 phút sau mốc).",
            "Bấm **Đóng cửa ô #{o}** ở thẻ Cửa ô.",
            "Người nhận lấy hàng: **Mở tủ** → gõ **mã lấy hàng** → lấy xong bấm **Đóng cửa ô #{o}** ngay.",
            "App {ktv}: hoàn tất phiếu.",
        ],
        mong_doi=[
            DON_TRONG_TU,
            KIOSK_NHAC,
            CO_PHIEU,
            Tay("Người gửi nhận thông báo \"Cửa ô chưa đóng\"", "Xem app người gửi."),
            KTV_DUOC_BAO,
            ADMIN_THAY,
            Tu("Ô #{o} vẫn Đang dùng khi quá mốc (người nhận vẫn lấy được)", _o_dang_dung_khi_qua_moc),
            Tay("Người nhận lấy hàng xong: đơn \"Hoàn tất\"", "Xem app người nhận."),
            Tu("Lấy xong: ô #{o} chuyển \"Chờ kiểm tra\" (chưa giao khách mới)", lambda r: r.tung_cho_kiem,
               goi_y="Chỉ đúng nếu người nhận lấy hàng TRƯỚC khi KTV hoàn tất phiếu."),
            PHIEU_XONG,
            Tu("Ô #{o} hoạt động lại (Trống) sau khi KTV hoàn tất",
               lambda r: r.tung_cho_kiem and not r.cua_mo and r.o == "AVAILABLE"),
        ],
    ),
    KichBan(
        id="gui-tai-kiosk", nhom="Gửi hàng", thoi_gian="≈ 2 phút", nhan=["Tạo đơn tại kiosk", "Đóng cửa ngay"],
        ten="Tạo đơn gửi ngay tại kiosk rồi bỏ hàng",
        tom_tat="Người gửi tạo đơn gửi hàng trên kiosk (không cần app), trả tiền, bỏ hàng ⇒ người nhận có mã lấy hàng; "
                "kiosk không hiện mã lấy hàng, không cho gửi cho chính mình (F2-G16).",
        cua="tu-dong",
        buoc=[
            "Kiosk: **Gửi Đồ / Thuê Tủ** → đăng nhập bằng tài khoản **người gửi** → chạm một ô **tiêu chuẩn** Trống → "
            "**Tiếp tục đặt tủ**.",
            "Bấm **Gửi hàng cho người khác** ở đầu màn. Gõ email của chính mình vào ô email người nhận để thấy kiosk chặn, "
            "rồi sửa thành SĐT + email của một tài khoản KHÁC → **Tạo đơn gửi hàng**.",
            "Màn VietQR: bấm **Giả lập thanh toán (test)** ⇒ ô tự mở.",
            "Ô mở ⇒ bấm **Đã bỏ hàng xong** trên kiosk, rồi bấm **Đóng cửa ô #{o}** ở thẻ Cửa ô.",
        ],
        mong_doi=[
            Tay("Gõ email / SĐT của chính mình ⇒ kiosk báo \"tài khoản của chính bạn\", nút Tạo đơn gửi hàng bị khoá"),
            KIOSK_MAN_O,
            Tay("Màn \"Ô Tủ #{o}\" KHÔNG hiện mã nào; nhắc chỉ khi bấm \"Đã bỏ hàng xong\" mới gửi mã, email người nhận bị che một phần"),
            Tu("Ô #{o} Đang dùng", lambda r: r.da_mo and r.o == "OCCUPIED"),
            Tay("Màn \"Đã bỏ hàng!\" có mã đơn + người nhận, KHÔNG có mã lấy hàng"),
            Tay("Người nhận có mã lấy hàng; người gửi không thấy mã",
                "Xem email người nhận (cả mục Spam) + app người nhận; app người gửi có thông báo \"Đã gửi hàng vào tủ\" ghi mã đã gửi qua kênh nào."),
            KHONG_PHIEU_O_CO_DO,
        ],
    ),
    # ======================= THUÊ Ô =======================
    KichBan(
        id="thue-cat-do", nhom="Thuê ô", thoi_gian="≈ 1 phút", nhan=["Đóng cửa ngay"],
        ten="Thuê ô: cất đồ lần đầu rồi đóng cửa",
        tom_tat="Người thuê nhập mã thuê, cất đồ, xác nhận ⇒ lượt thuê bắt đầu.",
        cua="tu-dong",
        buoc=[
            APP_THUE,
            "Kiosk: **Mở tủ** → gõ **mã thuê** (trong app).",
            "Ô mở ⇒ bấm **Đã bỏ hàng xong** (cất đồ xong), rồi bấm **Đóng cửa ô #{o}** ở thẻ Cửa ô.",
        ],
        mong_doi=[
            KIOSK_MAN_O,
            Tay("Lượt thuê bắt đầu (đơn \"Đang thuê\")", "Xem trong app người thuê."),
            Tu("Ô #{o} Đang dùng", lambda r: r.da_mo and r.o == "OCCUPIED"),
            KHONG_PHIEU_O_CO_DO,
        ],
    ),
    KichBan(
        id="thue-quen-dong", nhom="Thuê ô", thoi_gian="≈ 4 phút", nhan=["Quên đóng cửa", "Ô có đồ", "Phiếu KTV"],
        ten="Thuê ô: mở lại lấy đồ rồi QUÊN đóng cửa",
        tom_tat="Mở lại ô thuê không kết thúc lượt thuê; cửa mở quá mốc ⇒ phiếu cho KTV, người thuê được nhắc.",
        chuan_bi=CHUAN_BI_DANG_THUE, cua="giu", **MO_LAI_THUE,
        buoc=[
            "Kiosk: **Mở tủ** → gõ **mã thuê**.",
            "Kiosk hỏi kết thúc hay dùng tiếp ⇒ bấm **Chỉ lấy/cất đồ — tiếp tục thuê** (nút dưới).",
            "KHÔNG bấm Đóng cửa: để cửa ô MỞ. Chờ qua mốc {moc} tính từ lúc ô mở.",
            "Bấm **Đóng cửa ô #{o}** ở thẻ Cửa ô.",
            "App {ktv}: hoàn tất phiếu.",
        ],
        mong_doi=[
            Tay("Mở lại ô KHÔNG kết thúc lượt thuê", "App người thuê vẫn ghi \"Đang thuê\"."),
            KIOSK_NHAC,
            CO_PHIEU,
            Tay("Người thuê nhận thông báo \"Cửa ô chưa đóng\"", "Xem app người thuê."),
            KTV_DUOC_BAO,
            ADMIN_THAY,
            Tu("Ô #{o} vẫn Đang dùng khi quá mốc (đồ của người thuê còn trong ô)", _o_dang_dung_khi_qua_moc),
            PHIEU_XONG,
            Tu("Đóng cửa xong ô #{o} vẫn Đang dùng (lượt thuê vẫn chạy)",
               lambda r: r.qua_moc(30) and r.dong_lau(5) and r.o == "OCCUPIED"),
        ],
    ),
    KichBan(
        id="thue-ket-thuc", nhom="Thuê ô", thoi_gian="≈ 1 phút", nhan=["Kết thúc thuê"],
        ten="Thuê ô: kết thúc thuê tại kiosk",
        tom_tat="Người thuê mở ô, lấy hết đồ, bấm kết thúc thuê ⇒ đơn hoàn tất, ô trống.",
        chuan_bi=CHUAN_BI_DANG_THUE, cua="tu-dong",
        buoc=[
            "Kiosk: **Mở tủ** → gõ **mã thuê**.",
            "Bấm **Lấy hết đồ & kết thúc thuê**, rồi bấm **Kết thúc thuê** ở hộp hỏi lại.",
            "Lấy đồ xong ⇒ bấm **Đóng cửa ô #{o}** ở thẻ Cửa ô.",
        ],
        mong_doi=[
            Tay("Kiosk hỏi lại trước khi kết thúc thuê"),
            Tay("Đơn thuê \"Hoàn tất\"", "Xem trong app người thuê."),
            Tu("Ô #{o} về Trống", lambda r: r.da_mo and not r.cua_mo and r.o == "AVAILABLE"),
            KHONG_PHIEU_O_TRONG,
        ],
    ),
    # ======================= MÃ =======================
    KichBan(
        id="ma-sai", nhom="Mã mở tủ", thoi_gian="≈ 30 giây", nhan=["Mã sai"],
        ten="Nhập mã sai",
        tom_tat="Gõ một mã không thuộc đơn nào ⇒ kiosk báo lỗi, không ô nào mở.",
        cua="tu-dong",
        buoc=["Kiosk: **Mở tủ** → gõ mã **{ma_sai}**."],
        mong_doi=[
            Tay("Kiosk báo \"Mã không hợp lệ hoặc đã hết hạn\""),
            Tu("Không ô nào mở", lambda r: r.da_cho(20) and not r.co_o_nao_mo, lambda r: r.co_o_nao_mo,
               "Thẻ Cửa ô không có ô nào mở."),
        ],
    ),
]


def tim(kich_ban_id: str) -> KichBan | None:
    return next((k for k in KICH_BAN if k.id == kich_ban_id), None)


def kiem_hop_le():
    """Lỗi khai báo (để test bắt): trùng id, cửa không hợp lệ, thiếu bước / kết quả, đóng sau mà không có số giây,
    giữ cửa mà không nói giữ lần mở nào."""
    loi = []
    ids = [k.id for k in KICH_BAN]
    if len(ids) != len(set(ids)):
        loi.append("Trùng id tình huống")
    for k in KICH_BAN:
        if k.cua not in CUA:
            loi.append(f"{k.id}: cửa '{k.cua}' không hợp lệ")
        if k.cua == "dong-sau" and k.dong_sau <= 0:
            loi.append(f"{k.id}: 'dong-sau' cần dong_sau > 0")
        if not k.buoc or not k.mong_doi:
            loi.append(f"{k.id}: thiếu bước hoặc kết quả mong đợi")
        if k.cua in ("giu", "dong-sau") and not (k.giu_o and k.viec_giu):
            loi.append(f"{k.id}: '{k.cua}' cần giu_o + viec_giu (giữ lần mở nào)")
        if k.cua == "tu-dong" and k.giu_o:
            loi.append(f"{k.id}: 'tu-dong' không giữ cửa — bỏ giu_o")
        if not set(k.giu_o) <= TRANG_THAI_O:
            loi.append(f"{k.id}: giu_o có trạng thái ô lạ {sorted(set(k.giu_o) - TRANG_THAI_O)}")
    return loi
