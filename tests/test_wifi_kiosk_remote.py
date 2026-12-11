"""Admin web điều khiển Wi-Fi và màn kiosk của Pi qua MQTT (`cabinet/{id}/command/wifi|kiosk`, mqtt-contract § 2.1),
tự chuyển sang Wi-Fi mạnh hơn, Wi-Fi trong heartbeat.

    uv run python -m unittest tests.test_wifi_kiosk_remote -v
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from infracstructure.cabinet_state import CabinetState
from infracstructure.wifi import WifiManager, WifiSecret
from services.heartbeat_service import HeartbeatService
from services.kiosk_display import KioskDisplay
from services.locker_service import LockerService
from services.wifi_auto import WifiAutoSwitcher, check_config, pick_better
from tests.test_mqtt_contract import FakeMqtt

SAVED = ("Mang_chinh:802-11-wireless:yes:80:yes\n"
         "Thu_vien:802-11-wireless:yes:20:no\n"
         "Tat_tu_noi:802-11-wireless:no:0:no\n")
# IN-USE,SSID,SIGNAL,CHAN,FREQ,SECURITY
VISIBLE = ("*:Mang_chinh:40:11:2462 MHz:WPA2\n"
           " :Thu_vien:85:36:5180 MHz:WPA2\n"
           " :Thu_vien:60:6:2437 MHz:WPA2\n"
           " :Tat_tu_noi:99:1:2412 MHz:WPA2\n"
           " ::70:1:2412 MHz:WPA2\n")


class FakeRun:
    def __init__(self, saved=SAVED, visible=VISIBLE):
        self.saved, self.visible, self.calls = saved, visible, []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        out = ""
        if cmd[-2:] == ["connection", "show"]:
            out = self.saved
        elif cmd[:2] == ["nmcli", "-g"]:
            out = cmd[-1] + "\n"
        elif "GENERAL.CONNECTION,IP4.ADDRESS" in cmd:
            out = "GENERAL.CONNECTION:Mang_chinh\nIP4.ADDRESS[1]:192.168.0.102/24\n"
        elif "IN-USE,SSID,SIGNAL,CHAN,FREQ,SECURITY" in cmd:
            out = self.visible
        return subprocess.CompletedProcess(cmd, 0, out, "")

    def switches(self):
        return [c for c in self.calls if "systemd-run" in c]


class WifiReadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run = FakeRun()
        self.wifi = WifiManager(run=self.run, result_file=os.path.join(self.tmp.name, "r.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_visible_keeps_strongest_per_ssid_in_use_first(self):
        nets = self.wifi.visible()
        self.assertEqual([n["ssid"] for n in nets], ["Mang_chinh", "Tat_tu_noi", "Thu_vien"])
        self.assertTrue(nets[0]["inUse"])
        lib = nets[2]
        self.assertEqual((lib["signal"], lib["channel"], lib["band"]), (85, 36, "5 GHz"))
        self.assertIn("no", self.run.calls[-1])   # không bắt quét lại

    def test_brief_reports_current_network(self):
        self.assertEqual(self.wifi.brief(), {"connected": True, "connection": "Mang_chinh", "ssid": "Mang_chinh",
                                             "signal": 40, "band": "2.4 GHz", "channel": 11,
                                             "ip": "192.168.0.102"})

    def test_secret_roundtrip_with_backend_padding(self):
        secret = WifiSecret(os.path.join(self.tmp.name, "k.pem"))
        public = serialization.load_der_public_key(base64.b64decode(secret.public_key_b64()))
        token = base64.b64encode(public.encrypt(b"matkhau123", padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None))).decode()
        # Khoá đã lưu file ⇒ đối tượng mới (sau khởi động lại) vẫn giải được
        self.assertEqual(WifiSecret(secret.key_file).decrypt(token), "matkhau123")
        with self.assertRaises(ValueError):
            secret.decrypt("khong-phai-base64!")


class AutoSwitchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run = FakeRun()
        self.now = [1000.0]
        self.wifi = WifiManager(run=self.run, result_file=os.path.join(self.tmp.name, "r.json"),
                                clock=lambda: self.now[0])
        self.cfg = os.path.join(self.tmp.name, "auto.json")
        self.auto = WifiAutoSwitcher(self.wifi, self.cfg, clock=lambda: self.now[0])

    def tearDown(self):
        self.tmp.cleanup()

    def test_pick_better_needs_margin_min_signal_and_autoconnect(self):
        saved, visible = self.wifi.saved(), self.wifi.visible()
        self.assertEqual(pick_better("Mang_chinh", visible, saved, 20, 50)["name"], "Thu_vien")
        self.assertIsNone(pick_better("Mang_chinh", visible, saved, 50, 50))     # hơn 45 điểm < 50
        self.assertIsNone(pick_better("Mang_chinh", visible, saved, 20, 90))     # 85% < 90%
        self.assertIsNone(pick_better(None, visible, saved, 20, 50))             # chưa vào mạng nào

    def test_disabled_by_default_does_nothing(self):
        self.assertFalse(self.auto.config()["enabled"])
        self.auto.tick()
        self.assertEqual(self.run.switches(), [])

    def test_switches_after_two_confirming_scans_then_cools_down(self):
        self.auto.update({"enabled": True})
        self.auto.tick()
        self.assertEqual(self.run.switches(), [])
        self.assertEqual(self.auto.state()["candidate"]["name"], "Thu_vien")
        self.auto.tick()
        (cmd,) = self.run.switches()
        self.assertEqual(cmd[-5:], ["Thu_vien", "Mang_chinh", self.wifi.result_file, "45", "auto"])
        self.assertTrue(any("--rescan" in c and "yes" in c for c in self.run.calls))
        # Vẫn thấy mạnh hơn (giả lập chưa đổi) nhưng đang nghỉ sau lần chuyển
        self.auto.tick()
        self.auto.tick()
        self.assertEqual(len(self.run.switches()), 1)
        self.assertIn("chờ thêm", self.auto.state()["lastDecision"])
        self.now[0] += 601
        self.auto.tick()
        self.assertEqual(len(self.run.switches()), 2)

    def test_config_is_validated_and_persisted(self):
        with self.assertRaises(ValueError):
            self.auto.update({"marginPercent": 1})
        with self.assertRaises(ValueError):
            check_config({"enabled": "yes"})
        with self.assertRaises(ValueError):
            check_config({"khac": 1})
        self.auto.update({"enabled": True, "minSignal": 60})
        again = WifiAutoSwitcher(self.wifi, self.cfg)
        self.assertEqual((again.config()["enabled"], again.config()["minSignal"]), (True, 60))


class KioskDisplayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = os.path.join(self.tmp.name, "kiosk.json")
        self.now = [100.0]
        self.kiosk = KioskDisplay(self.file, clock=lambda: self.now[0])

    def tearDown(self):
        self.tmp.cleanup()

    def test_mode_message_actions_and_persistence(self):
        self.kiosk.apply({"mode": "maintenance", "message": " Tủ đang sửa "})
        self.kiosk.apply({"action": "reload"})
        self.kiosk.apply({"action": "lang", "lang": "en"})
        st = KioskDisplay(self.file).state()
        self.assertEqual((st["mode"], st["message"], st["reloadSeq"], st["lang"], st["langSeq"]),
                         ("maintenance", "Tủ đang sửa", 1, "en", 1))

    def test_invalid_commands_change_nothing(self):
        for bad in ({}, {"mode": "khac"}, {"action": "tat"}, {"action": "lang", "lang": "fr"},
                    {"mode": "status", "message": "x" * 201}):
            with self.assertRaises(ValueError, msg=bad):
                self.kiosk.apply(bad)
        self.assertEqual(self.kiosk.state()["mode"], "customer")

    def test_kiosk_poll_marks_online_and_showing(self):
        self.assertFalse(self.kiosk.state()["kioskOnline"])
        self.kiosk.display("status")
        self.now[0] += 5
        st = self.kiosk.state()
        self.assertEqual((st["kioskOnline"], st["showing"], st["kioskSeenSecondsAgo"]), (True, "status", 5))
        self.now[0] += 60
        self.assertFalse(self.kiosk.state()["kioskOnline"])


class RemoteCommandTest(unittest.TestCase):
    """Lệnh MQTT `wifi` / `kiosk` qua LockerService — payload phải khớp iot-service (CabinetNetworkService)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run = FakeRun()
        self.wifi = WifiManager(run=self.run, result_file=os.path.join(self.tmp.name, "r.json"))
        self.secret = WifiSecret(os.path.join(self.tmp.name, "k.pem"))
        self.auto = WifiAutoSwitcher(self.wifi, os.path.join(self.tmp.name, "auto.json"))
        self.kiosk = KioskDisplay(os.path.join(self.tmp.name, "kiosk.json"))
        self.mqtt = FakeMqtt()
        self.state = CabinetState(state_path=os.path.join(self.tmp.name, "cab.json"), fallback_locker_id="1")
        self.service = LockerService(self.mqtt, None, cabinet_state=self.state, wifi=self.wifi,
                                     wifi_secret=self.secret, wifi_auto=self.auto, kiosk=self.kiosk)

    def tearDown(self):
        self.service.shutdown()
        self.tmp.cleanup()

    def send(self, action, payload):
        self.service.handle_incoming_message(f"cabinet/1/command/{action}", json.dumps(payload))
        self.service._net_executor.submit(lambda: None).result(timeout=10)
        self.service._executor.submit(lambda: None).result(timeout=10)
        (result,) = self.mqtt.on(f"cabinet/1/command/{action}/result")
        self.mqtt.published.clear()
        return result

    def test_wifi_status_has_current_saved_visible_auto_and_key(self):
        r = self.send("wifi", {"commandId": "w-1", "action": "status"})
        self.assertEqual((r["commandId"], r["status"], r["action"]), ("w-1", "SUCCESS", "status"))
        res = r["result"]
        self.assertEqual(res["current"]["ssid"], "Mang_chinh")
        self.assertEqual([n["name"] for n in res["saved"]][0], "Mang_chinh")
        self.assertEqual(res["visible"][0]["ssid"], "Mang_chinh")
        self.assertFalse(res["auto"]["enabled"])
        self.assertTrue(res["publicKey"])

    def test_wifi_switch_add_with_encrypted_password_and_auto(self):
        r = self.send("wifi", {"commandId": "w-2", "action": "switch", "name": "Thu_vien"})
        self.assertEqual(r["result"]["trigger"], "admin")
        self.assertEqual(self.run.switches()[-1][-1], "admin")

        public = serialization.load_der_public_key(base64.b64decode(self.secret.public_key_b64()))
        enc = base64.b64encode(public.encrypt(b"matkhau123", padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None))).decode()
        r = self.send("wifi", {"commandId": "w-3", "action": "add", "ssid": "Phong lab",
                               "passwordEnc": enc, "priority": 30})
        self.assertEqual(r["status"], "SUCCESS")
        add = [c for c in self.run.calls if "add" in c and "connection" in c][-1]
        self.assertEqual(add[add.index("wifi-sec.psk") + 1], "matkhau123")

        r = self.send("wifi", {"commandId": "w-4", "action": "auto", "auto": {"enabled": True, "marginPercent": 25}})
        self.assertEqual((r["result"]["auto"]["enabled"], r["result"]["auto"]["marginPercent"]), (True, 25))

    def test_wifi_errors_are_reported(self):
        cases = [({"action": "tat"}, "UNKNOWN_ACTION"), ({"action": "switch", "name": "Khong_co"}, "NOT_FOUND"),
                 ({"action": "delete", "name": "Mang_chinh"}, "INVALID"),
                 ({"action": "add", "ssid": "X", "passwordEnc": "AAAA"}, "INVALID")]
        for payload, code in cases:
            r = self.send("wifi", {"commandId": "w-x", **payload})
            self.assertEqual((r["status"], r["errorCode"]), ("FAILED", code), payload)
        self.service.wifi = None
        r = self.send("wifi", {"commandId": "w-y", "action": "status"})
        self.assertEqual(r["errorCode"], "NO_WIFI")

    def test_kiosk_command_and_panel(self):
        r = self.send("kiosk", {"commandId": "k-1", "mode": "maintenance", "message": "Bảo trì 30 phút"})
        self.assertEqual((r["status"], r["kiosk"]["mode"], r["kiosk"]["message"]),
                         ("SUCCESS", "maintenance", "Bảo trì 30 phút"))
        r = self.send("kiosk", {"commandId": "k-2", "action": "home"})
        self.assertEqual(r["kiosk"]["homeSeq"], 1)
        r = self.send("kiosk", {"commandId": "k-3"})                     # chỉ hỏi trạng thái
        self.assertEqual(r["kiosk"]["homeSeq"], 1)
        r = self.send("kiosk", {"commandId": "k-4", "mode": "x"})
        self.assertEqual((r["status"], r["errorCode"]), ("FAILED", "INVALID"))
        r = self.send("panel", {"commandId": "p-1"})
        self.assertEqual(r["kiosk"]["mode"], "maintenance")

    def test_heartbeat_carries_network(self):
        hb = HeartbeatService(self.mqtt, self.state, interval=3600, network=self.wifi.brief)
        hb.mqtt.is_connected = True
        hb.publish_now()
        (payload,) = self.mqtt.on("cabinet/1/heartbeat")
        self.assertEqual((payload["network"]["ssid"], payload["network"]["signal"]), ("Mang_chinh", 40))
        hb_plain = HeartbeatService(self.mqtt, self.state, interval=3600)
        self.assertNotIn("network", json.loads(hb_plain.build_payload(self.state.all_cabinets[0]).to_json()))


if __name__ == "__main__":
    unittest.main()
