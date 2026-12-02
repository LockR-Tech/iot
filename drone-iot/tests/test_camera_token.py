import io
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lockr_drone import camera_token, tunnel  # noqa: E402
from lockr_drone.camera import StreamHandler  # noqa: E402

SECRET = "test-camera-secret"
DRONE = "DRONE-S550-01"
EXP = 1_800_000_600
# Cùng vector với DroneParcelIncidentServiceTest ở backend (DroneCameraLinkSigner).
VECTOR = "d76c375ae129a820276956b3d7c999e8cb1f63cd38d2360bd255cbd13debf84c"


class CameraTokenTest(unittest.TestCase):
    def query(self, exp=EXP, sig=None, drone=DRONE):
        return f"drone={drone}&exp={exp}&sig={sig or camera_token.signature(SECRET, drone, exp)}"

    def test_signature_matches_the_backend_vector(self):
        self.assertEqual(camera_token.signature(SECRET, DRONE, EXP), VECTOR)

    def test_valid_link_passes(self):
        self.assertEqual(camera_token.check(self.query(), SECRET, DRONE, now=EXP - 600), (True, "ok", EXP))

    def test_rejections(self):
        now = EXP - 600
        self.assertEqual(camera_token.check(self.query(), "", DRONE, now=now)[1], "no_secret")
        self.assertEqual(camera_token.check("", SECRET, DRONE, now=now)[1], "missing")
        self.assertEqual(camera_token.check(self.query(drone="DRONE-02"), SECRET, DRONE, now=now)[1], "wrong_drone")
        self.assertEqual(camera_token.check(self.query(), SECRET, DRONE, now=EXP + 61)[1], "expired")
        self.assertEqual(camera_token.check(self.query(), SECRET, DRONE, now=EXP - 7200)[1], "too_long")
        self.assertEqual(camera_token.check(self.query(sig="0" * 64), SECRET, DRONE, now=now)[1], "bad_signature")
        # Sửa hạn mà giữ chữ ký cũ ⇒ sai chữ ký.
        forged = f"drone={DRONE}&exp={EXP + 300}&sig={VECTOR}"
        self.assertEqual(camera_token.check(forged, SECRET, DRONE, now=now)[1], "bad_signature")

    def test_tunnel_requests_are_recognised_by_cloudflare_headers(self):
        self.assertTrue(camera_token.is_tunnel_request({"Cf-Connecting-Ip": "1.2.3.4"}))
        self.assertFalse(camera_token.is_tunnel_request({}))

    def test_quick_tunnel_url_is_read_from_cloudflared_output(self):
        line = "2026-11-30T10:00:00Z INF |  https://brave-lion-42.trycloudflare.com                      |"
        self.assertEqual(tunnel.parse_quick_url(line), "https://brave-lion-42.trycloudflare.com")
        self.assertIsNone(tunnel.parse_quick_url("INF Starting tunnel"))
        tunnel.configure("https://drone-cam.locker-drone.tech/")
        self.assertEqual(tunnel.public_camera_url(), "https://drone-cam.locker-drone.tech/stream.mjpg")
        tunnel.configure("")
        self.assertIsNone(tunnel.public_camera_url())


class _Capture:
    """Camera giả: một khung JPEG cố định."""
    lock = threading.Lock()

    def get_frame(self):
        return b"\xff\xd8jpeg\xff\xd9"


class CameraHttpGuardTest(unittest.TestCase):
    """Lượt qua tunnel cần link ký; lượt LAN như cũ; trang trạng thái không lộ ra tunnel."""

    @classmethod
    def setUpClass(cls):
        StreamHandler.camera_capture = _Capture()
        StreamHandler.settings = SimpleNamespace(
            drone_id=DRONE, camera_stream_secret=SECRET, camera_max_link_ttl_s=3600)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), StreamHandler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path, tunnel_request=False):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if tunnel_request:
            request.add_header("Cf-Connecting-Ip", "203.0.113.9")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.read(64)
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def test_snapshot_over_the_tunnel_needs_a_signed_link(self):
        self.assertEqual(self.get("/snapshot.jpg", tunnel_request=True)[0], 403)
        import time
        exp = int(time.time()) + 600
        query = f"drone={DRONE}&exp={exp}&sig={camera_token.signature(SECRET, DRONE, exp)}"
        status, body = self.get(f"/snapshot.jpg?{query}", tunnel_request=True)
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith(b"\xff\xd8"))

    def test_lan_access_is_unchanged(self):
        self.assertEqual(self.get("/snapshot.jpg")[0], 200)

    def test_status_page_is_not_exposed_through_the_tunnel(self):
        import time
        exp = int(time.time()) + 600
        query = f"drone={DRONE}&exp={exp}&sig={camera_token.signature(SECRET, DRONE, exp)}"
        self.assertEqual(self.get(f"/status?{query}", tunnel_request=True)[0], 404)

    def test_falls_back_to_device_key_when_camera_secret_is_blank(self):
        import time
        from lockr_drone.config import Settings

        settings = Settings(
            drone_id=DRONE,
            mavlink_port="/dev/ttyACM0",
            mavlink_baud=115200,
            message_rate_hz=2,
            publish_interval_s=1,
            heartbeat_timeout_s=5,
            stale_after_s=5,
            mqtt_host="broker.hivemq.com",
            device_key="per-drone-device-key",
            camera_tunnel="quick",
        )
        self.assertEqual(settings.effective_camera_stream_secret, "per-drone-device-key")
        self.assertEqual(settings.problems(mqtt=True), [])

        prev = StreamHandler.settings
        try:
            StreamHandler.settings = settings
            exp = int(time.time()) + 600
            query = f"drone={DRONE}&exp={exp}&sig={camera_token.signature('per-drone-device-key', DRONE, exp)}"
            status, body = self.get(f"/snapshot.jpg?{query}", tunnel_request=True)
            self.assertEqual(status, 200)
            self.assertTrue(body.startswith(b"\xff\xd8"))
        finally:
            StreamHandler.settings = prev


if __name__ == "__main__":
    unittest.main()
