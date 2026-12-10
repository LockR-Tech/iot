"""Gọi API Lock.R cho bảng thử kiosk — chỉ dùng thư viện chuẩn.

Mặc định gọi production (`https://api.locker-drone.tech`, đổi bằng biến môi trường `LOCKR_API`). Tài khoản là tài
khoản người thử nhập trong Cài đặt — demo hay thật (email hoặc số điện thoại + mật khẩu). Công cụ chỉ đụng tới đơn
do chính nó tạo và phiếu do lượt thử của nó gây ra.
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request

DEMO_DOMAIN = "@demo.lockr.test"


class ApiError(Exception):
    """Lỗi trả về từ máy chủ (`status` 0 = không gọi được tới máy chủ)."""

    def __init__(self, status: int, code: str | None, message: str | None):
        super().__init__(message or code or f"HTTP {status}")
        self.status = status
        self.code = code or ""
        self.message = message or code or f"HTTP {status}"


def la_tai_khoan_demo(tai_khoan: str) -> bool:
    return bool(tai_khoan) and tai_khoan.strip().lower().endswith(DEMO_DOMAIN)


GOI_Y_DANG_NHAP = {
    "AUTH_INVALID": "Sai tài khoản hoặc mật khẩu. Tài khoản tạo bằng Google / mã OTP điện thoại thường chưa có mật "
                    "khẩu — đặt mật khẩu trong app (Tài khoản) rồi nhập lại.",
}


class Api:
    def __init__(self, base: str, timeout: float = 20):
        self.base = base.rstrip("/")
        self.timeout = timeout

    def goi(self, method: str, path: str, body=None, token: str | None = None, query: dict | None = None):
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "lockr-kiosk-thu/1")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            try:
                payload = json.loads(e.read() or b"{}")
            except ValueError:
                payload = {}
            raise ApiError(e.code, payload.get("code"), payload.get("message")) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ApiError(0, "NETWORK", f"Không gọi được máy chủ ({e})") from None
        try:
            payload = json.loads(raw or b"{}")
        except ValueError:
            raise ApiError(0, "BAD_JSON", "Máy chủ trả về dữ liệu không đọc được") from None
        if isinstance(payload, dict) and payload.get("success") is False:
            raise ApiError(200, payload.get("code"), payload.get("message"))
        return payload.get("data") if isinstance(payload, dict) and "data" in payload else payload

    # ---- Công khai (không cần đăng nhập) ----
    def cai_dat_cong_khai(self, scope: str) -> dict:
        return self.goi("GET", f"/api/settings/{scope}/public") or {}

    def ds_tu(self) -> list[dict]:
        """Mọi tủ (công khai): id, code, name, status, acceptingOrders, online, assignedTechnicianId…"""
        data = self.goi("GET", "/api/lockers") or []
        return data.get("content", []) if isinstance(data, dict) else data

    def so_do_tu(self, locker_id: int) -> dict:
        return self.goi("GET", f"/api/lockers/{locker_id}/layout") or {}

    def mo_bang_ma(self, locker_id: int, code: str, token: str | None = None) -> dict:
        return self.goi("POST", "/api/iot/unlock-with-code", {"lockerId": locker_id, "code": code}, token) or {}

    def xac_nhan_bo_hang_bang_ma(self, locker_id: int, code: str) -> dict:
        return self.goi("POST", "/api/iot/confirm-drop-with-code", {"lockerId": locker_id, "code": code}) or {}

    def ket_thuc_thue_bang_ma(self, locker_id: int, code: str) -> dict:
        return self.goi("POST", "/api/iot/end-rental-with-code", {"lockerId": locker_id, "code": code}) or {}

    # ---- Tài khoản ----
    def dang_nhap(self, tai_khoan: str, mat_khau: str) -> dict:
        if not mat_khau:
            raise ApiError(0, "NO_PASSWORD", f"{tai_khoan}: chưa có mật khẩu — bấm ⚙ Cài đặt để nhập.")
        try:
            return self.goi("POST", "/api/auth/login", {"identifier": tai_khoan.strip(), "password": mat_khau}) or {}
        except ApiError as e:
            goi_y = GOI_Y_DANG_NHAP.get(e.code)
            if goi_y:
                raise ApiError(e.status, e.code, f"{tai_khoan}: {goi_y}") from None
            raise


class TaiKhoan:
    """Một tài khoản đã đăng nhập (email hoặc số điện thoại); tự đăng nhập lại khi token hết hạn (401)."""

    def __init__(self, api: Api, tai_khoan: str, mat_khau_fn):
        self.api = api
        self.email = tai_khoan.strip()  # tên giữ cho gọn: có thể là email hoặc số điện thoại
        self._mat_khau_fn = mat_khau_fn
        self.token: str | None = None
        self.user_id: int | None = None
        self._lock = threading.Lock()

    def dang_nhap(self):
        with self._lock:
            data = self.api.dang_nhap(self.email, self._mat_khau_fn() or "")
            token = data.get("accessToken")
            if not token:
                raise ApiError(200, data.get("code") or "LOGIN_FAILED",
                               f"{self.email}: đăng nhập không trả token (tài khoản cần OTP?)")
            self.token = token
            self.user_id = data.get("userId")
        return self

    def goi(self, method: str, path: str, body=None, query: dict | None = None):
        if not self.token:
            self.dang_nhap()
        try:
            return self.api.goi(method, path, body, self.token, query)
        except ApiError as e:
            if e.status != 401:
                raise
        self.dang_nhap()
        return self.api.goi(method, path, body, self.token, query)

    # ---- Đơn của khách ----
    def ho_so(self) -> dict:
        """Hồ sơ của chính tài khoản: email, số điện thoại, họ tên…"""
        return self.goi("GET", "/api/user/profile") or {}

    def tao_don_gui(self, locker_id: int, box_id: int, nguoi_nhan_email: str, ghi_chu: str,
                    nguoi_nhan_sdt: str | None = None, nguoi_nhan_ten: str | None = None) -> dict:
        return self.goi("POST", "/api/orders/send", {
            "lockerId": locker_id, "boxId": box_id,
            "receiverEmail": nguoi_nhan_email, "receiverPhone": nguoi_nhan_sdt or "0100999999",
            "receiverName": nguoi_nhan_ten or "Người nhận (thử kiosk)", "note": ghi_chu,
        })

    def tao_don_thue(self, locker_id: int, box_id: int, so_gio: int, ghi_chu: str) -> dict:
        return self.goi("POST", "/api/orders/rental", {
            "lockerId": locker_id, "boxId": box_id, "cellType": "STANDARD", "hours": so_gio, "note": ghi_chu,
        })

    def don(self, order_id: int) -> dict:
        return self.goi("GET", f"/api/orders/{order_id}") or {}

    def don_cua_toi(self) -> list:
        """Đơn của chính tài khoản này (người gửi / người thuê), như màn "Đơn của tôi" trên app."""
        ds = self.goi("GET", "/api/orders/my-orders") or []
        return ds if isinstance(ds, list) else []

    def don_nhan(self, order_id: int) -> dict:
        return self.goi("GET", f"/api/orders/incoming/{order_id}") or {}

    def huy_don(self, order_id: int) -> dict:
        return self.goi("PUT", f"/api/orders/{order_id}/cancel") or {}

    def thanh_toan_gia_lap(self, order_id: int) -> dict:
        """Tạo giao dịch SePay rồi giả lập đã nhận đủ tiền (chỉ chạy khi admin bật giả lập thanh toán)."""
        giao_dich = self.goi("POST", "/api/payments/checkout", {"orderId": order_id, "method": "SEPAY"}) or {}
        payment_id = giao_dich.get("id")
        if payment_id is None:
            raise ApiError(200, "NO_PAYMENT", "Tạo giao dịch thanh toán không trả mã giao dịch")
        return self.goi("POST", "/api/payments/simulate", {"paymentId": payment_id}) or {}

    def thong_bao(self, role: str | None = None) -> list:
        return self.goi("GET", "/api/notifications", query={"role": role} if role else None) or []

    # ---- KTV tủ ----
    def phieu_ktv(self) -> list:
        return self.goi("GET", "/api/locker-technician/reports", query={"all": "true"}) or []

    def phieu(self, report_id: int) -> dict:
        return self.goi("GET", f"/api/locker-technician/reports/{report_id}") or {}

    def nhan_phieu(self, report_id: int) -> dict:
        return self.goi("PUT", f"/api/locker-technician/reports/{report_id}/claim") or {}

    def hoan_tat_phieu(self, report_id: int, ghi_chu: str) -> dict:
        return self.goi("PUT", f"/api/locker-technician/reports/{report_id}/resolve", {"note": ghi_chu}) or {}
