"""Hộp đen chuyến bay của drone (F1-G29) — ghi ngay trên Pi, không cần mạng.

Mỗi lần autopilot ARM là một chuyến bay (một phiên). Trong phiên, Pi ghi xuống thẻ nhớ:

  • flight.tlog   mọi bản tin MAVLink nhận được, nguyên byte, kèm mốc thời gian (định dạng .tlog chuẩn: 8 byte
                  big-endian micro giây UNIX + gói MAVLink) — mở thẳng bằng Mission Planner / UAV Log Viewer.
                  Có cả `PRE_ROLL_S` giây trước lúc arm để thấy tình trạng ngay trước khi cất cánh.
  • events.jsonl  sự kiện: arm/disarm, đổi chế độ bay, cất/hạ cánh, GPS mất/có lại, pin xuống ngưỡng, cảnh báo
                  của autopilot (STATUSTEXT), nghiêng bất thường, mất/có lại autopilot, mất/có lại MQTT, các mốc
                  giao hàng (nhiệm vụ, ArUco, mở nắp, nhả hàng).
  • track.jsonl   đường bay rút gọn mỗi giây một điểm (toạ độ, độ cao, tốc độ, hướng, pin, chế độ) để vẽ lại.

Ghi liên tục (flush mỗi nhịp `tick`, fsync mỗi `FSYNC_EVERY_S` giây): mất mạng giữa chuyến không mất gì, mất điện
chỉ mất vài giây cuối.

Phiên đóng khi: disarm rồi thêm `POST_ROLL_S` giây · mất autopilot quá `AUTOPILOT_LOST_CLOSE_S` giây · Pi khởi
động lại giữa phiên (lần chạy sau đóng phiên dở với endReason INTERRUPTED, tóm tắt dựng lại từ chính file .tlog).
Đóng = nén gzip, tính SHA-256 từng file, viết manifest.json (tóm tắt chuyến bay) rồi chuyển sang outbox/ chờ
tải lên (flight_log_uploader.py).

Thư mục gốc (BLACKBOX_DIR):  active/<phiên>/ → outbox/<phiên>/ → uploaded/<phiên>/ (hoặc rejected/<phiên>/).

Hộp đen CHỈ ĐỌC autopilot như mavlink_reader: không gửi lệnh nào xuống Pixhawk.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import math
import os
import shutil
import struct
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from lockr_drone import battery
from lockr_drone.state import ARMED_FLAG, LANDED_STATES, SEVERITIES, SYSTEM_STATES

log = logging.getLogger("blackbox")

RECORDER_VERSION = 1
MANIFEST_SCHEMA_VERSION = 1

PRE_ROLL_S = 30.0
POST_ROLL_S = 10.0
AUTOPILOT_TIMEOUT_S = 5.0
AUTOPILOT_LOST_CLOSE_S = 120.0
FSYNC_EVERY_S = 5.0
TRACK_INTERVAL_S = 1.0
# Nghiêng quá ngần này độ khi đang arm ⇒ sự kiện ATTITUDE_EXTREME (lật, va chạm, mất ổn định).
EXTREME_TILT_DEG = 60.0
EXTREME_TILT_REPEAT_S = 10.0
# Gia tốc tổng >= ngưỡng này (m/s², ~3.5G) khi đang arm ⇒ nghi ngờ va chạm mạnh (IMPACT_DETECTED).
IMPACT_ACCEL_MS2 = 34.3
IMPACT_REPEAT_S = 10.0
# Ngưỡng pin (%): xuống dưới mỗi ngưỡng ghi một sự kiện; ngưỡng cuối là CRITICAL.
BATTERY_THRESHOLDS = (30, 20, 10)
BATTERY_HYSTERESIS = 5
# Chỉ cộng quãng đường khi drone đang bay, hoặc chạy nhanh hơn ngần này (GPS rung tại chỗ không tính).
MOVING_SPEED_MS = 1.0

INFO = "INFO"
WARNING = "WARNING"
CRITICAL = "CRITICAL"

# MAVLink HEARTBEAT: autopilot INVALID (8) = không phải autopilot; type GCS (6) = trạm mặt đất.
_MAV_AUTOPILOT_INVALID = 8
_MAV_TYPE_GCS = 6
_CRITICAL_SYSTEM_STATES = {"CRITICAL", "EMERGENCY", "FLIGHT_TERMINATION"}

ACTIVE = "active"
OUTBOX = "outbox"
UPLOADED = "uploaded"
REJECTED = "rejected"

TLOG = "flight.tlog"
EVENTS = "events.jsonl"
TRACK = "track.jsonl"
STATE = "state.json"
MANIFEST = "manifest.json"
FILES = {"tlog": TLOG, "events": EVENTS, "track": TRACK}


def iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def tlog_record(ts: float, raw: bytes) -> bytes:
    """Một bản ghi .tlog: mốc thời gian (µs UNIX, big-endian) + gói MAVLink nguyên byte."""
    return struct.pack(">Q", int(ts * 1_000_000)) + bytes(raw)


def _mode_of(msg) -> Optional[str]:
    try:
        from pymavlink import mavutil
        return mavutil.mode_string_v10(msg)
    except Exception:
        return None


def _is_autopilot_heartbeat(msg) -> bool:
    return msg.get_type() == "HEARTBEAT" and msg.autopilot != _MAV_AUTOPILOT_INVALID and msg.type != _MAV_TYPE_GCS


class FlightSummary:
    """Tóm tắt một chuyến bay, dựng từ các bản tin của autopilot theo thứ tự thời gian.

    Dùng chung cho lúc bay (bản tin trực tiếp) và lúc khôi phục (đọc lại file .tlog), nên hai đường ra cùng số.
    `on_track(point)` nhận từng điểm đường bay rút gọn (mỗi `track_interval_s` giây một điểm).
    """

    def __init__(self, battery_cells: int = 4, track_interval_s: float = TRACK_INTERVAL_S,
                 on_track: Optional[Callable[[dict], None]] = None):
        self.battery_cells = battery_cells
        self.track_interval_s = track_interval_s
        self.on_track = on_track
        self.message_count = 0
        self.first_ts: Optional[float] = None
        self.last_ts: Optional[float] = None
        self.armed_ts: Optional[float] = None
        self.disarmed_ts: Optional[float] = None
        self._armed = False
        self.modes: list[str] = []
        self._mode: Optional[str] = None
        self._landed: Optional[str] = None
        self._landed_since: Optional[float] = None
        self.airborne_s = 0.0
        self.max_alt_m: Optional[float] = None
        self.max_speed_ms: Optional[float] = None
        self.max_climb_ms: Optional[float] = None
        self.max_tilt_deg: Optional[float] = None
        self.distance_m = 0.0
        self.start_pos: Optional[tuple[float, float]] = None
        self.end_pos: Optional[tuple[float, float]] = None
        self._last_track_pos: Optional[tuple[float, float]] = None
        self._last_track_ts: Optional[float] = None
        self.track_points = 0
        self.battery_start: Optional[int] = None
        self.battery_end: Optional[int] = None
        self.battery_min: Optional[int] = None
        self.voltage_min: Optional[float] = None
        self.current_max: Optional[float] = None
        self.min_satellites: Optional[int] = None
        self._speed: Optional[float] = None
        self._airspeed: Optional[float] = None
        self._climb: Optional[float] = None
        self._alt: Optional[float] = None
        self._battery: Optional[int] = None
        self._voltage: Optional[float] = None
        self._current: Optional[float] = None
        self._roll_deg: Optional[float] = None
        self._pitch_deg: Optional[float] = None
        self._satellites: Optional[int] = None
        self._gps_fix_type: Optional[int] = None
        self._gps_hdop: Optional[float] = None
        self._motor_pwms: Optional[list[int]] = None
        self._motor_rpms: Optional[list[int]] = None
        self._esc_temp_c: Optional[float] = None
        self._esc_status: Optional[str] = None
        self._rc_channels: Optional[list[int]] = None
        self._rc_rssi: Optional[int] = None
        self._gyro: Optional[tuple[float, float, float]] = None
        self._accel: Optional[tuple[float, float, float]] = None
        self._pressure_hpa: Optional[float] = None
        self._baro_temp_c: Optional[float] = None

    def _airborne(self) -> bool:
        return self._landed in ("TAKEOFF", "IN_AIR", "LANDING")

    def _close_airborne(self, ts: float) -> None:
        if self._airborne() and self._landed_since is not None:
            self.airborne_s += max(0.0, ts - self._landed_since)

    def feed(self, ts: float, msg) -> None:
        kind = msg.get_type()
        self.message_count += 1
        if self.first_ts is None:
            self.first_ts = ts
        self.last_ts = ts
        if kind == "HEARTBEAT":
            armed = bool(msg.base_mode & ARMED_FLAG)
            if armed and not self._armed:
                if self.armed_ts is None:
                    self.armed_ts = ts
                self.disarmed_ts = None
            elif not armed and self._armed:
                self.disarmed_ts = ts
            self._armed = armed
            mode = _mode_of(msg)
            if mode:
                self._mode = mode
                # Chế độ lúc arm và mọi lần đổi sau đó (trước khi arm không tính).
                if self.armed_ts is not None and (not self.modes or self.modes[-1] != mode):
                    self.modes.append(mode)
        elif kind == "EXTENDED_SYS_STATE":
            landed = LANDED_STATES.get(msg.landed_state)
            if landed != self._landed:
                self._close_airborne(ts)
                self._landed = landed
                self._landed_since = ts
        elif kind == "GLOBAL_POSITION_INT":
            if msg.lat == 0 and msg.lon == 0:
                return
            lat, lng = msg.lat / 1e7, msg.lon / 1e7
            alt = round(msg.relative_alt / 1000, 2)
            self._alt = alt
            if self.armed_ts is not None:
                self.max_alt_m = alt if self.max_alt_m is None else max(self.max_alt_m, alt)
            if self.start_pos is None:
                self.start_pos = (lat, lng)
            self.end_pos = (lat, lng)
            if self._last_track_ts is None or ts - self._last_track_ts >= self.track_interval_s:
                moving = self._airborne() or (self._speed or 0) >= MOVING_SPEED_MS
                if self._last_track_pos is not None and moving:
                    self.distance_m += haversine_m(*self._last_track_pos, lat, lng)
                self._last_track_pos = (lat, lng)
                self._last_track_ts = ts
                self.track_points += 1
                if self.on_track is not None:
                    track_point = {
                        "t": round(ts, 3),
                        "lat": lat,
                        "lng": lng,
                        "altM": alt,
                        "headingDeg": None if msg.hdg == 65535 else msg.hdg / 100,
                        "speedMs": self._speed,
                        "airspeedMs": self._airspeed,
                        "climbMs": self._climb,
                        "rollDeg": self._roll_deg,
                        "pitchDeg": self._pitch_deg,
                        "battery": self._battery,
                        "voltageV": self._voltage,
                        "currentA": self._current,
                        "satellites": self._satellites,
                        "gpsFixType": self._gps_fix_type,
                        "gpsHdop": self._gps_hdop,
                        "motorPwms": self._motor_pwms,
                        "motorRpms": self._motor_rpms,
                        "escTempC": self._esc_temp_c,
                        "escStatus": self._esc_status,
                        "rcChannels": self._rc_channels,
                        "rcRssi": self._rc_rssi,
                        "gyroX": self._gyro[0] if self._gyro else None,
                        "gyroY": self._gyro[1] if self._gyro else None,
                        "gyroZ": self._gyro[2] if self._gyro else None,
                        "accelX": self._accel[0] if self._accel else None,
                        "accelY": self._accel[1] if self._accel else None,
                        "accelZ": self._accel[2] if self._accel else None,
                        "pressureHpa": self._pressure_hpa,
                        "baroTempC": self._baro_temp_c,
                        "mode": self._mode,
                        "landed": self._landed,
                        "armed": self._armed,
                        "dataSource": "REAL_DRONE",
                    }
                    self.on_track({k: v for k, v in track_point.items() if v is not None})
        elif kind == "VFR_HUD":
            self._speed = round(msg.groundspeed, 2)
            self._airspeed = round(getattr(msg, "airspeed", 0.0), 2)
            climb = round(msg.climb, 2)
            self._climb = climb
            if self.armed_ts is not None:
                self.max_speed_ms = self._speed if self.max_speed_ms is None else max(self.max_speed_ms, self._speed)
                self.max_climb_ms = climb if self.max_climb_ms is None else max(self.max_climb_ms, climb)
        elif kind == "SYS_STATUS":
            voltage = None if msg.voltage_battery == 65535 else round(msg.voltage_battery / 1000, 2)
            current = None if msg.current_battery < 0 else round(msg.current_battery / 100, 2)
            self._voltage = voltage
            self._current = current
            percent, _ = battery.resolve(
                None if msg.battery_remaining < 0 else msg.battery_remaining, voltage, self.battery_cells)
            if voltage is not None and voltage >= 1:
                self.voltage_min = voltage if self.voltage_min is None else min(self.voltage_min, voltage)
            if current is not None:
                self.current_max = current if self.current_max is None else max(self.current_max, current)
            if percent is not None:
                self._battery = percent
                if self.battery_start is None:
                    self.battery_start = percent
                self.battery_end = percent
                self.battery_min = percent if self.battery_min is None else min(self.battery_min, percent)
        elif kind == "ATTITUDE":
            roll = round(math.degrees(msg.roll), 1)
            pitch = round(math.degrees(msg.pitch), 1)
            self._roll_deg = roll
            self._pitch_deg = pitch
            if self._armed:
                tilt = max(abs(roll), abs(pitch))
                self.max_tilt_deg = tilt if self.max_tilt_deg is None else max(self.max_tilt_deg, tilt)
        elif kind == "GPS_RAW_INT":
            self._gps_fix_type = getattr(msg, "fix_type", None)
            eph = getattr(msg, "eph", 65535)
            if eph is not None and eph != 65535:
                self._gps_hdop = round(eph / 100.0, 2)
            if msg.satellites_visible != 255:
                sats = msg.satellites_visible
                self._satellites = sats
                if self._armed:
                    self.min_satellites = sats if self.min_satellites is None else min(self.min_satellites, sats)
        elif kind == "SERVO_OUTPUT_RAW":
            pwms = [int(getattr(msg, f"servo{i}_raw", 0)) for i in range(1, 5)]
            if any(p > 0 for p in pwms):
                self._motor_pwms = pwms
        elif kind == "ESC_TELEMETRY_1_TO_4":
            rpms = list(getattr(msg, "rpm", []) or [])
            if rpms:
                self._motor_rpms = [int(r) for r in rpms[:4]]
            temps = [t for t in (getattr(msg, "temperature", []) or []) if t is not None and t != 0]
            if temps:
                max_t = round(max(temps), 1)
                self._esc_temp_c = max_t
                self._esc_status = "OVERHEAT" if max_t >= 85 else "OK"
        elif kind == "RAW_RPM":
            rpm = getattr(msg, "frequency", None)
            if rpm is not None:
                self._motor_rpms = [int(round(rpm))]
        elif kind == "RC_CHANNELS":
            chans = [int(getattr(msg, f"chan{i}_raw", 0)) for i in range(1, 5)]
            if any(c > 0 for c in chans):
                self._rc_channels = chans
            rssi = getattr(msg, "rssi", 255)
            if rssi is not None and rssi != 255:
                self._rc_rssi = int(round(rssi * 100 / 254))
        elif kind == "RAW_IMU":
            # MAVLink RAW_IMU: xgyro/ygyro/zgyro in mrad/s, xacc/yacc/zacc in mG.
            self._gyro = (
                round(msg.xgyro / 1000.0, 3),
                round(msg.ygyro / 1000.0, 3),
                round(msg.zgyro / 1000.0, 3),
            )
            self._accel = (
                round(msg.xacc / 1000.0 * 9.80665, 2),
                round(msg.yacc / 1000.0 * 9.80665, 2),
                round(msg.zacc / 1000.0 * 9.80665, 2),
            )
        elif kind == "SCALED_PRESSURE":
            press = getattr(msg, "press_abs", None)
            if press is not None and press > 0:
                self._pressure_hpa = round(press, 2)
            temp = getattr(msg, "temperature", None)
            if temp is not None:
                self._baro_temp_c = round(temp / 100.0, 1)

    def to_dict(self, end_ts: Optional[float] = None) -> dict:
        end = end_ts if end_ts is not None else self.last_ts
        airborne = self.airborne_s
        if self._airborne() and self._landed_since is not None and end is not None:
            airborne += max(0.0, end - self._landed_since)
        flight_end = self.disarmed_ts if self.disarmed_ts is not None else end
        duration = None
        if self.armed_ts is not None and flight_end is not None:
            duration = round(max(0.0, flight_end - self.armed_ts), 1)
        return {
            "durationS": duration,
            "recordingS": None if self.first_ts is None or end is None else round(max(0.0, end - self.first_ts), 1),
            "airborneS": round(airborne, 1),
            "maxRelativeAltM": self.max_alt_m,
            "maxGroundSpeedMs": self.max_speed_ms,
            "maxClimbMs": self.max_climb_ms,
            "maxTiltDeg": self.max_tilt_deg,
            "distanceM": round(self.distance_m, 1),
            "batteryStartPercent": self.battery_start,
            "batteryEndPercent": self.battery_end,
            "batteryMinPercent": self.battery_min,
            "voltageMinV": self.voltage_min,
            "currentMaxA": self.current_max,
            "minSatellites": self.min_satellites,
            "startLat": self.start_pos[0] if self.start_pos else None,
            "startLng": self.start_pos[1] if self.start_pos else None,
            "endLat": self.end_pos[0] if self.end_pos else None,
            "endLng": self.end_pos[1] if self.end_pos else None,
            "modes": list(self.modes),
            "messageCount": self.message_count,
            "trackPoints": self.track_points,
        }


class _Session:
    def __init__(self, session_id: str, directory: Path, started_ts: float, summary: FlightSummary):
        self.id = session_id
        self.dir = directory
        self.started_ts = started_ts
        self.summary = summary
        self.disarmed_ts: Optional[float] = None
        self.missions: list[dict] = []
        self.tlog = open(directory / TLOG, "ab")
        self.events = open(directory / EVENTS, "a", encoding="utf-8")
        self.track = open(directory / TRACK, "a", encoding="utf-8")
        self.last_fsync = time.monotonic()

    def files(self):
        return (self.tlog, self.events, self.track)

    def flush(self, fsync: bool) -> None:
        for handle in self.files():
            handle.flush()
            if fsync:
                os.fsync(handle.fileno())

    def close(self) -> None:
        for handle in self.files():
            try:
                handle.flush()
                os.fsync(handle.fileno())
            except (OSError, ValueError):
                pass
            handle.close()


class FlightRecorder:
    """Nhận mọi bản tin MAVLink (từ luồng mavlink_reader) và sự kiện (từ main.py), ghi thành phiên bay."""

    def __init__(self, root: Path | str, drone_id: str, battery_cells: int = 4,
                 pre_roll_s: float = PRE_ROLL_S, post_roll_s: float = POST_ROLL_S,
                 autopilot_timeout_s: float = AUTOPILOT_TIMEOUT_S,
                 autopilot_lost_close_s: float = AUTOPILOT_LOST_CLOSE_S,
                 clock: Callable[[], float] = time.time, monotonic: Callable[[], float] = time.monotonic):
        self.root = Path(root)
        self.drone_id = drone_id
        self.battery_cells = battery_cells
        self.pre_roll_s = pre_roll_s
        self.post_roll_s = post_roll_s
        self.autopilot_timeout_s = autopilot_timeout_s
        self.autopilot_lost_close_s = autopilot_lost_close_s
        self._clock = clock
        self._mono = monotonic
        self._lock = threading.RLock()
        self._pre: deque = deque()          # (ts, bản ghi tlog, msg nếu là của autopilot)
        self._pre_events: deque = deque()   # sự kiện trước khi có phiên
        self._session: Optional[_Session] = None
        self._armed = False
        self._mode: Optional[str] = None
        self._landed: Optional[str] = None
        self._system_status: Optional[str] = None
        self._gps_ok: Optional[bool] = None
        self._battery_level: Optional[int] = None   # số ngưỡng pin đã xuống dưới
        self._battery_percent: Optional[int] = None
        self._last_tilt_event: Optional[float] = None
        self._last_impact_event: Optional[float] = None
        self._rc_ok: Optional[bool] = None
        self._last_heartbeat_mono: Optional[float] = None
        self._autopilot_lost_since: Optional[float] = None
        self._mission: tuple[Optional[int], Optional[int]] = (None, None)
        self.on_closed: Optional[Callable[[Path], None]] = None
        for name in (ACTIVE, OUTBOX, UPLOADED, REJECTED):
            (self.root / name).mkdir(parents=True, exist_ok=True)

    # ─── trạng thái ───

    @property
    def recording(self) -> bool:
        with self._lock:
            return self._session is not None

    @property
    def session_id(self) -> Optional[str]:
        with self._lock:
            return self._session.id if self._session else None

    # ─── bản tin MAVLink (luồng mavlink-reader) ───

    def on_message(self, msg, autopilot: bool, mode: Optional[str] = None) -> None:
        """Mọi bản tin nhận được trên cổng (trừ BAD_DATA). `autopilot` = bản tin của chính autopilot."""
        try:
            raw = msg.get_msgbuf()
        except Exception:
            return
        if not raw:
            return
        ts = getattr(msg, "_timestamp", None) or self._clock()
        record = tlog_record(ts, raw)
        with self._lock:
            session = self._session
            if session is not None:
                session.tlog.write(record)
                if autopilot:
                    session.summary.feed(ts, msg)
            else:
                self._pre.append((ts, record, msg if autopilot else None))
                while self._pre and ts - self._pre[0][0] > self.pre_roll_s:
                    self._pre.popleft()
            if autopilot:
                self._detect(ts, msg, mode)

    def _detect(self, ts: float, msg, mode: Optional[str]) -> None:
        kind = msg.get_type()
        if kind == "HEARTBEAT":
            self._last_heartbeat_mono = self._mono()
            if self._autopilot_lost_since is not None:
                lost_s = round(self._mono() - self._autopilot_lost_since, 1)
                self._autopilot_lost_since = None
                self._event(ts, "AUTOPILOT_RESTORED", INFO, f"Có lại tín hiệu autopilot sau {lost_s} giây",
                            {"lostSeconds": lost_s})
            armed = bool(msg.base_mode & ARMED_FLAG)
            mode = mode or _mode_of(msg)
            if armed and not self._armed:
                if self._session is None:
                    self._open(ts)
                self._session.disarmed_ts = None
                self._armed = True
                self._event(ts, "ARMED", INFO, f"Drone arm (chế độ {mode})",
                            {"mode": mode, "batteryPercent": self._battery_percent})
            elif not armed and self._armed:
                self._armed = False
                if self._session is not None:
                    self._session.disarmed_ts = ts
                self._event(ts, "DISARMED", INFO, "Drone disarm", {"mode": mode})
            if mode and mode != self._mode:
                if self._mode is not None:
                    self._event(ts, "MODE_CHANGED", INFO, f"Đổi chế độ bay {self._mode} → {mode}",
                                {"from": self._mode, "to": mode})
                self._mode = mode
            status = SYSTEM_STATES.get(msg.system_status)
            if status != self._system_status:
                if status in _CRITICAL_SYSTEM_STATES:
                    self._event(ts, "SYSTEM_STATUS", CRITICAL, f"Autopilot báo trạng thái {status}",
                                {"from": self._system_status, "to": status})
                self._system_status = status
        elif kind == "EXTENDED_SYS_STATE":
            landed = LANDED_STATES.get(msg.landed_state)
            if landed and landed != self._landed:
                if self._landed is not None:
                    labels = {"TAKEOFF": "Đang cất cánh", "IN_AIR": "Đang bay", "LANDING": "Đang hạ cánh",
                              "ON_GROUND": "Đã chạm đất"}
                    self._event(ts, "LANDED_STATE", INFO, labels.get(landed, landed),
                                {"from": self._landed, "to": landed})
                self._landed = landed
        elif kind == "GPS_RAW_INT":
            ok = msg.fix_type >= 3
            sats = None if msg.satellites_visible == 255 else msg.satellites_visible
            if self._gps_ok is True and not ok:
                self._event(ts, "GPS_LOST", WARNING if not self._armed else CRITICAL,
                            f"Mất GPS 3D (fix {msg.fix_type}, {sats} vệ tinh)",
                            {"fixType": msg.fix_type, "satellites": sats})
            elif self._gps_ok is False and ok:
                self._event(ts, "GPS_RESTORED", INFO, f"Có lại GPS 3D ({sats} vệ tinh)",
                            {"fixType": msg.fix_type, "satellites": sats})
            self._gps_ok = ok
        elif kind == "SYS_STATUS":
            voltage = None if msg.voltage_battery == 65535 else round(msg.voltage_battery / 1000, 2)
            percent, source = battery.resolve(
                None if msg.battery_remaining < 0 else msg.battery_remaining, voltage, self.battery_cells)
            if percent is None:
                return
            self._battery_percent = percent
            level = sum(1 for threshold in BATTERY_THRESHOLDS if percent < threshold)
            if self._battery_level is None:
                self._battery_level = level
            elif level > self._battery_level:
                self._battery_level = level
                threshold = BATTERY_THRESHOLDS[level - 1]
                self._event(ts, "BATTERY_LOW", CRITICAL if level == len(BATTERY_THRESHOLDS) else WARNING,
                            f"Pin còn {percent}% (dưới {threshold}%)",
                            {"percent": percent, "threshold": threshold, "voltageV": voltage, "source": source})
            elif level < self._battery_level:
                # Thay / sạc pin: chỉ hạ mức khi đã vượt ngưỡng một khoảng, tránh báo nhấp nháy quanh ngưỡng.
                recovered = sum(1 for threshold in BATTERY_THRESHOLDS if percent < threshold + BATTERY_HYSTERESIS)
                self._battery_level = min(self._battery_level, recovered)
        elif kind == "STATUSTEXT":
            if msg.severity > 6:   # bỏ DEBUG
                return
            text = str(msg.text).rstrip("\x00").strip()
            if not text:
                return
            severity = CRITICAL if msg.severity <= 2 else WARNING if msg.severity <= 4 else INFO
            self._event(ts, "AUTOPILOT_MESSAGE", severity, text, {"mavSeverity": SEVERITIES[msg.severity]})
        elif kind == "ATTITUDE":
            if not self._armed:
                return
            tilt = max(abs(math.degrees(msg.roll)), abs(math.degrees(msg.pitch)))
            if tilt >= EXTREME_TILT_DEG and (
                    self._last_tilt_event is None or ts - self._last_tilt_event >= EXTREME_TILT_REPEAT_S):
                self._last_tilt_event = ts
                self._event(ts, "ATTITUDE_EXTREME", CRITICAL, f"Drone nghiêng {tilt:.0f}° khi đang arm",
                            {"rollDeg": round(math.degrees(msg.roll), 1),
                             "pitchDeg": round(math.degrees(msg.pitch), 1)})
        elif kind == "RC_CHANNELS":
            rssi = getattr(msg, "rssi", 255)
            if rssi is None or rssi == 255:
                return
            rc_ok = rssi > 0
            if self._rc_ok is True and not rc_ok:
                self._event(ts, "RC_LOST", CRITICAL if self._armed else WARNING,
                            "Mất tín hiệu điều khiển RC", {"rssi": rssi})
            elif self._rc_ok is False and rc_ok:
                self._event(ts, "RC_RESTORED", INFO, "Có lại tín hiệu điều khiển RC", {"rssi": rssi})
            self._rc_ok = rc_ok
        elif kind == "RAW_IMU":
            if not self._armed:
                return
            ax = msg.xacc / 1000.0 * 9.80665
            ay = msg.yacc / 1000.0 * 9.80665
            az = msg.zacc / 1000.0 * 9.80665
            accel_mag = math.sqrt(ax * ax + ay * ay + az * az)
            if accel_mag >= IMPACT_ACCEL_MS2 and (
                    self._last_impact_event is None or ts - self._last_impact_event >= IMPACT_REPEAT_S):
                self._last_impact_event = ts
                self._event(ts, "IMPACT_DETECTED", CRITICAL,
                            f"Phát hiện xung lực va chạm mạnh ({accel_mag:.1f} m/s²)",
                            {"accelMs2": round(accel_mag, 2)})

    # ─── sự kiện ngoài MAVLink (luồng chính) ───

    def event(self, kind: str, severity: str = INFO, message: Optional[str] = None, **data) -> None:
        with self._lock:
            self._event(self._clock(), kind, severity, message, {k: v for k, v in data.items() if v is not None})

    def set_mission(self, mission_id: Optional[int], order_id: Optional[int]) -> None:
        """Nhiệm vụ giao hàng Pi đang theo (từ DELIVERY_TARGET) — gắn chuyến bay với đơn."""
        with self._lock:
            if (mission_id, order_id) == self._mission:
                return
            previous = self._mission
            self._mission = (mission_id, order_id)
            if order_id is not None or mission_id is not None:
                self._event(self._clock(), "MISSION_ASSIGNED", INFO,
                            f"Nhận nhiệm vụ giao đơn #{order_id}" if order_id else "Nhận mục tiêu thử nắp",
                            {"missionId": mission_id, "orderId": order_id})
                self._remember_mission()
            elif previous != (None, None):
                self._event(self._clock(), "MISSION_CLEARED", INFO, f"Bỏ nhiệm vụ đơn #{previous[1]}",
                            {"missionId": previous[0], "orderId": previous[1]})

    def _remember_mission(self) -> None:
        session = self._session
        if session is None or self._mission == (None, None):
            return
        entry = {"missionId": self._mission[0], "orderId": self._mission[1]}
        if entry not in session.missions:
            session.missions.append(entry)
            self._write_state(session)

    def _event(self, ts: float, kind: str, severity: str, message: Optional[str], data: dict) -> None:
        line = {"at": iso(ts), "t": round(ts, 3), "type": kind, "severity": severity}
        if message:
            line["message"] = message
        if data:
            line["data"] = data
        level = logging.WARNING if severity != INFO else logging.INFO
        log.log(level, "[%s] %s %s", severity, kind, message or "")
        if self._session is not None:
            self._session.events.write(json.dumps(line, ensure_ascii=False) + "\n")
        else:
            self._pre_events.append(line)
            while self._pre_events and ts - self._pre_events[0]["t"] > self.pre_roll_s:
                self._pre_events.popleft()

    # ─── phiên ───

    def _open(self, ts: float) -> None:
        stamp = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        session_id = f"{stamp}-{uuid.uuid4().hex[:6]}"
        directory = self.root / ACTIVE / session_id
        directory.mkdir(parents=True, exist_ok=True)
        started = self._pre[0][0] if self._pre else ts
        track_sink: list[_Session] = []
        summary = FlightSummary(self.battery_cells, on_track=lambda p: self._write_track(track_sink[0], p))
        session = _Session(session_id, directory, started, summary)
        track_sink.append(session)
        self._session = session
        for pre_ts, record, msg in self._pre:
            session.tlog.write(record)
            if msg is not None:
                session.summary.feed(pre_ts, msg)
        self._pre.clear()
        for line in self._pre_events:
            session.events.write(json.dumps(line, ensure_ascii=False) + "\n")
        self._pre_events.clear()
        self._write_state(session)
        self._remember_mission()
        log.info("Bắt đầu ghi hộp đen phiên %s", session_id)

    @staticmethod
    def _write_track(session: _Session, point: dict) -> None:
        session.track.write(json.dumps(point, ensure_ascii=False) + "\n")

    def _write_state(self, session: _Session) -> None:
        state = {
            "sessionId": session.id,
            "droneId": self.drone_id,
            "startedAt": session.started_ts,
            "missions": session.missions,
            "batteryCells": self.battery_cells,
            "recorderVersion": RECORDER_VERSION,
        }
        tmp = session.dir / (STATE + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, session.dir / STATE)

    def tick(self) -> None:
        """Gọi đều (mỗi giây) từ luồng chính: ghi xuống thẻ, phát hiện mất autopilot, đóng phiên đến hạn."""
        to_close: Optional[tuple[_Session, str]] = None
        with self._lock:
            now_mono = self._mono()
            if (self._last_heartbeat_mono is not None and self._autopilot_lost_since is None
                    and now_mono - self._last_heartbeat_mono > self.autopilot_timeout_s):
                self._autopilot_lost_since = self._last_heartbeat_mono
                self._event(self._clock(), "AUTOPILOT_LOST", CRITICAL if self._armed else WARNING,
                            f"Mất tín hiệu autopilot quá {self.autopilot_timeout_s:.0f} giây",
                            {"armed": self._armed})
            session = self._session
            if session is not None:
                fsync = now_mono - session.last_fsync >= FSYNC_EVERY_S
                try:
                    session.flush(fsync)
                except OSError as error:
                    log.error("Không ghi được hộp đen xuống thẻ: %s", error)
                if fsync:
                    session.last_fsync = now_mono
                if session.disarmed_ts is not None and self._clock() - session.disarmed_ts >= self.post_roll_s:
                    to_close = (session, "DISARMED")
                elif (self._autopilot_lost_since is not None
                      and now_mono - self._autopilot_lost_since >= self.autopilot_lost_close_s):
                    to_close = (session, "AUTOPILOT_LOST")
                    # Autopilot có lại mà vẫn đang arm ⇒ mở phiên mới thay vì ghi tiếp vào phiên đã đóng.
                    self._armed = False
                if to_close is not None:
                    self._session = None
        if to_close is not None:
            # Nén + băm file có thể mất vài trăm ms: làm ở luồng riêng để telemetry không trễ nhịp.
            # Không daemon: bridge dừng giữa chừng vẫn đóng xong phiên.
            threading.Thread(target=self._finish, args=to_close, name="blackbox-finalize").start()

    def close_now(self, reason: str) -> Optional[Path]:
        """Đóng phiên đang ghi ngay (dùng khi test hoặc khi chủ động kết thúc)."""
        with self._lock:
            session = self._session
            self._session = None
        return self._finish(session, reason) if session is not None else None

    def shutdown(self) -> None:
        """Bridge dừng: ghi hết xuống thẻ, để phiên dở lại trong active/ — lần chạy sau đóng nó là INTERRUPTED."""
        with self._lock:
            session = self._session
            self._session = None
            if session is not None:
                self._write_state(session)
                session.close()
                log.info("Bridge dừng giữa phiên %s — giữ lại để đóng ở lần chạy sau", session.id)

    def _finish(self, session: _Session, reason: str) -> Optional[Path]:
        end_ts = self._clock()
        session.close()
        try:
            return finalize(session.dir, self.root, self.drone_id, reason, end_ts, session.summary,
                            session.missions, on_closed=self.on_closed)
        except Exception:
            log.exception("Không đóng được phiên hộp đen %s", session.id)
            return None

    def recover(self) -> list[Path]:
        """Khởi động: đóng các phiên dở của lần chạy trước (Pi mất điện / bridge khởi động lại giữa chuyến)."""
        closed = []
        # Lấy danh sách trong khoá: phiên mới mở cùng lúc (drone arm ngay khi bridge vừa chạy) không bị đóng nhầm.
        with self._lock:
            current = self._session.dir if self._session is not None else None
            leftovers = [d for d in sorted((self.root / ACTIVE).iterdir()) if d.is_dir() and d != current]
        for directory in leftovers:
            try:
                path = finalize(directory, self.root, self.drone_id, "INTERRUPTED", None, None, None,
                                on_closed=self.on_closed, battery_cells=self.battery_cells)
                if path is not None:
                    closed.append(path)
                    log.warning("Đã đóng phiên hộp đen dở %s (INTERRUPTED)", directory.name)
            except Exception:
                log.exception("Không khôi phục được phiên hộp đen %s", directory.name)
        return closed


def replay_tlog(path: Path, battery_cells: int, on_track: Optional[Callable[[dict], None]] = None) -> FlightSummary:
    """Dựng lại tóm tắt từ file .tlog (bản ghi cuối bị cắt dở do mất điện thì dừng ở đó)."""
    from pymavlink import mavutil

    summary = FlightSummary(battery_cells, on_track=on_track)
    if not path.is_file() or path.stat().st_size == 0:
        return summary
    autopilot_sysid = None
    mav = mavutil.mavlink.MAVLink(None)
    mav.robust_parsing = True
    data = path.read_bytes()
    offset = 0
    while offset + 8 <= len(data):
        ts = struct.unpack(">Q", data[offset:offset + 8])[0] / 1_000_000
        offset += 8
        # Gói MAVLink 2: 0xFD, len, ... ; MAVLink 1: 0xFE, len, ...
        if offset >= len(data):
            break
        magic = data[offset]
        if magic == 0xFD and offset + 3 <= len(data):
            length = data[offset + 1] + 12 + (13 if data[offset + 2] & 0x01 else 0)
        elif magic == 0xFE and offset + 2 <= len(data):
            length = data[offset + 1] + 8
        else:
            break
        packet = data[offset:offset + length]
        offset += length
        if len(packet) < length:
            break
        try:
            messages = mav.parse_buffer(packet) or []
        except Exception:
            continue
        for msg in messages:
            if msg.get_type() == "BAD_DATA":
                continue
            if autopilot_sysid is None and _is_autopilot_heartbeat(msg):
                autopilot_sysid = msg.get_srcSystem()
            if autopilot_sysid is not None and msg.get_srcSystem() == autopilot_sysid:
                summary.feed(ts, msg)
    return summary


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _count_events(path: Path) -> tuple[int, int, int, Optional[float]]:
    total = warnings = critical = 0
    last_t = None
    if not path.is_file():
        return 0, 0, 0, None
    with open(path, encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            try:
                line = json.loads(raw)
            except ValueError:
                continue
            total += 1
            if line.get("severity") == WARNING:
                warnings += 1
            elif line.get("severity") == CRITICAL:
                critical += 1
            if isinstance(line.get("t"), (int, float)):
                last_t = line["t"]
    return total, warnings, critical, last_t


def finalize(directory: Path, root: Path, drone_id: str, reason: str, end_ts: Optional[float],
             summary: Optional[FlightSummary], missions: Optional[list[dict]],
             on_closed: Optional[Callable[[Path], None]] = None, battery_cells: int = 4) -> Optional[Path]:
    """Đóng một thư mục phiên: tóm tắt, nén, băm, manifest, chuyển sang outbox/. Trả về thư mục trong outbox."""
    state_path = directory / STATE
    state = {}
    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except ValueError:
            state = {}
    session_id = state.get("sessionId") or directory.name
    if missions is None:
        missions = state.get("missions") or []
    tlog_path = directory / TLOG
    if summary is None:
        # Khôi phục: dựng lại tóm tắt và đường bay từ chính file .tlog (nguồn sự thật).
        cells = int(state.get("batteryCells") or battery_cells)
        with open(directory / TRACK, "w", encoding="utf-8") as track:
            summary = replay_tlog(tlog_path, cells,
                                  on_track=lambda p: track.write(json.dumps(p, ensure_ascii=False) + "\n"))
    if summary.message_count == 0 and summary.armed_ts is None:
        # Phiên rỗng (không có bản tin nào) — không có gì để lưu.
        shutil.rmtree(directory, ignore_errors=True)
        return None
    event_total, warning_count, critical_count, last_event_t = _count_events(directory / EVENTS)
    if end_ts is None:
        candidates = [t for t in (summary.last_ts, last_event_t) if t is not None]
        end_ts = max(candidates) if candidates else time.time()
    started_ts = state.get("startedAt") or summary.first_ts or end_ts

    staging = root / OUTBOX / (session_id + ".tmp")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    files = {}
    for key, name in FILES.items():
        source = directory / name
        if not source.exists():
            source.touch()
        target = staging / (name + ".gz")
        with open(source, "rb") as src, gzip.open(target, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst, 1 << 16)
        files[key] = {
            "name": target.name,
            "sha256": _sha256(target),
            "bytes": target.stat().st_size,
            "rawBytes": source.stat().st_size,
        }
    last_mission = missions[-1] if missions else {}
    summary_dict = summary.to_dict(end_ts)
    summary_dict.update({"eventCount": event_total, "warningCount": warning_count, "criticalCount": critical_count})
    manifest = {
        "schemaVersion": MANIFEST_SCHEMA_VERSION,
        "recorderVersion": RECORDER_VERSION,
        "droneId": drone_id,
        "sessionId": session_id,
        "startedAt": iso(started_ts),
        "armedAt": iso(summary.armed_ts),
        "disarmedAt": iso(summary.disarmed_ts),
        "endedAt": iso(end_ts),
        "endReason": reason,
        "missionId": last_mission.get("missionId"),
        "orderId": last_mission.get("orderId"),
        "missions": missions,
        "summary": summary_dict,
        "files": files,
    }
    (staging / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    final = root / OUTBOX / session_id
    if final.exists():
        shutil.rmtree(final)
    os.replace(staging, final)
    shutil.rmtree(directory, ignore_errors=True)
    log.info("Đã đóng hộp đen phiên %s (%s): %s giây bay, %s m, %d sự kiện (%d cảnh báo, %d nghiêm trọng)",
             session_id, reason, summary_dict["durationS"], summary_dict["distanceM"],
             event_total, warning_count, critical_count)
    if on_closed is not None:
        try:
            on_closed(final)
        except Exception:
            log.exception("on_closed lỗi")
    return final
