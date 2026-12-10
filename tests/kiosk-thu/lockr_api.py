"""Đọc dữ liệu CÔNG KHAI của Lock.R cho bảng thử kiosk — chỉ dùng thư viện chuẩn, không đăng nhập.

Mặc định gọi production (`https://api.locker-drone.tech`, đổi bằng biến môi trường `LOCKR_API`). Công cụ chỉ đọc danh
sách tủ, sơ đồ ô của tủ và cài đặt công khai; đơn, mã, phiếu, thông báo người thử xem trên app / web bằng tài khoản
của mình.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request


class ApiError(Exception):
    """Lỗi trả về từ máy chủ (`status` 0 = không gọi được tới máy chủ)."""

    def __init__(self, status: int, code: str | None, message: str | None):
        super().__init__(message or code or f"HTTP {status}")
        self.status = status
        self.code = code or ""
        self.message = message or code or f"HTTP {status}"


class Api:
    def __init__(self, base: str, timeout: float = 20):
        self.base = base.rstrip("/")
        self.timeout = timeout

    def goi(self, path: str, query: dict | None = None):
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        req = urllib.request.Request(url, method="GET")
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "lockr-kiosk-thu/2")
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

    def cai_dat_cong_khai(self, scope: str) -> dict:
        return self.goi(f"/api/settings/{scope}/public") or {}

    def ds_tu(self) -> list[dict]:
        """Mọi tủ: id, code, name, status, acceptingOrders, online, assignedTechnicianName…"""
        data = self.goi("/api/lockers") or []
        return data.get("content", []) if isinstance(data, dict) else data

    def so_do_tu(self, locker_id: int) -> dict:
        """Sơ đồ tủ: code, online, acceptingOrders, cells[{id, boxNumber, cellType, status, doorOpen, hwState…}]."""
        return self.goi(f"/api/lockers/{locker_id}/layout") or {}
