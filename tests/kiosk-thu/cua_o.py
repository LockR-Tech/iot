"""Theo dõi và giữ cửa ô của MỘT tủ ảo qua MQTT, để thử "quên đóng cửa" mà không cần tủ thật.

Mọi tủ trên hệ thống là tủ ảo, TRỪ tủ thật trong `TU_THAT` (CAB-TU01): công cụ từ chối tủ thật.

Tủ ảo có hai loại:
- Có bộ điều khiển đang chạy (tủ demo 800001–800012 có máy giả lập trên VM): máy đó trả lời lệnh mở rồi khoảng
  6 giây sau báo "đã đóng". Khi đang giữ cửa, mỗi lần thấy tin "đã đóng" của ô đó (không phải tin của chính công
  cụ) thì báo lại ngay "đang mở", nên máy chủ và kiosk thấy cửa vẫn mở. Tin "đã đóng" lọt qua vài phần mười giây
  nên đôi khi (khoảng 1/15 lần) kiosk kịp thấy cửa đóng.
- Không có bộ điều khiển nào (tủ "mất kết nối" hoặc chưa gắn bộ điều khiển): công cụ ĐÓNG VAI bộ điều khiển
  (`tu_tra_loi`) — trả lời lệnh mở ô, báo cửa mở, 6 giây sau báo đóng; đang giữ cửa thì không báo đóng. Thấy bộ
  điều khiển khác của tủ đó (heartbeat, hay câu trả lời lệnh mở không phải của công cụ — VD ai đó chạy
  simulate_demo_cabinet.py, máy này gửi heartbeat không MAC nên máy chủ vẫn báo tủ "mất kết nối") thì công cụ nhường,
  để không có hai câu trả lời; im quá `KHAC_IM_GIAY` thì công cụ trả lời lại.

Lúc giữ cửa, công cụ mở thêm một kết nối có "di chúc" (MQTT last will) = tin "đã đóng" của ô đó: công cụ bị tắt
ngang (đóng cửa sổ, mất mạng) thì sau khoảng 20 giây broker tự gửi tin đóng, ô không kẹt "đang mở".
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

import paho.mqtt.client as mqtt

# Tủ THẬT (có phần cứng, khách thật). Công cụ không bao giờ đụng tới. Lắp thêm tủ thật ⇒ thêm vào đây.
TU_THAT = {7: "CAB-TU01"}
GIU_TOI_DA_GIAY = 15 * 60
GIU_KEEPALIVE_GIAY = 15
TRE_MO_GIAY = 1.0          # đóng vai bộ điều khiển: chờ chừng này rồi báo "đã mở" (như máy giả lập VM)
TU_DONG_SAU_GIAY = 6       # … và chừng này sau khi mở thì báo "đã đóng" nếu không giữ cửa
KHAC_IM_GIAY = 150         # bộ điều khiển khác im chừng này (= cửa sổ "online" của máy chủ) thì công cụ trả lời lại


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
    def __init__(self, broker_url: str, ghi_log):
        self.broker_url = broker_url
        self._log = ghi_log
        self._lock = threading.RLock()
        self.locker_id: int | None = None
        self.ket_noi = False
        self._o: dict[int, dict] = {}          # slot → {hw, luc, nguon, box_id}
        self._lich_su: list[dict] = []        # các tin cửa gần đây của tủ đang chọn
        self._cua_minh: set[str] = set()      # payload chính công cụ đã gửi (broker gửi lại cho mình)
        self._giu: dict | None = None
        self._muon_tra_loi = False            # tủ đang chọn cần công cụ đóng vai bộ điều khiển
        self._khac_luc = 0.0                  # lần cuối thấy bộ điều khiển khác của tủ đó
        self._kq_minh: list[str] = []         # tin trả lời lệnh mở công cụ đã gửi (để nhận ra bộ điều khiển khác)
        self._da_nhuong = False               # đã báo "nhường bộ điều khiển khác" (báo một lần)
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
            client.subscribe(self._topic_tu(self.locker_id), qos=1)
            if self._muon_tra_loi:
                self._nghe_tu(client, self.locker_id, True)

    def _khi_mat_ket_noi(self, client, userdata, flags, reason_code, properties=None):
        self.ket_noi = False

    @staticmethod
    def _topic_tu(locker_id: int) -> str:
        return f"cabinet/{locker_id}/locker/+/status"

    @staticmethod
    def _topic_o(locker_id: int, slot: int) -> str:
        return f"cabinet/{locker_id}/locker/{slot}/status"

    @staticmethod
    def _nghe_tu(client, locker_id: int, bat: bool):
        """Lệnh mở ô + heartbeat của tủ (để trả lời lệnh và nhận ra bộ điều khiển khác)."""
        for topic in (f"cabinet/{locker_id}/command/open/#", f"cabinet/{locker_id}/heartbeat"):
            if bat:
                client.subscribe(topic, qos=1)
            else:
                client.unsubscribe(topic)

    @property
    def tu_tra_loi(self) -> bool:
        """Công cụ đang trả lời lệnh mở của tủ đang chọn (cần đóng vai và không thấy bộ điều khiển khác gần đây)."""
        return self._muon_tra_loi and time.time() - self._khac_luc > KHAC_IM_GIAY

    def chon_tu(self, locker_id: int, ma: str | None = None, tu_tra_loi: bool | None = None):
        """Chọn tủ để theo dõi. `tu_tra_loi` = công cụ đóng vai bộ điều khiển (None = giữ như cũ nếu cùng tủ)."""
        locker_id = kiem_tu(locker_id, ma)
        if self.locker_id != locker_id:
            self.tha(dong=True)
            with self._lock:
                if self.locker_id is not None:
                    self._xem.unsubscribe(self._topic_tu(self.locker_id))
                    if self._muon_tra_loi:
                        self._nghe_tu(self._xem, self.locker_id, False)
                self.locker_id = locker_id
                self._muon_tra_loi = False
                self._khac_luc = 0.0
                self._da_nhuong = False
                self._o.clear()
                self._lich_su.clear()
            if self.ket_noi:
                self._xem.subscribe(self._topic_tu(locker_id), qos=1)
        if tu_tra_loi is not None:
            self.dat_tu_tra_loi(tu_tra_loi)

    def dat_tu_tra_loi(self, bat: bool):
        with self._lock:
            if bool(bat) == self._muon_tra_loi or self.locker_id is None:
                return
            self._muon_tra_loi = bool(bat)
            locker_id = self.locker_id
        if self.ket_noi:  # chưa nối thì _khi_ket_noi tự đăng ký
            self._nghe_tu(self._xem, locker_id, bool(bat))

    # ---------- tin cửa ----------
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
        if len(parts) >= 4 and parts[2] == "command":
            self._khi_co_lenh(parts, text)
            return
        if len(parts) == 3 and parts[2] == "heartbeat":
            if parts[1] == str(self.locker_id) and self._muon_tra_loi:
                self._thay_khac("heartbeat")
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
            if not giu or giu["slot"] != slot or giu["da_tha"]:
                return
            if hw == "OPEN" and giu["mo_luc"] is None:
                giu["mo_luc"] = now
                self._log(f"Cửa ô #{slot + 1} đã mở — công cụ giữ cửa ở trạng thái MỞ.")
                if giu["dong_sau"]:
                    _hen_gio(giu["dong_sau"], self._het_gio_giu, giu["ma"])
            elif hw == "CLOSED" and not cua_minh and giu["mo_luc"] is not None:
                threading.Thread(target=self._bao_lai_mo, args=(giu["ma"],), daemon=True).start()

    # ---------- đóng vai bộ điều khiển (tủ không có bộ điều khiển nào) ----------
    def _khi_co_lenh(self, parts: list[str], text: str):
        """`cabinet/{id}/command/open` (lệnh của máy chủ) hoặc `…/open/result` (câu trả lời của ai đó)."""
        try:
            locker_id = int(parts[1])
            data = json.loads(text or "{}")
        except (IndexError, ValueError):
            return
        if not isinstance(data, dict) or parts[3] != "open":
            return
        with self._lock:
            if locker_id != self.locker_id or not self._muon_tra_loi:
                return
            if len(parts) == 5 and parts[4] == "result":
                if text not in self._kq_minh:  # câu trả lời không phải của công cụ
                    self._thay_khac("trả lời lệnh mở")
                return
            if len(parts) != 4 or not self.tu_tra_loi:
                return
            if self._da_nhuong:
                self._da_nhuong = False
                self._log("Không còn thấy bộ điều khiển khác của tủ — công cụ trả lời lệnh mở trở lại.")
        threading.Thread(target=self._tra_loi_mo, args=(locker_id, data), daemon=True).start()

    def _thay_khac(self, qua: str):
        """Thấy bộ điều khiển khác của tủ đang chọn ⇒ nhường (thôi trả lời lệnh mở) tới khi nó im đủ lâu."""
        with self._lock:
            dang_tra_loi = self.tu_tra_loi
            self._khac_luc = time.time()
            if not dang_tra_loi:
                return
            self._da_nhuong = True
        self._log(f"Tủ này đang có bộ điều khiển khác chạy (thấy {qua}) — công cụ nhường, không trả lời lệnh mở.",
                  "canh-bao")

    def _con_tra_loi(self, locker_id: int) -> bool:
        with self._lock:
            return self.tu_tra_loi and self.locker_id == locker_id

    def _bao_nhu_tu(self, locker_id: int, slot: int, box_id, hw: str):
        """Tin cửa đóng vai bộ điều khiển: KHÔNG đánh dấu là tin của công cụ (giống tin của tủ thật gửi)."""
        self._xem.publish(self._topic_o(locker_id, slot), self._payload(slot, box_id, hw), qos=1)

    def _tra_loi_mo(self, locker_id: int, data: dict):
        cmd = data.get("commandId")
        box_id = data.get("boxId", data.get("box_id"))
        slot = data.get("slotIndex")
        time.sleep(TRE_MO_GIAY)
        if not self._con_tra_loi(locker_id):
            return
        kq = json.dumps({"commandId": cmd, "boxId": box_id, "slotIndex": slot, "status": "SUCCESS", "hwState": "OPEN",
                         "errorCode": None, "errorMessage": "Bảng thử kiosk ảo: cửa đã mở", "timestamp": _bay_gio_iso()})
        with self._lock:
            self._kq_minh.append(kq)
            del self._kq_minh[:-50]  # giữ vài chục tin gần nhất (broker có thể gửi lại một tin hai lần)
        self._xem.publish(f"cabinet/{locker_id}/command/open/result", kq, qos=1)
        try:
            slot = int(slot)
        except (TypeError, ValueError):
            self._log("Lệnh mở không có số ô (slotIndex) — chỉ trả lời \"đã mở\", không báo cửa.", "canh-bao")
            return
        self._log(f"Đóng vai bộ điều khiển: mở ô #{slot + 1}.")
        self._bao_nhu_tu(locker_id, slot, box_id, "OPEN")
        time.sleep(TU_DONG_SAU_GIAY)
        with self._lock:
            g = self._giu
            dang_giu = bool(g and not g["da_tha"] and g["slot"] == slot)
        if dang_giu or not self._con_tra_loi(locker_id):
            return
        self._bao_nhu_tu(locker_id, slot, box_id, "CLOSED")

    def _bao_lai_mo(self, ma: int):
        # Báo lại vài lần cho chắc: tin "đã đóng" của máy giả lập có thể tới chậm hơn tin của mình.
        for tre in (0, 0.3, 1.0):
            time.sleep(tre)
            with self._lock:
                giu = self._giu
                if not giu or giu["ma"] != ma or giu["da_tha"]:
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

    # ---------- giữ / thả cửa ----------
    def giu(self, slot: int, box_id, dong_sau: float | None = None, ly_do_het_gio: str | None = None):
        """Giữ cửa ô `slot` (= số ô − 1) mở từ lần mở tới; `dong_sau` giây sau khi mở thì tự đóng."""
        if self.locker_id is None:
            raise ValueError("Chưa chọn tủ")
        self.tha(dong=False)
        client, host, port, _ = _tao_client(self.broker_url, "giu", GIU_KEEPALIVE_GIAY)
        will = self._payload(slot, box_id, "CLOSED")
        client.will_set(self._topic_o(self.locker_id, slot), will, qos=1)
        client.connect_async(host, port, GIU_KEEPALIVE_GIAY)
        client.loop_start()
        ma = int(time.time() * 1000)
        with self._lock:
            self._giu = {"ma": ma, "slot": slot, "box_id": box_id, "dong_sau": dong_sau, "mo_luc": None,
                         "bat_dau": time.time(), "client": client, "da_tha": False,
                         "ly_do_het_gio": ly_do_het_gio or f"Đã giữ cửa ô #{slot + 1} đủ thời gian — báo đóng cửa."}
        _hen_gio(GIU_TOI_DA_GIAY, self._het_gio_giu, ma)

    def tha(self, dong: bool = True):
        """Thôi giữ cửa; `dong` = báo "đã đóng" (giả như khách / KTV đóng cửa)."""
        with self._lock:
            giu = self._giu
            if not giu or giu["da_tha"]:
                self._giu = None
                return False
            giu["da_tha"] = True
            self._giu = None
            client = giu["client"]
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

    def bao_dong(self, slot: int, box_id):
        """Báo "đã đóng" một lần cho ô kẹt "đang mở" (VD công cụ bị tắt ngang lần trước)."""
        if self.locker_id is None:
            raise ValueError("Chưa chọn tủ")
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
        try:
            self._xem.disconnect()
            self._xem.loop_stop()
        except Exception:
            pass
