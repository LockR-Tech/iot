"""Trạng thái drone gom từ các message MAVLink, kèm thời điểm từng nhóm được làm mới.

Không phụ thuộc pymavlink: nhận message qua `get_type()` và thuộc tính, nên test được
bằng đối tượng giả. Đơn vị MAVLink được đổi sang đơn vị thường dùng ngay tại đây; giá trị
autopilot báo "không biết" (65535, -1, 255…) thành None.
"""
import math
import threading
import time
from dataclasses import dataclass, field

from lockr_drone import battery

# MAV_LANDED_STATE
LANDED_STATES = {1: "ON_GROUND", 2: "IN_AIR", 3: "TAKEOFF", 4: "LANDING"}
# MAV_STATE
SYSTEM_STATES = {
    0: "UNINIT", 1: "BOOT", 2: "CALIBRATING", 3: "STANDBY", 4: "ACTIVE",
    5: "CRITICAL", 6: "EMERGENCY", 7: "POWEROFF", 8: "FLIGHT_TERMINATION",
}
SEVERITIES = ["EMERGENCY", "ALERT", "CRITICAL", "ERROR", "WARNING", "NOTICE", "INFO", "DEBUG"]
ARMED_FLAG = 128  # MAV_MODE_FLAG_SAFETY_ARMED
MAX_WARNINGS = 5
# Chỉ giữ STATUSTEXT từ WARNING trở lên (số nhỏ = nặng hơn).
WARNING_SEVERITY = 4


@dataclass
class Group:
    """Một nhóm số đo đến từ cùng một message, cùng thời điểm."""
    values: dict = field(default_factory=dict)
    updated_at: float | None = None  # time.monotonic()

    def set(self, now: float, **values) -> None:
        self.values = values
        self.updated_at = now

    def age_ms(self, now: float) -> int | None:
        return None if self.updated_at is None else int((now - self.updated_at) * 1000)


class DroneState:
    def __init__(self, battery_cells: int = 4):
        self._lock = threading.Lock()
        # Số cell pin LiPo — để ước tính % theo điện áp khi autopilot không báo % (F1-G25).
        self.battery_cells = battery_cells
        self.serial_open = False
        self.last_heartbeat_at: float | None = None
        self.autopilot_sysid: int | None = None
        self.position = Group()
        self.gps = Group()
        self.battery = Group()
        self.velocity = Group()
        self.flight = Group()
        self.landed = Group()
        self.warnings: list[dict] = []
        self._blackbox_ext: dict = {}

    def set_serial_open(self, is_open: bool) -> None:
        with self._lock:
            self.serial_open = is_open

    def apply(self, msg, mode: str | None = None, now: float | None = None) -> None:
        """Gộp một message MAVLink. `mode` là tên flight mode đã giải mã (chỉ cho HEARTBEAT)."""
        now = time.monotonic() if now is None else now
        kind = msg.get_type()
        with self._lock:
            if kind == "HEARTBEAT":
                self.last_heartbeat_at = now
                self.flight.set(
                    now,
                    mode=mode,
                    armed=bool(msg.base_mode & ARMED_FLAG),
                    systemStatus=SYSTEM_STATES.get(msg.system_status),
                )
            elif kind == "GLOBAL_POSITION_INT":
                # Chưa có ước lượng vị trí (GPS chưa khoá) thì autopilot gửi đúng (0, 0).
                located = not (msg.lat == 0 and msg.lon == 0)
                self.position.set(
                    now,
                    lat=msg.lat / 1e7 if located else None,
                    lng=msg.lon / 1e7 if located else None,
                    relativeAltM=round(msg.relative_alt / 1000, 2),
                    headingDeg=None if msg.hdg == 65535 else msg.hdg / 100,
                )
            elif kind == "GPS_RAW_INT":
                self.gps.set(
                    now,
                    fixType=msg.fix_type,
                    satellites=None if msg.satellites_visible == 255 else msg.satellites_visible,
                )
                eph = getattr(msg, "eph", 65535)
                if eph is not None and eph != 65535:
                    self._blackbox_ext["hdop"] = round(eph / 100.0, 2)
            elif kind == "SYS_STATUS":
                voltage = None if msg.voltage_battery == 65535 else round(msg.voltage_battery / 1000, 2)
                percent, source = battery.resolve(
                    None if msg.battery_remaining < 0 else msg.battery_remaining, voltage, self.battery_cells)
                self.battery.set(
                    now,
                    percent=percent,
                    # AUTOPILOT = Pixhawk tự báo · VOLTAGE_ESTIMATE = Pi ước tính theo điện áp · null = không biết.
                    percentSource=source,
                    voltageV=voltage,
                    currentA=None if msg.current_battery < 0 else round(msg.current_battery / 100, 2),
                )
            elif kind == "VFR_HUD":
                self.velocity.set(
                    now,
                    groundSpeedMs=round(msg.groundspeed, 2),
                    climbMs=round(msg.climb, 2),
                )
                airspeed = getattr(msg, "airspeed", None)
                if airspeed is not None:
                    self._blackbox_ext["airspeedMs"] = round(airspeed, 2)
            elif kind == "ATTITUDE":
                self._blackbox_ext["rollDeg"] = round(math.degrees(msg.roll), 1)
                self._blackbox_ext["pitchDeg"] = round(math.degrees(msg.pitch), 1)
            elif kind == "SERVO_OUTPUT_RAW":
                pwms = [int(getattr(msg, f"servo{i}_raw", 0)) for i in range(1, 5)]
                if any(p > 0 for p in pwms):
                    self._blackbox_ext["motorPwms"] = pwms
            elif kind == "ESC_TELEMETRY_1_TO_4":
                rpms = list(getattr(msg, "rpm", []) or [])
                if rpms:
                    self._blackbox_ext["motorRpms"] = [int(r) for r in rpms[:4]]
                temps = [t for t in (getattr(msg, "temperature", []) or []) if t is not None and t != 0]
                if temps:
                    max_t = round(max(temps), 1)
                    self._blackbox_ext["escTempC"] = max_t
                    self._blackbox_ext["escStatus"] = "OVERHEAT" if max_t >= 85 else "OK"
            elif kind == "RAW_RPM":
                rpm = getattr(msg, "frequency", None)
                if rpm is not None:
                    self._blackbox_ext["motorRpms"] = [int(round(rpm))]
            elif kind == "RC_CHANNELS":
                chans = [int(getattr(msg, f"chan{i}_raw", 0)) for i in range(1, 5)]
                if any(c > 0 for c in chans):
                    self._blackbox_ext["rcChannels"] = chans
                rssi = getattr(msg, "rssi", 255)
                if rssi is not None and rssi != 255:
                    self._blackbox_ext["rcRssi"] = int(round(rssi * 100 / 254))
            elif kind == "RAW_IMU":
                self._blackbox_ext["gyroX"] = round(msg.xgyro / 1000.0, 3)
                self._blackbox_ext["gyroY"] = round(msg.ygyro / 1000.0, 3)
                self._blackbox_ext["gyroZ"] = round(msg.zgyro / 1000.0, 3)
                self._blackbox_ext["accelX"] = round(msg.xacc / 1000.0 * 9.80665, 2)
                self._blackbox_ext["accelY"] = round(msg.yacc / 1000.0 * 9.80665, 2)
                self._blackbox_ext["accelZ"] = round(msg.zacc / 1000.0 * 9.80665, 2)
            elif kind == "SCALED_PRESSURE":
                press = getattr(msg, "press_abs", None)
                if press is not None and press > 0:
                    self._blackbox_ext["pressureHpa"] = round(press, 2)
                temp = getattr(msg, "temperature", None)
                if temp is not None:
                    self._blackbox_ext["baroTempC"] = round(temp / 100.0, 1)
            elif kind == "EXTENDED_SYS_STATE":
                self.landed.set(now, landedState=LANDED_STATES.get(msg.landed_state))
            elif kind == "STATUSTEXT" and msg.severity <= WARNING_SEVERITY:
                self.warnings.append({
                    "severity": SEVERITIES[msg.severity],
                    "text": str(msg.text).rstrip("\x00"),
                    "at": int(time.time() * 1000),
                })
                del self.warnings[:-MAX_WARNINGS]

    def snapshot(self, now: float | None = None) -> dict:
        """Bản chụp nhất quán để dựng payload: mỗi nhóm là (values, age_ms)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            return {
                "serial_open": self.serial_open,
                "heartbeat_age_ms": None if self.last_heartbeat_at is None
                else int((now - self.last_heartbeat_at) * 1000),
                "groups": {
                    name: (dict(group.values), group.age_ms(now))
                    for name, group in (
                        ("position", self.position), ("gps", self.gps), ("battery", self.battery),
                        ("velocity", self.velocity), ("flight", self.flight), ("landed", self.landed),
                    )
                },
                "warnings": list(self.warnings),
                "blackbox": dict(self._blackbox_ext) if self._blackbox_ext else None,
            }
