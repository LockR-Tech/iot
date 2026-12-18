"""Cửa ô của MỘT tủ ảo trên máy này: bật / tắt tủ ảo (`tu_ao.py`), giữ / đóng cửa bằng phần cứng giả, nghe MQTT để
biết máy khác có đang chạy tủ ảo của tủ này không.

Mọi tủ trên hệ thống là tủ ảo, TRỪ tủ thật trong `TU_THAT` (CAB-TU01): công cụ từ chối tủ thật.

Chế độ (`che_do`):
- "tu-ao": máy này chạy ĐÚNG phần mềm bộ điều khiển của Pi (`main.py`) cho tủ đó, chỉ khoá và cảm biến cửa là giả.
  Cửa tự đóng vài giây sau khi mở (= khách đóng cửa ngay), trừ khi bảng thử giữ cửa (= khách quên đóng).
- "ban": tủ đang bận — máy khác đang chạy tủ ảo của tủ này, hoặc tủ đang có bộ điều khiển khác trả lời (VD trạm thử
  trên VM). Công cụ không chạy bộ điều khiển thứ hai.

Trạm thử trên VM chạy nhiều tủ trong một tiến trình: các `CuaO` dùng chung một kết nối theo dõi (`XemChung`) và không
báo "có mặt" (máy chủ VM là nơi chạy tủ ảo thường trực; bảng thử trên máy cá nhân thấy tủ "Hoạt động" nên tự nhường).
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import threading
import time
from urllib.parse import urlparse

import paho.mqtt.client as mqtt

# Tủ THẬT (có phần cứng, khách thật). Công cụ không bao giờ đụng tới. Lắp thêm tủ thật ⇒ thêm vào đây.
TU_THAT = {7: "CAB-TU01"}
GIU_TOI_DA_GIAY = 15 * 60
TU_DONG_SAU_GIAY = 6       # số giây tự đóng của tình huống "đóng ngay" (API chạy tình huống cũ). Mặc định cửa KHÔNG tự
                           # đóng: người thử bấm "Đóng cửa ô #N" trên bảng thử.
CHO_CO_MAT_GIAY = 2.0      # chờ tin "có mặt" giữ lại trên broker khi chọn tủ
TOPIC_CO_MAT = "lockr-kiosk-thu/tu-ao/{id}"
TAT_CON_TINH_GIAY = 600    # tin "tủ ảo đã tắt" cũ hơn thế thì tủ "Hoạt động" chắc chắn do bộ điều khiển khác
# Backend tự gửi heartbeat thay tủ demo không có bộ điều khiển nào trả lời (`DemoGatewaySyncService`, nguồn này) và tự
# trả lời lệnh thay tủ. Heartbeat đó KHÔNG phải bộ điều khiển khác: tủ thật ra đang trống, tủ ảo chạy được.
NGUON_MAY_CHU_GIA_LAP = "iot-demo-sync"
# Phải theo dõi tủ ít nhất bấy nhiêu giây (= máy chủ giữ "Hoạt động" 150 s; bộ điều khiển thật gửi heartbeat mỗi 60 s)
# mà chỉ thấy heartbeat giả lập của máy chủ thì mới coi tủ đang trống.
XET_GIA_LAP_GIAY = 150


def la_tu_that(locker_id, ma: str | None = None) -> bool:
    """Tủ thật theo id HOẶC mã tủ (đề phòng tủ thật được tạo lại với id khác)."""
    try:
        if int(locker_id) in TU_THAT:
            return True
    except (TypeError, ValueError):
        pass
    return bool(ma) and str(ma).strip().upper() in {m.upper() for m in TU_THAT.values()}


def kiem_tu(locker_id, ma: str | None = None) -> int:
    """Trả id tủ (số) nếu công cụ được dùng tủ này; tủ thật hay id sai ⇒ ValueError."""
    try:
        so = int(locker_id)
    except (TypeError, ValueError):
        raise ValueError(f"Mã tủ phải là số, không nhận {locker_id!r}") from None
    if so <= 0:
        raise ValueError(f"Mã tủ không hợp lệ: {so}")
    if la_tu_that(so, ma):
        ten = TU_THAT.get(so) or ma
        raise ValueError(f"Tủ {ten} (id {so}) là TỦ THẬT — công cụ không dùng tủ thật. Chọn tủ ảo khác.")
    return so


def ma_may() -> str:
    """Định danh ngắn của máy này (băm, không lộ tên máy / tên người dùng)."""
    goc = f"{platform.node()}|{os.environ.get('USERNAME') or os.environ.get('USER') or ''}"
    return hashlib.sha256(goc.encode("utf-8")).hexdigest()[:10]


def _hen_gio(giay: float, ham, *args):
    t = threading.Timer(giay, ham, args=args)
    t.daemon = True  # không giữ tiến trình sống khi tắt công cụ
    t.start()
    return t


def _tao_client(broker_url: str, ten: str, keepalive: int):
    u = urlparse(broker_url)
    scheme = (u.scheme or "tcp").lower()
    transport = "websockets" if scheme in ("ws", "wss") else "tcp"
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id=f"lockr-kiosk-thu-{ten}-{os.getpid()}-{int(time.time() * 1000) % 100000}",
                         transport=transport)
    if transport == "websockets":
        client.ws_set_options(path=u.path or "/mqtt")
    if scheme in ("ssl", "mqtts", "wss"):
        client.tls_set()
    default_port = {"ssl": 8883, "mqtts": 8883, "wss": 443, "ws": 80}.get(scheme, 1883)
    return client, u.hostname, u.port or default_port, keepalive


class XemChung:
    """MỘT kết nối MQTT theo dõi heartbeat + tin "có mặt" cho nhiều tủ, chuyển tin tới đúng `CuaO` của tủ đó."""

    def __init__(self, broker_url: str):
        self._lock = threading.RLock()
        self._cua: dict[int, "CuaO"] = {}
        self.ket_noi = False
        client, host, port, keepalive = _tao_client(broker_url, "xem-chung", 30)
        client.on_connect = self._khi_ket_noi
        client.on_disconnect = self._khi_mat_ket_noi
        client.on_message = self._khi_co_tin
        client.reconnect_delay_set(1, 10)
        self.client = client
        client.connect_async(host, port, keepalive)
        client.loop_start()

    def dang_ky(self, locker_id: int, cua: "CuaO"):
        with self._lock:
            self._cua[int(locker_id)] = cua
        cua.ket_noi = self.ket_noi
        if self.ket_noi:
            CuaO._nghe(self.client, int(locker_id), True)

    def huy(self, locker_id: int, cua: "CuaO"):
        with self._lock:
            if self._cua.get(int(locker_id)) is not cua:
                return
            del self._cua[int(locker_id)]
        if self.ket_noi:
            CuaO._nghe(self.client, int(locker_id), False)

    def _khi_ket_noi(self, client, userdata, flags, reason_code, properties=None):
        self.ket_noi = not getattr(reason_code, "is_failure", False)
        with self._lock:
            ds = dict(self._cua)
        for locker_id, cua in ds.items():
            cua.ket_noi = self.ket_noi
            if self.ket_noi:
                cua.bat_dau_theo_doi()
                CuaO._nghe(client, locker_id, True)

    def _khi_mat_ket_noi(self, client, userdata, flags, reason_code, properties=None):
        self.ket_noi = False
        with self._lock:
            ds = list(self._cua.values())
        for cua in ds:
            cua.ket_noi = False

    def _khi_co_tin(self, client, userdata, msg):
        parts = msg.topic.split("/")
        try:
            locker_id = int(parts[-1] if msg.topic.startswith("lockr-kiosk-thu/") else parts[1])
        except (IndexError, ValueError):
            return
        with self._lock:
            cua = self._cua.get(locker_id)
        if cua is not None:
            cua._khi_co_tin(client, userdata, msg)

    def tat(self):
        try:
            self.client.disconnect()
            self.client.loop_stop()
        except Exception:
            pass


class CuaO:
    def __init__(self, broker_url: str, ghi_log, api_url: str = "", xem: XemChung | None = None,
                 bao_co_mat: bool = True):
        from tu_ao import BoDieuKhienAo

        self.broker_url = broker_url
        self.api_url = api_url
        self._log = ghi_log
        self._chung = xem                     # kết nối theo dõi dùng chung (trạm thử trên VM) hoặc None
        self.bao_co_mat = bao_co_mat
        self._lock = threading.RLock()
        self.locker_id: int | None = None
        self.ma_tu = ""
        self.che_do: str | None = None        # "tu-ao" | "ban"
        self.ket_noi = False
        self._su_kien: list[dict] = []        # tin cửa của phần cứng giả: {slot, hw, luc, nguon}
        self._giu: dict | None = None         # ô đang giữ mở
        self._hen: dict | None = None         # giữ mở ô nào mở TIẾP THEO (chưa biết ô nào)
        self._co_mat: dict[int, dict] = {}    # id tủ → tin "có mặt" giữ lại trên broker (tủ ảo đang chạy ở đâu)
        self._cm_client = None                # kết nối báo "có mặt" (di chúc = "đã tắt") khi máy này chạy tủ ảo
        self._hb_la: dict[str, float] = {}    # heartbeat lạ của tủ đang chạy tủ ảo: mac → lúc đã báo
        self.hb_minh_luc = 0.0                # lần cuối thấy heartbeat của chính tủ ảo (bộ điều khiển đã nối)
        self.theo_doi_luc = 0.0               # bắt đầu nghe heartbeat của tủ đang chọn (nối lại MQTT ⇒ tính lại)
        self.hb_khac_luc = 0.0                # lần cuối thấy heartbeat của bộ điều khiển KHÁC (không phải máy chủ giả lập)
        self.hb_gia_lap_luc = 0.0             # lần cuối thấy heartbeat máy chủ tự giả lập (`iot-demo-sync`)
        self.phan_cung: dict = {"mo": [], "giu": [], "tu_dong_sau": None, "so_o": 0}
        self.tu_ao = BoDieuKhienAo(ghi_log, self._khi_phan_cung)
        self.ma_may = ma_may()
        self._xem = None
        if xem is not None:
            self.ket_noi = xem.ket_noi
            return
        client, host, port, keepalive = _tao_client(broker_url, "xem", 30)
        client.on_connect = self._khi_ket_noi
        client.on_disconnect = self._khi_mat_ket_noi
        client.on_message = self._khi_co_tin
        client.reconnect_delay_set(1, 10)
        self._xem = client
        client.connect_async(host, port, keepalive)
        client.loop_start()

    # ---------- kết nối ----------
    def _khi_ket_noi(self, client, userdata, flags, reason_code, properties=None):
        self.ket_noi = not getattr(reason_code, "is_failure", False)
        if self.ket_noi and self.locker_id is not None:
            self.bat_dau_theo_doi()
            self._nghe(client, self.locker_id, True)

    def _khi_mat_ket_noi(self, client, userdata, flags, reason_code, properties=None):
        self.ket_noi = False

    def bat_dau_theo_doi(self):
        """Mới (lại) nghe heartbeat của tủ: lúc mất kết nối có thể đã lỡ heartbeat ⇒ đếm lại thời gian theo dõi."""
        with self._lock:
            self.theo_doi_luc = time.time()

    @staticmethod
    def _nghe(client, locker_id: int, bat: bool):
        for topic in (f"cabinet/{locker_id}/heartbeat", TOPIC_CO_MAT.format(id=locker_id)):
            if bat:
                client.subscribe(topic, qos=1)
            else:
                client.unsubscribe(topic)

    def cho_ket_noi(self, giay: float = 8) -> bool:
        han = time.time() + giay
        while not self.ket_noi and time.time() < han:
            time.sleep(0.2)
        return self.ket_noi

    # ---------- chọn tủ / chế độ ----------
    @property
    def tu_ao_chay(self) -> bool:
        return self.che_do == "tu-ao" and self.tu_ao.dang_chay and self.tu_ao.locker_id == self.locker_id

    def chon_tu(self, locker_id: int, ma: str | None = None):
        """Theo dõi tủ `locker_id` (chưa đổi chế độ). Đổi tủ thì thả cửa và tắt tủ ảo của tủ cũ."""
        locker_id = kiem_tu(locker_id, ma)
        if ma:
            self.ma_tu = ma
        if self.locker_id == locker_id:
            return
        self.huy_hen()
        self.tha(dong=True)
        self._tat_tu_ao()
        with self._lock:
            cu, self.locker_id = self.locker_id, locker_id
            self.che_do = None
            self.ma_tu = ma or ""
            self._su_kien.clear()
            self._hb_la.clear()
            self.hb_minh_luc = 0.0
            self.hb_khac_luc = 0.0
            self.hb_gia_lap_luc = 0.0
            self.theo_doi_luc = time.time() if self.ket_noi else 0.0
        if self._chung is not None:
            if cu is not None:
                self._chung.huy(cu, self)
            self._chung.dang_ky(locker_id, self)
        elif self.ket_noi:
            if cu is not None:
                self._nghe(self._xem, cu, False)
            self._nghe(self._xem, locker_id, True)

    def co_mat_khac(self, locker_id: int | None = None) -> dict | None:
        """Tin "có mặt" của MÁY KHÁC đang chạy tủ ảo cho tủ này (đọc tin giữ lại trên broker), None nếu không có."""
        locker_id = self.locker_id if locker_id is None else int(locker_id)
        han = time.time() + CHO_CO_MAT_GIAY
        while time.time() < han and locker_id not in self._co_mat and self.ket_noi:
            time.sleep(0.1)
        cm = self._co_mat.get(locker_id)
        if not cm or cm.get("tat") or cm.get("may") == self.ma_may:
            return None
        return cm

    def tu_ao_vua_tat(self, locker_id: int | None = None) -> bool:
        """Tủ ảo của tủ này (máy nào cũng được) vừa tắt ⇒ máy chủ còn ghi tủ "Hoạt động" tới 150 s theo heartbeat
        cuối của MAC ảo — đó KHÔNG phải bộ điều khiển khác. Tin "đã tắt" do di chúc (không có giờ) coi như vừa tắt."""
        locker_id = self.locker_id if locker_id is None else int(locker_id)
        cm = self._co_mat.get(locker_id) or {}
        if not cm.get("tat"):
            return False
        luc = cm.get("luc")
        return not isinstance(luc, (int, float)) or time.time() - luc < TAT_CON_TINH_GIAY

    def chi_may_chu_gia_lap(self) -> bool:
        """Tủ "Hoạt động" chỉ vì máy chủ tự giả lập (heartbeat `iot-demo-sync` khi tủ demo không có bộ điều khiển nào
        trả lời) ⇒ tủ thật ra đang trống, chạy tủ ảo được. Chỉ kết luận khi đã nghe tủ đủ `XET_GIA_LAP_GIAY` giây liền
        (MQTT không đứt) mà trong khoảng đó chỉ có heartbeat giả lập, không có bộ điều khiển nào khác."""
        now = time.time()
        with self._lock:
            return bool(self.ket_noi and self.theo_doi_luc and now - self.theo_doi_luc >= XET_GIA_LAP_GIAY
                        and self.hb_gia_lap_luc and now - self.hb_gia_lap_luc < XET_GIA_LAP_GIAY
                        and now - self.hb_khac_luc >= XET_GIA_LAP_GIAY)

    def dat_che_do(self, che_do: str, so_o: int = 0):
        """`tu-ao` ⇒ bật bộ điều khiển ảo (nếu chưa chạy); `ban` ⇒ tắt nó."""
        if self.locker_id is None:
            raise ValueError("Chưa chọn tủ")
        if che_do == "tu-ao":
            if not (self.tu_ao.dang_chay and self.tu_ao.locker_id == self.locker_id):
                self.tu_ao.bat(self.locker_id, self.ma_tu, so_o, self.broker_url, self.api_url)
                self._bao_co_mat(self.locker_id)
        else:
            self._tat_tu_ao()
        with self._lock:
            self.che_do = che_do

    def _tat_tu_ao(self):
        if self.tu_ao.dang_chay or self.tu_ao.locker_id is not None:
            self.tu_ao.tat()
        self._xoa_co_mat()
        with self._lock:
            self.phan_cung = {"mo": [], "giu": [], "tu_dong_sau": None, "so_o": 0}

    def _bao_co_mat(self, locker_id: int):
        """Tin giữ lại "máy này đang chạy tủ ảo của tủ X". Tắt (kể cả tắt ngang, nhờ di chúc) ⇒ tin "đã tắt"."""
        self._xoa_co_mat()
        if not self.bao_co_mat:
            return
        topic = TOPIC_CO_MAT.format(id=locker_id)
        client, host, port, _ = _tao_client(self.broker_url, "co-mat", 30)
        client.will_set(topic, json.dumps({"may": self.ma_may, "tat": True}), qos=1, retain=True)
        tin = json.dumps({"may": self.ma_may, "luc": int(time.time())})
        client.on_connect = lambda c, *a, **k: c.publish(topic, tin, qos=1, retain=True)
        client.connect_async(host, port, 30)
        client.loop_start()
        self._cm_client = (client, topic)

    def _xoa_co_mat(self):
        cm, self._cm_client = self._cm_client, None
        if not cm:
            return
        client, topic = cm
        try:
            tin = json.dumps({"may": self.ma_may, "tat": True, "luc": int(time.time())})
            client.publish(topic, tin, qos=1, retain=True).wait_for_publish(3)
        except Exception:
            pass
        try:
            client.disconnect()
            client.loop_stop()
        except Exception:
            pass

    # ---------- sự kiện của phần cứng giả ----------
    def _khi_phan_cung(self, ev: dict):
        loai = ev.get("su_kien")
        if loai == "phan_cung":
            with self._lock:
                self.phan_cung["so_o"] = int(ev.get("so_o") or 0)
            self.tu_ao.gui(lenh="tu_dong", giay=self.phan_cung.get("tu_dong_sau"))
            return
        if loai == "loi":
            self._log(f"Tủ ảo: {ev.get('thong_bao')}", "loi")
            return
        if loai == "trang_thai":
            with self._lock:
                self.phan_cung.update({k: ev.get(k) for k in ("mo", "giu", "tu_dong_sau", "so_o") if k in ev})
            return
        if loai == "da_dung":
            with self._lock:
                self.phan_cung["mo"] = []
            return
        slot = ev.get("o")
        if not isinstance(slot, int) or loai not in ("mo", "dong"):
            return
        now = time.time()
        with self._lock:
            mo = set(self.phan_cung.get("mo") or [])
            (mo.add if loai == "mo" else mo.discard)(slot)
            self.phan_cung["mo"] = sorted(mo)
            self._su_kien.append({"slot": slot, "hw": "OPEN" if loai == "mo" else "CLOSED", "luc": now,
                                  "nguon": ev.get("nguon") or ""})
            del self._su_kien[:-300]
            giu, hen, bo_qua = self._giu, None, False
            giu_o_nay = bool(giu and not giu["da_tha"] and giu["slot"] == slot)
            if loai == "mo" and self._hen is not None and not giu_o_nay:
                if self._hen_nhan(slot):
                    hen, self._hen = self._hen, None
                else:
                    bo_qua = True
        if loai == "dong":
            ai = {"tu-dong": "khách đóng", "nguoi-thu": "bấm Đóng cửa", "thu-o": "thử ô"}.get(ev.get("nguon"), "")
            self._log(f"Tủ ảo: cửa ô #{slot + 1} ĐÓNG{' (' + ai + ')' if ai else ''}.")
            return
        nguon = {"lenh-mo": "lệnh mở từ máy chủ", "bluetooth": "Bluetooth", "thu-o": "thử ô",
                 "bang-ky-thuat": "bảng kỹ thuật"}.get(ev.get("nguon"), ev.get("nguon") or "")
        self._log(f"Tủ ảo: cửa ô #{slot + 1} MỞ ({nguon}).")
        if bo_qua:
            self._log(f"Ô #{slot + 1} mở cho việc khác — cửa tự đóng như thường, vẫn chờ lần mở cần giữ.")
        if giu_o_nay and giu["mo_luc"] is None:
            giu["mo_luc"] = now
            self._log(f"Giữ cửa ô #{slot + 1} MỞ (khách quên đóng).")
            if giu["dong_sau"]:
                _hen_gio(giu["dong_sau"], self._het_gio_giu, giu["ma"])
        elif hen is not None:
            # Ô vừa mở là ô cần giữ: báo phần cứng giữ NGAY (cửa còn ~6 giây mới tự đóng).
            self.giu(slot, dong_sau=hen["dong_sau"], ly_do_het_gio=hen["ly_do"])

    def dat_tu_dong(self, giay: float | None):
        """Cửa tủ ảo tự đóng `giay` giây sau khi mở (= khách đóng cửa ngay); None = chờ người thử bấm Đóng cửa."""
        with self._lock:
            self.phan_cung["tu_dong_sau"] = giay
        if self.tu_ao_chay:
            self.tu_ao.gui(lenh="tu_dong", giay=giay)

    # ---------- tin MQTT: "có mặt" + heartbeat ----------
    def _khi_co_tin(self, client, userdata, msg):
        text = msg.payload.decode("utf-8", errors="replace")
        parts = msg.topic.split("/")
        if msg.topic.startswith("lockr-kiosk-thu/tu-ao/"):
            try:
                locker_id = int(parts[-1])
                data = json.loads(text) if text else None
            except ValueError:
                return
            with self._lock:
                self._co_mat[locker_id] = data if isinstance(data, dict) else {}
            return
        if len(parts) == 3 and parts[2] == "heartbeat":
            self._khi_heartbeat(parts[1], text)

    def _khi_heartbeat(self, locker_id: str, text: str):
        if locker_id != str(self.locker_id):
            return
        try:
            data = json.loads(text) or {}
            mac = str(data.get("macAddress") or "").upper()
            nguon = str(data.get("source") or "")
        except (ValueError, AttributeError):
            mac, nguon = "", ""
        now = time.time()
        if nguon == NGUON_MAY_CHU_GIA_LAP:
            # Máy chủ giả lập mang MAC của bộ điều khiển đã gán (thường chính MAC tủ ảo): không phải tủ ảo đã nối,
            # cũng không phải bộ điều khiển khác.
            with self._lock:
                self.hb_gia_lap_luc = now
            return
        if self.tu_ao_chay and mac == self.tu_ao.mac:
            self.hb_minh_luc = now
            return
        with self._lock:
            self.hb_khac_luc = now
        if not self.tu_ao_chay:
            return
        khoa = mac or "(không MAC)"
        if time.time() - self._hb_la.get(khoa, 0) < 600:
            return
        self._hb_la[khoa] = time.time()
        self._log(f"Có bộ điều khiển KHÁC cũng gửi heartbeat cho tủ này ({khoa}"
                  f"{' — VD simulate_demo_cabinet.py' if not mac else ''}): lệnh mở ô có thể được trả lời hai lần.",
                  "canh-bao")

    # ---------- giữ / thả / đóng cửa ----------
    def hen_giu(self, dong_sau: float | None = None, ly_do: str | None = None, chi_o=None):
        """Ô nào mở TIẾP THEO thì giữ cửa ô đó mở (khách quên đóng); `dong_sau` giây sau khi mở thì tự đóng.

        `chi_o(slot) -> bool`: chỉ giữ lần mở mà hàm này nhận (VD chỉ lần mở ô đang có đồ = lấy hàng); lần mở khác tự
        đóng như thường và hẹn vẫn còn."""
        self.tha(dong=False)
        with self._lock:
            self._hen = {"dong_sau": dong_sau, "ly_do": ly_do, "luc": time.time(), "chi_o": chi_o}

    def _hen_nhan(self, slot: int) -> bool:
        chi_o = (self._hen or {}).get("chi_o")
        if chi_o is None:
            return True
        try:
            return bool(chi_o(slot))
        except Exception:
            return True

    def huy_hen(self):
        with self._lock:
            self._hen = None

    def co_hen(self) -> dict | None:
        with self._lock:
            return dict(self._hen) if self._hen else None

    def giu(self, slot: int, dong_sau: float | None = None, ly_do_het_gio: str | None = None):
        """Giữ cửa ô `slot` (= số ô − 1) mở: ngay nếu đang mở, không thì từ lần mở tới; `dong_sau` giây sau khi mở
        thì tự đóng."""
        if not self.tu_ao_chay:
            raise ValueError("Tủ ảo chưa chạy trên máy này")
        self.tha(dong=False)
        self.tu_ao.gui(lenh="giu", o=slot, bat=True)
        ma = int(time.time() * 1000)
        with self._lock:
            mo_san = slot in (self.phan_cung.get("mo") or [])
            # Lúc mở = lúc của tin "mở" (không phải lúc bắt đầu giữ, trễ hơn vài ms): bảng thử đếm giờ và tìm tin cửa từ
            # đúng mốc này.
            mo_luc = next((ev["luc"] for ev in reversed(self._su_kien) if ev["slot"] == slot and ev["hw"] == "OPEN"),
                          time.time()) if mo_san else None
            self._giu = {"ma": ma, "slot": slot, "dong_sau": dong_sau, "mo_luc": mo_luc,
                         "bat_dau": time.time(), "da_tha": False,
                         "ly_do_het_gio": ly_do_het_gio or f"Đã giữ cửa ô #{slot + 1} đủ thời gian — đóng cửa."}
        if mo_san:
            self._log(f"Giữ cửa ô #{slot + 1} MỞ (khách quên đóng).")
            if dong_sau:
                _hen_gio(dong_sau, self._het_gio_giu, ma)
        _hen_gio(GIU_TOI_DA_GIAY, self._het_gio_giu, ma)

    def _het_gio_giu(self, ma: int):
        with self._lock:
            giu = self._giu
            if not giu or giu["ma"] != ma or giu["da_tha"]:
                return
            ly_do = giu["ly_do_het_gio"]
        self._log(ly_do)
        self.tha(dong=True)

    def tha(self, dong: bool = True):
        """Thôi giữ cửa; `dong` = đóng cửa (giả như khách / KTV đóng cửa). Trả False nếu không giữ cửa nào."""
        with self._lock:
            giu = self._giu
            self._giu = None
            if not giu or giu["da_tha"]:
                return False
            giu["da_tha"] = True
        self.tu_ao.gui(lenh="giu", o=giu["slot"], bat=False)
        if dong:
            self.tu_ao.gui(lenh="dong", o=giu["slot"])
        return True

    def dong_o(self, slot: int):
        """Đóng cửa một ô (nút "Đóng cửa" của người thử)."""
        with self._lock:
            giu = self._giu
        if giu and not giu["da_tha"] and giu["slot"] == slot:
            self.tha(dong=True)
            return
        self.tu_ao.gui(lenh="dong", o=slot)

    def bao_dong(self, slot: int):
        """Cảm biến báo lại "đã đóng" cho ô máy chủ còn ghi "đang mở" (VD công cụ bị tắt ngang lần trước)."""
        if not self.tu_ao_chay:
            raise ValueError("Tủ ảo chưa chạy trên máy này — bấm \"Bật lại tủ ảo\" trước.")
        self.tu_ao.gui(lenh="dong", o=slot, ep=True)
        self._log(f"Tủ ảo báo lại cửa ô #{slot + 1} ĐÓNG.")

    def dang_giu(self) -> bool:
        with self._lock:
            return bool(self._giu and not self._giu["da_tha"])

    def giu_o(self, slot: int) -> bool:
        """Đang giữ cửa ô `slot` và cửa đã mở."""
        with self._lock:
            g = self._giu
            return bool(g and not g["da_tha"] and g["slot"] == slot and g["mo_luc"] is not None)

    def thong_tin_giu(self) -> dict | None:
        with self._lock:
            giu = self._giu
            if not giu or giu["da_tha"]:
                return None
            return {"so_o": giu["slot"] + 1, "mo_luc": giu["mo_luc"], "dong_sau": giu["dong_sau"],
                    "bat_dau": giu["bat_dau"]}

    # ---------- đọc trạng thái ----------
    def cua_dang_mo(self) -> list[int]:
        """Số ô (1…) đang mở theo phần cứng giả."""
        with self._lock:
            return [s + 1 for s in self.phan_cung.get("mo") or []]

    def mo_tu_luc(self) -> dict[int, float]:
        """Số ô (1…) đang mở → lúc mở (tin "mở" gần nhất), cho đồng hồ "mở được bao lâu" trên bảng thử."""
        with self._lock:
            mo = set(self.phan_cung.get("mo") or [])
            luc: dict[int, float] = {}
            for ev in self._su_kien:
                if ev["slot"] in mo and ev["hw"] == "OPEN":
                    luc[ev["slot"] + 1] = ev["luc"]
            return luc

    def su_kien(self, slot: int, sau: float) -> list[dict]:
        """Các tin cửa của ô `slot` từ mốc `sau`, cũ trước mới sau: [{hw, luc, nguon}]."""
        with self._lock:
            return [dict(ev) for ev in self._su_kien if ev["slot"] == slot and ev["luc"] >= sau]

    def lan_mo_dau(self, sau: float) -> tuple[int, float] | None:
        """(slot, lúc) của lần mở cửa đầu tiên từ mốc `sau` (ô nào cũng được), None nếu chưa có ô nào mở."""
        with self._lock:
            for ev in self._su_kien:
                if ev["hw"] == "OPEN" and ev["luc"] >= sau:
                    return ev["slot"], ev["luc"]
        return None

    def co_o_nao_mo(self, sau: float) -> bool:
        return self.lan_mo_dau(sau) is not None

    def dong_tat_ca(self):
        self.huy_hen()
        self.tha(dong=True)
        self._tat_tu_ao()
        if self._chung is not None:
            if self.locker_id is not None:
                self._chung.huy(self.locker_id, self)
            return
        try:
            self._xem.disconnect()
            self._xem.loop_stop()
        except Exception:
            pass
