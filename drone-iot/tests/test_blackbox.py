"""Hộp đen chuyến bay (F1-G29): phiên arm → disarm, sự kiện, tóm tắt, khôi phục, tải lên máy chủ.

Bản tin là gói MAVLink thật (pymavlink) — file .tlog sinh ra phải mở lại được bằng pymavlink như Mission Planner.
"""
import gzip
import hashlib
import json
import math
import shutil
import tempfile
import threading
import time
import unittest
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from pymavlink import mavutil
from pymavlink.dialects.v20 import ardupilotmega as mavlink2

from lockr_drone import signing
from lockr_drone.blackbox import (ACTIVE, OUTBOX, REJECTED, UPLOADED, FlightRecorder, replay_tlog)
from lockr_drone.flight_log_uploader import FlightLogUploader, signing_topic
from lockr_drone.mavlink_reader import message_rates

COPTER = mavlink2.MAV_TYPE_QUADROTOR
ARDUPILOT = mavlink2.MAV_AUTOPILOT_ARDUPILOTMEGA
GUIDED, AUTO, RTL, LAND = 4, 3, 6, 9          # ArduCopter custom_mode
ARMED = 128 | 1                                # SAFETY_ARMED | CUSTOM_MODE_ENABLED
DISARMED = 1
BASE_LAT, BASE_LNG = 10.8412345, 106.8098765


class Clock:
    def __init__(self, t=None):
        # Mốc thật (giây chẵn): bước dọn ổ của uploader so với mtime thật của thư mục.
        self.t = float(int(time.time())) if t is None else t

    def __call__(self):
        return self.t


class FlightBuilder:
    """Sinh bản tin autopilot (sysid 1) và đưa vào recorder theo đúng thứ tự thời gian."""

    def __init__(self, recorder, clock):
        self.recorder = recorder
        self.clock = clock
        self.mav = mavlink2.MAVLink(None, srcSystem=1, srcComponent=1)
        self.gcs = mavlink2.MAVLink(None, srcSystem=255, srcComponent=190)

    def send(self, msg, autopilot=True, mode=None):
        msg.pack(self.mav if autopilot else self.gcs)
        msg._timestamp = self.clock.t
        if autopilot and msg.get_type() == "HEARTBEAT":
            mode = mavutil.mode_string_v10(msg)
        self.recorder.on_message(msg, autopilot=autopilot, mode=mode)

    def heartbeat(self, armed, custom_mode=GUIDED, status=4):
        self.send(self.mav.heartbeat_encode(COPTER, ARDUPILOT, ARMED if armed else DISARMED, custom_mode, status, 3))

    def position(self, north_m=0.0, alt_m=0.0):
        lat = BASE_LAT + north_m / 111_320
        self.send(self.mav.global_position_int_encode(0, int(lat * 1e7), int(BASE_LNG * 1e7), 0,
                                                      int(alt_m * 1000), 0, 0, 0, 9000))

    def speed(self, ground_ms, climb_ms=0.0):
        self.send(self.mav.vfr_hud_encode(0, ground_ms, 90, 50, 0, climb_ms))

    def battery(self, percent, voltage=15.8):
        self.send(self.mav.sys_status_encode(0, 0, 0, 0, int(voltage * 1000), 1250, percent, 0, 0, 0, 0, 0, 0))

    def landed(self, state):
        self.send(self.mav.extended_sys_state_encode(0, state))

    def gps(self, fix, sats=14):
        self.send(self.mav.gps_raw_int_encode(0, fix, int(BASE_LAT * 1e7), int(BASE_LNG * 1e7), 0, 0, 0, 0, 0, sats))

    def attitude(self, roll_deg, pitch_deg=0.0):
        self.send(self.mav.attitude_encode(0, math.radians(roll_deg), math.radians(pitch_deg), 0, 0, 0, 0))

    def text(self, severity, text):
        self.send(self.mav.statustext_encode(severity, text.encode()))


def wait_finalizers():
    for thread in list(threading.enumerate()):
        if thread.name == "blackbox-finalize":
            thread.join(10)


class BlackboxTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.clock = Clock()
        self.mono = Clock(1000.0)
        self.recorder = self.new_recorder()
        self.f = FlightBuilder(self.recorder, self.clock)

    def tearDown(self):
        self.recorder.shutdown()
        wait_finalizers()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def new_recorder(self):
        return FlightRecorder(self.tmp, "DRONE-S550-07", battery_cells=4, clock=self.clock, monotonic=self.mono)

    def advance(self, seconds):
        self.clock.t += seconds
        self.mono.t += seconds

    def fly(self, seconds=20, speed=10.0, alt=25.0, battery_from=80, battery_to=25):
        """Đứng đất 40 giây (có GPS) → arm → cất cánh → bay về phía bắc → hạ cánh (chưa disarm)."""
        self.f.gps(3)
        for _ in range(40):
            self.f.heartbeat(False)
            self.f.position()
            self.f.battery(battery_from)
            self.f.landed(1)
            self.advance(1)
        self.f.heartbeat(True, GUIDED)
        self.f.landed(3)
        self.f.heartbeat(True, AUTO)
        self.f.landed(2)
        for i in range(seconds):
            pct = round(battery_from + (battery_to - battery_from) * (i + 1) / seconds)
            self.f.heartbeat(True, AUTO)
            self.f.speed(speed)
            self.f.position(north_m=speed * (i + 1), alt_m=alt)
            self.f.battery(pct)
            self.f.attitude(8)
            self.advance(1)
        self.f.text(4, "EKF variance")
        self.f.heartbeat(True, LAND)
        self.f.landed(4)
        self.advance(1)
        self.f.landed(1)
        self.f.speed(0)

    def only_dir(self, bucket):
        dirs = [d for d in (self.tmp / bucket).iterdir() if d.is_dir()]
        self.assertEqual(1, len(dirs), f"{bucket}: {dirs}")
        return dirs[0]

    def manifest(self, directory):
        return json.loads((directory / "manifest.json").read_text(encoding="utf-8"))

    def events(self, directory):
        with gzip.open(directory / "events.jsonl.gz", "rt", encoding="utf-8") as handle:
            return [json.loads(line) for line in handle]


class FlightSessionTest(BlackboxTestBase):
    def test_disarmed_drone_records_nothing(self):
        for _ in range(100):
            self.f.heartbeat(False)
            self.f.position()
            self.advance(1)
            self.recorder.tick()
        self.assertFalse(self.recorder.recording)
        self.assertEqual([], list((self.tmp / ACTIVE).iterdir()))
        self.assertEqual([], list((self.tmp / OUTBOX).iterdir()))

    def test_flight_is_recorded_from_arm_to_disarm_with_pre_and_post_roll(self):
        self.recorder.set_mission(5, 42)
        self.fly()
        armed_at = self.clock.t - 21
        self.assertTrue(self.recorder.recording)
        self.f.heartbeat(False, LAND)
        disarm_at = self.clock.t
        self.advance(5)
        self.f.heartbeat(False, LAND)
        self.recorder.tick()
        self.assertTrue(self.recorder.recording, "post-roll: vẫn ghi 10 giây sau disarm")
        self.advance(6)
        self.f.heartbeat(False, LAND)
        self.recorder.tick()
        wait_finalizers()
        self.assertFalse(self.recorder.recording)
        self.assertEqual([], list((self.tmp / ACTIVE).iterdir()))

        out = self.only_dir(OUTBOX)
        m = self.manifest(out)
        self.assertEqual("DRONE-S550-07", m["droneId"])
        self.assertEqual("DISARMED", m["endReason"])
        self.assertEqual(5, m["missionId"])
        self.assertEqual(42, m["orderId"])
        s = m["summary"]
        self.assertAlmostEqual(disarm_at - armed_at, s["durationS"], delta=1.0)
        # Pre-roll 30 giây: bản ghi bắt đầu trước lúc arm.
        self.assertGreaterEqual(s["recordingS"], s["durationS"] + 30 - 1)
        self.assertAlmostEqual(200, s["distanceM"], delta=15)
        self.assertEqual(25.0, s["maxRelativeAltM"])
        self.assertEqual(10.0, s["maxGroundSpeedMs"])
        self.assertEqual(80, s["batteryStartPercent"])
        self.assertEqual(25, s["batteryMinPercent"])
        self.assertEqual(["GUIDED", "AUTO", "LAND"], s["modes"])
        self.assertGreater(s["airborneS"], 15)
        self.assertGreaterEqual(s["trackPoints"], 20)

        types = [e["type"] for e in self.events(out)]
        for expected in ("ARMED", "MODE_CHANGED", "LANDED_STATE", "BATTERY_LOW", "AUTOPILOT_MESSAGE", "DISARMED"):
            self.assertIn(expected, types)
        battery_events = [e for e in self.events(out) if e["type"] == "BATTERY_LOW"]
        self.assertEqual([30], [e["data"]["threshold"] for e in battery_events])
        self.assertEqual(s["eventCount"], len(types))
        self.assertGreaterEqual(s["warningCount"], 2)   # pin < 30 % + STATUSTEXT WARNING

        # File nén khớp băm trong manifest; .tlog đọc lại được bằng pymavlink.
        for key, info in m["files"].items():
            data = (out / info["name"]).read_bytes()
            self.assertEqual(info["sha256"], hashlib.sha256(data).hexdigest(), key)
            self.assertEqual(info["bytes"], len(data))
        raw = self.tmp / "flight.tlog"
        raw.write_bytes(gzip.decompress((out / "flight.tlog.gz").read_bytes()))
        log = mavutil.mavlink_connection(str(raw))
        types_in_tlog = set()
        count = 0
        while True:
            msg = log.recv_match()
            if msg is None:
                break
            count += 1
            types_in_tlog.add(msg.get_type())
        log.close()
        self.assertEqual(s["messageCount"], count)
        self.assertTrue({"HEARTBEAT", "GLOBAL_POSITION_INT", "SYS_STATUS", "STATUSTEXT"} <= types_in_tlog)
        rebuilt = replay_tlog(raw, 4)
        self.assertEqual(s["messageCount"], rebuilt.message_count)
        self.assertAlmostEqual(s["distanceM"], round(rebuilt.distance_m, 1), delta=0.2)

        with gzip.open(out / "track.jsonl.gz", "rt", encoding="utf-8") as handle:
            track = [json.loads(line) for line in handle]
        self.assertEqual(s["trackPoints"], len(track))
        self.assertTrue(all({"t", "lat", "lng", "altM", "battery", "mode"} <= set(p) for p in track))

    def test_rearm_during_post_roll_keeps_one_session(self):
        self.fly(seconds=5)
        session = self.recorder.session_id
        self.f.heartbeat(False)
        self.advance(3)
        self.recorder.tick()
        self.f.heartbeat(True, GUIDED)
        self.advance(20)
        self.recorder.tick()
        self.assertEqual(session, self.recorder.session_id)

    def test_gcs_heartbeat_is_kept_in_tlog_but_does_not_arm(self):
        self.f.send(self.f.gcs.heartbeat_encode(mavlink2.MAV_TYPE_GCS, mavlink2.MAV_AUTOPILOT_INVALID, 0, 0, 0, 3),
                    autopilot=False)
        self.assertFalse(self.recorder.recording)

    def test_extreme_tilt_and_gps_loss_while_armed_are_critical(self):
        self.fly(seconds=3)
        self.f.heartbeat(True, AUTO)
        self.f.attitude(75)
        self.f.gps(1, 4)
        self.f.heartbeat(False)
        self.advance(11)
        self.recorder.tick()
        wait_finalizers()
        events = self.events(self.only_dir(OUTBOX))
        critical = {e["type"] for e in events if e["severity"] == "CRITICAL"}
        self.assertIn("ATTITUDE_EXTREME", critical)
        self.assertIn("GPS_LOST", critical)

    def test_lost_autopilot_closes_session_and_new_heartbeat_opens_a_new_one(self):
        self.fly(seconds=3)
        first = self.recorder.session_id
        for _ in range(130):
            self.advance(1)
            self.recorder.tick()
        wait_finalizers()
        out = self.only_dir(OUTBOX)
        self.assertEqual("AUTOPILOT_LOST", self.manifest(out)["endReason"])
        self.assertIn("AUTOPILOT_LOST", [e["type"] for e in self.events(out)])
        self.f.heartbeat(True, AUTO)
        self.assertTrue(self.recorder.recording)
        self.assertNotEqual(first, self.recorder.session_id)

    def test_interrupted_session_is_rebuilt_from_tlog_on_next_start(self):
        self.recorder.set_mission(7, 77)
        self.fly(seconds=10)
        self.recorder.shutdown()   # bridge dừng giữa chuyến (hoặc Pi mất điện)
        self.assertEqual(1, len(list((self.tmp / ACTIVE).iterdir())))

        restarted = self.new_recorder()
        closed = restarted.recover()
        self.assertEqual(1, len(closed))
        self.assertEqual([], list((self.tmp / ACTIVE).iterdir()))
        m = self.manifest(self.only_dir(OUTBOX))
        self.assertEqual("INTERRUPTED", m["endReason"])
        self.assertEqual(77, m["orderId"])
        self.assertAlmostEqual(100, m["summary"]["distanceM"], delta=15)
        self.assertGreater(m["summary"]["messageCount"], 100)
        self.assertGreaterEqual(m["summary"]["trackPoints"], 10)

    def test_truncated_tlog_from_power_loss_still_recovers(self):
        self.fly(seconds=6)
        session_dir = next((self.tmp / ACTIVE).iterdir())
        self.recorder.shutdown()
        tlog = session_dir / "flight.tlog"
        tlog.write_bytes(tlog.read_bytes()[:-7])   # bản ghi cuối bị cắt
        closed = self.new_recorder().recover()
        self.assertEqual(1, len(closed))
        self.assertGreater(self.manifest(closed[0])["summary"]["messageCount"], 50)


class Handler(BaseHTTPRequestHandler):
    responses_queue: list = []
    received: list = []

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        body = self.rfile.read(length)
        Handler.received.append((dict(self.headers), body))
        status = Handler.responses_queue.pop(0) if Handler.responses_queue else 201
        payload = json.dumps({"ok": status < 300}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


class UploaderTest(BlackboxTestBase):
    KEY = signing.device_key("master-secret", "DRONE-S550-07")

    def setUp(self):
        super().setUp()
        Handler.responses_queue = []
        Handler.received = []
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/api/drone-flight-logs"
        self.busy = False
        self.uploader = FlightLogUploader(self.tmp, "DRONE-S550-07", self.KEY, self.url,
                                          is_busy=lambda: self.busy, clock=self.clock)
        self.fly(seconds=5)
        self.recorder.close_now("DISARMED")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def parse(self, headers, body):
        message = BytesParser(policy=email_policy).parsebytes(
            f"Content-Type: {headers['Content-Type']}\r\n\r\n".encode() + body)
        return {part.get_param("name", header="content-disposition"): part.get_payload(decode=True)
                for part in message.iter_parts()}

    def test_upload_is_signed_and_carries_files_matching_the_manifest(self):
        self.uploader.run_once()
        self.assertEqual(1, len(Handler.received))
        headers, body = Handler.received[0]
        parts = self.parse(headers, body)
        manifest_json = parts["manifest"].decode("utf-8")
        self.assertEqual("DRONE-S550-07", headers["X-Drone-Id"])
        self.assertTrue(signing.verify(self.KEY, signing_topic("DRONE-S550-07"), manifest_json,
                                       headers["X-Drone-Signature"]))
        manifest = json.loads(manifest_json)
        self.assertIn("signedAt", manifest)
        for key in ("tlog", "events", "track"):
            self.assertEqual(manifest["files"][key]["sha256"], hashlib.sha256(parts[key]).hexdigest())
        self.only_dir(UPLOADED)
        self.assertEqual([], list((self.tmp / OUTBOX).iterdir()))

    def test_server_error_keeps_session_and_backs_off(self):
        Handler.responses_queue = [500]
        self.uploader.run_once()
        self.only_dir(OUTBOX)
        self.uploader.run_once()   # còn trong thời gian chờ: không gửi lại ngay
        self.assertEqual(1, len(Handler.received))
        self.clock.t += 61
        self.uploader.run_once()
        self.assertEqual(2, len(Handler.received))
        self.only_dir(UPLOADED)

    def test_bad_request_moves_session_to_rejected_with_reason(self):
        Handler.responses_queue = [422]
        self.uploader.run_once()
        rejected = self.only_dir(REJECTED)
        self.assertIn("HTTP 422", (rejected / "reason.txt").read_text(encoding="utf-8"))

    def test_nothing_is_uploaded_while_flying(self):
        self.busy = True
        self.uploader.run_once()
        self.assertEqual([], Handler.received)
        self.only_dir(OUTBOX)

    def test_prune_removes_old_uploads_but_never_the_outbox(self):
        self.uploader.run_once()
        uploaded = self.only_dir(UPLOADED)
        self.fly(seconds=3)
        self.recorder.close_now("DISARMED")
        self.busy = True   # phiên mới còn nằm trong outbox
        self.clock.t += 31 * 86400
        self.uploader.prune()
        self.assertFalse(uploaded.exists())
        self.only_dir(OUTBOX)


class SignatureVectorTest(unittest.TestCase):
    """Kiểm chéo với backend: DroneFlightLogSignatureTest.java phải ra đúng các số này."""

    def test_matches_backend_vector(self):
        key = signing.device_key("lockr-test-secret", "DRONE-S550-07")
        self.assertEqual("caf9111059ad56639aab7006b9e301ee941bb61d7a1fdc6764adeb4a8409a43d", key)
        self.assertEqual("lockr/drones/DRONE-S550-07/flight-log", signing_topic("DRONE-S550-07"))
        manifest = '{"droneId":"DRONE-S550-07","sessionId":"20261215T010203Z-abc123"}'
        self.assertEqual("d320a51ee34d5f5852c99c7f036acdcbde5fca30ef45b364bebe291de6ea02ec",
                         signing.sign(key, signing_topic("DRONE-S550-07"), manifest))


class RatesTest(unittest.TestCase):
    def test_blackbox_only_raises_rates_and_adds_attitude(self):
        plain = message_rates(2)
        self.assertNotIn("ATTITUDE", plain)
        with_box = message_rates(2, 5)
        self.assertEqual(5, with_box["ATTITUDE"])
        self.assertEqual(5, with_box["GLOBAL_POSITION_INT"])
        self.assertEqual(2, with_box["GPS_RAW_INT"])
        self.assertEqual(10, message_rates(10, 5)["GLOBAL_POSITION_INT"])
        self.assertEqual(2, with_box["RAW_IMU"])
        self.assertEqual(2, with_box["SCALED_PRESSURE"])
        self.assertEqual(2, with_box["ESC_TELEMETRY_1_TO_4"])


class ExtendedTelemetryTest(unittest.TestCase):
    def test_summary_captures_nine_groups_and_incident_events(self):
        class Msg:
            def __init__(self, kind, **kw):
                self._kind = kind
                self.__dict__.update(kw)

            def get_type(self):
                return self._kind

            def get_msgbuf(self):
                return b"\xfe\x01"

        tracks = []
        clock = Clock()
        rec = FlightRecorder(Path(tempfile.mkdtemp()), "DRONE-S550-07", clock=clock, monotonic=clock)
        rec.on_message(Msg("HEARTBEAT", base_mode=ARMED_FLAG, custom_mode=4, system_status=4,
                           autopilot=3, type=2), True)
        rec._session.summary.on_track = tracks.append
        rec.on_message(Msg("VFR_HUD", groundspeed=8.5, airspeed=9.1, climb=1.4), True)
        rec.on_message(Msg("SYS_STATUS", voltage_battery=15800, current_battery=1850, battery_remaining=78), True)
        rec.on_message(Msg("ATTITUDE", roll=0.1, pitch=-0.05), True)
        rec.on_message(Msg("GPS_RAW_INT", fix_type=3, eph=95, satellites_visible=14), True)
        rec.on_message(Msg("SERVO_OUTPUT_RAW", servo1_raw=1520, servo2_raw=1515, servo3_raw=1525, servo4_raw=1518), True)
        rec.on_message(Msg("ESC_TELEMETRY_1_TO_4", rpm=[6100, 6120, 6080, 6110], temperature=[42, 43, 41, 42]), True)
        rec.on_message(Msg("RC_CHANNELS", chan1_raw=1500, chan2_raw=1502, chan3_raw=1620, chan4_raw=1498, rssi=200), True)
        rec.on_message(Msg("SCALED_PRESSURE", press_abs=1012.4, temperature=3120), True)
        rec.on_message(Msg("RAW_IMU", xgyro=120, ygyro=-50, zgyro=30, xacc=4000, yacc=100, zacc=-980), True)
        clock.advance(2)
        rec.on_message(Msg("GLOBAL_POSITION_INT", lat=109000000, lon=1064000000, relative_alt=25000, hdg=9000), True)
        rec.on_message(Msg("RC_CHANNELS", chan1_raw=1500, chan2_raw=1500, chan3_raw=1500, chan4_raw=1500, rssi=0), True)
        rec.close_now("TEST_DONE")

        self.assertEqual(1, len(tracks))
        pt = tracks[0]
        self.assertEqual(9.1, pt["airspeedMs"])
        self.assertEqual([1520, 1515, 1525, 1518], pt["motorPwms"])
        self.assertEqual([6100, 6120, 6080, 6110], pt["motorRpms"])
        self.assertEqual([1500, 1502, 1620, 1498], pt["rcChannels"])
        self.assertEqual(1012.4, pt["pressureHpa"])
        self.assertEqual("REAL_DRONE", pt["dataSource"])
        events_path = next((rec.root / OUTBOX).iterdir()) / "events.jsonl"
        kinds = [json.loads(line)["kind"] for line in events_path.read_text(encoding="utf-8").splitlines() if line]
        self.assertIn("IMPACT_DETECTED", kinds)
        self.assertIn("RC_LOST", kinds)


if __name__ == "__main__":
    unittest.main()
