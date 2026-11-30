import os
import uuid
from pathlib import Path
from dotenv import load_dotenv
from utils.logger import get_logger

load_dotenv()
logger = get_logger("Settings")

# Cấu hình phần cứng admin đẩy xuống từ web (config/hardware_config.json) ghi đè `.env` — phải chạy
# trước class Settings bên dưới vì các thuộc tính đọc os.environ lúc import.
from config.hardware_config import apply_overlay  # noqa: E402
HARDWARE_OVERLAY = apply_overlay()
if HARDWARE_OVERLAY:
    logger.info("Hardware config from admin web applied (config/hardware_config.json overrides .env)")


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in ("1", "true", "yes", "on")


def _env_int_list(name: str, default: str) -> list:
    raw = os.getenv(name, default)
    return [int(p) for p in raw.replace(" ", "").split(",") if p]


def _get_mac_address() -> str:
    """Lấy MAC address thật của máy."""
    mac_num = uuid.getnode()
    mac = ':'.join(('%012X' % mac_num)[i:i+2] for i in range(0, 12, 2))
    return mac


class Settings:
    # ─── RPi Identity (chỉ MAC address) ───
    MAC_ADDRESS = (os.getenv("MAC_ADDRESS") or _get_mac_address()).strip().upper()

    # ─── Tủ Pi phục vụ (ADR-0008, docs/01-overview/mqtt-contract.md) ───
    # id số của tủ trên admin. Chỉ là dự phòng: khi admin gán Pi vào tủ trên web,
    # lệnh setup ghi đè giá trị này (lưu ở config/cabinet_state.json).
    LOCKER_ID = os.getenv("LOCKER_ID", "").strip()
    LOCKER_CODE = os.getenv("LOCKER_CODE", "CAB-TU01").strip()
    BLE_ENABLED = _env_bool("BLE_ENABLED", True)
    BLE_DEVICE_NAME = os.getenv("BLE_DEVICE_NAME", "").strip()
    # Mở ô qua Bluetooth (F3-G11): GATT server nhận mã do backend ký Ed25519 (docs ble-open-contract).
    # Khoá công khai tải từ backend rồi lưu ở BLE_PUBLIC_KEY_FILE; BLE_PUBLIC_KEY (base64) ghi đè.
    BLE_GATT_ENABLED = _env_bool("BLE_GATT_ENABLED", True)
    BLE_PUBLIC_KEY = os.getenv("BLE_PUBLIC_KEY", "").strip()
    BLE_PUBLIC_KEY_FILE = os.getenv("BLE_PUBLIC_KEY_FILE", str(Path(__file__).parent / "ble_public_key.json"))
    # Mã Bluetooth đã dùng (nonce → hạn), giữ qua khởi động lại để mã còn hạn không dùng lại được.
    BLE_USED_NONCES_FILE = os.getenv("BLE_USED_NONCES_FILE", str(Path(__file__).parent / "ble_used_nonces.json"))
    # Mở/thử ô chỉ báo SUCCESS khi cảm biến thấy cửa mở. Đặt false khi chưa nối cảm biến.
    REQUIRE_DOOR_SENSOR = _env_bool("REQUIRE_DOOR_SENSOR", True)

    # ─── MQTT connection ───
    MQTT_BROKER = os.getenv("MQTT_BROKER", "localhost")
    MQTT_PORT = int(os.getenv("MQTT_PORT", 1883))
    MQTT_PORT_SSL = int(os.getenv("MQTT_PORT_SSL", 8883))
    MQTT_USERNAME = os.getenv("MQTT_USERNAME", "")
    MQTT_PASSWORD = os.getenv("MQTT_PASSWORD", "")
    MQTT_KEEPALIVE = int(os.getenv("MQTT_KEEPALIVE", 60))
    MQTT_RECONNECT_INTERVAL = int(os.getenv("MQTT_RECONNECT_INTERVAL", 5))
    MQTT_USE_TLS = os.getenv("MQTT_USE_TLS", "true").lower() == "true"
    # tcp: MQTT thường (cổng MQTT_PORT_SSL khi TLS, MQTT_PORT khi không).
    # websockets: qua Nginx của backend, ví dụ wss://api.locker-drone.tech:443/mqtt.
    MQTT_TRANSPORT = os.getenv("MQTT_TRANSPORT", "tcp").strip().lower()
    MQTT_WS_PATH = os.getenv("MQTT_WS_PATH", "/mqtt")
    # Kho CA riêng (PEM) nếu broker dùng chứng chỉ tự ký; trống = kho CA của hệ điều hành.
    MQTT_CA_CERTS = os.getenv("MQTT_CA_CERTS", "").strip()

    # ─── Phần cứng điều khiển khoá ───
    # rs485: Pi ⇄ USB-RS485 ⇄ Arduino (locker_controller.ino) · gpio: relay + cảm biến
    # nối thẳng GPIO của Pi theo sơ đồ nhà cung cấp tủ. SIMULATION=true bỏ qua cả hai.
    HARDWARE_BACKEND = os.getenv("HARDWARE_BACKEND", "rs485").strip().lower()

    # ─── Serial / Arduino (HARDWARE_BACKEND=rs485) ───
    SERIAL_PORT = os.getenv("SERIAL_PORT", "AUTO")
    SERIAL_BAUD_RATE = int(os.getenv("SERIAL_BAUD_RATE", 9600))

    # ─── GPIO trực tiếp (HARDWARE_BACKEND=gpio) — số chân BCM ───
    # Chân relay mặc định nằm trong GPIO9–27 (kéo xuống lúc khởi động) để khoá
    # không bị kích trước khi main.py chạy. Thứ tự = slot 0…6.
    GPIO_CHIP = os.getenv("GPIO_CHIP", "AUTO")
    GPIO_SLAVE_ID = int(os.getenv("GPIO_SLAVE_ID", 1))
    GPIO_RELAY_PINS = _env_int_list("GPIO_RELAY_PINS", "17,27,22,23,24,25,16")
    GPIO_DOOR_PINS = _env_int_list("GPIO_DOOR_PINS", "5,6,12,13,19,26,20")
    GPIO_RELAY_ACTIVE_HIGH = _env_bool("GPIO_RELAY_ACTIVE_HIGH", True)   # jumper relay ở H
    GPIO_DOOR_CLOSED_LOW = _env_bool("GPIO_DOOR_CLOSED_LOW", True)       # như firmware Arduino
    UNLOCK_PULSE_MS = int(os.getenv("UNLOCK_PULSE_MS", 1000))
    DOOR_SETTLE_MS = int(os.getenv("DOOR_SETTLE_MS", 2000))

    # ─── Nắp trượt: TB6600 + 2 công tắc hành trình (chỉ khi HARDWARE_BACKEND=gpio) ───
    LID_ENABLED = _env_bool("LID_ENABLED", False)
    LID_PUL_PIN = int(os.getenv("LID_PUL_PIN", 18))
    LID_DIR_PIN = int(os.getenv("LID_DIR_PIN", 21))
    LID_HOME_PIN = int(os.getenv("LID_HOME_PIN", 4))
    LID_END_PIN = int(os.getenv("LID_END_PIN", 10))
    LID_STEP_ACTIVE_LOW = _env_bool("LID_STEP_ACTIVE_LOW", True)    # PUL+/DIR+ nối 3,3 V
    LID_LIMIT_ACTIVE_LOW = _env_bool("LID_LIMIT_ACTIVE_LOW", True)  # công tắc thường mở về GND
    LID_OPEN_DIR_HIGH = _env_bool("LID_OPEN_DIR_HIGH", True)        # đảo nếu nắp chạy ngược
    LID_STEPS_PER_SEC = int(os.getenv("LID_STEPS_PER_SEC", 800))
    LID_START_STEPS_PER_SEC = int(os.getenv("LID_START_STEPS_PER_SEC", 200))
    LID_RAMP_STEPS = int(os.getenv("LID_RAMP_STEPS", 200))
    LID_MAX_STEPS = int(os.getenv("LID_MAX_STEPS", 20000))          # chặn chạy mãi khi hỏng công tắc
    LID_STEPS_PER_REV = int(os.getenv("LID_STEPS_PER_REV", 1600))   # theo DIP của TB6600
    # Opto TB6600 nối 3,3 V cần xung dài: 20 µs động cơ chỉ rung, 1000 µs chạy đủ vòng.
    LID_PULSE_US = int(os.getenv("LID_PULSE_US", 1000))

    # Trục thứ hai (driver TB6600 thứ hai + 2 công tắc). Tốc độ, xung, DIP dùng chung LID_*.
    LID2_ENABLED = _env_bool("LID2_ENABLED", False)
    LID2_PUL_PIN = int(os.getenv("LID2_PUL_PIN", 9))
    LID2_DIR_PIN = int(os.getenv("LID2_DIR_PIN", 11))
    LID2_HOME_PIN = int(os.getenv("LID2_HOME_PIN", 7))
    LID2_END_PIN = int(os.getenv("LID2_END_PIN", 8))
    LID2_OPEN_DIR_HIGH = _env_bool("LID2_OPEN_DIR_HIGH", True)
    LID2_LIMIT_ACTIVE_LOW = _env_bool("LID2_LIMIT_ACTIVE_LOW", LID_LIMIT_ACTIVE_LOW)
    # Nắp của trục nằm trên ô nào (số ô in trên cửa, cách nhau dấu phẩy), ví dụ LID1_BOXES=3.
    # Lệnh drone `lid: true` cho ô không thuộc trục nào ⇒ Pi báo NO_LID, không mở nhầm nắp.
    # Cả hai để trống ⇒ mọi lệnh drone dùng trục 1 (như trước).
    LID1_BOXES = _env_int_list("LID1_BOXES", "")
    LID2_BOXES = _env_int_list("LID2_BOXES", "")

    # Tốc độ/xung chỉnh trên bảng điều khiển kỹ thuật, ghi đè LID_* (riêng từng Pi, không commit).
    LID_TUNING_FILE = os.getenv("LID_TUNING_FILE", str(Path(__file__).parent / "lid_tuning.json"))
    # Vị trí bàn trượt (vòng cách gốc) theo đếm bước — chỉ dùng khi chưa có công tắc hành trình
    # (LID_REQUIRE_LIMIT_SWITCH=false); giữ qua khởi động lại để Mở/Đóng chỉ chạy phần còn thiếu tới đầu ray.
    LID_POSITION_FILE = os.getenv("LID_POSITION_FILE", str(Path(__file__).parent / "lid_position.json"))
    # Bản đồ chân admin sửa trên web (lệnh hw-config) — ghi đè `.env`, xem config/hardware_config.py.
    HARDWARE_CONFIG_FILE = os.getenv("HARDWARE_CONFIG_FILE", str(Path(__file__).parent / "hardware_config.json"))
    # Script root cập nhật dòng `gpio=…=op,dl` (relay về mức thấp lúc khởi động) và ExecStopPost khi đổi chân relay.
    BOOT_RELAY_SCRIPT = os.getenv("BOOT_RELAY_SCRIPT", str(Path(__file__).parent.parent / "scripts" / "boot_relay_pins.py"))
    # Nhật ký điều khiển (mở ô, chạy nắp) chờ gửi lên backend — giữ qua mất mạng và khởi động lại.
    CONTROL_LOG_FILE = os.getenv("CONTROL_LOG_FILE", str(Path(__file__).parent / "control_log_outbox.jsonl"))
    # Bỏ qua phát xung vật lý cho nắp trượt khi nhận lệnh MQTT (chỉ gửi log & bản tin kết quả MQTT)
    LID_BYPASS_PHYSICAL_MOTION = _env_bool("LID_BYPASS_PHYSICAL_MOTION", False)
    # Lệnh nắp drone: bật khi đã lắp công tắc hành trình — chạy hết số bước mà không chạm công tắc thì báo
    # FAILED thay vì "đã mở theo số bước, chưa xác nhận".
    LID_REQUIRE_LIMIT_SWITCH = _env_bool("LID_REQUIRE_LIMIT_SWITCH", False)
    # Nhớ commandId lệnh nắp drone đã chạy chừng này giây để lệnh gửi lại không chạy motor lần hai.
    DRONE_LID_COMMAND_MEMORY_S = int(os.getenv("DRONE_LID_COMMAND_MEMORY_S", 3600))
    # Lệnh nắp và lệnh mở cửa ô đã nhận (commandId → kết quả), giữ qua khởi động lại: lệnh gửi lại sau khi
    # tiến trình chạy lại không chạy motor / nhả khoá lần hai.
    COMMAND_JOURNAL_FILE = os.getenv("COMMAND_JOURNAL_FILE", str(Path(__file__).parent / "command_journal.json"))

    # ─── Hardware ───
    TOTAL_SLOTS = int(os.getenv("TOTAL_SLOTS", 24))
    MAX_CABINETS = 1
    SERVO_OPEN_ANGLE = int(os.getenv("SERVO_OPEN_ANGLE", 90))
    SERVO_CLOSE_ANGLE = int(os.getenv("SERVO_CLOSE_ANGLE", 0))
    SENSOR_DEBOUNCE_MS = int(os.getenv("SENSOR_DEBOUNCE_MS", 200))

    # ─── Network / Backend ───
    BACKEND_API_URL = os.getenv("BACKEND_API_URL", "")
    BACKEND_HEALTH_URL = os.getenv("BACKEND_HEALTH_URL", "")
    
    # ─── Firmware ───
    FIRMWARE_VERSION = os.getenv("FIRMWARE_VERSION", "v1.0.0")

    # ─── Database (PostgreSQL) ───
    # DATABASE_PATH chỉ là tham số legacy (SQLite) — DatabaseManager hiện bỏ qua và dùng POSTGRES_*
    DATABASE_PATH = os.getenv("DATABASE_PATH", "locker.db")
    POSTGRES_HOST = os.getenv("POSTGRES_HOST", "localhost")
    POSTGRES_PORT = int(os.getenv("POSTGRES_PORT", 5432))
    POSTGRES_DB = os.getenv("POSTGRES_DB", "iot_locker")
    POSTGRES_USER = os.getenv("POSTGRES_USER", "postgres")
    POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "postgres")

    def update_mqtt_config(self, db_config: dict):
        """Cập nhật cấu hình MQTT từ database (ghi đè env)."""
        if not db_config:
            return
        
        self.MQTT_BROKER = db_config.get("broker", self.MQTT_BROKER)
        self.MQTT_PORT_SSL = db_config.get("port", self.MQTT_PORT_SSL) # Mặc định IoT dùng SSL port
        self.MQTT_USERNAME = db_config.get("username", self.MQTT_USERNAME)
        self.MQTT_PASSWORD = db_config.get("password", self.MQTT_PASSWORD)
        self.MQTT_USE_TLS = db_config.get("useTls", self.MQTT_USE_TLS)
        
        logger.info(f"Settings updated from DB: broker={self.MQTT_BROKER}")

    def update_system_config(self, db_manager):
        """Cập nhật các cấu hình hệ thống từ database."""
        max_cabs = db_manager.get_system_setting("max_cabinets")
        if max_cabs is not None:
            try:
                self.MAX_CABINETS = int(max_cabs)
                logger.info(f"Settings updated from DB: MAX_CABINETS={self.MAX_CABINETS}")
            except ValueError:
                logger.error(f"Invalid value for max_cabinets in DB: {max_cabs}")


settings = Settings()
