"""Lệnh nắp trượt của luồng drone: `cabinet/{id}/command/open|close` có `lid: true`.

    Backend gửi {commandId, boxId, lid: true, action, issuedAt, expiresAt?}; Pi trả
    `.../result` hai lần: ACCEPTED (đã nhận, nắp đang chạy) rồi SUCCESS/FAILED.

    uv run python -m unittest tests.test_drone_lid_commands -v
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config.settings import settings
from hardware.gpio_locker import GpioLockerManager
from hardware.gpio_pins import FakePins
from hardware.lid_controller import LidController
from infracstructure.cabinet_state import CabinetState
from services.locker_service import LockerService
from tests.test_mqtt_contract import DOORS, RELAYS, FakeMqtt

PUL, DIR, HOME, END = 18, 27, 17, 10


def make_lid(pins):
    return LidController(pins, pul_pin=PUL, dir_pin=DIR, home_pin=HOME, end_pin=END,
                         steps_per_sec=50_000, start_steps_per_sec=50_000, ramp_steps=0,
                         max_steps=400, pulse_us=0, steps_per_rev=100).start()


class DroneLidCommandTest(unittest.TestCase):
    def setUp(self):
        self.patches = [mock.patch.object(settings, "REQUIRE_DOOR_SENSOR", False),
                        mock.patch.object(settings, "LID_BYPASS_PHYSICAL_MOTION", False),
                        mock.patch.object(settings, "LID_REQUIRE_LIMIT_SWITCH", False)]
        for p in self.patches:
            p.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.mqtt = FakeMqtt()
        self.state = CabinetState(state_path=os.path.join(self.tmp.name, "s.json"), fallback_locker_id="7")
        self.door_pins = FakePins()
        self.locker = GpioLockerManager(self.door_pins, RELAYS, DOORS, unlock_ms=5, settle_ms=5,
                                        close_wait_ms=1, poll_ms=10_000, debounce_ms=50).start()
        self.lid_pins = FakePins()
        self.lid = make_lid(self.lid_pins)
        self.service = LockerService(self.mqtt, None, serial_manager=self.locker,
                                     cabinet_state=self.state, lids={1: self.lid})

    def tearDown(self):
        self.service.shutdown()
        self.locker.close()
        self.tmp.cleanup()
        for p in self.patches:
            p.stop()

    # ─── helpers ───

    def send(self, action, command_id, **extra):
        payload = {"commandId": command_id, "boxId": 41, "slotIndex": 1, "action": action.upper(),
                   "lid": True, "source": "DRONE_DELIVERY"}
        payload.update(extra)
        self.service.handle_incoming_message(f"cabinet/7/command/{action}", json.dumps(payload))
        self.service._executor.submit(lambda: None).result(timeout=10)

    def results(self, action, command_id):
        return [r for r in self.mqtt.on(f"cabinet/7/command/{action}/result") if r["commandId"] == command_id]

    def motor_pulses(self):
        return sum(1 for pin, high in self.lid_pins.history if pin == PUL and high)

    def relay_pulses(self):
        return [pin for pin, high in self.door_pins.history if high]

    @staticmethod
    def in_seconds(seconds):
        return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()

    # ─── 1. đúng lệnh ⇒ nhận lệnh rồi trượt nắp thật ───

    def test_open_is_acknowledged_then_runs_the_real_lid_motor(self):
        self.send("open", "drone-1", expiresAt=self.in_seconds(60))

        first, last = self.results("open", "drone-1")
        self.assertEqual(first["status"], "ACCEPTED")
        self.assertEqual(first["hwState"], "MOVING")
        self.assertEqual(last["status"], "SUCCESS")
        self.assertEqual(last["hwState"], "OPEN")
        self.assertGreater(self.motor_pulses(), 0, "phải trượt nắp thật")
        self.assertEqual(self.relay_pulses(), [], "lệnh nắp drone không được kích relay cửa ô")

    def test_without_limit_switch_the_open_is_reported_as_unconfirmed(self):
        self.send("open", "drone-2")

        last = self.results("open", "drone-2")[-1]
        self.assertEqual(last["status"], "SUCCESS")
        self.assertEqual(last["lidConfirmation"], "STEP_COUNT")
        self.assertIn("chưa có công tắc hành trình", last["errorMessage"])

    def test_full_step_count_run_is_remembered_so_the_next_open_does_not_push_the_lid_again(self):
        # Chưa có công tắc hành trình: chạy hết số vòng giới hạn = tới đích (hết ray), không để FAULT.
        self.send("open", "drone-full-1")
        self.assertEqual(self.lid.status()["state"], "OPEN")
        pulses = self.motor_pulses()

        self.send("open", "drone-full-2")          # lệnh mở khác khi nắp đã mở hết
        self.assertEqual(self.motor_pulses(), pulses, "nắp đã mở hết mà vẫn đẩy thêm một lượt")
        self.assertTrue(self.results("open", "drone-full-2")[-1].get("alreadyInPosition"))

        self.send("close", "drone-full-3")         # đóng vẫn chạy thật, rồi ghi nhận đã đóng
        self.assertGreater(self.motor_pulses(), pulses)
        self.assertEqual(self.results("close", "drone-full-3")[-1]["hwState"], "CLOSED")
        self.assertEqual(self.lid.status()["state"], "CLOSED")

    def test_position_tracked_lid_slides_only_the_missing_travel_then_closes_fully(self):
        # Tủ CAB-TU01: không công tắc, Pi đếm bước. Bàn trượt cách gốc 1 vòng (ray 4 vòng trong test).
        lid = LidController(self.lid_pins, pul_pin=PUL, dir_pin=DIR, home_pin=HOME, end_pin=END,
                            steps_per_sec=50_000, start_steps_per_sec=50_000, ramp_steps=0,
                            max_steps=400, pulse_us=0, steps_per_rev=100, position_travel=True,
                            step_active_low=False)
        self.service.lids = {1: lid}
        self.lid.shutdown()
        lid.start()
        lid.set_position(1)
        before = self.motor_pulses()

        self.send("open", "track-1")
        opened = self.results("open", "track-1")[-1]
        self.assertEqual(opened["status"], "SUCCESS")
        self.assertEqual(opened["revolutions"], 3, "chỉ chạy 3 vòng còn thiếu tới cuối ray")
        self.assertEqual(self.motor_pulses() - before, 300)

        self.send("open", "track-2")               # lệnh mở khác khi nắp đã mở hết: không chạy motor
        self.assertTrue(self.results("open", "track-2")[-1].get("alreadyInPosition"))
        self.assertEqual(self.motor_pulses() - before, 300)

        self.send("close", "track-3")
        closed = self.results("close", "track-3")[-1]
        self.assertEqual((closed["status"], closed["hwState"], closed["revolutions"]), ("SUCCESS", "CLOSED", 4))
        lid.shutdown()

    def test_limit_switch_reached_is_reported_as_confirmed(self):
        # Công tắc cuối hành trình đã chạm (mức thấp, active-low) ⇒ xác nhận bằng công tắc.
        self.lid_pins.levels[END] = False
        self.send("open", "drone-3")

        last = self.results("open", "drone-3")[-1]
        self.assertEqual(last["status"], "SUCCESS")
        self.assertEqual(last["lidConfirmation"], "LIMIT_SWITCH")

    # ─── 4. mất ACK rồi backend gửi lại cùng commandId ⇒ không chạy motor lần hai ───

    def test_retry_with_the_same_command_id_does_not_run_the_motor_again(self):
        self.send("open", "drone-4")
        pulses = self.motor_pulses()
        self.lid.state = self.lid.state.__class__("UNKNOWN")   # kể cả khi trạng thái nắp không rõ

        self.send("open", "drone-4")

        self.assertEqual(self.motor_pulses(), pulses)
        replay = self.results("open", "drone-4")[-1]
        self.assertEqual(replay["status"], "SUCCESS")
        self.assertTrue(replay["duplicate"])

    # ─── 4b. nhớ lệnh qua khởi động lại tiến trình (nhật ký trên đĩa) ───

    def restarted_service(self, journal):
        """Tiến trình mới đọc cùng nhật ký lệnh (như lockr-controller chạy lại sau mất điện / cập nhật)."""
        self.service.shutdown()
        self.service = LockerService(self.mqtt, None, serial_manager=self.locker, cabinet_state=self.state,
                                     lids={1: self.lid}, command_journal_file=journal)
        return self.service

    def test_command_resent_after_a_restart_does_not_run_the_motor_again(self):
        journal = os.path.join(self.tmp.name, "command_journal.json")
        self.restarted_service(journal)
        self.send("open", "drone-r1")
        pulses = self.motor_pulses()

        self.restarted_service(journal)
        self.send("open", "drone-r1")

        self.assertEqual(self.motor_pulses(), pulses)
        replay = self.results("open", "drone-r1")[-1]
        self.assertEqual(replay["status"], "SUCCESS")
        self.assertTrue(replay["duplicate"])

    def test_after_a_restart_with_unknown_position_the_resent_command_fails_instead_of_moving(self):
        journal = os.path.join(self.tmp.name, "command_journal.json")
        self.restarted_service(journal)
        self.send("open", "drone-r2")
        pulses = self.motor_pulses()
        self.lid.set_position(None)                     # mất điện lúc chạy / nắp bị đẩy tay

        self.restarted_service(journal)
        self.send("open", "drone-r2", expiresAt=self.in_seconds(60))

        self.assertEqual(self.motor_pulses(), pulses)
        last = self.results("open", "drone-r2")[-1]
        self.assertEqual(last["status"], "FAILED")
        self.assertEqual(last["errorCode"], "POSITION_UNKNOWN")
        self.assertTrue(last["duplicate"])

    def test_command_interrupted_by_a_restart_is_not_run_again(self):
        journal = os.path.join(self.tmp.name, "command_journal.json")
        from services.command_journal import CommandJournal
        CommandJournal(journal, 3600).claim("7|open|drone-r3")   # đã ghi "đang chạy", tiến trình dừng giữa chừng

        self.restarted_service(journal)
        self.send("open", "drone-r3", expiresAt=self.in_seconds(60))

        self.assertEqual(self.motor_pulses(), 0)
        self.assertEqual(self.results("open", "drone-r3")[-1]["errorCode"], "POSITION_UNKNOWN")

    def test_customer_door_command_resent_opens_the_lock_once(self):
        journal = os.path.join(self.tmp.name, "command_journal.json")
        self.restarted_service(journal)
        door = {"commandId": "door-1", "boxId": 41, "slotIndex": 1, "action": "OPEN"}
        for _ in range(5):
            self.service.handle_incoming_message("cabinet/7/command/open", json.dumps(door))
        self.service._executor.submit(lambda: None).result(timeout=10)
        self.assertEqual(len(self.relay_pulses()), 1)

        self.restarted_service(journal)
        self.service.handle_incoming_message("cabinet/7/command/open", json.dumps(door))
        self.service._executor.submit(lambda: None).result(timeout=10)

        self.assertEqual(len(self.relay_pulses()), 1)
        results = self.results("open", "door-1")
        self.assertEqual(len(results), 6)
        self.assertEqual({r["status"] for r in results}, {"SUCCESS"})
        self.assertTrue(all(r.get("duplicate") for r in results[1:]))

    def test_unreadable_journal_starts_empty(self):
        journal = os.path.join(self.tmp.name, "command_journal.json")
        with open(journal, "w", encoding="utf-8") as f:
            f.write("{không phải json")
        self.restarted_service(journal)
        self.send("open", "drone-r4")
        self.assertEqual(self.results("open", "drone-r4")[-1]["status"], "SUCCESS")

    # ─── 5. nắp đã mở ⇒ lệnh mới không kích motor ───

    def test_lid_already_open_does_not_trigger_the_motor(self):
        self.lid_pins.levels[END] = False
        self.send("open", "drone-5a")
        pulses = self.motor_pulses()

        self.send("open", "drone-5b")

        self.assertEqual(self.motor_pulses(), pulses)
        last = self.results("open", "drone-5b")[-1]
        self.assertEqual(last["status"], "SUCCESS")
        self.assertTrue(last["alreadyInPosition"])
        self.assertEqual(len(self.results("open", "drone-5b")), 1, "không báo ACCEPTED khi không chạy motor")

    # ─── 6. lệnh hết hạn / lỗi ⇒ trạng thái đúng ───

    def test_expired_open_command_is_dropped_without_moving_the_lid(self):
        self.send("open", "drone-6", expiresAt=self.in_seconds(-5))

        (only,) = self.results("open", "drone-6")
        self.assertEqual(only["status"], "FAILED")
        self.assertEqual(only["errorCode"], "COMMAND_EXPIRED")
        self.assertEqual(self.motor_pulses(), 0)

    def test_expiry_in_the_backend_format_is_understood(self):
        # Backend gửi Instant.toString() cắt về mili giây, ví dụ 2026-10-24T12:35:09.762Z.
        future = (datetime.now(timezone.utc) + timedelta(seconds=60)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        self.send("open", "drone-6e", expiresAt=future)
        self.assertEqual(self.results("open", "drone-6e")[-1]["status"], "SUCCESS")

    def test_unreadable_expiry_is_treated_as_expired(self):
        self.send("open", "drone-6b", expiresAt="không-phải-thời-gian")

        self.assertEqual(self.results("open", "drone-6b")[-1]["errorCode"], "COMMAND_EXPIRED")
        self.assertEqual(self.motor_pulses(), 0)

    def test_required_limit_switch_turns_an_unconfirmed_open_into_a_failure(self):
        with mock.patch.object(settings, "LID_REQUIRE_LIMIT_SWITCH", True):
            self.send("open", "drone-6c")

        last = self.results("open", "drone-6c")[-1]
        self.assertEqual(last["status"], "FAILED")
        self.assertEqual(last["errorCode"], "LIMIT_NOT_REACHED")

    def test_required_switch_rejects_stale_open_state_without_sensor_confirmation(self):
        self.lid.state = self.lid.state.__class__("OPEN")
        with mock.patch.object(settings, "LID_REQUIRE_LIMIT_SWITCH", True):
            self.send("open", "drone-stale-open")

        (result,) = self.results("open", "drone-stale-open")
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["errorCode"], "LIMIT_NOT_REACHED")
        self.assertEqual(self.motor_pulses(), 0)

    def test_old_bypass_flag_no_longer_fakes_the_drone_lid(self):
        # Lệnh nắp drone chạy y như "Mở hết" ở trang Điều khiển tủ — cờ giả lập cũ không chặn motor nữa.
        with mock.patch.object(settings, "LID_BYPASS_PHYSICAL_MOTION", True):
            self.send("open", "drone-6d")

        last = self.results("open", "drone-6d")[-1]
        self.assertEqual(last["status"], "SUCCESS")
        self.assertNotEqual(last["lidConfirmation"], "BYPASS")
        self.assertGreater(self.motor_pulses(), 0)

    def test_close_retry_is_idempotent_too_and_close_ignores_expiry(self):
        self.send("open", "drone-7-open")
        self.send("close", "drone-7-close", expiresAt=self.in_seconds(-5))   # đóng nắp không bị chặn vì hạn
        pulses = self.motor_pulses()
        closed = self.results("close", "drone-7-close")[-1]
        self.assertEqual(closed["status"], "SUCCESS")
        self.assertEqual(closed["hwState"], "CLOSED")

        self.send("close", "drone-7-close")

        self.assertEqual(self.motor_pulses(), pulses)
        self.assertTrue(self.results("close", "drone-7-close")[-1]["duplicate"])


if __name__ == "__main__":
    unittest.main()
