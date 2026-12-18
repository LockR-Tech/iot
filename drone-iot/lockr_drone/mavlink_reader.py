"""Đọc MAVLink từ autopilot trên luồng nền: tự mở lại cổng, tự yêu cầu lại tần suất message.

CHỈ ĐỌC. Thứ duy nhất gửi xuống autopilot là MAV_CMD_SET_MESSAGE_INTERVAL (xin tần suất
message). Không gửi heartbeat kiểu trạm mặt đất — để Pi tắt đi không kích hoạt GCS failsafe —
và không có lệnh arm, đổi mode, servo hay nhiệm vụ nào ở đây.
"""
import glob
import logging
import os
import threading
import time

from pymavlink import mavutil

from .state import DroneState

log = logging.getLogger("mavlink")

# Message cần cho telemetry. HEARTBEAT autopilot tự gửi 1 Hz.
WANTED = (
    "GLOBAL_POSITION_INT", "GPS_RAW_INT", "SYS_STATUS", "VFR_HUD", "EXTENDED_SYS_STATE",
)
# F1-G29 — hộp đen xin thêm (nếu autopilot không hỗ trợ message nào thì bỏ qua, không xin lại):
# nhanh = tư thế, vị trí, tốc độ theo BLACKBOX_RATE_HZ; chậm = sức khoẻ EKF, rung, đầu ra động cơ, RC, pin.
BLACKBOX_FAST = ("ATTITUDE", "GLOBAL_POSITION_INT", "VFR_HUD")
BLACKBOX_SLOW = {
    "EKF_STATUS_REPORT": 1, "VIBRATION": 1, "BATTERY_STATUS": 1, "MISSION_CURRENT": 1,
    "SERVO_OUTPUT_RAW": 2, "RC_CHANNELS": 2, "NAV_CONTROLLER_OUTPUT": 2,
    "RAW_IMU": 2, "SCALED_PRESSURE": 2, "ESC_TELEMETRY_1_TO_4": 2, "RAW_RPM": 2,
}
# Cổng mở mà không có byte nào trong ngần này giây ⇒ đóng và mở lại.
SILENCE_REOPEN_S = 10
# Đã xin tần suất mà message vẫn không về ⇒ xin lại sau ngần này giây.
REREQUEST_AFTER_S = 5
RECONNECT_DELAYS_S = (1, 2, 5, 10)


def message_rates(rate_hz: float, blackbox_rate_hz: float | None = None) -> dict[str, float]:
    """Tần suất (Hz) xin cho từng message. Có hộp đen ⇒ xin thêm và tăng nhịp nhóm nhanh (không giảm nhịp nào)."""
    rates = {name: rate_hz for name in WANTED}
    if blackbox_rate_hz:
        for name in BLACKBOX_FAST:
            rates[name] = max(rates.get(name, 0), blackbox_rate_hz)
        for name, hz in BLACKBOX_SLOW.items():
            rates[name] = max(rates.get(name, 0), hz)
    return rates


class MavlinkReader(threading.Thread):
    def __init__(self, state: DroneState, port: str, baud: int, rate_hz: float,
                 recorder=None, blackbox_rate_hz: float | None = None):
        super().__init__(name="mavlink-reader", daemon=True)
        self.state = state
        self.port = port
        self.baud = baud
        self.rate_hz = rate_hz
        # F1-G29 — FlightRecorder (blackbox.py): nhận MỌI bản tin để ghi hộp đen; None = tắt.
        self.recorder = recorder
        self.rates = message_rates(rate_hz, blackbox_rate_hz if recorder is not None else None)
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def _resolve_port(self) -> str:
        """Ưu tiên cổng cấu hình; nếu đổi mạch Pixhawk khác serial ID thì tự dò trong /dev/serial/by-id."""
        if self.port and os.path.exists(self.port):
            return self.port
        candidates = sorted(
            glob.glob("/dev/serial/by-id/usb-*Pixhawk*-if00")
            + glob.glob("/dev/serial/by-id/usb-*ArduPilot*-if00")
            + glob.glob("/dev/serial/by-id/usb-*Holybro*-if00")
        )
        if candidates:
            return candidates[0]
        if os.path.exists("/dev/ttyACM0"):
            return "/dev/ttyACM0"
        return self.port

    def run(self) -> None:
        attempt = 0
        while not self._stop_event.is_set():
            link = None
            active_port = self._resolve_port()
            try:
                if active_port != self.port:
                    log.info("Cổng cấu hình %s không tồn tại, tự động dùng cổng Pixhawk thực tế: %s", self.port, active_port)
                # Thành phần "máy tính đi kèm" trên chính drone, không giả làm trạm mặt đất.
                link = mavutil.mavlink_connection(
                    active_port, baud=self.baud,
                    source_system=1, source_component=mavutil.mavlink.MAV_COMP_ID_ONBOARD_COMPUTER,
                )
                self.state.set_serial_open(True)
                log.info("Đã mở cổng %s", active_port)
                attempt = 0
                self._read(link)
            except Exception as error:  # cổng bị rút, không có quyền, thiết bị chưa lên…
                log.warning("Mất cổng MAVLink %s: %s", active_port, error)
            finally:
                self.state.set_serial_open(False)
                if link is not None:
                    try:
                        link.close()
                    except Exception:
                        pass
            delay = RECONNECT_DELAYS_S[min(attempt, len(RECONNECT_DELAYS_S) - 1)]
            attempt += 1
            self._stop_event.wait(delay)

    def _read(self, link) -> None:
        target = None           # (sysid, compid) của autopilot
        requested_at = None
        last_seen = {}          # message → time.monotonic() lần nhận gần nhất
        last_byte_at = time.monotonic()
        last_heartbeat_at = None

        while not self._stop_event.is_set():
            msg = link.recv_match(blocking=True, timeout=1)
            now = time.monotonic()
            if msg is None:
                if now - last_byte_at > SILENCE_REOPEN_S:
                    raise TimeoutError(f"không có dữ liệu trong {SILENCE_REOPEN_S} s")
                continue
            kind = msg.get_type()
            if kind == "BAD_DATA":
                continue
            last_byte_at = now

            if kind == "HEARTBEAT":
                # Bỏ heartbeat của trạm mặt đất, gimbal, thiết bị phụ (hộp đen vẫn ghi nguyên byte).
                if (msg.autopilot == mavutil.mavlink.MAV_AUTOPILOT_INVALID
                        or msg.type == mavutil.mavlink.MAV_TYPE_GCS):
                    self._record(msg, autopilot=False)
                    continue
                source = (msg.get_srcSystem(), msg.get_srcComponent())
                # Autopilot vừa xuất hiện, đổi id, hoặc im một lúc rồi có lại (khởi động lại):
                # tần suất đã xin trước đó mất, phải xin lại.
                returned = last_heartbeat_at is not None and now - last_heartbeat_at > REREQUEST_AFTER_S
                if source != target or returned:
                    target = source
                    log.info("Autopilot sysid=%d compid=%d — xin tần suất message", *target)
                    self._request_rates(link, target)
                    requested_at = now
                last_heartbeat_at = now
                mode = mavutil.mode_string_v10(msg)
                self.state.apply(msg, mode=mode)
                self._record(msg, autopilot=True, mode=mode)
            elif target is not None and msg.get_srcSystem() == target[0]:
                last_seen[kind] = now
                self.state.apply(msg)
                self._record(msg, autopilot=True)
            else:
                self._record(msg, autopilot=False)

            if target is not None and requested_at is not None and now - requested_at > REREQUEST_AFTER_S:
                missing = [name for name in WANTED if now - last_seen.get(name, 0) > REREQUEST_AFTER_S]
                if missing:
                    log.info("Chưa thấy %s — xin lại tần suất", ", ".join(missing))
                    self._request_rates(link, target, missing)
                requested_at = now

    def _record(self, msg, autopilot: bool, mode: str | None = None) -> None:
        """Hộp đen lỗi (thẻ đầy, hỏng file…) không được làm gián đoạn telemetry."""
        if self.recorder is None:
            return
        try:
            self.recorder.on_message(msg, autopilot=autopilot, mode=mode)
        except Exception as error:
            log.debug("Hộp đen bỏ một bản tin: %s", error)

    def _request_rates(self, link, target, names=None) -> None:
        for name in (self.rates if names is None else names):
            message_id = getattr(mavutil.mavlink, f"MAVLINK_MSG_ID_{name}", None)
            if message_id is None:
                continue
            interval_us = int(1_000_000 / self.rates.get(name, self.rate_hz))
            link.mav.command_long_send(
                target[0], target[1],
                mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL, 0,
                message_id, interval_us, 0, 0, 0, 0, 0,
            )
