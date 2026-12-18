"""Cấu hình bridge, đọc từ biến môi trường (file .env cạnh main.py)."""
import os
import re
from dataclasses import dataclass
from pathlib import Path


def load_env_file(path: Path) -> None:
    """Nạp KEY=VALUE từ file .env; biến đã có sẵn trong môi trường được ưu tiên."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _float(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, "true" if default else "false").strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    # Mã drone trên admin Lock.R (drone_units.code) — nằm trong topic MQTT.
    drone_id: str
    # Cổng MAVLink: ưu tiên đường dẫn /dev/serial/by-id/… (không đổi khi rút/cắm lại).
    mavlink_port: str
    mavlink_baud: int
    # Tần suất yêu cầu autopilot gửi từng loại message (Hz).
    message_rate_hz: float
    # Chu kỳ in/gửi một bản tin telemetry (giây).
    publish_interval_s: float
    # Quá ngần này giây không có heartbeat ⇒ coi như mất liên lạc với autopilot.
    heartbeat_timeout_s: float
    # Một nhóm số đo không được làm mới quá ngần này giây ⇒ đánh dấu stale.
    stale_after_s: float
    # ─── MQTT ───
    mqtt_host: str = ""
    mqtt_port: int = 8883
    mqtt_tls: bool = True
    mqtt_transport: str = "tcp"      # tcp | websockets (broker riêng sau Nginx)
    mqtt_ws_path: str = "/mqtt"
    mqtt_username: str = ""
    mqtt_password: str = ""
    mqtt_ca_certs: str = ""
    # Khoá ký bản tin của riêng drone này (bí mật) — xem signing.py.
    device_key: str = ""
    # ─── ArUco → mở nắp tủ (xem delivery.py) ───
    aruco_dictionary: str = "DICT_4X4_50"     # phải trùng từ điển của ô đích (backend gửi kèm mục tiêu)
    aruco_marker_size_m: float = 0.08         # cạnh marker in trên nắp ô, để ước lượng khoảng cách
    aruco_stable_frames: int = 5              # số frame liên tiếp phải thấy đúng mã
    aruco_stable_seconds: float = 0.6         # và thấy liên tục ít nhất chừng này giây
    aruco_lost_reset_s: float = 1.0           # mất dấu quá chừng này giây thì đếm lại
    delivery_response_timeout_s: float = 15.0  # chờ backend trả lời MARKER_DETECTED
    delivery_max_requests: int = 3            # số lần gửi MARKER_DETECTED tối đa mỗi lần tiếp cận
    delivery_lid_timeout_s: float = 180.0     # chờ tủ báo nắp đã mở sau khi backend đã gửi lệnh
    target_poll_s: float = 10.0               # chưa có nhiệm vụ: hỏi backend mỗi chừng này giây
    # ─── Pin (F1-G25, xem battery.py) ───
    battery_cells: int = 4                    # số cell LiPo nối tiếp (S550-07: 4S = 16,8 V đầy, 14,0 V cạn)
    # ─── Servo nhả hàng (xem release.py; đấu nối ở servo.py) ───
    servo_release_enabled: bool = False      # tắt ⇒ đơn DEMO giả lập nhả hàng như trước, giao thật báo lỗi
    servo_gpio_pin: int = 18                  # BCM; 18 = chân vật lý 12
    servo_open_angle: float = 180.0           # góc mở chốt thả kiện (mở hết hành trình)
    servo_lock_angle: float = 0.0             # góc khoá chốt giữ kiện
    servo_hold_s: float = 5.0                 # giữ chốt mở chừng này giây cho kiện rơi
    servo_move_s: float = 0.8                 # cấp xung mỗi lần quay chừng này giây rồi ngắt (chống rung, nóng)
    servo_release_attempts: int = 2           # lỗi trước khi chốt mở: thử tổng cộng chừng này lần
    # ─── Độ cao nhả hàng: nắp đã mở, chỉ nhả khi camera đo tới mã ArUco ô đích dưới ngưỡng (delivery.py) ───
    release_max_height_m: float = 0.5         # ≤ 0 ⇒ tắt điều kiện độ cao (nhả ngay khi nắp mở như trước)
    release_height_frames: int = 3            # số frame liên tiếp phải đo dưới ngưỡng (chống nhiễu một frame)
    release_height_timeout_s: float = 180.0   # mặc định; backend gửi releaseHeightTimeoutS (admin cấu hình) thì theo backend; 0 = chờ mãi
    # ─── Camera qua Internet (F1-G16, xem tunnel.py / camera_token.py) ───
    camera_stream_secret: str = ""            # trùng DRONE_CAMERA_STREAM_SECRET của backend; trống ⇒ chặn mọi lượt qua tunnel
    camera_public_url: str = ""               # tunnel có tên, vd https://drone-cam.locker-drone.tech
    camera_tunnel: str = "off"                # off | quick (bridge tự chạy cloudflared quick tunnel)
    camera_max_link_ttl_s: int = 3600         # link ký dài hạn hơn chừng này thì không nhận
    camera_width: int = 640
    camera_height: int = 480
    camera_fps: int = 30
    camera_jpeg_quality: int = 60
    camera_tunnel_width: int = 480
    camera_tunnel_height: int = 360
    camera_tunnel_jpeg_quality: int = 48
    # ─── Hộp đen chuyến bay (F1-G29, xem blackbox.py / flight_log_uploader.py) ───
    blackbox_enabled: bool = True
    blackbox_dir: str = ""                    # trống ⇒ thư mục blackbox/ cạnh main.py
    blackbox_rate_hz: float = 5.0             # tần suất xin ATTITUDE / vị trí / tốc độ cho hộp đen
    blackbox_upload_url: str = "https://api.locker-drone.tech/api/drone-flight-logs"
    blackbox_keep_days: float = 30.0          # bản đã tải lên máy chủ giữ trên Pi chừng này ngày
    blackbox_max_disk_mb: float = 2048.0      # trần dung lượng cho bản đã tải / bị từ chối
    blackbox_pre_roll_s: float = 30.0         # ghi kèm chừng này giây trước lúc arm
    blackbox_post_roll_s: float = 10.0        # ghi thêm chừng này giây sau khi disarm rồi mới đóng phiên

    @staticmethod
    def from_env() -> "Settings":
        return Settings(
            drone_id=os.getenv("DRONE_ID", "").strip(),
            mavlink_port=os.getenv("MAVLINK_PORT", "").strip(),
            mavlink_baud=int(os.getenv("MAVLINK_BAUD", 115200)),
            message_rate_hz=_float("MESSAGE_RATE_HZ", 2),
            publish_interval_s=_float("PUBLISH_INTERVAL_S", 1),
            heartbeat_timeout_s=_float("HEARTBEAT_TIMEOUT_S", 5),
            stale_after_s=_float("STALE_AFTER_S", 5),
            mqtt_host=os.getenv("MQTT_HOST", "").strip(),
            mqtt_port=int(os.getenv("MQTT_PORT", 8883)),
            mqtt_tls=os.getenv("MQTT_TLS", "true").strip().lower() in ("1", "true", "yes", "on"),
            mqtt_transport=os.getenv("MQTT_TRANSPORT", "tcp").strip().lower(),
            mqtt_ws_path=os.getenv("MQTT_WS_PATH", "/mqtt"),
            mqtt_username=os.getenv("MQTT_USERNAME", "").strip(),
            mqtt_password=os.getenv("MQTT_PASSWORD", ""),
            mqtt_ca_certs=os.getenv("MQTT_CA_CERTS", "").strip(),
            device_key=os.getenv("DEVICE_KEY", "").strip(),
            aruco_dictionary=os.getenv("ARUCO_DICTIONARY", "DICT_4X4_50").strip().upper(),
            aruco_marker_size_m=_float("ARUCO_MARKER_SIZE_M", 0.08),
            aruco_stable_frames=int(os.getenv("ARUCO_STABLE_FRAMES", 5)),
            aruco_stable_seconds=_float("ARUCO_STABLE_SECONDS", 0.6),
            aruco_lost_reset_s=_float("ARUCO_LOST_RESET_S", 1.0),
            delivery_response_timeout_s=_float("DELIVERY_RESPONSE_TIMEOUT_S", 15),
            delivery_max_requests=int(os.getenv("DELIVERY_MAX_REQUESTS", 3)),
            delivery_lid_timeout_s=_float("DELIVERY_LID_TIMEOUT_S", 180),
            target_poll_s=_float("TARGET_POLL_S", 10),
            battery_cells=int(os.getenv("BATTERY_CELLS", 4)),
            servo_release_enabled=_bool("SERVO_RELEASE_ENABLED", False),
            servo_gpio_pin=int(os.getenv("SERVO_GPIO_PIN", 18)),
            servo_open_angle=_float("SERVO_OPEN_ANGLE", 180),
            servo_lock_angle=_float("SERVO_LOCK_ANGLE", 0),
            servo_hold_s=_float("SERVO_HOLD_S", 5),
            release_max_height_m=_float("RELEASE_MAX_HEIGHT_M", 0.5),
            release_height_frames=int(os.getenv("RELEASE_HEIGHT_FRAMES", 3)),
            release_height_timeout_s=_float("RELEASE_HEIGHT_TIMEOUT_S", 180),
            servo_move_s=_float("SERVO_MOVE_S", 0.8),
            servo_release_attempts=int(os.getenv("SERVO_RELEASE_ATTEMPTS", 2)),
            camera_stream_secret=os.getenv("DRONE_CAMERA_STREAM_SECRET", "").strip(),
            camera_public_url=os.getenv("CAMERA_PUBLIC_URL", "").strip().rstrip("/"),
            camera_tunnel=os.getenv("CAMERA_TUNNEL", "off").strip().lower(),
            camera_max_link_ttl_s=int(os.getenv("CAMERA_MAX_LINK_TTL_S", 3600)),
            camera_width=int(os.getenv("CAMERA_WIDTH", 640)),
            camera_height=int(os.getenv("CAMERA_HEIGHT", 480)),
            camera_fps=max(5, min(60, int(os.getenv("CAMERA_FPS", 30)))),
            camera_jpeg_quality=max(30, min(95, int(os.getenv("CAMERA_JPEG_QUALITY", 60)))),
            camera_tunnel_width=int(os.getenv("CAMERA_TUNNEL_WIDTH", 480)),
            camera_tunnel_height=int(os.getenv("CAMERA_TUNNEL_HEIGHT", 360)),
            camera_tunnel_jpeg_quality=max(25, min(90, int(os.getenv("CAMERA_TUNNEL_JPEG_QUALITY", 48)))),
            blackbox_enabled=_bool("BLACKBOX_ENABLED", True),
            blackbox_dir=os.getenv("BLACKBOX_DIR", "").strip(),
            blackbox_rate_hz=_float("BLACKBOX_RATE_HZ", 5),
            blackbox_upload_url=os.getenv(
                "BLACKBOX_UPLOAD_URL", "https://api.locker-drone.tech/api/drone-flight-logs").strip(),
            blackbox_keep_days=_float("BLACKBOX_KEEP_DAYS", 30),
            blackbox_max_disk_mb=_float("BLACKBOX_MAX_DISK_MB", 2048),
            blackbox_pre_roll_s=_float("BLACKBOX_PRE_ROLL_S", 30),
            blackbox_post_roll_s=_float("BLACKBOX_POST_ROLL_S", 10),
        )

    @property
    def effective_camera_stream_secret(self) -> str:
        """Khoá ký link camera qua tunnel: ưu tiên DRONE_CAMERA_STREAM_SECRET, nếu trống thì dùng DEVICE_KEY của drone."""
        return self.camera_stream_secret or self.device_key

    def problems(self, mqtt: bool = True) -> list[str]:
        problems = []
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,50}", self.drone_id):
            problems.append("DRONE_ID phải là 1–50 ký tự chữ, số, '-' hoặc '_' (nó nằm trong topic MQTT)")
        if not self.mavlink_port:
            problems.append("MAVLINK_PORT chưa đặt (xem: ls -l /dev/serial/by-id/)")
        if mqtt:
            if not self.mqtt_host:
                problems.append("MQTT_HOST chưa đặt")
            elif self.mqtt_host in ("localhost", "127.0.0.1"):
                problems.append("MQTT_HOST không được là localhost — broker không chạy trên Pi")
            if not self.device_key and not self.mqtt_username:
                problems.append("cần DEVICE_KEY (ký bản tin) hoặc tài khoản broker riêng")
            if self.mqtt_password and not self.mqtt_tls:
                problems.append("có MQTT_PASSWORD thì phải bật MQTT_TLS")
        if (self.camera_public_url or self.camera_tunnel == "quick") and not self.effective_camera_stream_secret:
            problems.append("mở camera ra Internet (CAMERA_PUBLIC_URL / CAMERA_TUNNEL=quick) thì phải có "
                            "DRONE_CAMERA_STREAM_SECRET hoặc DEVICE_KEY — không thì ai cũng xem được camera")
        if self.camera_public_url and not self.camera_public_url.startswith("https://"):
            problems.append("CAMERA_PUBLIC_URL phải là https://…")
        if self.camera_tunnel not in ("off", "quick"):
            problems.append("CAMERA_TUNNEL chỉ nhận off hoặc quick")
        if self.blackbox_enabled:
            if not 1 <= self.blackbox_rate_hz <= 50:
                problems.append("BLACKBOX_RATE_HZ phải trong 1..50")
            url = self.blackbox_upload_url
            if url and not (url.startswith("https://") or url.startswith("http://localhost")
                            or url.startswith("http://127.0.0.1")):
                problems.append("BLACKBOX_UPLOAD_URL phải là https://… (http chỉ cho localhost khi thử)")
            if self.blackbox_pre_roll_s < 0 or self.blackbox_post_roll_s < 0:
                problems.append("BLACKBOX_PRE_ROLL_S / BLACKBOX_POST_ROLL_S không được âm")
        if not 1 <= self.battery_cells <= 12:
            problems.append("BATTERY_CELLS phải trong 1..12 (pin 4S thì đặt 4)")
        if self.servo_release_enabled:
            for name, angle in (("SERVO_OPEN_ANGLE", self.servo_open_angle), ("SERVO_LOCK_ANGLE", self.servo_lock_angle)):
                if not 0 <= angle <= 180:
                    problems.append(f"{name} phải trong 0..180 độ")
            if self.servo_open_angle == self.servo_lock_angle:
                problems.append("SERVO_OPEN_ANGLE và SERVO_LOCK_ANGLE trùng nhau — chốt sẽ không mở")
        return problems
