"""Điều kiện độ cao nhả hàng: nắp đã mở nhưng chỉ nhả khi camera đo độ cao tới mã ArUco ô đích dưới ngưỡng.

    python -m unittest tests.test_release_height -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from lockr_drone import delivery
from lockr_drone.delivery import DeliveryTracker
from lockr_drone.telemetry import build_payload

TARGET = {
    "eventType": "DELIVERY_TARGET", "missionId": 301, "orderId": 21, "lockerId": 7, "compartmentId": 9001,
    "arucoMarkerId": 23, "arucoDictionary": "DICT_4X4_50", "mode": "REAL_OUTDOOR",
}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def at(height, marker=23):
    """Một frame camera thấy `marker` ở độ cao `height` mét (pose = (x, y, z))."""
    return [(marker, (0.01, -0.02, height))]


class ReleaseHeightTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.tracker = self.make()

    def make(self, servo_enabled=True, max_height=0.5, timeout=180.0):
        return DeliveryTracker("DRONE-A1", stable_frames=5, stable_seconds=0.6, response_timeout_s=15,
                               max_requests=3, cooldown_s=5, servo_enabled=servo_enabled,
                               release_max_height_m=max_height, release_height_frames=3,
                               release_height_timeout_s=timeout, clock=self.clock)

    def frame(self, detections, tracker=None):
        (tracker or self.tracker).observe(detections)
        self.clock.now += 0.1

    def open_lid(self, tracker=None, **extra):
        tracker = tracker or self.tracker
        tracker.handle_command(dict(TARGET, mode=extra.pop("mode", "REAL_OUTDOOR")))
        for _ in range(10):
            self.frame(at(1.8), tracker)        # thấy mã ở 1,8 m ⇒ đủ để xin mở nắp
        tracker.handle_command({"eventType": "MARKER_VALIDATED", "orderId": 21})
        tracker.handle_command({"eventType": "LID_OPENING", "orderId": 21})
        command = {"eventType": "LID_OPENED", "orderId": 21, "sessionId": "SESSION-21", "correlationId": "corr-21",
                   "lidConfirmation": "STEP_COUNT", "parcelRelease": True}
        command.update(extra)
        tracker.handle_command(command)

    def events(self, tracker=None):
        out = []
        while (event := (tracker or self.tracker).due_event()) is not None:
            out.append(event)
        return out

    def test_lid_open_does_not_release_until_the_marker_is_below_50_cm(self):
        self.open_lid()
        self.assertEqual(self.tracker.state, delivery.DESCENDING)
        self.assertFalse(self.tracker.claim_release(), "servo quay ngay khi nắp vừa mở")
        waiting = self.events()
        self.assertEqual([e["eventType"] for e in waiting], ["RELEASE_HEIGHT_WAITING"])
        self.assertEqual(waiting[0]["releaseMaxHeightM"], 0.5)
        self.assertEqual(waiting[0]["sessionId"], "SESSION-21")
        self.assertEqual(waiting[0]["heightM"], 1.8)

        for height in (1.5, 1.0, 0.7, 0.55):
            self.frame(at(height))
        self.assertEqual(self.tracker.state, delivery.DESCENDING)
        self.assertFalse(self.tracker.claim_release())
        self.assertEqual(self.tracker.snapshot()["markerHeightM"], 0.55)

        for height in (0.48, 0.46, 0.45):
            self.frame(at(height))
        self.assertEqual(self.tracker.state, delivery.RELEASING)
        self.assertTrue(self.tracker.claim_release())
        reached = self.events()
        self.assertEqual([e["eventType"] for e in reached], ["RELEASE_HEIGHT_REACHED"])
        self.assertEqual(reached[0]["heightM"], 0.45)
        self.assertEqual(reached[0]["releaseMethod"], "SERVO")

        self.tracker.release_finished(True, 1)
        report = self.tracker.due_drop_report()
        self.assertEqual(report["eventType"], "DROP_PHASE_COMPLETED")
        self.assertEqual((report["releaseHeightM"], report["releaseMaxHeightM"]), (0.45, 0.5))

    def test_a_single_low_frame_or_a_lost_marker_resets_the_count(self):
        self.open_lid()
        self.frame(at(0.4))
        self.frame(at(0.4))
        self.frame([])                          # mất mã một frame ⇒ đếm lại
        self.frame(at(0.4))
        self.frame(at(0.6))                     # trên ngưỡng ⇒ đếm lại
        self.frame(at(0.4))
        self.frame(at(0.4))
        self.assertEqual(self.tracker.state, delivery.DESCENDING)
        self.frame(at(0.4))
        self.assertEqual(self.tracker.state, delivery.RELEASING)

    def test_other_markers_below_the_threshold_do_not_count(self):
        self.open_lid()
        self.clock.now += 1.5                   # mã ô đích đã rời khung hình
        for _ in range(5):
            self.frame(at(0.3, marker=99))
        self.assertEqual(self.tracker.state, delivery.DESCENDING)
        self.assertIsNone(self.tracker.snapshot()["markerHeightM"], "độ cao của mã khác bị lấy làm độ cao ô đích")

    def test_duplicate_lid_opened_while_descending_keeps_waiting(self):
        self.open_lid()
        self.events()
        self.tracker.handle_command({"eventType": "LID_OPENED", "orderId": 21, "parcelRelease": True})
        self.assertEqual(self.tracker.state, delivery.DESCENDING)
        self.assertEqual(self.events(), [], "gửi lại RELEASE_HEIGHT_WAITING vì lệnh lặp")

    def test_timeout_reports_release_failed_so_the_locker_closes_the_lid(self):
        self.open_lid()
        self.frame(at(0.9))
        self.clock.now += 181
        self.tracker.tick()
        self.assertEqual(self.tracker.state, delivery.RELEASE_FAILED)
        self.assertFalse(self.tracker.claim_release())
        report = self.tracker.due_drop_report()
        self.assertEqual(report["eventType"], "PARCEL_RELEASE_FAILED")
        self.assertEqual(report["errorCode"], delivery.HEIGHT_NOT_REACHED)
        self.assertIn("50 cm", report["errorMessage"])
        self.assertEqual(report["releaseMaxHeightM"], 0.5)
        self.assertNotIn("lastHeightM", report, "độ cao cũ quá 1 giây vẫn bị báo là lần đo gần nhất")

    def test_timeout_zero_waits_forever(self):
        tracker = self.make(timeout=0)
        self.open_lid(tracker)
        self.clock.now += 3600
        tracker.tick()
        self.assertEqual(tracker.state, delivery.DESCENDING)

    def test_threshold_zero_keeps_the_old_behaviour(self):
        tracker = self.make(max_height=0)
        self.open_lid(tracker)
        self.assertEqual(tracker.state, delivery.RELEASING)
        self.assertEqual(self.events(tracker), [])

    def test_demo_simulation_also_waits_for_the_height(self):
        tracker = self.make(servo_enabled=False)
        self.open_lid(tracker, mode="INDOOR_ARUCO_DEMO", dropSimulationSeconds=3)
        self.assertEqual(tracker.state, delivery.DESCENDING)
        for _ in range(3):
            self.frame(at(0.3), tracker)
        self.assertEqual(tracker.state, delivery.DROPPING)
        self.clock.now += 3
        report = tracker.due_drop_report()
        self.assertEqual(report["releaseMethod"], "SIMULATION")
        self.assertEqual(report["releaseHeightM"], 0.3)

    def test_real_order_without_servo_still_fails_immediately(self):
        tracker = self.make(servo_enabled=False)
        self.open_lid(tracker)
        self.assertEqual(tracker.state, delivery.RELEASE_FAILED)
        self.assertEqual(tracker.due_drop_report()["errorCode"], "SERVO_DISABLED")

    def test_servo_test_is_refused_while_descending(self):
        self.open_lid()
        self.tracker.handle_command({"eventType": "SERVO_TEST", "commandId": "c1"})
        report = self.tracker.due_servo_test_report()
        self.assertEqual(report["errorCode"], "DRONE_BUSY")

    def test_admin_threshold_from_the_backend_overrides_the_env_default(self):
        tracker = self.make(max_height=0.5)
        tracker.handle_command(dict(TARGET, releaseMaxHeightM=0.3))
        self.assertEqual(tracker.release_max_height_m, 0.3)
        self.open_lid(tracker, releaseMaxHeightM=0.3)
        for _ in range(3):
            self.frame(at(0.4), tracker)        # dưới 50 cm nhưng trên 30 cm admin đặt
        self.assertEqual(tracker.state, delivery.DESCENDING)
        for _ in range(3):
            self.frame(at(0.25), tracker)
        self.assertEqual(tracker.state, delivery.RELEASING)

    def test_admin_timeout_from_the_backend_overrides_the_env_default(self):
        tracker = self.make(timeout=180)
        self.open_lid(tracker, releaseHeightTimeoutS=60)
        waiting = self.events(tracker)
        self.assertEqual(waiting[0]["timeoutSeconds"], 60)
        self.clock.now += 59
        tracker.tick()
        self.assertEqual(tracker.state, delivery.DESCENDING)
        self.clock.now += 2
        tracker.tick()
        self.assertEqual(tracker.state, delivery.RELEASE_FAILED)
        self.assertIn("sau 60 giây", tracker.due_drop_report()["errorMessage"])

    def test_admin_timeout_zero_waits_forever(self):
        tracker = self.make(timeout=180)
        self.open_lid(tracker, releaseHeightTimeoutS=0)
        self.clock.now += 3600
        tracker.tick()
        self.assertEqual(tracker.state, delivery.DESCENDING)

    def test_invalid_admin_timeout_is_ignored(self):
        tracker = self.make(timeout=180)
        tracker.handle_command(dict(TARGET, releaseHeightTimeoutS="abc"))
        tracker.handle_command(dict(TARGET, releaseHeightTimeoutS=-5))
        self.assertEqual(tracker.release_height_timeout_s, 180)

    def test_admin_threshold_zero_disables_the_height_check(self):
        tracker = self.make(max_height=0.5)
        self.open_lid(tracker, releaseMaxHeightM=0)
        self.assertEqual(tracker.state, delivery.RELEASING)

    def test_threshold_does_not_change_while_descending(self):
        self.open_lid()
        self.tracker.handle_command(dict(TARGET, releaseMaxHeightM=0.2))
        self.assertEqual(self.tracker.release_max_height_m, 0.5)

    def test_without_camera_the_backend_threshold_is_ignored(self):
        tracker = DeliveryTracker("DRONE-A1", servo_enabled=True, release_max_height_m=0.5, camera_available=False,
                                  clock=self.clock)
        tracker.handle_command(dict(TARGET, releaseMaxHeightM=0.5))
        self.assertEqual(tracker.release_max_height_m, 0.0)

    def test_event_put_back_after_publish_failure_is_sent_first(self):
        self.open_lid()
        event = self.tracker.due_event()
        self.tracker.event_failed(event)
        self.assertEqual(self.tracker.due_event()["messageId"], event["messageId"])

    # ─── chế độ thử nắp: nhả hàng (servo) như đơn thật ───

    LID_TEST_TARGET = {"eventType": "DELIVERY_TARGET", "lockerId": 7, "compartmentId": 39, "arucoMarkerId": 0,
                       "arucoDictionary": "DICT_4X4_50", "mode": "LID_TEST", "sessionId": "SESSION-LT"}

    def open_lid_test(self):
        self.tracker.observe([0])
        self.tracker.handle_command(self.LID_TEST_TARGET)
        for _ in range(10):
            self.frame(at(1.2, marker=0))
        self.tracker.handle_command({"eventType": "LID_OPENED", "sessionId": "SESSION-LT", "parcelRelease": True,
                                     "releaseMaxHeightM": 0.5, "releaseHeightTimeoutS": 180})

    def test_lid_test_descends_then_turns_the_servo_like_a_real_order(self):
        self.open_lid_test()
        self.assertEqual(self.tracker.state, delivery.DESCENDING)
        self.assertFalse(self.tracker.claim_release())
        for _ in range(3):
            self.frame(at(0.4, marker=0))
        self.assertEqual(self.tracker.state, delivery.RELEASING)
        self.assertTrue(self.tracker.claim_release(), "thử nắp không quay servo")
        self.tracker.release_finished(True, 1)
        report = self.tracker.due_drop_report()
        self.assertEqual(report["eventType"], "DROP_PHASE_COMPLETED")
        self.assertEqual(report["sessionId"], "SESSION-LT")
        self.assertIsNone(report["orderId"])

        self.tracker.handle_command({"eventType": "LID_CLOSING", "sessionId": "SESSION-LT"})
        self.assertIsNone(self.tracker.due_drop_report(), "vẫn gửi lại báo cáo sau khi hệ thống đã nhận")
        self.tracker.handle_command({"eventType": "LID_TEST_DONE", "sessionId": "SESSION-LT"})
        self.assertEqual(self.tracker.state, delivery.NO_TARGET)

    def test_lid_test_done_clears_the_target_after_a_release_failure(self):
        self.open_lid_test()
        self.clock.now += 181
        self.tracker.tick()
        self.assertEqual(self.tracker.state, delivery.RELEASE_FAILED)
        self.assertEqual(self.tracker.due_drop_report()["eventType"], "PARCEL_RELEASE_FAILED")
        self.tracker.handle_command({"eventType": "LID_CLOSING", "sessionId": "SESSION-LT"})
        self.tracker.handle_command({"eventType": "LID_TEST_DONE", "sessionId": "SESSION-LT"})
        self.assertEqual(self.tracker.state, delivery.NO_TARGET, "drone kẹt ở RELEASE_FAILED sau lượt thử nắp")
        self.assertIsNone(self.tracker.due_drop_report())


class ArucoTelemetryTest(unittest.TestCase):
    def test_aruco_group_is_added_only_when_given(self):
        snapshot = {"serial_open": False, "heartbeat_age_ms": None, "warnings": [],
                    "groups": {name: ({}, None) for name in
                               ("position", "gps", "battery", "velocity", "flight", "landed")}}
        without = build_payload(snapshot, "D1", 1, 5, 5)
        self.assertNotIn("aruco", without)
        aruco = {"visible": True, "markerId": 23, "heightM": 0.42, "releaseMaxHeightM": 0.5, "heightOk": True}
        self.assertEqual(build_payload(snapshot, "D1", 1, 5, 5, aruco=aruco)["aruco"], aruco)


if __name__ == "__main__":
    unittest.main()
