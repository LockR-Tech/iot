import os
import shutil
import time
import signal
import sys
import threading
from config.settings import settings
from infracstructure.mqtt_client import MQTTClientWrapper
from infracstructure.serial_manager import SerialManager
from infracstructure.cabinet_state import CabinetState
from hardware.rpi_locker import HardwareController
from infracstructure.database import DatabaseManager
from services.locker_service import LockerService
from services.heartbeat_service import HeartbeatService
from services.discovery_service import DiscoveryService, UnconfiguredAnnouncer
from services.ble_service import BleAdvertiserService
from services.ble_gatt_service import BleGattService
from services.ble_open_token import PublicKeyStore
from services.control_log import ControlLog
from services.kiosk_display import KioskDisplay
from services.wifi_auto import WifiAutoSwitcher
from infracstructure.wifi import WifiManager, WifiSecret
from utils.logger import get_logger

logger = get_logger("Main")

# ─── Graceful shutdown ───
_running = True
_exit_code = 0
# Lệnh restart: dừng êm không xong trong chừng này giây (luồng nào đó treo) thì ép thoát.
RESTART_FORCE_EXIT_SECONDS = 20
# Pi chưa gán tủ báo discovery lại sau chừng này giây — phải nhỏ hơn cửa sổ online 150 s của iot-service.
UNCONFIGURED_DISCOVERY_INTERVAL_S = 60


def _signal_handler(sig, frame):
    global _running
    logger.info(f"Received signal {sig}, shutting down...")
    _running = False


def _request_restart(code: int):
    """Lệnh restart từ backend (LockerService đã báo ACCEPTED): dừng các dịch vụ như khi nhận SIGTERM
    nhưng thoát với mã khác 0 để systemd chạy lại lockr-controller. Không reboot máy."""
    global _running, _exit_code
    _exit_code = code
    _running = False
    watchdog = threading.Timer(RESTART_FORCE_EXIT_SECONDS, os._exit, args=(code,))
    watchdog.daemon = True
    watchdog.start()


signal.signal(signal.SIGINT, _signal_handler)
signal.signal(signal.SIGTERM, _signal_handler)


def main():
    import logging
    from utils.logger import set_global_log_level
    # Default level is INFO for startup, we'll quiet it down later
    set_global_log_level(logging.INFO)

    logger.info("=" * 60)
    logger.info("  AISL Smart Locker System – Starting...")
    logger.info("=" * 60)
    logger.info(f"  MAC Address : {settings.MAC_ADDRESS}")
    logger.info(f"  Firmware    : {settings.FIRMWARE_VERSION}")
    logger.info("=" * 60)


    logger.info(f"   MQTT Broker : {settings.MQTT_BROKER}:{settings.MQTT_PORT_SSL if settings.MQTT_USE_TLS else settings.MQTT_PORT} ({settings.MQTT_TRANSPORT})")
    logger.info(f"   Serial Port : {settings.SERIAL_PORT}")

    # 2. Khởi tạo tầng Hardware (GPIO simulation)
    hw_controller = HardwareController()
    logger.info("[2/7] Hardware controller initialized")

    # 3. Khởi tạo phần cứng điều khiển khoá
    # SIMULATION=true cho phép chạy trên PC không có phần cứng (mặc định false).
    # HARDWARE_BACKEND=gpio: relay + cảm biến nối thẳng GPIO của Pi; mặc định rs485 (Arduino).
    # Hai loại có cùng giao diện nên các service bên dưới không phân biệt.
    simulation = os.getenv("SIMULATION", "false").lower() == "true"
    lids = {}   # {số trục: LidController}
    if settings.HARDWARE_BACKEND == "gpio" and not simulation:
        from hardware.factory import create_gpio_hardware
        serial_manager, lids = create_gpio_hardware(settings)
        logger.info(f"[3/7] GPIO hardware initialized (lid axes: {sorted(lids) or 'off'})")
    else:
        serial_manager = SerialManager(
            port=settings.SERIAL_PORT,
            baud_rate=settings.SERIAL_BAUD_RATE,
            simulation=simulation
        )
        logger.info("[3/7] Serial manager initialized")

    # 4. Khởi tạo Database Manager
    db_manager = DatabaseManager(settings.DATABASE_PATH)
    logger.info(f"[4/7] Database manager ready")

    # 4.1 Cập nhật settings từ DB (nếu có)
    settings.update_system_config(db_manager)
    mqtt_db_config = db_manager.get_mqtt_config()
    if mqtt_db_config:
        settings.update_mqtt_config(mqtt_db_config)
        logger.info("[4.1/7] MQTT settings overridden from Database")

    # 5. Khởi tạo Cabinet State
    # Tủ dự phòng từ LOCKER_ID (.env) khi Pi chưa được admin gán vào tủ nào (ADR-0008)
    cabinet_state = CabinetState(db_manager=db_manager,
                                 fallback_locker_id=settings.LOCKER_ID,
                                 fallback_slave_id=settings.GPIO_SLAVE_ID)
    if cabinet_state.is_configured:
        cabs = cabinet_state.all_cabinets
        source = "admin" if cabinet_state.provisioned_cabinets else "LOCKER_ID trong .env"
        logger.info(f"[5/7] Serving {len(cabs)} locker(s) ({source})")
        for i, c in enumerate(cabs):
            logger.info(f"   {i+1}. lockerId={c['id']} {c['name']} (slaveId={c.get('slaveId', 1)})")
    else:
        logger.info("[5/7] System state: NOT CONFIGURED — chờ admin gán Pi vào tủ (hoặc đặt LOCKER_ID)")

    # 4.1.1 Wi-Fi + màn kiosk (admin điều khiển từ web qua MQTT; bảng /service dùng chung WifiManager).
    # Máy không có NetworkManager (PC chạy giả lập) ⇒ không quản lý Wi-Fi.
    wifi = WifiManager() if shutil.which("nmcli") else None
    wifi_auto = WifiAutoSwitcher(wifi) if wifi is not None else None
    kiosk = KioskDisplay()

    # 4.2 Chạy Config API server (Local)
    from infracstructure.config_api import start_config_api
    start_config_api(db_manager, cabinet_state, port=8000,
                     hardware=serial_manager, lids=lids, wifi=wifi, kiosk=kiosk, wifi_auto=wifi_auto)
    logger.info("[4.2/7] Local Config API started on port 8000")

    # 6. Khởi tạo MQTT Client & Heartbeat (chưa connect)
    mqtt_wrapper = MQTTClientWrapper(on_message_callback=None)
    
    heartbeat_service = HeartbeatService(
        mqtt_client=mqtt_wrapper,
        cabinet_state=cabinet_state,
        interval=cabinet_state.heartbeat_interval if cabinet_state.is_configured else 60,
        hardware=serial_manager,
        network=(lambda: {**wifi.brief(), "autoSwitch": wifi_auto.config()["enabled"]}) if wifi else None,
    )

    # 8. Khởi tạo Discovery Service
    discovery_service = DiscoveryService(mqtt_wrapper, serial_manager, cabinet_state=cabinet_state)
    logger.info("[6/7] Components initialized (Heartbeat, MQTT Client, Discovery)")

    # 7. Khởi tạo Locker Service
    locker_service = LockerService(
        mqtt_client=mqtt_wrapper,
        hardware_controller=hw_controller,
        serial_manager=serial_manager,
        cabinet_state=cabinet_state,
        heartbeat_service=heartbeat_service,
        db_manager=db_manager,
        discovery_service=discovery_service,
        exit_process=_request_restart,
        lids=lids,
        command_journal_file=settings.COMMAND_JOURNAL_FILE,
        wifi=wifi,
        wifi_secret=WifiSecret() if wifi is not None else None,
        wifi_auto=wifi_auto,
        kiosk=kiosk,
    )
    logger.info("[7/7] Services ready (Locker, Heartbeat, Discovery)")

    serial_manager.on_door_event = locker_service.handle_door_event
    serial_manager.on_reconnect = discovery_service.discover_and_report
    mqtt_wrapper.callback = locker_service.handle_incoming_message

    # Nhật ký điều khiển: mọi lần kích relay và mọi lượt chạy nắp, bất kể lệnh từ đâu.
    control_log = ControlLog(mqtt_wrapper, settings.CONTROL_LOG_FILE,
                             locker_id=lambda: cabinet_state.primary_locker_id,
                             box_id_for_slot=cabinet_state.box_id_for_slot)
    if hasattr(serial_manager, "on_pulse"):
        serial_manager.on_pulse = control_log.box_pulsed
    for lid in lids.values():
        lid.on_finish = control_log.lid_finished

    # Mỗi lần (kết nối lại) broker: báo discovery + heartbeat ngay để backend biết Pi đang online
    # và phục vụ tủ nào (heartbeat QoS 0 gửi lúc chưa kết nối thì mất, chờ tới 60 s); gửi nhật ký còn chờ.
    def _on_mqtt_connected():
        discovery_service.discover_and_report()
        heartbeat_service.publish_now()
        control_log.wake()
    mqtt_wrapper.on_connected = _on_mqtt_connected

    # Start services at INFO level
    logger.info("System initializing...")

    # 8. Kết nối MQTT, Heartbeat & khởi động BLE Advertising
    locker_service.refresh_subscriptions()
    mqtt_wrapper.start()
    heartbeat_service.start()
    control_log.start()
    if wifi_auto is not None:
        wifi_auto.start()   # chỉ quét khi admin đã bật tự chuyển Wi-Fi

    # 9. BLE: GATT server mở ô bằng mã backend ký (F3-G11) — tự quảng bá tên LOCKR_<mã tủ>.
    # Không chạy được (không có Bluetooth/bless) thì chỉ phát beacon để app nhận ra tủ ở gần.
    ble_service = BleAdvertiserService(cabinet_state=cabinet_state)
    ble_gatt = None
    if settings.BLE_ENABLED and settings.BLE_GATT_ENABLED:
        from infracstructure.service_panel import DEFAULT_BACKEND
        key_store = PublicKeyStore(settings.BLE_PUBLIC_KEY_FILE,
                                   settings.BACKEND_API_URL or DEFAULT_BACKEND,
                                   env_key=settings.BLE_PUBLIC_KEY)
        ble_gatt = BleGattService(cabinet_state, serial_manager, key_store,
                                  name_fn=ble_service.resolve_device_name, control_log=control_log,
                                  require_door_sensor=lambda: settings.REQUIRE_DOOR_SENSOR,
                                  used_nonces_file=settings.BLE_USED_NONCES_FILE)
        if not ble_gatt.start():
            ble_service.start()
    else:
        ble_service.start()

    logger.warning("✅ System is READY (Logged at WARNING level)")

    # Pi chưa gán tủ thì không có heartbeat: báo lại discovery định kỳ để backend vẫn thấy Pi online
    # (cửa sổ 150 s) — KTV mới quét QR / chọn được Pi trong danh sách khi lắp đặt tủ (F3-G12).
    announcer = UnconfiguredAnnouncer(UNCONFIGURED_DISCOVERY_INTERVAL_S)
    try:
        while _running:
            time.sleep(1)
            if announcer.tick(cabinet_state.is_configured, mqtt_wrapper.is_connected):
                threading.Thread(target=discovery_service.discover_and_report, daemon=True).start()
    except KeyboardInterrupt:
        pass
    finally:
        logger.info("Shutting down...")
        if ble_gatt:
            ble_gatt.stop()
        ble_service.stop()
        control_log.stop()
        if wifi_auto is not None:
            wifi_auto.stop()
        heartbeat_service.stop()
        locker_service.shutdown()
        for lid in lids.values():
            lid.shutdown()
        serial_manager.close()
        mqtt_wrapper.stop()
        if _exit_code:
            logger.warning(f"Thoát với mã {_exit_code} để systemd khởi động lại lockr-controller")
        logger.info("Goodbye!")
    return _exit_code


if __name__ == "__main__":
    sys.exit(main())
