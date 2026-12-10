"""Cửa ô của MỘT tủ ảo: theo dõi qua MQTT và điều khiển phần cứng giả, để thử như tủ thật mà không cần tủ thật.

Mọi tủ trên hệ thống là tủ ảo, TRỪ tủ thật trong `TU_THAT` (CAB-TU01): công cụ từ chối tủ thật.

Ba chế độ (`che_do`), bảng thử chọn theo tình trạng tủ:
- "tu-ao" (mặc định): công cụ chạy ĐÚNG phần mềm bộ điều khiển của Pi (`main.py`) cho tủ đó, chỉ phần cứng là giả
  (`tu_ao.py`). Máy chủ thấy một bộ điều khiển thật: heartbeat, nhận lệnh mở, báo cửa. Người thử đóng / giữ cửa bằng
  nút trên bảng thử (= khách đóng cửa / quên đóng).
- "gan-vao": tủ ĐANG có bộ điều khiển khác chạy (VD máy giả lập demo trên VM, tủ 800001–800013). Không chạy thêm bộ
  điều khiển thứ hai; công cụ chỉ giữ cửa bằng tin MQTT: thấy tin "đã đóng" của tủ khi đang giữ thì báo lại "đang
  mở" (tin đóng lọt qua vài phần mười giây nên đôi khi kiosk kịp thấy). Có "di chúc" MQTT: công cụ tắt ngang thì
  sau ~20 giây broker tự báo đóng.
- "xem": tủ đang được MÁY KHÁC chạy tủ ảo (thấy tin "có mặt" giữ lại trên broker) — chỉ xem, không chạy lượt thử.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

import paho.mqtt.client as mqtt

# Tủ THẬT (có phần cứng, khách thật). Công cụ không bao giờ đụng tới. Lắp thêm tủ thật ⇒ thêm vào đây.
TU_THAT = {7: "CAB-TU01"}
GIU_TOI_DA_GIAY = 15 * 60
GIU_KEEPALIVE_GIAY = 15
TU_DONG_SAU_GIAY = 6       # "khách đóng cửa ngay": cửa tự đóng chừng này giây sau khi mở
CHO_CO_MAT_GIAY = 2.0      # chờ tin "có mặt" giữ lại trên broker khi chọn tủ
TOPIC_CO_MAT = "lockr-kiosk-thu/tu-ao/{id}"
TAT_CON_TINH_GIAY = 600    # tin "tủ ảo đã tắt" cũ hơn thế thì tủ "Hoạt động" chắc chắn do bộ điều khiển khác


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


def _bay_gio_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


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


class CuaO:
    def __init__(self, broker_url: str, ghi_log, api_url: str = ""):
        from tu_ao import BoDieuKhienAo

        self.broker_url = broker_url
        self.api_url = api_url
        self._log = ghi_log
        self._lock = threading.RLock()
        self.locker_id: int | None = None
        self.ma_tu = ""
        self.che_do: str | None = None        # "tu-ao" | "gan-vao" | "xem"
        self.ket_noi = False
        self._o: dict[int, dict] = {}          # slot → {hw, luc, nguon, box_id} theo tin MQTT
        self._lich_su: list[dict] = []        # các tin cửa gần đây của tủ đang chọn
        self._cua_minh: set[str] = set()      # payload chính công cụ đã gửi (chế độ gắn vào)
        self._giu: dict | None = None
        self._co_mat: dict[int, dict] = {}    # id tủ → tin "có mặt" giữ lại trên broker (tủ ảo đang chạy ở đâu)
        self._cm_client = None                # kết nối báo "có mặt" (di chúc = xoá tin) khi máy này chạy tủ ảo
        self._hb_la: dict[str, float] = {}    # heartbeat lạ của tủ đang chạy tủ ảo: mac → lúc đã báo
        self.hb_minh_luc = 0.0                # lần cuối thấy heartbeat của chính tủ ảo (bộ điều khiển đã nối)
        self.phan_cung: dict = {"mo": [], "giu": [], "tu_dong_sau": None, "so_o": 0}
        self.tu_ao = BoDieuKhienAo(ghi_log, self._khi_phan_cung)
        self.ma_may = ma_may()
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
            self._nghe(client, self.locker_id, True)

    def _khi_mat_ket_noi(self, client, userdata, flags, reason_code, properties=None):
        self.ket_noi = False

    @staticmethod
    def _topic_o(locker_id: int, slot: int) -> str:
        return f"cabinet/{locker_id}/locker/{slot}/status"

    @staticmethod
    def _nghe(client, locker_id: int, bat: bool):
        for topic in (f"cabinet/{locker_id}/locker/+/status", f"cabinet/{locker_id}/heartbeat",
                      TOPIC_CO_MAT.format(id=locker_id)):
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
        self.tha(dong=True)
        self._tat_tu_ao()
        with self._lock:
            cu, self.locker_id = self.locker_id, locker_id
            self.che_do = None
            self.ma_tu = ma or ""
            self._o.clear()
            self._lich_su.clear()
            self._hb_la.clear()
            self.hb_minh_luc = 0.0
        if self.ket_noi:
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

    def dat_che_do(self, che_do: str, so_o: int = 0):
        """`tu-ao` ⇒ bật bộ điều khiển ảo (nếu chưa chạy); chế độ khác ⇒ tắt nó."""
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

    # ---------- phần cứng giả (chế độ tủ ảo) ----------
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
        if not isinstance(slot, int):
            return
        with self._lock:
            mo = set(self.phan_cung.get("mo") or [])
            (mo.add if loai == "mo" else mo.discard)(slot)
            self.phan_cung["mo"] = sorted(mo)
            giu = self._giu
        if loai == "mo":
            nguon = {"lenh-mo": "lệnh mở từ máy chủ", "bluetooth": "Bluetooth", "thu-o": "thử ô",
                     "bang-ky-thuat": "bảng kỹ thuật"}.get(ev.get("nguon"), ev.get("nguon") or "")
            self._log(f"Tủ ảo: cửa ô #{slot + 1} MỞ ({nguon}).")
            if giu and not giu["da_tha"] and giu["slot"] == slot and giu["mo_luc"] is None:
                giu["mo_luc"] = time.time()
                self._log(f"Giữ cửa ô #{slot + 1} MỞ (khách quên đóng).")
                if giu["dong_sau"]:
                    _hen_gio(giu["dong_sau"], self._het_gio_giu, giu["ma"])
        elif loai == "dong":
            ai = {"tu-dong": "khách đóng", "nguoi-thu": "bấm Đóng cửa", "thu-o": "thử ô"}.get(ev.get("nguon"), "")
            self._log(f"Tủ ảo: cửa ô #{slot + 1} ĐÓNG{' (' + ai + ')' if ai else ''}.")

    def dat_tu_dong(self, giay: float | None):
        """Cửa tủ ảo tự đóng `giay` giây sau khi mở (= khách đóng cửa ngay); None = chờ người thử bấm Đóng cửa."""
        with self._lock:
            self.phan_cung["tu_dong_sau"] = giay
        if self.tu_ao_chay:
            self.tu_ao.gui(lenh="tu_dong", giay=giay)

    # ---------- tin MQTT ----------
    def _payload(self, slot: int, box_id, hw: str) -> str:
        return json.dumps({"slotIndex": slot, "boxId": box_id, "hwState": hw,
                           "doorOpen": hw == "OPEN", "timestamp": _bay_gio_iso()})

    def _gui(self, client, slot: int, box_id, hw: str):
        payload = self._payload(slot, box_id, hw)
        with self._lock:
            self._cua_minh.add(payload)
        return client.publish(self._topic_o(self.locker_id, slot), payload, qos=1)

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
                if isinstance(data, dict):
                    self._co_mat[locker_id] = data
                else:
                    self._co_mat[locker_id] = {}
            return
        if len(parts) == 3 and parts[2] == "heartbeat":
            self._khi_heartbeat(parts[1], text)
            return
        try:
            locker_id, slot = int(parts[1]), int(parts[3])
        except (IndexError, ValueError):
            return
        try:
            data = json.loads(text)
        except ValueError:
            return
        hw = str(data.get("hwState") or ("OPEN" if data.get("doorOpen") else "CLOSED")).upper()
        if hw not in ("OPEN", "CLOSED"):
            return
        with self._lock:
            if locker_id != self.locker_id:
                return
            cua_minh = text in self._cua_minh
            self._cua_minh.discard(text)
            nguon = "cong-cu" if cua_minh else "tu"
            now = time.time()
            self._o[slot] = {"hw": hw, "luc": now, "nguon": nguon, "box_id": data.get("boxId")}
            self._lich_su.append({"slot": slot, "hw": hw, "luc": now, "nguon": nguon})
            del self._lich_su[:-200]
            giu = self._giu
            if self.che_do != "gan-vao" or not giu or giu["slot"] != slot or giu["da_tha"]:
                return
            if hw == "OPEN" and giu["mo_luc"] is None:
                giu["mo_luc"] = now
                self._log(f"Cửa ô #{slot + 1} đã mở — công cụ giữ cửa ở trạng thái MỞ.")
                if giu["dong_sau"]:
                    _hen_gio(giu["dong_sau"], self._het_gio_giu, giu["ma"])
            elif hw == "CLOSED" and not cua_minh and giu["mo_luc"] is not None:
                threading.Thread(target=self._bao_lai_mo, args=(giu["ma"],), daemon=True).start()

    def _khi_heartbeat(self, locker_id: str, text: str):
        if locker_id != str(self.locker_id):
            return
        try:
            mac = str((json.loads(text) or {}).get("macAddress") or "").upper()
        except (ValueError, AttributeError):
            mac = ""
        if self.tu_ao_chay and mac == self.tu_ao.mac:
            self.hb_minh_luc = time.time()
            return
        if not self.tu_ao_chay:
            return
        khoa = mac or "(không MAC)"
        if time.time() - self._hb_la.get(khoa, 0) < 600:
            return
        self._hb_la[khoa] = time.time()
        self._log(f"Có bộ điều khiển KHÁC cũng gửi heartbeat cho tủ này ({khoa}"
                  f"{' — VD simulate_demo_cabinet.py' if not mac else ''}): lệnh mở ô có thể được trả lời hai lần.",
                  "canh-bao")

    def _bao_lai_mo(self, ma: int):
        # Báo lại vài lần cho chắc: tin "đã đóng" của máy giả lập có thể tới chậm hơn tin của mình.
        for tre in (0, 0.3, 1.0):
            time.sleep(tre)
            with self._lock:
                giu = self._giu
                if not giu or giu["ma"] != ma or giu["da_tha"] or not giu.get("client"):
                    return
                self._gui(giu["client"], giu["slot"], giu["box_id"], "OPEN")
        self._log("Máy giả lập báo cửa đã đóng — công cụ báo lại \"cửa đang mở\".")

    def _het_gio_giu(self, ma: int):
        with self._lock:
            giu = self._giu
            if not giu or giu["ma"] != ma or giu["da_tha"]:
                return
            ly_do = giu["ly_do_het_gio"]
        self._log(ly_do)
        self.tha(dong=True)

    # ---------- giữ / thả / đóng cửa ----------
    def giu(self, slot: int, box_id, dong_sau: float | None = None, ly_do_het_gio: str | None = None):
        """Giữ cửa ô `slot` (= số ô − 1) mở từ lần mở tới (khách quên đóng); `dong_sau` giây sau khi mở thì đóng."""
        if self.locker_id is None:
            raise ValueError("Chưa chọn tủ")
        self.tha(dong=False)
        client = None
        if self.che_do == "gan-vao":
            client, host, port, _ = _tao_client(self.broker_url, "giu", GIU_KEEPALIVE_GIAY)
            client.will_set(self._topic_o(self.locker_id, slot), self._payload(slot, box_id, "CLOSED"), qos=1)
            client.connect_async(host, port, GIU_KEEPALIVE_GIAY)
            client.loop_start()
        elif self.tu_ao_chay:
            self.tu_ao.gui(lenh="giu", o=slot, bat=True)
        ma = int(time.time() * 1000)
        with self._lock:
            mo_san = self.che_do == "tu-ao" and slot in (self.phan_cung.get("mo") or [])
            self._giu = {"ma": ma, "slot": slot, "box_id": box_id, "dong_sau": dong_sau,
                         "mo_luc": time.time() if mo_san else None, "bat_dau": time.time(), "client": client,
                         "da_tha": False,
                         "ly_do_het_gio": ly_do_het_gio or f"Đã giữ cửa ô #{slot + 1} đủ thời gian — đóng cửa."}
        if mo_san and dong_sau:
            _hen_gio(dong_sau, self._het_gio_giu, ma)
        _hen_gio(GIU_TOI_DA_GIAY, self._het_gio_giu, ma)

    def tha(self, dong: bool = True):
        """Thôi giữ cửa; `dong` = đóng cửa (giả như khách / KTV đóng cửa). Trả False nếu không giữ cửa nào."""
        with self._lock:
            giu = self._giu
            self._giu = None
            if not giu or giu["da_tha"]:
                return False
            giu["da_tha"] = True
        client = giu.get("client")
        if client is None:   # chế độ tủ ảo: phần cứng giả đóng cửa ⇒ main.py báo máy chủ như tủ thật
            self.tu_ao.gui(lenh="giu", o=giu["slot"], bat=False)
            if dong:
                self.tu_ao.gui(lenh="dong", o=giu["slot"])
            return True
        try:
            if dong:
                info = self._gui(client, giu["slot"], giu["box_id"], "CLOSED")
                info.wait_for_publish(5)
                self._log(f"Đã báo ĐÓNG cửa ô #{giu['slot'] + 1}.")
        except Exception as e:  # mất mạng: di chúc của kết nối giữ cửa sẽ tự báo đóng
            self._log(f"Chưa báo đóng được ({e}); broker sẽ tự báo đóng sau ít giây.", "canh-bao")
            return True
        try:
            client.disconnect()  # ngắt bình thường ⇒ broker bỏ di chúc
            client.loop_stop()
        except Exception:
            pass
        return True

    def dong_o(self, slot: int, box_id=None):
        """Đóng cửa một ô (nút "Đóng cửa" của người thử, hoặc công cụ bỏ hàng giúp xong)."""
        with self._lock:
            giu = self._giu
        if giu and not giu["da_tha"] and giu["slot"] == slot:
            self.tha(dong=True)
            return
        if self.tu_ao_chay:
            self.tu_ao.gui(lenh="dong", o=slot)
        elif self.che_do == "gan-vao":
            self.bao_dong(slot, box_id)

    def bao_dong(self, slot: int, box_id):
        """Báo "đã đóng" cho ô máy chủ còn ghi "đang mở" (VD công cụ bị tắt ngang lần trước)."""
        if self.locker_id is None:
            raise ValueError("Chưa chọn tủ")
        if self.tu_ao_chay:   # cảm biến báo lại "đóng" ⇒ main.py gửi tin như tủ thật
            self.tu_ao.gui(lenh="dong", o=slot, ep=True)
            self._log(f"Tủ ảo báo lại cửa ô #{slot + 1} ĐÓNG.")
            return
        info = self._gui(self._xem, slot, box_id, "CLOSED")
        info.wait_for_publish(5)
        self._log(f"Đã báo ĐÓNG cửa ô #{slot + 1}.")

    def dang_giu(self) -> bool:
        with self._lock:
            return bool(self._giu and not self._giu["da_tha"])

    # ---------- đọc trạng thái ----------
    def trang_thai_o(self, slot: int) -> dict | None:
        with self._lock:
            o = self._o.get(slot)
            return dict(o) if o else None

    def cua_dang_mo(self) -> list[int]:
        """Số ô (1…) đang mở: theo phần cứng giả (tủ ảo) hoặc theo tin MQTT (chế độ khác)."""
        with self._lock:
            if self.che_do == "tu-ao":
                return [s + 1 for s in self.phan_cung.get("mo") or []]
            return sorted(s + 1 for s, o in self._o.items() if o["hw"] == "OPEN")

    def lan_mo_dau(self, slot: int, sau: float) -> float | None:
        """Lúc cửa ô `slot` mở lần đầu sau mốc `sau` (theo tin MQTT), None nếu chưa mở."""
        with self._lock:
            for ev in self._lich_su:
                if ev["slot"] == slot and ev["hw"] == "OPEN" and ev["luc"] >= sau:
                    return ev["luc"]
        return None

    def su_kien(self, slot: int, sau: float) -> list[dict]:
        """Các tin cửa của ô `slot` từ mốc `sau`, cũ trước mới sau: [{hw, luc, nguon}]."""
        with self._lock:
            return [dict(ev) for ev in self._lich_su if ev["slot"] == slot and ev["luc"] >= sau]

    def giu_o(self, slot: int) -> bool:
        """Đang giữ cửa ô `slot` và cửa đã mở (tin "đã đóng" lọt qua lúc này không tính)."""
        with self._lock:
            g = self._giu
            return bool(g and not g["da_tha"] and g["slot"] == slot and g["mo_luc"] is not None)

    def co_o_nao_mo(self, sau: float) -> bool:
        with self._lock:
            return any(ev["hw"] == "OPEN" and ev["luc"] >= sau for ev in self._lich_su)

    def thong_tin_giu(self) -> dict | None:
        with self._lock:
            giu = self._giu
            if not giu or giu["da_tha"]:
                return None
            return {"so_o": giu["slot"] + 1, "mo_luc": giu["mo_luc"], "dong_sau": giu["dong_sau"],
                    "bat_dau": giu["bat_dau"]}

    def dong_tat_ca(self):
        self.tha(dong=True)
        self._tat_tu_ao()
        try:
            self._xem.disconnect()
            self._xem.loop_stop()
        except Exception:
            pass
