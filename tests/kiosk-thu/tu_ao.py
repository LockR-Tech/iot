"""Tủ ảo: chạy ĐÚNG phần mềm bộ điều khiển của Pi (`main.py` của repo iot) trên máy này — chỉ phần cứng là giả.

Tủ thật = Pi chạy `main.py` + relay khoá + cảm biến cửa. Tủ ảo = cùng `main.py` (MQTT, heartbeat, discovery, nhận lệnh
setup / mở / đóng / đồng bộ, báo trạng thái cửa, nhật ký điều khiển, bảng điều khiển cục bộ :8000), chỉ thay:

- relay + cảm biến cửa ⇒ `PhanCungAo`: lệnh mở nhả khoá thì cửa bật mở; cửa đóng khi người thử bấm "Đóng cửa" (hoặc
  tự đóng sau vài giây nếu bảng thử đặt vậy). Mọi tin cửa vẫn do `main.py` gửi lên máy chủ như tủ thật.
- PostgreSQL cục bộ của Pi ⇒ `KhoAo` (bộ nhớ), file trạng thái ⇒ thư mục riêng của từng tủ trong
  `~/.lockr-kiosk-thu/tu-ao/` (không ghi vào repo, không đọc `.env` của repo).
- Bluetooth tắt.

Mỗi tủ ảo có một MAC cố định (`mac_tu`): MAC ảo `02:4C:4B…` (admin gán vào tủ MỘT lần — web admin › Thiết bị, hoặc
script), riêng các tủ demo 800001–800013 dùng đúng MAC demo mà seed-demo đã gán sẵn (`mac_demo`). Tủ ảo chạy là tủ
"Hoạt động" — app đặt đơn, mở ô, thông báo… chạy như tủ thật.

Tiến trình con (`python tu_ao.py --chay`, biến môi trường do `moi_truong()` dựng) nói chuyện với bảng thử qua:
- stdin: mỗi dòng một lệnh JSON — {"lenh": "dong", "o": slot, "ep": false} · {"lenh": "giu", "o": slot, "bat": true}
  · {"lenh": "tu_dong", "giay": 6 | null} · {"lenh": "trang_thai"} · {"lenh": "dung"}. Hết stdin (bảng thử tắt) ⇒ dừng.
- stdout: mỗi dòng một sự kiện JSON — {"su_kien": "mo" | "dong" | "trang_thai" | "phan_cung" | "loi", …}.
Nhật ký của `main.py` ra stderr (bảng thử ghi vào `bo-dieu-khien.log` trong thư mục của tủ).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

IOT = Path(__file__).resolve().parents[2]
TIEN_TO_MAC = (0x02, 0x4C, 0x4B)   # 02 = địa chỉ tự đặt (không trùng card mạng thật) · 4C 4B = "LK"
PHIEN_BAN = "tu-ao-kiosk-thu"      # firmwareVersion báo lên máy chủ — admin nhận ra bộ điều khiển ảo
CHO_TAT_GIAY = 8


def thu_muc_goc() -> Path:
    return Path(os.environ.get("KIOSK_THU_TU_AO_DIR") or (Path.home() / ".lockr-kiosk-thu" / "tu-ao"))


def mac_ao(locker_id) -> str:
    """MAC ảo cố định của tủ `locker_id`: 02:4C:4B + 3 byte id tủ. Ai chạy tủ đó cũng dùng đúng MAC này."""
    so = int(locker_id)
    if not 0 < so < 1 << 24:
        raise ValueError(f"Id tủ ngoài phạm vi MAC ảo: {so}")
    b = TIEN_TO_MAC + ((so >> 16) & 0xFF, (so >> 8) & 0xFF, so & 0xFF)
    return ":".join(f"{x:02X}" for x in b)


def la_mac_ao(mac) -> bool:
    return str(mac or "").upper().startswith("02:4C:4B:")


TU_DEMO = range(800001, 800014)   # tủ demo do seed-demo tạo (ngoài dải này không bao giờ dùng MAC demo)


def mac_demo(locker_id) -> str:
    """MAC mà seed-demo đã gán cho tủ demo `locker_id` (cùng công thức với dữ liệu seed)."""
    so = int(locker_id)
    if so not in TU_DEMO:
        raise ValueError(f"Tủ {so} không phải tủ demo")
    return "D8:3A:DD:" + ":".join(f"{(so * 7 + k * 13) % 256:02X}" for k in range(3))


def mac_tu(locker_id) -> str:
    """MAC của bộ điều khiển ảo cho tủ: tủ demo ⇒ MAC demo đã gán sẵn, tủ khác ⇒ MAC ảo 02:4C:4B…"""
    return mac_demo(locker_id) if int(locker_id) in TU_DEMO else mac_ao(locker_id)


def mac_hop_le(mac, locker_id) -> bool:
    """Tiến trình tủ ảo chỉ chạy với ĐÚNG MAC của tủ đó (không bao giờ MAC của Pi thật)."""
    try:
        return str(mac or "").upper() == mac_tu(locker_id)
    except (TypeError, ValueError):
        return False


def thu_muc_tu(locker_id) -> Path:
    return thu_muc_goc() / f"tu-{int(locker_id)}"


def moi_truong(locker_id: int, ma_tu: str, so_o: int, broker_url: str, api_url: str) -> dict:
    """Biến môi trường cho tiến trình tủ ảo. Ghi rõ mọi thứ `config/settings.py` đọc mà ảnh hưởng hành vi."""
    from cua_o import kiem_tu  # tủ thật ⇒ ValueError

    locker_id = kiem_tu(locker_id, ma_tu)
    thu_muc = thu_muc_tu(locker_id)
    u = urlparse(broker_url)
    scheme = (u.scheme or "tcp").lower()
    tls = scheme in ("ssl", "mqtts", "wss")
    cong = u.port or {"ssl": 8883, "mqtts": 8883, "wss": 443, "ws": 80}.get(scheme, 1883)
    env = dict(os.environ)
    env.update({
        "KIOSK_THU_TU_AO": "1",
        "PYTHONUTF8": "1",
        "PYTHONUNBUFFERED": "1",
        "SIMULATION": "true",
        "HARDWARE_BACKEND": "rs485",          # SIMULATION=true ⇒ không mở cổng serial nào
        "LOCKER_ID": str(locker_id),
        "LOCKER_CODE": ma_tu or f"TU-{locker_id}",
        "MAC_ADDRESS": mac_tu(locker_id),
        "FIRMWARE_VERSION": PHIEN_BAN,
        "SIM_SLOTS": str(max(1, int(so_o))),
        "GPIO_SLAVE_ID": "1",
        "BLE_ENABLED": "false",
        "BLE_GATT_ENABLED": "false",
        "REQUIRE_DOOR_SENSOR": "true",
        "MQTT_BROKER": u.hostname or "broker.hivemq.com",
        "MQTT_PORT": str(cong),
        "MQTT_PORT_SSL": str(cong),
        "MQTT_USE_TLS": "true" if tls else "false",
        "MQTT_TRANSPORT": "websockets" if scheme in ("ws", "wss") else "tcp",
        "MQTT_WS_PATH": u.path or "/mqtt",
        "MQTT_USERNAME": "",
        "MQTT_PASSWORD": "",
        "MQTT_CA_CERTS": "",
        "BACKEND_API_URL": api_url,
        "HARDWARE_CONFIG_FILE": str(thu_muc / "hardware_config.json"),
        "LID_TUNING_FILE": str(thu_muc / "lid_tuning.json"),
        "LID_POSITION_FILE": str(thu_muc / "lid_position.json"),
        "CONTROL_LOG_FILE": str(thu_muc / "control_log_outbox.jsonl"),
        "COMMAND_JOURNAL_FILE": str(thu_muc / "command_journal.json"),
        "BLE_PUBLIC_KEY_FILE": str(thu_muc / "ble_public_key.json"),
        "BLE_USED_NONCES_FILE": str(thu_muc / "ble_used_nonces.json"),
        "KIOSK_THU_TU_AO_STATE": str(thu_muc / "cabinet_state.json"),
    })
    return env


# ====================================================================== phía bảng thử
class BoDieuKhienAo:
    """Bật / tắt tiến trình tủ ảo của một tủ, gửi lệnh phần cứng, chuyển sự kiện cửa cho `khi_su_kien`."""

    def __init__(self, ghi_log, khi_su_kien):
        self._log = ghi_log
        self._khi_su_kien = khi_su_kien
        self._lock = threading.RLock()
        self._p: subprocess.Popen | None = None
        self.locker_id: int | None = None
        self.mac = ""
        self.bat_luc = 0.0
        self._dung_chu_dong = False

    @property
    def dang_chay(self) -> bool:
        with self._lock:
            return self._p is not None and self._p.poll() is None

    def file_log(self, locker_id=None) -> Path:
        return thu_muc_tu(locker_id or self.locker_id) / "bo-dieu-khien.log"

    def bat(self, locker_id: int, ma_tu: str, so_o: int, broker_url: str, api_url: str):
        env = moi_truong(locker_id, ma_tu, so_o, broker_url, api_url)
        locker_id = int(env["LOCKER_ID"])
        with self._lock:
            if self.dang_chay and self.locker_id == locker_id:
                return
        self.tat()
        thu_muc = thu_muc_tu(locker_id)
        thu_muc.mkdir(parents=True, exist_ok=True)
        log = open(self.file_log(locker_id), "w", encoding="utf-8", errors="replace")
        co = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        p = subprocess.Popen([sys.executable, "-u", str(Path(__file__).resolve()), "--chay"], env=env, cwd=str(thu_muc),
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, creationflags=co,
                             text=True, encoding="utf-8", errors="replace", bufsize=1)
        log.close()  # tiến trình con giữ bản sao của file
        with self._lock:
            self._p = p
            self.locker_id = locker_id
            self.mac = env["MAC_ADDRESS"]
            self.bat_luc = time.time()
            self._dung_chu_dong = False
        threading.Thread(target=self._doc, args=(p,), daemon=True, name=f"tu-ao-{locker_id}").start()
        self._log(f"Tủ ảo {ma_tu or locker_id}: bật bộ điều khiển (main.py thật, phần cứng giả, MAC {self.mac}).")

    def _doc(self, p: subprocess.Popen):
        for dong in p.stdout:
            try:
                ev = json.loads(dong)
            except ValueError:
                continue
            if isinstance(ev, dict):
                try:
                    self._khi_su_kien(ev)
                except Exception as e:  # không để lỗi xử lý làm chết luồng đọc
                    self._log(f"Lỗi xử lý sự kiện tủ ảo: {e}", "canh-bao")
        ma = p.wait()
        with self._lock:
            chu_dong = self._dung_chu_dong or self._p is not p
        if not chu_dong:
            self._log(f"Bộ điều khiển tủ ảo dừng bất ngờ (mã {ma}). Xem {self.file_log()} — bấm \"Bật lại tủ ảo\".",
                      "loi")
            self._khi_su_kien({"su_kien": "da_dung", "ma": ma})

    def gui(self, **lenh) -> bool:
        with self._lock:
            p = self._p
        if p is None or p.poll() is not None:
            return False
        try:
            p.stdin.write(json.dumps(lenh) + "\n")
            p.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def tat(self):
        with self._lock:
            p, self._p = self._p, None
            self._dung_chu_dong = True
            locker_id = self.locker_id
        if p is None:
            return
        if p.poll() is None:
            try:
                p.stdin.write(json.dumps({"lenh": "dung"}) + "\n")
                p.stdin.flush()
                p.stdin.close()
            except (OSError, ValueError):
                pass
            try:
                p.wait(CHO_TAT_GIAY)
            except subprocess.TimeoutExpired:
                p.kill()
        if locker_id is not None:
            try:
                (thu_muc_tu(locker_id) / "tat-luc.txt").write_text(str(time.time()), encoding="utf-8")
            except OSError:
                pass
            self._log(f"Tủ ảo {locker_id}: đã tắt bộ điều khiển (máy chủ sẽ ghi tủ mất kết nối sau ~150 giây).")


def vua_tat_gan_day(locker_id, giay: float = 150) -> bool:
    """Bảng thử trên máy này vừa tắt tủ ảo đó chưa lâu: cờ "Hoạt động" của tủ có thể vẫn là của chính mình."""
    try:
        luc = float((thu_muc_tu(locker_id) / "tat-luc.txt").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return time.time() - luc < giay


# ====================================================================== trong tiến trình tủ ảo
class KhoAo:
    """Thay PostgreSQL cục bộ của Pi: giữ trong bộ nhớ (trạng thái tủ đã nằm trong cabinet_state.json)."""

    def __init__(self, *_a, **_k):
        self._cai_dat: dict = {}
        self._mqtt: dict | None = None
        self._vi_tri: dict | None = None
        self._tu: dict = {}
        self._o: dict = {}
        self._nhat_ky: list = []

    def save_system_setting(self, key, value):
        self._cai_dat[key] = value

    def get_system_setting(self, key, default=None):
        return self._cai_dat.get(key, default)

    def log_mqtt(self, topic, payload, direction="IN"):
        self._nhat_ky.append({"topic": topic, "payload": payload if isinstance(payload, str) else json.dumps(payload),
                              "direction": direction, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        del self._nhat_ky[:-200]

    def log_event(self, *a, **k):
        pass

    def get_recent_logs(self, limit=50):
        return list(reversed(self._nhat_ky[-int(limit):]))

    def save_location(self, data):
        self._vi_tri = data

    def get_location(self):
        return self._vi_tri

    def save_cabinet(self, data):
        if isinstance(data, dict) and data.get("id") is not None:
            self._tu[str(data["id"])] = dict(data)

    def get_cabinets(self):
        return list(self._tu.values())

    def save_lockers(self, cabinet_id, lockers):
        self._o[str(cabinet_id)] = list(lockers or [])

    def get_lockers(self, cabinet_id):
        return list(self._o.get(str(cabinet_id), []))

    def get_locker_by_slot(self, cabinet_id, slot_index):
        return next((o for o in self._o.get(str(cabinet_id), []) if o.get("slotIndex") == slot_index), None)

    def delete_cabinet(self, cabinet_id):
        self._tu.pop(str(cabinet_id), None)
        self._o.pop(str(cabinet_id), None)

    def clear_all_state(self):
        self._tu.clear()
        self._o.clear()
        self._vi_tri = None

    def save_mqtt_config(self, data):
        self._mqtt = dict(data or {})

    def get_mqtt_config(self):
        return self._mqtt


class _Kenh:
    """Ghi sự kiện JSON ra stdout gốc (stdout của Python đã chuyển sang stderr cho nhật ký main.py)."""

    def __init__(self, f):
        self._f = f
        self._lock = threading.Lock()

    def __call__(self, **ev):
        with self._lock:
            try:
                self._f.write(json.dumps(ev, ensure_ascii=False) + "\n")
                self._f.flush()
            except (OSError, ValueError):
                pass


def tao_phan_cung_ao(SerialManagerGoc, bao, slave_mac_dinh: int = 1):
    """Lớp phần cứng giả cùng giao diện SerialManager (main.py, LockerService, HeartbeatService dùng y như thật)."""

    class PhanCungAo(SerialManagerGoc):
        hien_tai = None

        def __init__(self, port, baud_rate, simulation=True, on_door_event=None):
            super().__init__(port, baud_rate, simulation=True, on_door_event=on_door_event)
            self._k = threading.RLock()
            self._k_bao = threading.RLock()   # báo cửa theo đúng thứ tự: không bao giờ "mở" sau "đóng"
            self._dong = [True] * int(getattr(self, "num_slots", 7))   # True = cửa đóng (như cảm biến)
            self._giu: set[int] = set()
            self._tu_dong_sau: float | None = None
            self._hen: dict[int, threading.Timer] = {}
            PhanCungAo.hien_tai = self
            bao(su_kien="phan_cung", so_o=len(self._dong))

        # ---- như phần cứng thật ----
        def _hop_le(self, slot) -> bool:
            return isinstance(slot, int) and 0 <= slot < len(self._dong)

        def _mo(self, slot: int, slave_id: int, nguon: str) -> dict:
            if not self._hop_le(slot):
                return {"slave": slave_id, "slot": slot, "result": "ERROR", "error": "INVALID_SLOT"}
            time.sleep(0.2)   # relay nhả khoá
            with self._k:
                vua_mo = self._dong[slot]
                self._dong[slot] = False
            if vua_mo:
                bao(su_kien="mo", o=slot, nguon=nguon)
                # cảm biến thấy cửa bật ra ngay sau kết quả lệnh mở (như Pi thật)
                threading.Timer(0.05, self._bao_mo, args=(slot,)).start()
                self._hen_dong(slot)
            return {"slave": slave_id, "slot": slot, "result": "OK", "door": False}

        def open_slot(self, slot_index: int, slave_id: int = 1, timeout: int = 5) -> dict:
            return self._mo(slot_index, slave_id, "lenh-mo")

        def ble_open_slot(self, slot_index: int) -> dict:
            return self._mo(slot_index, slave_mac_dinh, "bluetooth")

        def pulse_slot(self, slot_index: int, unlock_ms: int) -> dict:
            return self._mo(slot_index, slave_mac_dinh, "bang-ky-thuat")

        def test_slot(self, slot_index: int, slave_id: int = 1, timeout: int = 10) -> dict:
            kq = self._mo(slot_index, slave_id, "thu-o")
            if kq.get("result") == "OK":
                threading.Timer(1.0, self.dong, args=(slot_index, "thu-o")).start()
            return kq

        def close_slot(self, slot_index: int, slave_id: int = 1, timeout: int = 5) -> dict:
            if not self._hop_le(slot_index):
                return {"slave": slave_id, "slot": slot_index, "result": "ERROR", "error": "INVALID_SLOT"}
            time.sleep(0.1)   # khoá lại; cửa đang mở thì vẫn mở (cảm biến báo thật)
            with self._k:
                dong = self._dong[slot_index]
            return {"slave": slave_id, "slot": slot_index, "result": "OK", "door": dong}

        def door_states(self) -> list:
            with self._k:
                return list(self._dong)

        def door_closed(self, slot_index: int) -> bool:
            with self._k:
                return self._dong[slot_index]

        # ---- bảng thử điều khiển ----
        def _day(self, slot: int, su_kien: str):
            cb = self.on_door_event
            if cb:
                try:
                    cb(slot, su_kien, slave_id=slave_mac_dinh)
                except Exception as e:
                    bao(su_kien="loi", thong_bao=f"Lỗi khi báo cửa: {e}")

        def _bao_mo(self, slot: int):
            with self._k_bao:
                if not self.door_closed(slot):   # đã đóng lại trước khi kịp báo mở: chỉ còn "đóng" là đúng
                    self._day(slot, "DOOR_OPENED")

        def _hen_dong(self, slot: int):
            with self._k:
                cu = self._hen.pop(slot, None)
                if cu:
                    cu.cancel()
                if slot in self._giu or self._tu_dong_sau is None:
                    return
                t = threading.Timer(self._tu_dong_sau, self.dong, args=(slot, "tu-dong"))
                t.daemon = True
                self._hen[slot] = t
                t.start()

        def dong(self, slot: int, nguon: str = "nguoi-thu", ep: bool = False):
            if not self._hop_le(slot):
                return
            with self._k_bao:
                with self._k:
                    t = self._hen.pop(slot, None)
                    if t:
                        t.cancel()
                    vua_dong = not self._dong[slot]
                    self._dong[slot] = True
                if vua_dong or ep:
                    bao(su_kien="dong", o=slot, nguon=nguon)
                    self._day(slot, "DOOR_CLOSED")

        def giu(self, slot: int, bat: bool):
            if not self._hop_le(slot):
                return
            with self._k:
                if bat:
                    self._giu.add(slot)
                    t = self._hen.pop(slot, None)
                    if t:
                        t.cancel()
                else:
                    self._giu.discard(slot)
            if not bat and not self.door_closed(slot):
                self._hen_dong(slot)

        def dat_tu_dong(self, giay):
            with self._k:
                self._tu_dong_sau = float(giay) if giay else None
                dang_mo = [i for i, d in enumerate(self._dong) if not d]
            for slot in dang_mo:
                self._hen_dong(slot)

        def trang_thai(self) -> dict:
            with self._k:
                return {"mo": [i for i, d in enumerate(self._dong) if not d], "giu": sorted(self._giu),
                        "tu_dong_sau": self._tu_dong_sau, "so_o": len(self._dong)}

    return PhanCungAo


def _chay_trong_tien_trinh_con():
    kenh = _Kenh(sys.stdout)
    sys.stdout = sys.stderr   # print/log của main.py không lẫn vào kênh sự kiện
    if os.environ.get("KIOSK_THU_TU_AO") != "1":
        kenh(su_kien="loi", thong_bao="Thiếu môi trường tủ ảo — chỉ bảng thử được chạy tu_ao.py --chay")
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from cua_o import la_tu_that
    if (la_tu_that(os.environ.get("LOCKER_ID"), os.environ.get("LOCKER_CODE"))
            or not mac_hop_le(os.environ.get("MAC_ADDRESS"), os.environ.get("LOCKER_ID"))):
        kenh(su_kien="loi", thong_bao="Từ chối: tủ thật hoặc MAC không phải MAC của tủ ảo này")
        return 2
    sys.path.insert(0, str(IOT))
    try:
        import dotenv
        dotenv.load_dotenv = lambda *a, **k: False      # không đọc .env của repo (có thể là cấu hình Pi thật)
        import types
        kho = types.ModuleType("infracstructure.database")
        kho.DatabaseManager = KhoAo                      # không cần PostgreSQL
        sys.modules["infracstructure.database"] = kho
        import uvicorn
        chay_goc = uvicorn.run
        # API cấu hình của Pi: chỉ trong máy, cổng trống bất kỳ (không tranh :8000 với backend chạy cục bộ / tủ ảo khác)
        uvicorn.run = lambda app, *a, **k: chay_goc(app, *a, **{**k, "host": "127.0.0.1", "port": 0})
        from infracstructure import cabinet_state as cs
        from infracstructure import serial_manager as sm

        class TrangThaiTuAo(cs.CabinetState):
            def __init__(self, state_path=None, **kw):
                super().__init__(state_path=os.environ["KIOSK_THU_TU_AO_STATE"], **kw)

        cs.CabinetState = TrangThaiTuAo
        PhanCungAo = tao_phan_cung_ao(sm.SerialManager, kenh, int(os.environ.get("GPIO_SLAVE_ID", "1")))
        sm.SerialManager = PhanCungAo
        import main as bo_dieu_khien
    except ImportError as e:
        kenh(su_kien="loi", thong_bao=f"Thiếu thư viện để chạy bộ điều khiển ({e}). Trong thư mục iot chạy: uv sync")
        return 3

    def nghe_lenh():
        for dong in sys.stdin:
            try:
                lenh = json.loads(dong)
            except ValueError:
                continue
            hw = PhanCungAo.hien_tai
            viec = lenh.get("lenh")
            if viec == "dung":
                break
            if hw is None:
                continue
            if viec == "dong":
                hw.dong(int(lenh.get("o", -1)), "nguoi-thu", bool(lenh.get("ep")))
            elif viec == "giu":
                hw.giu(int(lenh.get("o", -1)), bool(lenh.get("bat", True)))
            elif viec == "tu_dong":
                hw.dat_tu_dong(lenh.get("giay"))
            elif viec == "trang_thai":
                kenh(su_kien="trang_thai", **hw.trang_thai())
        bo_dieu_khien._running = False   # hết stdin (bảng thử tắt) hoặc lệnh dừng ⇒ main.py tự dọn rồi thoát

    threading.Thread(target=nghe_lenh, daemon=True, name="lenh-bang-thu").start()
    return bo_dieu_khien.main()


if __name__ == "__main__" and "--chay" in sys.argv:
    sys.exit(_chay_trong_tien_trinh_con())
