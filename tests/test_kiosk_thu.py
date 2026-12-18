"""Test offline cho bảng thử kiosk ảo (tests/kiosk-thu) — không gọi API, không nối MQTT thật.

Chạy: uv run python -m unittest tests.test_kiosk_thu
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "kiosk-thu"))

import bang_dieu_khien  # noqa: E402
import cua_o  # noqa: E402
import kich_ban  # noqa: E402
import phien_thu  # noqa: E402
import tram_thu  # noqa: E402
from cau_hinh import CauHinh, CauHinhTu  # noqa: E402
from phien_thu import Luot, Nhin, PhienThu, loc_ds_tu, tinh_mo_dong  # noqa: E402


# ---------------------------------------------------------------- MQTT giả
class _Info:
    def wait_for_publish(self, timeout=None):
        return True


class FakeClient:
    tat_ca: list["FakeClient"] = []

    def __init__(self, ten):
        self.ten = ten
        self.gui: list[tuple[str, dict]] = []
        self.will = None
        self.ngat = False
        FakeClient.tat_ca.append(self)

    def reconnect_delay_set(self, *a): pass
    def connect_async(self, *a): pass
    def loop_start(self): pass
    def loop_stop(self): pass
    def subscribe(self, *a, **k): pass
    def unsubscribe(self, *a, **k): pass

    @staticmethod
    def _doc(payload):
        try:
            return json.loads(payload) if payload else payload
        except ValueError:
            return payload

    def will_set(self, topic, payload, qos=0, retain=False):
        self.will = (topic, self._doc(payload))

    def publish(self, topic, payload, qos=0, retain=False):
        self.gui.append((topic, self._doc(payload)))
        return _Info()

    def disconnect(self):
        self.ngat = True


def _tao_client_gia(broker_url, ten, keepalive):
    return FakeClient(ten), "localhost", 1883, keepalive


class _Msg:
    def __init__(self, topic, payload):
        self.topic = topic
        self.payload = payload.encode() if isinstance(payload, str) else payload


class _TuAoGia:
    """Thay BoDieuKhienAo: ghi lại lệnh, không bật tiến trình."""

    def __init__(self):
        self.lenh = []
        self.dang_chay = False
        self.locker_id = None
        self.mac = ""
        self.so_lan_bat = 0
        self.da_tat = False
        self.bat_voi = None

    def bat(self, locker_id, ma, so_o, broker, api):
        self.dang_chay, self.locker_id, self.so_lan_bat = True, locker_id, self.so_lan_bat + 1
        self.mac = f"02:4C:4B:00:00:{int(locker_id) % 256:02X}"
        self.bat_voi = (locker_id, ma, so_o)

    def gui(self, **lenh):
        self.lenh.append(lenh)
        return True

    def tat(self):
        self.dang_chay, self.da_tat = False, True

    def file_log(self, locker_id=None):
        return Path("bo-dieu-khien.log")


def _cua_gia(test: unittest.TestCase, log: list) -> cua_o.CuaO:
    """CuaO thật với MQTT giả và tủ ảo giả; không chờ tin "có mặt" trên broker."""
    for p in (mock.patch.object(cua_o, "_tao_client", _tao_client_gia),
              mock.patch.object(cua_o, "CHO_CO_MAT_GIAY", 0)):
        p.start()
        test.addCleanup(p.stop)
    cua = cua_o.CuaO("tcp://localhost:1883", lambda text, muc="": log.append(text))
    cua.tu_ao = _TuAoGia()
    cua.ket_noi = True
    return cua


def mo(cua, o, nguon="lenh-mo"):
    """Phần cứng giả báo cửa ô `o` (= số ô − 1) mở."""
    cua._khi_phan_cung({"su_kien": "mo", "o": o, "nguon": nguon})


def dong(cua, o, nguon="tu-dong"):
    cua._khi_phan_cung({"su_kien": "dong", "o": o, "nguon": nguon})


class CuaOTest(unittest.TestCase):
    def setUp(self):
        FakeClient.tat_ca.clear()
        self.log = []
        self.cua = _cua_gia(self, self.log)
        self.xem = FakeClient.tat_ca[0]

    def _tu_ao(self, locker=4, ma="CAB-A"):
        self.cua.chon_tu(locker, ma)
        self.cua.dat_che_do("tu-ao", 7)
        self.assertTrue(self.cua.tu_ao_chay)
        return self.cua.tu_ao

    def test_chan_tu_that_nhan_moi_tu_ao(self):
        for sai in (7, "7", 0, -3, "abc", None):
            with self.assertRaises(ValueError):
                self.cua.chon_tu(sai)
        with self.assertRaises(ValueError, msg="tủ thật nhận ra cả theo mã tủ"):
            self.cua.chon_tu(12345, "cab-tu01")
        for dung in (1, 4, 6, 800011, 800013):
            self.cua.chon_tu(dung)
            self.assertEqual(self.cua.locker_id, dung)

    def test_tu_ao_bat_bo_dieu_khien_va_bao_co_mat(self):
        tu = self._tu_ao()
        self.assertEqual(tu.bat_voi, (4, "CAB-A", 7))
        cm = FakeClient.tat_ca[-1]
        self.assertEqual(cm.will, ("lockr-kiosk-thu/tu-ao/4", {"may": self.cua.ma_may, "tat": True}),
                         "công cụ tắt ngang ⇒ broker thay tin có mặt bằng tin \"đã tắt\"")
        self.cua.dat_che_do("tu-ao", 7)
        self.assertEqual(tu.so_lan_bat, 1, "đang chạy thì không bật lại")
        self.cua.chon_tu(6)
        self.assertTrue(tu.da_tat, "đổi tủ ⇒ tắt tủ ảo của tủ cũ")
        self.assertIsNone(self.cua.che_do)
        topic, tin = cm.gui[-1]
        self.assertEqual((topic, tin["may"], tin["tat"]), ("lockr-kiosk-thu/tu-ao/4", self.cua.ma_may, True))
        self.assertAlmostEqual(tin["luc"], time.time(), delta=5)

    def test_tu_ban_khong_chay_tu_ao_khong_giu_cua(self):
        tu = self._tu_ao()
        self.cua.dat_che_do("ban")
        self.assertTrue(tu.da_tat)
        self.assertEqual(self.cua.che_do, "ban")
        self.assertFalse(self.cua.tu_ao_chay)
        with self.assertRaises(ValueError):
            self.cua.giu(1)
        with self.assertRaises(ValueError):
            self.cua.bao_dong(1)

    def test_giu_lan_mo_toi(self):
        """Tình huống "quên đóng": chưa biết ô nào sẽ mở — ô mở TIẾP THEO được giữ, các lần mở sau tự đóng."""
        tu = self._tu_ao()
        self.cua.hen_giu()
        self.assertIsNotNone(self.cua.co_hen())
        mo(self.cua, 2)
        self.assertIn({"lenh": "giu", "o": 2, "bat": True}, tu.lenh, "báo phần cứng giữ ngay khi ô mở")
        self.assertTrue(self.cua.giu_o(2))
        self.assertIsNone(self.cua.co_hen(), "hẹn chỉ dùng một lần")
        self.assertEqual(self.cua.thong_tin_giu()["so_o"], 3)
        mo(self.cua, 4)
        self.assertNotIn({"lenh": "giu", "o": 4, "bat": True}, tu.lenh, "ô mở sau tự đóng như thường")
        self.assertEqual(self.cua.cua_dang_mo(), [3, 5])
        self.assertTrue(self.cua.tha(dong=True))
        self.assertEqual(tu.lenh[-2:], [{"lenh": "giu", "o": 2, "bat": False}, {"lenh": "dong", "o": 2}])
        self.assertFalse(self.cua.tha(), "thả lần hai không làm gì")

    def test_hen_chi_giu_lan_mo_duoc_nhan(self):
        tu = self._tu_ao()
        self.cua.hen_giu(chi_o=lambda slot: slot == 3)
        mo(self.cua, 1)
        self.assertNotIn({"lenh": "giu", "o": 1, "bat": True}, tu.lenh, "lần mở khác tự đóng")
        self.assertIsNotNone(self.cua.co_hen(), "hẹn vẫn chờ")
        mo(self.cua, 3)
        self.assertTrue(self.cua.giu_o(3))
        self.assertIsNone(self.cua.co_hen())

    def test_giu_lay_luc_cua_tin_mo(self):
        """Báo phần cứng giữ cửa mất vài ms (tủ ảo thật): lúc mở phải là lúc của tin "mở", không phải lúc giữ."""
        tu = self._tu_ao()
        goc = tu.gui
        tu.gui = lambda **lenh: (time.sleep(0.01), goc(**lenh))[1]
        self.cua.hen_giu()
        mo(self.cua, 5)
        luc_mo = self.cua.su_kien(5, 0)[-1]["luc"]
        self.assertEqual(self.cua.thong_tin_giu()["mo_luc"], luc_mo)

    def test_hen_loi_ham_nhan_thi_giu_nhu_cu(self):
        self._tu_ao()
        self.cua.hen_giu(chi_o=lambda slot: 1 / 0)
        mo(self.cua, 2)
        self.assertTrue(self.cua.giu_o(2))

    def test_huy_hen_thi_cua_tu_dong(self):
        tu = self._tu_ao()
        self.cua.hen_giu()
        self.cua.huy_hen()
        mo(self.cua, 1)
        self.assertFalse(any(lenh.get("lenh") == "giu" for lenh in tu.lenh))
        self.assertFalse(self.cua.dang_giu())

    def test_giu_roi_dong_sau_hen_gio(self):
        tu = self._tu_ao()
        hen = []
        with mock.patch.object(cua_o, "_hen_gio", lambda giay, ham, *a: hen.append((giay, ham, a))):
            self.cua.hen_giu(dong_sau=45, ly_do="Khách quay lại đóng.")
            self.assertEqual(hen, [], "chưa mở thì chưa hẹn giờ")
            mo(self.cua, 3)
            self.assertEqual(sorted(h[0] for h in hen), [45, cua_o.GIU_TOI_DA_GIAY])
            _, ham, args = next(h for h in hen if h[0] == 45)
            ham(*args)   # hết 45 giây
        self.assertFalse(self.cua.dang_giu())
        self.assertEqual(tu.lenh[-1], {"lenh": "dong", "o": 3})
        self.assertIn("Khách quay lại đóng.", self.log)

    def test_giu_o_dang_mo(self):
        tu = self._tu_ao()
        mo(self.cua, 2)
        self.cua.giu(2)
        self.assertIn({"lenh": "giu", "o": 2, "bat": True}, tu.lenh)
        self.assertTrue(self.cua.giu_o(2), "ô đang mở ⇒ giữ ngay")
        self.cua.dong_o(2)
        self.assertFalse(self.cua.dang_giu(), "Đóng cửa ô đang giữ = thả")
        self.assertEqual(tu.lenh[-1], {"lenh": "dong", "o": 2})

    def test_cua_dang_mo_va_nut_dong(self):
        tu = self._tu_ao()
        mo(self.cua, 0)
        mo(self.cua, 4)
        dong(self.cua, 0)
        self.assertEqual(self.cua.cua_dang_mo(), [5])
        self.cua.dong_o(4)
        self.assertEqual(tu.lenh[-1], {"lenh": "dong", "o": 4})
        self.cua.bao_dong(1)
        self.assertEqual(tu.lenh[-1], {"lenh": "dong", "o": 1, "ep": True}, "ô kẹt: cảm biến báo lại đóng")
        self.cua.dat_tu_dong(6)
        self.assertEqual(tu.lenh[-1], {"lenh": "tu_dong", "giay": 6})
        self.cua._khi_phan_cung({"su_kien": "phan_cung", "so_o": 7})
        self.assertEqual(tu.lenh[-1], {"lenh": "tu_dong", "giay": 6}, "phần cứng khởi động lại vẫn giữ chế độ đóng")

    def test_lan_mo_dau_tu_moc(self):
        self._tu_ao()
        mo(self.cua, 1)
        dong(self.cua, 1)
        time.sleep(0.03)
        moc = time.time()
        self.assertIsNone(self.cua.lan_mo_dau(moc), "lần mở trước mốc (lúc chuẩn bị) không tính")
        self.assertFalse(self.cua.co_o_nao_mo(moc))
        mo(self.cua, 5)
        mo(self.cua, 2)
        self.assertEqual(self.cua.lan_mo_dau(moc)[0], 5)
        self.assertTrue(self.cua.co_o_nao_mo(moc))
        self.assertEqual([e["hw"] for e in self.cua.su_kien(1, 0)], ["OPEN", "CLOSED"])
        self.assertEqual(self.cua.su_kien(1, moc), [])

    def test_tu_ao_heartbeat_la_canh_bao_mot_lan(self):
        self._tu_ao()
        self.cua._khi_co_tin(self.xem, None, _Msg("cabinet/4/heartbeat", json.dumps({"macAddress": "02:4C:4B:00:00:04"})))
        self.assertTrue(self.cua.hb_minh_luc)
        self.assertFalse([x for x in self.log if "KHÁC" in x])
        for _ in range(2):
            self.cua._khi_co_tin(self.xem, None, _Msg("cabinet/4/heartbeat", json.dumps({"status": "ONLINE"})))
        self.assertEqual(len([x for x in self.log if "KHÁC" in x]), 1)
        self.cua._khi_co_tin(self.xem, None, _Msg("cabinet/800011/heartbeat", json.dumps({"status": "ONLINE"})))
        self.assertEqual(len([x for x in self.log if "KHÁC" in x]), 1, "heartbeat tủ khác không tính")

    def _hb(self, locker, **data):
        self.cua._khi_co_tin(self.xem, None, _Msg(f"cabinet/{locker}/heartbeat", json.dumps(data)))

    def test_heartbeat_may_chu_gia_lap_khong_phai_tu_ao_cung_khong_phai_bo_dieu_khien_khac(self):
        tu = self._tu_ao()
        self._hb(4, macAddress=tu.mac, status="ONLINE", source="iot-demo-sync")
        self.assertFalse(self.cua.hb_minh_luc, "máy chủ giả lập mang MAC tủ ảo ⇒ không coi là tủ ảo đã nối")
        self.assertTrue(self.cua.hb_gia_lap_luc)
        self.assertFalse(self.cua.hb_khac_luc)
        self.assertFalse([x for x in self.log if "KHÁC" in x], "không cảnh báo bộ điều khiển khác")

    def test_chi_may_chu_gia_lap_khi_nghe_du_lau_khong_co_bo_dieu_khien_khac(self):
        self.cua.chon_tu(800001)
        self.assertAlmostEqual(self.cua.theo_doi_luc, time.time(), delta=5)
        self._hb(800001, macAddress="D8:3A:DD:07:14:21", source="iot-demo-sync")
        self.assertFalse(self.cua.chi_may_chu_gia_lap(), "mới nghe chưa đủ lâu ⇒ chưa kết luận")
        self.cua.theo_doi_luc -= cua_o.XET_GIA_LAP_GIAY + 1
        self.assertTrue(self.cua.chi_may_chu_gia_lap())

        self.cua.ket_noi = False
        self.assertFalse(self.cua.chi_may_chu_gia_lap(), "mất MQTT ⇒ không biết có ai khác")
        self.cua.ket_noi = True

        self._hb(800001, macAddress="D8:3A:DD:07:14:21", status="ONLINE")   # bộ điều khiển thật / tủ ảo máy khác
        self.assertTrue(self.cua.hb_khac_luc)
        self.assertFalse(self.cua.chi_may_chu_gia_lap(), "có bộ điều khiển khác gửi heartbeat ⇒ tủ không trống")
        self.cua.hb_khac_luc -= cua_o.XET_GIA_LAP_GIAY + 1
        self.assertTrue(self.cua.chi_may_chu_gia_lap(), "bộ điều khiển khác im quá cửa sổ xét")

        self.cua.hb_gia_lap_luc -= cua_o.XET_GIA_LAP_GIAY + 1
        self.assertFalse(self.cua.chi_may_chu_gia_lap(), "không còn heartbeat nào gần đây ⇒ không phải giả lập")

        self._hb(800001, source="iot-demo-sync")
        self.cua.bat_dau_theo_doi()
        self.assertFalse(self.cua.chi_may_chu_gia_lap(), "nối lại MQTT ⇒ đếm lại thời gian nghe")
        self.cua.theo_doi_luc -= cua_o.XET_GIA_LAP_GIAY + 1
        self.assertTrue(self.cua.chi_may_chu_gia_lap())
        self.cua.chon_tu(800002)
        self.assertFalse(self.cua.chi_may_chu_gia_lap(), "đổi tủ ⇒ xoá lịch sử heartbeat của tủ cũ")

    def test_co_mat_may_khac(self):
        self.cua.chon_tu(800011)
        self.cua._khi_co_tin(self.xem, None, _Msg("lockr-kiosk-thu/tu-ao/800011", json.dumps({"may": "khac"})))
        self.assertEqual(self.cua.co_mat_khac(800011), {"may": "khac"})
        self.cua._khi_co_tin(self.xem, None, _Msg("lockr-kiosk-thu/tu-ao/800011",
                                                  json.dumps({"may": self.cua.ma_may})))
        self.assertIsNone(self.cua.co_mat_khac(800011), "tin của chính máy này không tính")
        self.cua._khi_co_tin(self.xem, None, _Msg("lockr-kiosk-thu/tu-ao/800011", b""))
        self.assertIsNone(self.cua.co_mat_khac(800011), "tin đã xoá")
        self.assertFalse(self.cua.tu_ao_vua_tat(800011))

    def test_tu_ao_vua_tat(self):
        tin = lambda **d: _Msg("lockr-kiosk-thu/tu-ao/4", json.dumps({"may": "khac", **d}))  # noqa: E731
        self.cua._khi_co_tin(self.xem, None, tin(tat=True, luc=int(time.time()) - 30))
        self.assertIsNone(self.cua.co_mat_khac(4), "máy kia đã tắt tủ ảo ⇒ không còn ai đang chạy")
        self.assertTrue(self.cua.tu_ao_vua_tat(4), "máy chủ còn ghi Hoạt động theo heartbeat cuối của MAC ảo")
        self.cua._khi_co_tin(self.xem, None, tin(tat=True))
        self.assertTrue(self.cua.tu_ao_vua_tat(4), "di chúc (tắt ngang, không có giờ) coi như vừa tắt")
        self.cua._khi_co_tin(self.xem, None, tin(tat=True, luc=int(time.time()) - cua_o.TAT_CON_TINH_GIAY - 5))
        self.assertFalse(self.cua.tu_ao_vua_tat(4), "tắt lâu rồi ⇒ Hoạt động là do bộ điều khiển khác")
        self.cua._khi_co_tin(self.xem, None, tin())
        self.assertFalse(self.cua.tu_ao_vua_tat(4))

    def test_dong_tat_ca(self):
        tu = self._tu_ao()
        self.cua.hen_giu()
        mo(self.cua, 0)
        self.cua.dong_tat_ca()
        self.assertFalse(self.cua.dang_giu())
        self.assertIn({"lenh": "dong", "o": 0}, tu.lenh)
        self.assertTrue(tu.da_tat)
        self.assertTrue(self.xem.ngat)


class TinhMoDongTest(unittest.TestCase):
    def ev(self, *ds):
        return [{"hw": hw, "luc": luc, "nguon": "tu"} for hw, luc in ds]

    def test_chua_mo(self):
        self.assertEqual(tinh_mo_dong([], False), (None, None, False))
        self.assertEqual(tinh_mo_dong(self.ev(("CLOSED", 1)), False), (None, None, False))

    def test_mo_roi_dong(self):
        self.assertEqual(tinh_mo_dong(self.ev(("OPEN", 10), ("CLOSED", 16)), False), (10, 16, False))

    def test_dong_lot_qua_luc_giu_khong_tinh(self):
        evs = self.ev(("OPEN", 10), ("CLOSED", 16), ("OPEN", 16.05))
        self.assertEqual(tinh_mo_dong(evs, True), (10, None, True))
        self.assertEqual(tinh_mo_dong(evs, False), (10, None, True))
        # đang giữ mà đúng lúc tin "đóng" lọt qua: vẫn coi là mở
        self.assertEqual(tinh_mo_dong(self.ev(("OPEN", 10), ("CLOSED", 16)), True), (10, None, True))

    def test_mo_lai_lan_hai(self):
        evs = self.ev(("OPEN", 10), ("CLOSED", 50), ("OPEN", 80), ("CLOSED", 86))
        self.assertEqual(tinh_mo_dong(evs, False), (10, 86, False))


class TuAoTest(unittest.TestCase):
    def setUp(self):
        import tu_ao
        self.tu_ao = tu_ao
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = mock.patch.dict(os.environ, {"KIOSK_THU_TU_AO_DIR": tmp.name})
        p.start()
        self.addCleanup(p.stop)
        self.goc = Path(tmp.name)

    def test_mac_ao_co_dinh_moi_tu(self):
        m = self.tu_ao.mac_ao
        self.assertEqual(m(4), "02:4C:4B:00:00:04")
        self.assertEqual(m("800011"), "02:4C:4B:0C:35:0B")
        self.assertTrue(self.tu_ao.la_mac_ao(m(6)))
        self.assertFalse(self.tu_ao.la_mac_ao("B8:27:EB:00:00:01"))
        for sai in (0, -1, 1 << 24):
            with self.assertRaises(ValueError):
                m(sai)

    def test_moi_truong_chi_gia_lap_phan_cung(self):
        env = self.tu_ao.moi_truong(4, "CAB-A", 12, "tcp://broker.hivemq.com:1883", "https://api.example")
        self.assertEqual((env["SIMULATION"], env["LOCKER_ID"], env["LOCKER_CODE"], env["SIM_SLOTS"]),
                         ("true", "4", "CAB-A", "12"))
        self.assertEqual(env["MAC_ADDRESS"], "02:4C:4B:00:00:04")
        self.assertEqual((env["BLE_ENABLED"], env["MQTT_USE_TLS"], env["MQTT_BROKER"], env["MQTT_PORT"]),
                         ("false", "false", "broker.hivemq.com", "1883"))
        for k in ("COMMAND_JOURNAL_FILE", "CONTROL_LOG_FILE", "HARDWARE_CONFIG_FILE", "KIOSK_THU_TU_AO_STATE"):
            self.assertTrue(env[k].startswith(str(self.goc)), f"{k} phải nằm ngoài repo")
        self.assertEqual(self.tu_ao.moi_truong(4, "", 7, "ssl://b.example:8883", "")["MQTT_USE_TLS"], "true")
        for that in ((7, "X"), (99, "CAB-TU01")):
            with self.assertRaises(ValueError):
                self.tu_ao.moi_truong(*that, 7, "tcp://b:1883", "")

    def test_tu_demo_dung_mac_demo_da_gan(self):
        t = self.tu_ao
        self.assertEqual(t.mac_tu(800011), "D8:3A:DD:4D:5A:67")  # cùng công thức seed-demo
        self.assertEqual(t.mac_tu(800001), t.mac_demo(800001))
        self.assertEqual(t.mac_tu(4), t.mac_ao(4))
        self.assertEqual(t.mac_tu(800014), t.mac_ao(800014))   # ngoài dải demo ⇒ MAC ảo
        with self.assertRaises(ValueError):
            t.mac_demo(4)
        self.assertTrue(t.mac_hop_le("d8:3a:dd:4d:5a:67", 800011))
        self.assertFalse(t.mac_hop_le(t.mac_ao(800011), 800011))
        self.assertFalse(t.mac_hop_le("D8:3A:DD:4D:5A:67", "x"))
        env = t.moi_truong(800011, "CAB-D", 4, "tcp://localhost:1883", "")
        self.assertEqual(env["MAC_ADDRESS"], "D8:3A:DD:4D:5A:67")

    def test_vua_tat_gan_day(self):
        self.assertFalse(self.tu_ao.vua_tat_gan_day(4))
        d = self.tu_ao.thu_muc_tu(4)
        d.mkdir(parents=True)
        (d / "tat-luc.txt").write_text(str(time.time() - 10))
        self.assertTrue(self.tu_ao.vua_tat_gan_day(4))
        (d / "tat-luc.txt").write_text(str(time.time() - 500))
        self.assertFalse(self.tu_ao.vua_tat_gan_day(4))

    def test_kho_ao_thay_postgres(self):
        k = self.tu_ao.KhoAo()
        self.assertIsNone(k.get_mqtt_config())
        self.assertEqual(k.get_system_setting("x", 3), 3)
        k.save_cabinet({"id": 4, "name": "t"})
        k.save_lockers(4, [{"slotIndex": 0, "boxId": 9}])
        self.assertEqual(k.get_locker_by_slot(4, 0)["boxId"], 9)
        k.log_mqtt("a", {"b": 1})
        self.assertEqual(k.get_recent_logs(5)[0]["topic"], "a")
        k.clear_all_state()
        self.assertEqual(k.get_cabinets(), [])

    def _phan_cung(self):
        class Goc:
            def __init__(self, port, baud_rate, simulation=False, on_door_event=None):
                self.num_slots = 5
                self._cb = on_door_event

            @property
            def on_door_event(self):
                return self._cb

            @on_door_event.setter
            def on_door_event(self, cb):
                self._cb = cb

        self.ev, self.cua = [], []
        lop = self.tu_ao.tao_phan_cung_ao(Goc, lambda **e: self.ev.append(e))
        hw = lop("SIM", 9600, simulation=True)
        hw.on_door_event = lambda slot, su_kien, slave_id=1: self.cua.append((slot, su_kien))
        return hw

    def _cho(self, dk, giay=2):
        han = time.time() + giay
        while time.time() < han and not dk():
            time.sleep(0.02)
        return dk()

    def test_phan_cung_gia_mo_cho_nguoi_thu_dong(self):
        hw = self._phan_cung()
        self.assertEqual(self.ev[0], {"su_kien": "phan_cung", "so_o": 5})
        kq = hw.open_slot(2)
        self.assertEqual((kq["result"], kq["door"]), ("OK", False), "lệnh mở: cảm biến thấy cửa mở")
        self.assertTrue(self._cho(lambda: (2, "DOOR_OPENED") in self.cua))
        self.assertEqual(hw.door_states(), [True, True, False, True, True])
        self.assertEqual(hw.close_slot(2)["door"], False, "khoá lại không làm cửa đóng")
        time.sleep(0.3)
        self.assertNotIn((2, "DOOR_CLOSED"), self.cua, "mặc định chờ người thử bấm Đóng cửa")
        hw.dong(2)
        self.assertEqual(self.cua[-1], (2, "DOOR_CLOSED"))
        self.assertEqual(self.ev[-1]["su_kien"], "dong")
        n = len(self.cua)
        hw.dong(2)
        self.assertEqual(len(self.cua), n, "cửa đã đóng thì không báo lại")
        hw.dong(2, ep=True)
        self.assertEqual(len(self.cua), n + 1, "ép báo lại (ô kẹt trên máy chủ)")
        self.assertEqual(hw.open_slot(9)["result"], "ERROR")

    def test_phan_cung_gia_tu_dong_tru_o_dang_giu(self):
        hw = self._phan_cung()
        hw.dat_tu_dong(0.1)
        hw.giu(3, True)
        hw.open_slot(1)
        hw.open_slot(3)
        self.assertTrue(self._cho(lambda: (1, "DOOR_CLOSED") in self.cua), "khách đóng cửa ngay")
        time.sleep(0.3)
        self.assertNotIn((3, "DOOR_CLOSED"), self.cua, "ô đang giữ (quên đóng) không tự đóng")
        hw.giu(3, False)
        self.assertTrue(self._cho(lambda: (3, "DOOR_CLOSED") in self.cua))
        self.assertEqual(hw.trang_thai()["mo"], [])

    def test_phan_cung_gia_giu_ngay_sau_khi_mo(self):
        """Bảng thử chỉ biết ô nào cần giữ SAU khi ô mở: lệnh giữ phải huỷ hẹn tự đóng đang chạy."""
        hw = self._phan_cung()
        hw.dat_tu_dong(0.3)
        hw.open_slot(2)
        hw.giu(2, True)
        time.sleep(0.6)
        self.assertNotIn((2, "DOOR_CLOSED"), self.cua, "đã giữ ⇒ không tự đóng")
        self.assertEqual(hw.trang_thai()["mo"], [2])
        hw.dong(2)
        self.assertEqual(self.cua[-1], (2, "DOOR_CLOSED"))

    def test_lenh_mo_cua_may_chu_qua_bo_dieu_khien_that(self):
        """Đường thật của tủ ảo: lệnh mở (payload iot-service) → LockerService của main.py → phần cứng giả → trả kết quả,
        báo cửa mở / đóng lên đúng topic như Pi thật."""
        from config.settings import settings
        from infracstructure.cabinet_state import CabinetState
        from infracstructure.serial_manager import SerialManager
        from services.locker_service import LockerService
        from tests.test_mqtt_contract import RESULT_KEYS, FakeMqtt

        for k, v in (("MAC_ADDRESS", self.tu_ao.mac_ao(4)), ("REQUIRE_DOOR_SENSOR", True),
                     ("HARDWARE_BACKEND", "rs485"), ("SIM_SLOTS", 7)):
            p = mock.patch.object(settings, k, v, create=True)
            p.start()
            self.addCleanup(p.stop)
        self.ev = []
        hw = self.tu_ao.tao_phan_cung_ao(SerialManager, lambda **e: self.ev.append(e))("SIM", 9600, simulation=True)
        mqtt = FakeMqtt()
        state = CabinetState(state_path=str(self.goc / "cabinet_state.json"), fallback_locker_id="4")
        dv = LockerService(mqtt, None, serial_manager=hw, cabinet_state=state, exit_process=lambda code: None)
        self.addCleanup(dv.shutdown)
        hw.on_door_event = dv.handle_door_event
        dv.refresh_subscriptions()
        self.assertEqual(mqtt.subscriptions, {"cabinet/4/command/+"})

        lenh = {"commandId": "c-1", "boxId": 12, "box_id": 12, "slotIndex": 3, "action": "OPEN", "timeout": 15}
        dv.handle_incoming_message("cabinet/4/command/open", json.dumps(lenh))
        dv._executor.submit(lambda: None).result(timeout=5)
        (kq,) = mqtt.on("cabinet/4/command/open/result")
        self.assertEqual(set(kq), RESULT_KEYS)
        self.assertEqual((kq["status"], kq["boxId"], kq["slotIndex"], kq["hwState"]), ("SUCCESS", 12, 3, "OPEN"))
        self.assertIn(("mo", 3), [(e.get("su_kien"), e.get("o")) for e in self.ev], "bảng thử thấy cửa ô 4 mở")
        self.assertEqual(hw.trang_thai()["mo"], [3])

        # Người thử bấm "Đóng cửa" ngay (trước cả lúc cảm biến kịp báo mở): máy chủ phải thấy tin cuối là ĐÓNG
        hw.dong(3, nguon="nguoi-thu")
        time.sleep(0.3)
        cua = [p["hwState"] for p in mqtt.on("cabinet/4/locker/3/status")]
        self.assertTrue(cua, f"đóng cửa phải báo lên máy chủ: {mqtt.published}")
        self.assertEqual(cua[-1], "CLOSED", f"không được báo mở sau khi đã đóng: {cua}")
        self.assertEqual(mqtt.on("cabinet/4/locker/3/status")[-1].get("boxId"), 12)

        # Mở lại, chờ cảm biến báo mở, rồi đóng: thứ tự OPEN → CLOSED
        dv.handle_incoming_message("cabinet/4/command/open", json.dumps({**lenh, "commandId": "c-2"}))
        dv._executor.submit(lambda: None).result(timeout=5)
        self.assertTrue(self._cho(lambda: [p["hwState"] for p in mqtt.on("cabinet/4/locker/3/status")][-1] == "OPEN"))
        hw.dong(3)
        self.assertEqual([p["hwState"] for p in mqtt.on("cabinet/4/locker/3/status")][-2:], ["OPEN", "CLOSED"])



class KichBanTest(unittest.TestCase):
    def test_khai_bao_hop_le(self):
        self.assertEqual(kich_ban.kiem_hop_le(), [])

    def test_bat_loi_khai_bao(self):
        sai = [kich_ban.KichBan(id="a", nhom="x", ten="a", tom_tat="", cua="mo-toang", buoc=["b"],
                                mong_doi=[kich_ban.Tay("t")]),
               kich_ban.KichBan(id="a", nhom="x", ten="b", tom_tat="", cua="dong-sau", buoc=[], mong_doi=[]),
               kich_ban.KichBan(id="c", nhom="x", ten="c", tom_tat="", cua="tu-dong", buoc=["b"],
                                mong_doi=[kich_ban.Tay("t")], giu_o=("LA",))]
        with mock.patch.object(kich_ban, "KICH_BAN", sai):
            loi = " | ".join(kich_ban.kiem_hop_le())
        for can in ("Trùng id", "không hợp lệ", "dong_sau > 0", "thiếu bước", "cần giu_o", "bỏ giu_o",
                    "trạng thái ô lạ"):
            self.assertIn(can, loi)

    def test_du_tinh_huong(self):
        ids = {k.id for k in kich_ban.KICH_BAN}
        for can in ("lay-dong-ngay", "lay-quen-dong", "lay-quen-quay-lai", "gui-dong-ngay", "gui-quen-dong",
                    "gui-tai-kiosk", "thue-cat-do", "thue-quen-dong", "thue-ket-thuc", "ma-sai"):
            self.assertIn(can, ids)

    def test_chi_dung_cho_trong_da_biet(self):
        biet = {"{tu}", "{o}", "{moc}", "{ktv}", "{ma_sai}"}
        for k in kich_ban.KICH_BAN:
            chu = " ".join(k.chuan_bi + k.buoc + [m.ten + " " + m.goi_y for m in k.mong_doi])
            for cho in re.findall(r"\{[a-z_]+\}", chu):
                self.assertIn(cho, biet, f"{k.id}: chỗ trống lạ {cho}")

    def test_cua_dung_tinh_huong(self):
        for k in kich_ban.KICH_BAN:
            if "quen-dong" in k.id:
                self.assertEqual(k.cua, "giu", k.id)
        quay_lai = kich_ban.tim("lay-quen-quay-lai")
        self.assertEqual((quay_lai.cua, quay_lai.dong_sau), ("dong-sau", 45))

    def test_giu_dung_lan_mo_cua_tinh_huong(self):
        """Giữ cửa theo trạng thái ô trước khi mở: lấy hàng / mở lại ô thuê = ô có đồ, bỏ hàng = ô đã giữ chỗ."""
        can = {"lay-quen-dong": ("OCCUPIED",), "lay-quen-quay-lai": ("OCCUPIED",), "gui-quen-dong": ("RESERVED",),
               "thue-quen-dong": ("OCCUPIED",)}
        for k in kich_ban.KICH_BAN:
            self.assertEqual(k.giu_o, can.get(k.id, ()), k.id)

    def test_lay_hang_va_dang_thue_can_chuan_bi_tren_app(self):
        for k in kich_ban.KICH_BAN:
            if k.id.startswith("lay-") or k.id in ("thue-quen-dong", "thue-ket-thuc"):
                self.assertTrue(k.chuan_bi, f"{k.id}: cần đơn có sẵn ⇒ phải có phần chuẩn bị")
                self.assertTrue(any("App" in b for b in k.chuan_bi), k.id)
            elif k.id in ("gui-dong-ngay", "gui-quen-dong", "gui-tai-kiosk", "thue-cat-do", "ma-sai"):
                self.assertEqual(k.chuan_bi, [], f"{k.id}: bắt đầu ngay khi chọn")

    def test_khong_con_cong_cu_tao_don_hay_tai_khoan(self):
        chu = json.dumps([[k.chuan_bi, k.buoc, [m.ten + m.goi_y for m in k.mong_doi]] for k in kich_ban.KICH_BAN],
                         ensure_ascii=False)
        for cu in ("Cài đặt", "Công cụ tạo giúp", "{ma_nhan}", "{ma_gui}", "{ma_thue}", "Kỹ thuật viên tủ"):
            self.assertNotIn(cu, chu)


def nhin(**kw):
    """Ảnh chụp ở thời điểm `bay_gio` = 1000 (giờ giả)."""
    with mock.patch("phien_thu.time.time", return_value=1000.0):
        kw.setdefault("san_sang_luc", 900)
        kw.setdefault("moc", 120)
        return Nhin(**kw)


def kiem(kb_id, ten_chua):
    kb = kich_ban.tim(kb_id)
    return next(m for m in kb.mong_doi if ten_chua in m.ten)


class HamKiemTest(unittest.TestCase):
    def test_moi_tinh_huong_co_ca_tu_kiem_va_tu_xem(self):
        for k in kich_ban.KICH_BAN:
            self.assertTrue(any(m.tu_dong for m in k.mong_doi), f"{k.id}: không có mục tự kiểm")
            self.assertTrue(any(not m.tu_dong for m in k.mong_doi), f"{k.id}: không có mục tự xem")

    def test_khong_phieu_o_trong(self):
        k = kich_ban.KHONG_PHIEU_O_TRONG
        self.assertTrue(k.dat(nhin(mo_luc=900, dong_luc=950, o="AVAILABLE")))
        self.assertFalse(k.dat(nhin(mo_luc=900, dong_luc=990, o="AVAILABLE")), "mới đóng 10 giây")
        self.assertFalse(k.dat(nhin(mo_luc=900, cua_mo=True, o="AVAILABLE")), "cửa còn mở")
        self.assertFalse(k.dat(nhin(mo_luc=900, dong_luc=950, o="AVAILABLE", tung_cho_kiem=True)))
        self.assertTrue(k.hong(nhin(tung_cho_kiem=True)))

    def test_lay_quen_dong(self):
        cho_kiem = kiem("lay-quen-dong", "Chờ kiểm tra")
        self.assertTrue(cho_kiem.dat(nhin(mo_luc=900, cua_mo=True, tung_cho_kiem=True, o="PENDING_CHECK")))
        self.assertFalse(cho_kiem.dat(nhin(mo_luc=900, cua_mo=True, o="AVAILABLE")))
        song_lai = kiem("lay-quen-dong", "hoạt động lại")
        self.assertTrue(song_lai.dat(nhin(mo_luc=800, dong_luc=950, tung_cho_kiem=True, o="AVAILABLE")))
        self.assertFalse(song_lai.dat(nhin(mo_luc=800, cua_mo=True, tung_cho_kiem=True, o="AVAILABLE")))
        self.assertFalse(song_lai.dat(nhin(mo_luc=800, dong_luc=950, o="AVAILABLE")), "chưa từng có phiếu")

    def test_quen_roi_quay_lai_truoc_moc(self):
        k = kiem("lay-quen-quay-lai", "Không tạo phiếu")
        self.assertTrue(k.dat(nhin(mo_luc=800, dong_luc=845, o="AVAILABLE", moc=120)))   # 200 s ≥ 120 + 60
        self.assertFalse(k.dat(nhin(mo_luc=900, dong_luc=945, o="AVAILABLE", moc=120)))  # mới 100 s
        self.assertTrue(k.hong(nhin(mo_luc=900, tung_cho_kiem=True)))

    def test_o_co_do_van_dang_dung_khi_qua_moc(self):
        for kb_id in ("gui-quen-dong", "thue-quen-dong"):
            k = kiem(kb_id, "vẫn Đang dùng khi quá mốc")
            self.assertTrue(k.dat(nhin(mo_luc=850, cua_mo=True, o="OCCUPIED")), kb_id)   # 150 s ≥ 120 + 30
            self.assertFalse(k.dat(nhin(mo_luc=900, cua_mo=True, o="OCCUPIED")), kb_id)
            self.assertFalse(k.dat(nhin(mo_luc=850, cua_mo=True, o="PENDING_CHECK")), kb_id)

    def test_thue_dong_cua_van_dang_thue(self):
        k = kiem("thue-quen-dong", "Đóng cửa xong")
        self.assertTrue(k.dat(nhin(mo_luc=800, dong_luc=990, o="OCCUPIED")))
        self.assertFalse(k.dat(nhin(mo_luc=800, cua_mo=True, o="OCCUPIED")))
        self.assertFalse(k.dat(nhin(mo_luc=800, dong_luc=990, o="AVAILABLE")))

    def test_ma_sai(self):
        k = kiem("ma-sai", "Không ô nào mở")
        self.assertTrue(k.dat(nhin(san_sang_luc=960)))
        self.assertFalse(k.dat(nhin(san_sang_luc=990)))
        self.assertTrue(k.hong(nhin(co_o_nao_mo=True)))


class CauHinhTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "cfg.json"

    def test_chi_nho_tu(self):
        cfg = CauHinh(self.path)
        self.assertIsNone(cfg.get("locker_id"))
        self.assertEqual(cfg.dat_tu("800011"), 800011)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {"locker_id": 800011})
        self.assertEqual(CauHinh(self.path).get("locker_id"), 800011)
        self.assertEqual(set(cfg.cong_khai()), {"api", "mqtt", "file", "locker_id"})

    def test_tu_choi_tu_that_va_id_sai(self):
        cfg = CauHinh(self.path)
        for sai in (7, "7", 0, -1, "abc", None):
            with self.assertRaises(ValueError):
                cfg.dat_tu(sai)
        self.assertFalse(self.path.exists(), "lỗi thì không ghi file")
        self.path.write_text(json.dumps({"locker_id": 7}), encoding="utf-8")
        self.assertIsNone(CauHinh(self.path).get("locker_id"), "file cũ ghi tủ thật ⇒ bỏ")

    def test_xoa_tai_khoan_mat_khau_cua_ban_cu(self):
        self.path.write_text(json.dumps({"locker_id": 800005, "mat_khau": "bi-mat", "nguoi_gui": "a@example.com",
                                         "mat_khau_rieng": {"b@example.com": "rieng"}}), encoding="utf-8")
        cfg = CauHinh(self.path)
        self.assertEqual(cfg.get("locker_id"), 800005)
        chu = self.path.read_text(encoding="utf-8")
        for bi_mat in ("bi-mat", "rieng", "a@example.com"):
            self.assertNotIn(bi_mat, chu)
        self.assertEqual(json.loads(chu), {"locker_id": 800005})


class PhienThuTest(unittest.TestCase):
    def setUp(self):
        FakeClient.tat_ca.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"KIOSK_THU_TU_AO_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.log = []
        self.cua = _cua_gia(self, self.log)
        self.api = mock.Mock()
        self.api.cai_dat_cong_khai.return_value = {"app.iot.door-left-open-alert-seconds": "90"}
        self.api.so_do_tu.return_value = {"code": "CAB-A", "online": None, "cells": [{"boxNumber": 6}]}
        self.phien = PhienThu(cfg=CauHinh(Path(tmp.name) / "c.json"), cua=self.cua, api=self.api)
        self.phien._kiem_gan = lambda *a: None   # luồng hỏi "tủ đã Hoạt động chưa" không cần trong test
        self.phien._theo_doi = lambda luot: None  # test gọi _mot_vong trực tiếp
        self.phien._cho_chuan_bi = lambda luot: None  # test gọi _mot_vong_chuan_bi trực tiếp
        self.addCleanup(self.phien.tat)

    def _san_tu(self, locker_id=4, **tu):
        self.phien.cfg.dat_tu(locker_id)
        self.phien.ds_tu = [{"id": locker_id, "code": "CAB-A", "name": "", "nhan_don": True, "ly_do": "",
                             "online": False, "ktv_ten": "KTV Bốn", **tu}]
        self.phien.chon_tu_theo_api(locker_id)
        self.assertTrue(self.cua.tu_ao_chay)

    def _luot(self, kb_id) -> Luot:
        self.phien.luot = luot = Luot(kich_ban.tim(kb_id), 1)
        self.phien._chuan_bi(luot)
        return luot

    def test_chon_che_do_theo_tinh_trang_tu(self):
        p, api = self.phien, self.api
        api.so_do_tu.return_value = {"code": "CAB-A", "online": None, "cells": [{"boxNumber": 12}, {"boxNumber": 3}]}
        p.chon_tu_theo_api(4)
        self.assertEqual(self.cua.che_do, "tu-ao", "tủ chưa có bộ điều khiển ⇒ chạy tủ ảo (main.py thật)")
        self.assertEqual(self.cua.tu_ao.bat_voi, (4, "CAB-A", 12), "số ô phần cứng = số ô lớn nhất của tủ")
        api.so_do_tu.return_value = {"code": "CAB-A", "online": True}
        p.chon_tu_theo_api(4)
        self.assertEqual(self.cua.che_do, "tu-ao", "tủ Hoạt động vì chính tủ ảo của máy này")

        api.so_do_tu.return_value = {"code": "TU-1", "online": True}
        p.chon_tu_theo_api(800011)
        self.assertEqual(self.cua.che_do, "ban", "bộ điều khiển khác đang chạy ⇒ không chạy thêm")
        self.assertFalse(self.cua.tu_ao_chay)
        self.assertIn("bộ điều khiển khác", p.ly_do_ban)

        self.cua._co_mat[800011] = {"may": "khac", "tat": True}   # tủ ảo của máy khác vừa tắt ngang
        p.chon_tu_theo_api(800011)
        self.assertEqual(self.cua.che_do, "tu-ao", "Hoạt động chỉ vì tủ ảo (máy khác) vừa tắt ⇒ máy này chạy")
        self.assertEqual(p.ly_do_ban, "")

        self.cua._co_mat[800012] = {"may": "khac"}
        api.so_do_tu.return_value = {"code": "TU-2", "online": None}
        p.chon_tu_theo_api(800012)
        self.assertEqual(self.cua.che_do, "ban", "máy khác đang chạy tủ ảo này")
        self.assertIn("MÁY KHÁC", p.ly_do_ban)
        with mock.patch.object(self.cua, "chi_may_chu_gia_lap", return_value=True):
            p.chon_tu_theo_api(800012)
        self.assertEqual(self.cua.che_do, "ban", "máy khác chạy tủ ảo thì vẫn nhường dù máy chủ cũng giả lập")

        api.so_do_tu.return_value = {"code": "CAB-TU01", "online": False}
        with self.assertRaises(ValueError):
            p.chon_tu_theo_api(55)   # mã tủ thật ⇒ từ chối dù id khác
        with self.assertRaises(ValueError):
            p.chon_tu_theo_api(7)

    def test_nhan_tu_chi_do_may_chu_gia_lap(self):
        """Backend tự giữ tủ demo "Hoạt động" (iot-demo-sync) ⇒ trạm thử vẫn nhận chạy tủ ảo, không kẹt "bận"."""
        p, api = self.phien, self.api
        p.tram = True
        api.so_do_tu.return_value = {"code": "HCM-Q1-01", "online": True, "cells": [{"boxNumber": 15}]}
        p.chon_tu_theo_api(800001)
        self.assertEqual(self.cua.che_do, "ban", "mới nghe, chưa biết ai giữ tủ ⇒ nhường, thử lại sau")
        self.assertIn("iot-demo-sync", p.ly_do_ban)
        self.cua._khi_co_tin(None, None, _Msg("cabinet/800001/heartbeat",
                                              json.dumps({"macAddress": "D8:3A:DD:07:14:21", "status": "ONLINE",
                                                          "source": "iot-demo-sync"})))
        self.cua.theo_doi_luc -= cua_o.XET_GIA_LAP_GIAY + 1
        p.chon_tu_theo_api(800001)   # vòng giữ chạy mỗi phút
        self.assertEqual(self.cua.che_do, "tu-ao", "chỉ máy chủ giả lập ⇒ chạy tủ ảo")
        self.assertTrue(self.cua.tu_ao_chay)
        self.assertEqual(self.cua.tu_ao.bat_voi, (800001, "HCM-Q1-01", 15))
        self.assertEqual(p.ly_do_ban, "")
        self.assertTrue(any("iot-demo-sync" in d["text"] for d in p.nhat_ky))

    def test_danh_sach_tu_bo_tu_that(self):
        self.api.ds_tu.return_value = [
            {"id": 7, "code": "CAB-TU01", "acceptingOrders": True},
            {"id": 99, "code": "cab-tu01", "acceptingOrders": True},   # tủ thật tạo lại với id khác
            {"id": 3, "code": "CAB-B", "acceptingOrders": False, "orderPauseReason": "MAINTENANCE"},
            {"id": 6, "code": "CAB-C", "acceptingOrders": True, "online": None, "assignedTechnicianName": "Ba"},
            {"id": 4, "code": "CAB-A", "acceptingOrders": True, "online": False},
            {"id": 800011, "code": "TU-1", "acceptingOrders": True, "online": True},
        ]
        ds = self.phien.doc_cac_tu()
        self.assertEqual([t["id"] for t in ds], [4, 6, 800011, 3], "tủ nhận đơn trước, rồi theo mã tủ")
        self.assertEqual(ds[-1]["ly_do"], "đang bảo trì / ngừng hoạt động")
        self.assertEqual([t["online"] for t in ds], [False, False, True, False])
        self.assertEqual(ds[1]["ktv_ten"], "Ba")
        self.assertEqual([t["id"] for t in self.phien.trang_thai()["tu"]], [4, 6, 800011, 3])

    def test_chon_tu_dung_luot_va_luu(self):
        p = self.phien
        p._chon_tu_nen = lambda so: None
        p.ds_tu = [{"id": 6, "code": "CAB-C"}]
        p.luot = luot = Luot(kich_ban.tim("ma-sai"), 1)
        self.assertIn("CAB-C", p.chon_tu(6))
        self.assertEqual(luot.giai_doan, "dung")
        self.assertEqual(p.cfg.get("locker_id"), 6)
        self.assertTrue(p.dang_doi_tu)
        with self.assertRaises(ValueError):
            p.chon_tu(7)
        self.assertEqual(p.cfg.get("locker_id"), 6)

    def _o(self, *o):
        """Sơ đồ tủ máy chủ trả về: (số ô, trạng thái[, thêm])."""
        self.api.so_do_tu.return_value = {"cells": [{"boxNumber": x[0], "status": x[1], **(x[2] if len(x) > 2 else {})}
                                                    for x in o]}

    def test_chuan_bi_roi_bat_dau_giu_lan_lay_hang(self):
        """Lấy hàng quên đóng: lần bỏ hàng (ô đã giữ chỗ) tự đóng; chỉ lần lấy hàng (ô có đồ) được giữ và theo dõi."""
        self._san_tu()
        luot = self._luot("lay-quen-dong")
        self.assertEqual((luot.giai_doan, luot.chuan_bi_xong, luot.moc), ("chuan-bi", True, 90))
        self.assertIsNotNone(self.cua.co_hen(), "hẹn giữ lần lấy hàng ngay từ lúc chuẩn bị")
        tt = self.phien.trang_thai()["luot"]
        self.assertIn("CAB-A", tt["chuan_bi"][0], "chỗ trống {tu} = mã tủ")
        self.assertTrue(any("KTV Bốn" in b for b in tt["buoc"]), "chỗ trống {ktv} = KTV phụ trách tủ")
        self.assertTrue(tt["tu_bat_dau"])

        self._o((3, "RESERVED"))
        self.phien._mot_vong_chuan_bi(luot)
        mo(self.cua, 2)              # người gửi bỏ hàng (chuẩn bị) vào ô #3 đang giữ chỗ
        self.assertNotIn({"lenh": "giu", "o": 2, "bat": True}, self.cua.tu_ao.lenh, "bỏ hàng ⇒ cửa tự đóng")
        self.assertIsNotNone(self.cua.co_hen(), "hẹn vẫn chờ lần lấy hàng")
        self.assertTrue(any("việc khác" in t for t in self.log))
        dong(self.cua, 2)
        self._o((3, "OCCUPIED"))
        self.phien._mot_vong_chuan_bi(luot)
        self.assertEqual(luot.giai_doan, "chuan-bi")
        time.sleep(0.03)
        self.assertIn("GIỮ MỞ", self.phien.bat_dau())
        self.assertIn("lấy hàng", self.phien.trang_thai()["luot"]["cua"]["mo_ta"])
        self.assertEqual(luot.giai_doan, "san-sang")
        self.assertIsNotNone(self.cua.co_hen())
        with self.assertRaises(ValueError):
            self.phien.bat_dau()

        self.phien._mot_vong(luot)
        self.assertIsNone(luot.so_o, "lần mở lúc chuẩn bị không tính")

        mo(self.cua, 2)              # người nhận lấy hàng ở ô #3 (đang có đồ)
        self.assertIn({"lenh": "giu", "o": 2, "bat": True}, self.cua.tu_ao.lenh)
        self._o((3, "AVAILABLE"))
        self.phien._mot_vong(luot)
        self.assertEqual((luot.so_o, luot.o, luot.vong), (3, "AVAILABLE", 1))
        tt = self.phien.trang_thai()
        self.assertTrue(tt["luot"]["cua"]["mo"])
        self.assertEqual(tt["tu_ao"]["giu"]["so_o"], 3)
        self.assertEqual(tt["tu_ao"]["cua_mo"], [3])

        self.api.so_do_tu.return_value = {"cells": [{"boxNumber": 3, "status": "PENDING_CHECK"}]}
        self.phien._mot_vong(luot)
        ten = [k.ten for k in luot.kb.mong_doi]
        chi_so = next(i for i, t in enumerate(ten) if "Chờ kiểm tra" in t)
        self.assertEqual(luot.kiem[chi_so]["kq"], "dat")

        self.assertEqual(self.phien.thao_tac_cua("dong"), "Đã đóng cửa.")
        self.assertEqual(self.cua.tu_ao.lenh[-1], {"lenh": "dong", "o": 2})
        dong(self.cua, 2, "nguoi-thu")
        self.api.so_do_tu.return_value = {"cells": [{"boxNumber": 3, "status": "AVAILABLE"}]}
        self.phien._mot_vong(luot)
        chi_so = next(i for i, t in enumerate(ten) if "hoạt động lại" in t)
        self.assertEqual(luot.kiem[chi_so]["kq"], "dat")
        self.assertTrue(any("ĐÓNG" in e["text"] for e in luot.dong_thoi_gian))

    def test_quen_dong_trung_o_drone_bao_ngay_mot_lan(self):
        """Máy chủ không mở phiếu cửa quên đóng cho ô drone ⇒ lượt "quên đóng" trúng ô drone phải báo ngay."""
        self._san_tu()
        self.phien.luot = luot = Luot(kich_ban.tim("lay-quen-dong"), 1)
        self._o((1, "OCCUPIED", {"cellType": "DRONE"}))
        self.phien._chuan_bi(luot)
        self.phien.bat_dau()
        time.sleep(0.02)
        mo(self.cua, 0)
        self._o((1, "AVAILABLE", {"cellType": "DRONE"}))
        self.phien._mot_vong(luot)
        self.phien._mot_vong(luot)
        self.assertEqual(luot.so_o, 1)
        canh_bao = [c for c in self.phien.trang_thai()["luot"]["luu_y"] if "ô DRONE" in c]
        self.assertEqual(len(canh_bao), 1, "báo đúng một lần")
        self.assertTrue(any(n["muc"] == "canh-bao" and "ô DRONE" in n["text"] for n in self.phien.nhat_ky))

    def test_quen_bam_bat_dau_thi_lan_lay_hang_tu_bat_dau(self):
        self._san_tu()
        self._o((2, "OCCUPIED"))
        luot = self._luot("lay-quen-dong")
        mo(self.cua, 1)              # người nhận lấy hàng khi người thử chưa bấm Bắt đầu
        self.assertTrue(self.cua.giu_o(1), "lần lấy hàng được giữ ngay")
        self.phien._mot_vong_chuan_bi(luot)
        self.assertEqual(luot.giai_doan, "san-sang", "tự bắt đầu")
        self.assertTrue(self.cua.giu_o(1), "bắt đầu không thả cửa đang giữ")
        with self.assertRaises(ValueError):
            self.phien.bat_dau()
        self._o((2, "AVAILABLE"))
        self.phien._mot_vong(luot)
        self.assertEqual((luot.so_o, luot.vong), (2, 1))
        tt = self.phien.trang_thai()["luot"]
        self.assertTrue(tt["cua"]["mo"], "thẻ cửa ghi MỞ dù lần mở có trước lúc bắt đầu")

    def test_the_cua_mo_va_dem_gio_khi_tu_ao_tra_loi_cham(self):
        """Lỗi 11/12: tủ ảo thật trả lời lệnh giữ chậm vài ms ⇒ thẻ cửa ghi "Chưa mở", không có đồng hồ / thanh mốc."""
        self._san_tu()
        goc = self.cua.tu_ao.gui
        self.cua.tu_ao.gui = lambda **lenh: (time.sleep(0.01), goc(**lenh))[1]
        self._o((6, "OCCUPIED"))
        luot = self._luot("lay-quen-dong")
        self.phien.bat_dau()
        mo(self.cua, 5)
        self._o((6, "AVAILABLE"))
        self.phien._mot_vong(luot)
        cua = self.phien.trang_thai()["luot"]["cua"]
        self.assertTrue(cua["mo"], "thẻ cửa ghi MỞ")
        self.assertIsNotNone(cua["mo_luc"], "có giờ mở để đếm")
        self.assertIsNotNone(cua["phieu_den"], "có thanh mốc phiếu")
        self.assertTrue(any("MỞ" in e["text"] and e["text"].startswith("Cửa ô #6") for e in luot.dong_thoi_gian))

    def test_moi_lan_lay_hang_sau_la_mot_vong_moi(self):
        """Vòng trước đã đóng cửa ⇒ lần lấy hàng tiếp theo lại được giữ mở, chấm lại từ đầu trên ô mới."""
        self._san_tu()
        self._o((3, "OCCUPIED"), (5, "RESERVED"))
        luot = self._luot("lay-quen-dong")
        self.phien.bat_dau()
        mo(self.cua, 2)
        self._o((3, "PENDING_CHECK"), (5, "RESERVED"))
        self.phien._mot_vong(luot)
        self.assertEqual((luot.so_o, luot.vong, luot.tung_cho_kiem), (3, 1, True))
        self.phien.thao_tac_cua("dong")
        dong(self.cua, 2, "nguoi-thu")
        self.phien._mot_vong(luot)
        self.assertIsNotNone(self.cua.co_hen(), "đóng cửa xong ⇒ hẹn giữ lần lấy hàng tiếp theo")

        mo(self.cua, 4)              # bỏ hàng vào ô #5 (đã giữ chỗ): tự đóng, không thành vòng mới
        self.assertFalse(self.cua.giu_o(4))
        dong(self.cua, 4)
        self._o((3, "AVAILABLE"), (5, "OCCUPIED"))
        self.phien._mot_vong(luot)
        self.assertEqual((luot.so_o, luot.vong), (3, 1))

        mo(self.cua, 4)              # lấy hàng ở ô #5 ⇒ vòng 2
        self.assertTrue(self.cua.giu_o(4))
        self._o((3, "AVAILABLE"), (5, "AVAILABLE"))
        self.phien._mot_vong(luot)
        self.assertEqual((luot.so_o, luot.vong, luot.o, luot.tung_cho_kiem), (5, 2, "AVAILABLE", False))
        self.assertTrue(all(k["kq"] is None for i, k in enumerate(luot.kiem) if luot.kb.mong_doi[i].tu_dong),
                        "vòng mới chấm lại từ đầu")
        self.assertTrue(any(e["text"].startswith("Vòng 2") for e in luot.dong_thoi_gian))
        tt = self.phien.trang_thai()["luot"]
        self.assertEqual(tt["vong"], 2)
        self.assertTrue(tt["cua"]["mo"])
        self.assertIn("vòng mới", tt["cua"]["sau"])

    def test_bao_khi_may_chu_ghi_dong_luc_tu_ao_giu_mo(self):
        """Nguồn khác báo "cửa đóng" cho tủ (VD bộ giả lập) ⇒ kiosk báo đã đóng, không có phiếu: phải nói ra."""
        self._san_tu()
        self._o((3, "OCCUPIED"))
        luot = self._luot("lay-quen-dong")
        self.phien.bat_dau()
        mo(self.cua, 2)
        self._o((3, "AVAILABLE", {"doorOpen": False, "hwState": "CLOSED"}))
        self.phien._mot_vong(luot)
        self.assertFalse(luot.bao_lech, "mới mở: máy chủ chưa kịp nhận tin cửa")
        self.cua._giu["mo_luc"] -= phien_thu.CHO_LECH_GIAY + 1
        self.phien._mot_vong(luot)
        self.phien._mot_vong(luot)
        lech = [c for c in luot.luu_y if "Máy chủ ghi cửa ô #3 ĐÓNG" in c]
        self.assertEqual(len(lech), 1, "báo một lần")

    def test_may_chu_ghi_mo_thi_khong_bao_lech(self):
        self._san_tu()
        self._o((3, "OCCUPIED"))
        luot = self._luot("lay-quen-dong")
        self.phien.bat_dau()
        mo(self.cua, 2)
        self.cua._giu["mo_luc"] -= phien_thu.CHO_LECH_GIAY + 1
        self._o((3, "AVAILABLE", {"doorOpen": True, "hwState": "OPEN"}))
        self.phien._mot_vong(luot)
        self.assertFalse(luot.bao_lech)

    def test_gui_quen_dong_chi_giu_lan_bo_hang(self):
        self._san_tu()
        self._o((2, "RESERVED"), (4, "OCCUPIED"))
        luot = self._luot("gui-quen-dong")
        self.assertEqual(luot.giai_doan, "san-sang")
        mo(self.cua, 3)              # ô #4 đang có đồ (người khác lấy hàng) ⇒ tự đóng
        self.assertFalse(self.cua.giu_o(3))
        mo(self.cua, 1)              # bỏ hàng vào ô #2 ⇒ giữ
        self.assertTrue(self.cua.giu_o(1))
        self.phien._mot_vong(luot)
        self.assertEqual(luot.so_o, 2)

    def test_quen_dong_o_thuong_khong_bao_o_drone(self):
        self._san_tu()
        luot = self._luot("lay-quen-dong")
        self.assertFalse(luot.bao_o_drone)
        self.assertFalse(any("ô DRONE" in c for c in luot.luu_y))

    def test_khong_chuan_bi_thi_bat_dau_ngay_va_cua_tu_dong(self):
        self._san_tu()
        self.cua.hen_giu()           # còn hẹn từ lúc dùng tự do
        luot = self._luot("gui-dong-ngay")
        self.assertEqual(luot.giai_doan, "san-sang")
        self.assertIsNone(self.cua.co_hen(), "tình huống đóng ngay ⇒ huỷ giữ mở")
        mo(self.cua, 4)
        self.assertFalse(self.cua.dang_giu())
        self.api.so_do_tu.return_value = {"cells": [{"boxNumber": 5, "status": "OCCUPIED"}]}
        self.phien._mot_vong(luot)
        self.assertEqual(luot.so_o, 5)
        chi_so = next(i for i, k in enumerate(luot.kb.mong_doi) if k.tu_dong)
        self.assertEqual(luot.kiem[chi_so]["kq"], "dat")

    def test_dong_sau_giu_roi_tu_dong(self):
        self._san_tu()
        self._luot("lay-quen-quay-lai")
        self.phien.bat_dau()
        self.assertEqual(self.cua.co_hen()["dong_sau"], 45)

    def test_loi_khi_chua_chon_tu_hoac_tu_ban(self):
        luot = self._luot("ma-sai")
        self.assertEqual(luot.giai_doan, "loi")
        self.assertIn("Chưa chọn tủ", luot.loi)
        self.api.so_do_tu.return_value = {"code": "TU-1", "online": True}
        self.phien.cfg.dat_tu(800011)
        self.phien.chon_tu_theo_api(800011)
        luot = self._luot("ma-sai")
        self.assertEqual(luot.giai_doan, "loi")
        self.assertIn("bộ điều khiển khác", luot.loi)

    def test_luu_y_tu_khong_nhan_don_va_chua_gan(self):
        self._san_tu(nhan_don=False, ly_do="đang bảo trì / ngừng hoạt động")
        self.phien.tu_ao_gan = False
        luot = self._luot("lay-dong-ngay")
        self.assertEqual(len(luot.luu_y), 2)
        self.assertIn("đang bảo trì", luot.luu_y[0])
        self.assertIn("Mất kết nối", luot.luu_y[1])
        self.phien.tu_ao_gan = True
        luot = self._luot("ma-sai")
        self.assertEqual(luot.luu_y, [], "mã sai chạy được ở tủ không nhận đơn")

    def test_danh_dau_chi_muc_tu_xem(self):
        self._san_tu()
        luot = self._luot("ma-sai")
        tay = next(i for i, k in enumerate(luot.kb.mong_doi) if not k.tu_dong)
        tu = next(i for i, k in enumerate(luot.kb.mong_doi) if k.tu_dong)
        self.phien.danh_dau(tay, True)
        self.assertEqual(luot.kiem[tay]["kq"], "dat")
        self.phien.danh_dau(tay, False)
        self.assertEqual(luot.kiem[tay]["kq"], "truot")
        self.phien.danh_dau(tay, None)
        self.assertIsNone(luot.kiem[tay]["kq"])
        for sai in (tu, 99, -1):
            with self.assertRaises(ValueError):
                self.phien.danh_dau(sai, True)

    def test_dung_luot_tha_cua(self):
        self._san_tu()
        self._o((2, "RESERVED"))
        luot = self._luot("gui-quen-dong")
        mo(self.cua, 1)
        self.assertTrue(self.cua.dang_giu())
        self.phien.dung()
        self.assertEqual(luot.giai_doan, "dung")
        self.assertFalse(self.cua.dang_giu())
        self.assertEqual(self.cua.tu_ao.lenh[-1], {"lenh": "dong", "o": 1})
        self.assertIsNone(self.cua.co_hen())

    def test_thao_tac_cua(self):
        p = self.phien
        p.cfg.dat_tu(4)
        p.cua.chon_tu(4)
        with self.assertRaises(ValueError):
            p.thao_tac_cua("giu")     # tủ ảo chưa chạy
        self._san_tu()
        p.thao_tac_cua("giu")
        self.assertIsNotNone(self.cua.co_hen())
        p.thao_tac_cua("huy-giu")
        self.assertIsNone(self.cua.co_hen())
        self.assertEqual(p.thao_tac_cua("dong"), "Không có cửa nào đang được giữ.")
        p.thao_tac_cua("dong-o", 3)
        self.assertEqual(self.cua.tu_ao.lenh[-1], {"lenh": "dong", "o": 2})
        p.o_ket = [{"so_o": 2}, {"so_o": 5}]
        p.thao_tac_cua("bao-dong", 2)
        self.assertEqual(self.cua.tu_ao.lenh[-1], {"lenh": "dong", "o": 1, "ep": True})
        self.assertEqual(p.o_ket, [{"so_o": 5}])
        for viec, so_o in (("dong-o", None), ("bao-dong", None), ("mo-het", None)):
            with self.assertRaises(ValueError):
                p.thao_tac_cua(viec, so_o)

    def test_tim_o_ket(self):
        self._san_tu()
        mo(self.cua, 3)   # ô #4 đang mở thật trên tủ ảo ⇒ không phải ô kẹt
        self.api.so_do_tu.return_value = {"cells": [
            {"boxNumber": 1, "status": "AVAILABLE", "doorOpen": True},
            {"boxNumber": 2, "status": "AVAILABLE", "hwState": "OPEN", "cellType": "DRONE"},
            {"boxNumber": 3, "status": "OCCUPIED", "hwState": "open"},
            {"boxNumber": 4, "status": "AVAILABLE", "doorOpen": True},
            {"boxNumber": 5, "status": "AVAILABLE", "hwState": "CLOSED"},
        ]}
        self.assertEqual([o["so_o"] for o in self.phien.tim_o_ket()], [1, 3])

    def test_trang_thai_cho_giao_dien(self):
        self._san_tu()
        tt = self.phien.trang_thai()
        self.assertEqual(set(tt["cau_hinh"]), {"api", "mqtt", "file", "locker_id"})
        self.assertEqual(tt["kiosk_url"], "http://127.0.0.1:3002/?lockerId=4&lockerCode=CAB-A")
        self.assertEqual(tt["tu_ao"]["che_do"], "tu-ao")
        self.assertFalse(tt["tu_ao"]["hen_giu"])
        self.assertIsNone(tt["luot"])
        self.assertTrue(all({"id", "ten", "nhom", "cua", "co_chuan_bi"} <= set(k) for k in tt["kich_ban"]))
        json.dumps(tt)

    def test_chi_huong_dan_cua_khong_tu_dong(self):
        """Chế độ chỉ hướng dẫn: cửa tủ ảo không tự đóng; mỗi ô đang mở có giờ mở cho đồng hồ "mở được"."""
        self._san_tu()
        self.assertIsNone(self.cua.phan_cung["tu_dong_sau"])
        mo(self.cua, 2)
        tt = self.phien.trang_thai()
        self.assertIsNone(tt["tu_ao"]["tu_dong_sau"])
        self.assertEqual(tt["tu_ao"]["cua_mo"], [3])
        self.assertEqual(set(tt["tu_ao"]["mo_tu_luc"]), {"3"})
        self.phien.thao_tac_cua("dong-o", 3)
        self.assertIn({"lenh": "dong", "o": 2}, self.cua.tu_ao.lenh, "nút Đóng cửa ô #3 gửi lệnh đóng cho tủ ảo")
        dong(self.cua, 2, "nguoi-thu")   # tủ ảo báo cửa đã đóng
        self.assertEqual(self.phien.trang_thai()["tu_ao"]["mo_tu_luc"], {})

    def test_chi_huong_dan_du_noi_dung_va_trang_thai_o(self):
        self.api.so_do_tu.return_value = {"cells": [{"boxNumber": 2, "status": "OCCUPIED", "cellType": "STANDARD"},
                                                    {"boxNumber": 1, "status": "AVAILABLE"}]}
        self._san_tu()
        self.phien.trang_thai()
        han = time.time() + 3
        while self.phien.o_xem["tu"] != 4 and time.time() < han:
            time.sleep(0.02)
        tt = self.phien.trang_thai()
        self.assertEqual([(o["so_o"], o["ten"]) for o in tt["o_tu"]["o"]], [(1, "Trống"), (2, "Đang dùng")])
        kb = {k["id"]: k for k in tt["kich_ban"]}
        self.assertEqual(set(kb), {k.id for k in kich_ban.KICH_BAN})
        for k in kb.values():
            self.assertTrue(k["buoc"] and k["mong_doi"], k["id"])
            self.assertTrue(all({"ten", "goi_y", "xem_o"} <= set(m) for m in k["mong_doi"]))
        chu = json.dumps(tt["kich_ban"], ensure_ascii=False)
        for ngoac in ("{tu}", "{o}", "{moc}", "{ktv}", "{ma_sai}"):
            self.assertNotIn(ngoac, chu)
        self.assertIn("CAB-A", chu)
        self.assertIn("KTV Bốn", chu)
        self.assertIn("1 phút 30 giây", chu, "mốc đọc từ cài đặt iot")
        self.assertIn(self.phien.ma_sai, " ".join(kb["ma-sai"]["buoc"]))
        viec = " ".join(b for k in kb.values() for b in k["chuan_bi"] + k["buoc"])
        self.assertNotIn("tự đóng", viec, "cửa không tự đóng — hướng dẫn không được nói vậy")
        self.assertNotIn("bảng thử giữ", viec)
        self.assertIn("Đóng cửa ô #N", viec)


class BangDieuKhienTest(unittest.TestCase):
    """Máy chủ cục bộ chỉ nhận yêu cầu JSON từ chính trang (chặn trang web lạ gọi vào)."""

    def setUp(self):
        self.phien = mock.Mock()
        self.phien.trang_thai.return_value = {"ok": 1}
        self.phien.dung.return_value = None
        self.phien.chon_tu.return_value = "Đang chuyển sang tủ 4…"
        kiosk = mock.Mock()
        kiosk.dang_chay.return_value = False
        kiosk.dang_bat, kiosk.loi = False, ""
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), bang_dieu_khien.tao_handler(self.phien, kiosk, 1))
        self.cong = self.server.server_address[1]
        self.server.RequestHandlerClass = bang_dieu_khien.tao_handler(self.phien, kiosk, self.cong)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def goi(self, path, body=None, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.cong}{path}",
                                     data=None if body is None else body.encode(),
                                     method="GET" if body is None else "POST", headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_trang_thai_va_trang_chu(self):
        st, raw = self.goi("/api/trang-thai")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["ok"], 1)
        st, raw = self.goi("/")
        self.assertEqual(st, 200)
        self.assertIn(b"Lock.R", raw)
        self.assertIn(b'id="chonTu"', raw)

    def test_khong_ra_ngoai_thu_muc_web(self):
        st, _ = self.goi("/../kich_ban.py")
        self.assertEqual(st, 404)

    def test_post_phai_la_json(self):
        st, _ = self.goi("/api/dung", "x=1", {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(st, 403)
        self.phien.dung.assert_not_called()
        st, _ = self.goi("/api/dung", "{}", {"Content-Type": "application/json"})
        self.assertEqual(st, 200)
        self.phien.dung.assert_called_once()

    def test_chon_tu_va_api_cu_da_bo(self):
        st, raw = self.goi("/api/chon-tu", json.dumps({"locker_id": 4}), {"Content-Type": "application/json"})
        self.assertEqual(st, 200)
        self.phien.chon_tu.assert_called_once_with(4)
        self.assertEqual(json.loads(raw)["tin"], "Đang chuyển sang tủ 4…")
        for cu in ("/api/cai-dat", "/api/ktv", "/api/kiem-tai-khoan", "/api/don-dep"):
            st, _ = self.goi(cu, "{}", {"Content-Type": "application/json"})
            self.assertGreaterEqual(st, 400, cu)

    def test_host_la_bi_chan(self):
        st, _ = self.goi("/api/trang-thai", headers={"Host": "evil.example:80"})
        self.assertEqual(st, 403)


# ---------------------------------------------------------------- trạm thử trên VM
class XemChungTest(unittest.TestCase):
    """Nhiều tủ dùng chung một kết nối theo dõi; tủ của trạm thử không báo "có mặt"."""

    def setUp(self):
        FakeClient.tat_ca.clear()
        for p in (mock.patch.object(cua_o, "_tao_client", _tao_client_gia),
                  mock.patch.object(cua_o, "CHO_CO_MAT_GIAY", 0)):
            p.start()
            self.addCleanup(p.stop)
        self.xem = cua_o.XemChung("tcp://localhost:1883")
        self.log = []

    def _cua(self, locker_id):
        cua = cua_o.CuaO("tcp://localhost:1883", lambda text, muc="": self.log.append(text), xem=self.xem,
                         bao_co_mat=False)
        cua.tu_ao = _TuAoGia()
        cua.chon_tu(locker_id, f"CAB-{locker_id}")
        return cua

    def test_mot_ket_noi_chuyen_tin_dung_tu(self):
        a, b = self._cua(4), self._cua(5)
        self.assertEqual(len(FakeClient.tat_ca), 1)  # chỉ kết nối của XemChung
        self.assertFalse(a.ket_noi)
        self.xem._khi_ket_noi(self.xem.client, None, None, 0)
        self.assertTrue(a.ket_noi and b.ket_noi)
        self.xem._khi_co_tin(None, None, _Msg("lockr-kiosk-thu/tu-ao/5", json.dumps({"may": "khac", "luc": 1})))
        self.assertIsNotNone(b.co_mat_khac())
        self.assertIsNone(a.co_mat_khac())
        a.dat_che_do("tu-ao", 3)
        a.tu_ao.mac = "02:4C:4B:00:00:04"
        self.xem._khi_co_tin(None, None, _Msg("cabinet/4/heartbeat", json.dumps({"macAddress": "02:4C:4B:00:00:04"})))
        self.assertGreater(a.hb_minh_luc, 0)
        self.assertEqual(b.hb_minh_luc, 0)
        self.xem._khi_co_tin(None, None, _Msg("cabinet/x/heartbeat", "{}"))  # tin rác: bỏ qua
        self.xem._khi_mat_ket_noi(None, None, None, 0)
        self.assertFalse(a.ket_noi or b.ket_noi)

    def test_tu_tram_khong_bao_co_mat_va_huy_khi_tat(self):
        a = self._cua(4)
        a.dat_che_do("tu-ao", 3)
        self.assertTrue(a.tu_ao_chay)
        self.assertEqual(len(FakeClient.tat_ca), 1)  # không có kết nối "có mặt" (di chúc) nào
        a.dong_tat_ca()
        self.assertNotIn(4, self.xem._cua)
        self.assertFalse(self.xem.client.ngat)    # kết nối chung vẫn dùng cho tủ khác
        self.xem.tat()
        self.assertTrue(self.xem.client.ngat)


class TramThuTest(unittest.TestCase):
    def setUp(self):
        FakeClient.tat_ca.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.object(cua_o, "_tao_client", _tao_client_gia),
                  mock.patch.object(cua_o, "CHO_CO_MAT_GIAY", 0),
                  mock.patch.object(phien_thu, "CHO_TIM_O_KET_GIAY", 0),
                  mock.patch.object(tram_thu, "GIAN_CACH_BAT_GIAY", 0),
                  mock.patch.dict(os.environ, {"KIOSK_THU_TU_AO_DIR": tmp.name})):
            p.start()
            self.addCleanup(p.stop)
        self.api = mock.Mock()
        self.api.ds_tu.return_value = [
            {"id": 7, "code": "CAB-TU01", "online": True},
            {"id": 4, "code": "CAB-B", "name": "Bốn", "acceptingOrders": True},
            {"id": 800011, "code": "CAB-D", "acceptingOrders": False, "orderPauseReason": "MAINTENANCE"},
        ]
        self.so_do = {4: {"code": "CAB-B", "online": None, "cells": [{"boxNumber": 3}]},
                      800011: {"code": "CAB-D", "online": None, "cells": [{"boxNumber": 6}]}}
        self.api.so_do_tu.side_effect = lambda i: self.so_do[int(i)]
        self.api.cai_dat_cong_khai.return_value = {}
        self.xem = cua_o.XemChung("tcp://localhost:1883")
        self.xem.ket_noi = True
        self.tram = tram_thu.TramThu("https://api.example", "tcp://localhost:1883", api=self.api, xem=self.xem,
                                     tao_phien=self._phien)
        self.addCleanup(self.tram.tat)

    def _phien(self, locker_id):
        log = []
        cua = cua_o.CuaO("tcp://x", lambda text, muc="": log.append(text), xem=self.xem, bao_co_mat=False)
        cua.tu_ao = _TuAoGia()
        p = PhienThu(CauHinhTu(locker_id, "https://api.example", "tcp://x"), cua=cua, api=self.api, tram=True)
        p._kiem_gan = lambda *a: None
        p._theo_doi = lambda luot: None
        return p

    def _cho(self, dk, giay=3):
        han = time.time() + giay
        while time.time() < han and not dk():
            time.sleep(0.02)
        return dk()

    def test_moi_tu_tru_tu_that_va_loc_theo_env(self):
        ds = self.tram.doc_cac_tu()
        self.assertEqual([t["id"] for t in ds], [4, 800011])   # tủ nhận đơn trước, không có tủ thật
        self.assertEqual(sorted(self.tram.phien), [4, 800011])
        self.assertEqual(self.tram.phien[4].ds_tu, ds)
        self.assertEqual(tram_thu.chi_tu_tu_env("3, 4;7,x"), {3, 4})
        self.assertIsNone(tram_thu.chi_tu_tu_env(""))
        self.tram.chi_tu = {4}
        self.assertEqual([t["id"] for t in self.tram.doc_cac_tu()], [4])
        with self.assertRaisesRegex(ValueError, "THẬT"):
            self.tram.phien_cua(7)
        with self.assertRaises(ValueError):
            self.tram.phien_cua(999)
        with self.assertRaises(ValueError):
            self.tram.phien_cua("")
        self.assertIs(self.tram.phien_cua("4"), self.tram.phien[4])

    def test_bat_tu_va_thu_lai_khi_bo_dieu_khien_cu_con_hoat_dong(self):
        self.so_do[800011]["online"] = True     # máy giả lập cũ vừa tắt: máy chủ còn ghi "Hoạt động"
        self.tram.doc_cac_tu()
        a, d = self.tram.phien[4], self.tram.phien[800011]
        self.tram._bat(a)
        self.tram._bat(d)
        self.assertTrue(a.cua.tu_ao_chay)
        self.assertEqual(d.cua.che_do, "ban")
        self.assertIn("tự thử lại", d.ly_do_ban)
        self.assertEqual(tram_thu.tinh_trang(d), "ban")
        self.so_do[800011]["online"] = False
        self.tram.mot_vong_giu_chay()
        self.assertTrue(self._cho(lambda: d.cua.tu_ao_chay))
        self.assertEqual(a.cua.tu_ao.so_lan_bat, 1)       # tủ đang chạy thì không bật lại

    def test_khong_bat_lai_khi_dang_co_luot(self):
        self.tram.doc_cac_tu()
        a = self.tram.phien[4]
        self.tram._bat(a)
        a.cua.tu_ao.tat()                                  # tiến trình con chết
        a.luot = Luot(kich_ban.tim("ma-sai"), 1)
        a.luot.giai_doan = "san-sang"
        self.tram.mot_vong_giu_chay()
        time.sleep(0.1)
        self.assertEqual(a.cua.tu_ao.so_lan_bat, 1)
        a.luot.giai_doan = "dung"
        self.tram.mot_vong_giu_chay()
        self.assertTrue(self._cho(lambda: a.cua.tu_ao.so_lan_bat == 2))

    def test_trang_thai_theo_tu(self):
        self.tram.doc_cac_tu()
        a = self.tram.phien[4]
        self.tram._bat(a)
        a.tu_ao_gan = True
        tt = self.tram.trang_thai("4")
        self.assertEqual(tt["cau_hinh"]["locker_id"], 4)
        self.assertEqual(tt["kiosk_url"], "kiosk/?lockerId=4&lockerCode=CAB-B")
        self.assertEqual(tt["tu_ao"]["log"], "")             # không lộ đường dẫn trên máy chủ
        self.assertEqual(tt["tram"]["che_do"], "vm")
        tinh = {t["id"]: t["tinh_trang"] for t in tt["tu"]}
        self.assertEqual(tinh, {4: "hoat-dong", 800011: "tat"})
        a.luot = Luot(kich_ban.tim("ma-sai"), 1, "abc")
        self.assertTrue(next(t for t in self.tram.trang_thai("4")["tu"] if t["id"] == 4)["dang_thu"])
        rong = self.tram.trang_thai(None)
        self.assertIsNone(rong["cau_hinh"]["locker_id"])
        self.assertEqual(len(rong["kich_ban"]), len(kich_ban.KICH_BAN))
        self.assertIsNone(self.tram.trang_thai("7")["cau_hinh"]["locker_id"])

    def test_luot_ghi_nguoi_chay(self):
        self.tram.doc_cac_tu()
        a = self.tram.phien[4]
        self.tram._bat(a)
        luot = a.chay("ma-sai", chu="trinh-duyet-1")
        self.assertEqual(luot.chu, "trinh-duyet-1")
        self.assertTrue(self._cho(lambda: a.trang_thai()["luot"]["chu"] == "trinh-duyet-1"))

    def test_tat_tat_moi_tu(self):
        self.tram.doc_cac_tu()
        for p in self.tram.phien.values():
            self.tram._bat(p)
        self.tram.tat()
        self.assertTrue(all(p.cua.tu_ao.da_tat for p in self.tram.phien.values()))
        self.assertTrue(self.xem.client.ngat)

    def test_loc_ds_tu(self):
        self.assertEqual(loc_ds_tu(None), [])
        self.assertEqual(loc_ds_tu([{"id": "x"}, {"code": "A"}, 5]), [])
        ds = loc_ds_tu([{"id": 9, "code": "b", "acceptingOrders": False, "orderPauseReason": "installing"},
                        {"id": 8, "code": "A"}])
        self.assertEqual([t["id"] for t in ds], [8, 9])
        self.assertEqual(ds[1]["ly_do"], "đang lắp đặt")
        with self.assertRaises(ValueError):
            CauHinhTu(7)
        cfg = CauHinhTu(4, "https://x/", "tcp://y")
        self.assertEqual((cfg.get("locker_id"), cfg.api, cfg.cong_khai()["file"]), (4, "https://x", ""))
        self.assertEqual(cfg.dat_tu("4"), 4)
        with self.assertRaises(ValueError):
            cfg.dat_tu(5)


class BangDieuKhienTramTest(unittest.TestCase):
    """Chế độ trạm thử: mọi yêu cầu mang `tu`, kiosk phục vụ ở /kiosk/, nhận Host tên miền công khai."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dist = Path(tmp.name)
        (self.dist / "assets").mkdir()
        (self.dist / "index.html").write_text("<html>KIOSK</html>", encoding="utf-8")
        (self.dist / "assets" / "a.js").write_text("console.log(1)", encoding="utf-8")
        self.phien = mock.Mock()
        self.phien.chay.return_value = mock.Mock(id=3)
        self.phien.thao_tac_cua.return_value = "ok"
        self.tram = mock.Mock()
        self.tram.trang_thai.side_effect = lambda tu: {"tu_chon": tu}
        self.tram.ds_tinh_trang.return_value = []

        def phien_cua(tu):
            if str(tu) != "4":
                raise ValueError("Chọn tủ ở thanh trên cùng")
            return self.phien
        self.tram.phien_cua.side_effect = phien_cua
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), bang_dieu_khien.tao_handler(None, None, 1))
        self.cong = self.server.server_address[1]
        self.server.RequestHandlerClass = bang_dieu_khien.tao_handler(
            None, None, self.cong, self.tram, ("api.example.test",), self.dist)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    goi = BangDieuKhienTest.goi

    def post(self, path, body, host=None):
        h = {"Content-Type": "application/json"}
        if host:
            h["Host"] = host
        st, raw = self.goi(path, json.dumps(body), h)
        return st, json.loads(raw or b"{}")

    def test_trang_thai_theo_tu_va_ten_mien(self):
        st, raw = self.goi("/api/trang-thai?tu=4", headers={"Host": "api.example.test"})
        self.assertEqual(st, 200)
        d = json.loads(raw)
        self.assertEqual(d["tu_chon"], "4")
        self.assertTrue(d["kiosk"]["chay"])
        st, _ = self.goi("/api/trang-thai", headers={"Host": "khac.example.test"})
        self.assertEqual(st, 403)

    def test_thao_tac_mang_tu_va_nguoi_chay(self):
        st, d = self.post("/api/chay", {"tu": 4, "ai": "trinh-duyet-1", "id": "ma-sai"})
        self.assertEqual((st, d["luot"]), (200, 3))
        self.phien.chay.assert_called_once_with("ma-sai", chu="trinh-duyet-1")
        st, d = self.post("/api/chay", {"tu": None, "id": "ma-sai"})
        self.assertEqual(st, 400)
        self.assertIn("Chọn tủ", d["loi"])
        st, _ = self.post("/api/chon-tu", {"locker_id": 4})
        self.assertEqual(st, 200)
        self.phien.chon_tu.assert_not_called()                  # trạm thử: chọn tủ ở trình duyệt

    def test_gioi_han_bat_lai_tu_ao(self):
        st, _ = self.post("/api/cua", {"tu": 4, "viec": "bat-tu-ao"})
        self.assertEqual(st, 200)
        st, d = self.post("/api/cua", {"tu": 4, "viec": "bat-tu-ao"})
        self.assertEqual(st, 400)
        self.assertIn("chờ", d["loi"])
        self.assertEqual(self.phien.thao_tac_cua.call_count, 1)
        st, _ = self.post("/api/cua", {"tu": 4, "viec": "dong"})   # thao tác thường không bị giới hạn
        self.assertEqual(st, 200)
        self.post("/api/doc-tu", {})
        self.post("/api/doc-tu", {})
        self.assertEqual(self.tram.doc_cac_tu.call_count, 1)

    def test_kiosk_ban_build(self):
        st, raw = self.goi("/kiosk/?lockerId=4")
        self.assertEqual((st, raw), (200, b"<html>KIOSK</html>"))
        st, raw = self.goi("/kiosk/assets/a.js")
        self.assertEqual((st, raw), (200, b"console.log(1)"))
        self.assertEqual(self.goi("/kiosk/assets/khong-co.js")[0], 404)
        st, raw = self.goi("/kiosk/man-nao-do")                   # trang đơn: về index.html
        self.assertEqual(raw, b"<html>KIOSK</html>")
        st, raw = self.goi("/kiosk/../../tram_thu.py")
        self.assertNotIn(b"TramThu", raw)
        self.assertEqual(self.goi("/khong-co-pi/system/state")[0], 404)

    def test_trang_dung_duong_dan_tuong_doi(self):
        st, raw = self.goi("/")
        self.assertEqual(st, 200)
        self.assertIn(b'href="style.css"', raw)
        self.assertIn(b'src="app.js"', raw)
        js = (Path(bang_dieu_khien.WEB) / "app.js").read_text(encoding="utf-8")
        self.assertNotRegex(js, r"['\"`]/api/")                  # sau Nginx ở /thu-kiosk/ vẫn đúng


if __name__ == "__main__":
    unittest.main()
