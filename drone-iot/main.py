"""Bridge telemetry drone Lock.R: đọc MAVLink từ autopilot, phát camera stream tích hợp nhận diện ArUco và gửi telemetry lên MQTT.

    python main.py             đọc MAVLink, mở camera stream và gửi telemetry lên broker
    python main.py --print     chỉ in telemetry, không gửi MQTT
"""
import argparse
import json
import logging
import signal
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from lockr_drone.config import Settings, load_env_file
from lockr_drone.mavlink_reader import MavlinkReader
from lockr_drone.state import DroneState
from lockr_drone.telemetry import build_payload, link_state
from lockr_drone.camera import CameraStreamerServer
from lockr_drone import tunnel
from lockr_drone.delivery import DeliveryTracker
from lockr_drone.release import ServoReleaser, gpio_backend_available
from lockr_drone.blackbox import CRITICAL, INFO, WARNING, FlightRecorder

log = logging.getLogger("bridge")
SUMMARY_EVERY_S = 60


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--print", dest="print_only", action="store_true", help="chỉ in telemetry, không gửi MQTT")
    parser.add_argument("--count", type=int, default=0, help="dừng sau N bản tin (0 = chạy mãi)")
    parser.add_argument("--no-camera", dest="no_camera", action="store_true", help="tắt camera stream")
    parser.add_argument("--camera-port", type=int, default=8080, help="cổng phát video camera (mặc định 8080)")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    load_env_file(Path(__file__).with_name(".env"))
    settings = Settings.from_env()
    problems = settings.problems(mqtt=not args.print_only)
    if problems:
        log.error("Cấu hình thiếu: %s", "; ".join(problems))
        return 2

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())

    state = DroneState(battery_cells=settings.battery_cells)

    # F1-G29 — hộp đen: ghi mọi chuyến bay (arm → disarm) xuống thẻ nhớ của Pi, kể cả khi mất mạng.
    recorder = None
    uploader = None
    if settings.blackbox_enabled:
        blackbox_dir = Path(settings.blackbox_dir) if settings.blackbox_dir else Path(__file__).with_name("blackbox")
        recorder = FlightRecorder(
            blackbox_dir, settings.drone_id, battery_cells=settings.battery_cells,
            pre_roll_s=settings.blackbox_pre_roll_s, post_roll_s=settings.blackbox_post_roll_s,
        )
        log.info("Hộp đen bật: %s", blackbox_dir)
        if not args.print_only and settings.blackbox_upload_url:
            if settings.device_key:
                from lockr_drone.flight_log_uploader import FlightLogUploader
                uploader = FlightLogUploader(
                    blackbox_dir, settings.drone_id, settings.device_key, settings.blackbox_upload_url,
                    is_busy=lambda: recorder.recording,
                    keep_days=settings.blackbox_keep_days, max_disk_mb=settings.blackbox_max_disk_mb,
                )
                recorder.on_closed = uploader.wake
            else:
                log.warning("Hộp đen chỉ lưu trên Pi: thiếu DEVICE_KEY nên không ký được bản tải lên máy chủ")
        # Phiên dở của lần chạy trước (mất điện / khởi động lại giữa chuyến): đóng lại để tải lên.
        threading.Thread(target=recorder.recover, name="blackbox-recover", daemon=True).start()

    publisher = None
    if not args.print_only:
        from lockr_drone.mqtt_publisher import MqttPublisher
        publisher = MqttPublisher(settings)

    # Chỉ xin mở nắp khi có nhiệm vụ và camera thấy ĐÚNG mã ô đích ổn định (xem lockr_drone/delivery.py).
    tracker = DeliveryTracker(
        settings.drone_id,
        dictionary=settings.aruco_dictionary,
        stable_frames=settings.aruco_stable_frames,
        stable_seconds=settings.aruco_stable_seconds,
        lost_reset_s=settings.aruco_lost_reset_s,
        response_timeout_s=settings.delivery_response_timeout_s,
        lid_timeout_s=settings.delivery_lid_timeout_s,
        max_requests=settings.delivery_max_requests,
        target_poll_s=settings.target_poll_s,
        servo_enabled=settings.servo_release_enabled,
        # Nắp mở rồi vẫn chưa nhả: chờ camera đo độ cao tới mã ArUco ô đích dưới ngưỡng. RELEASE_MAX_HEIGHT_M là số
        # mặc định; backend gửi ngưỡng admin cấu hình kèm lệnh giao hàng thì dùng số đó.
        release_max_height_m=settings.release_max_height_m,
        release_height_frames=settings.release_height_frames,
        release_height_timeout_s=settings.release_height_timeout_s,
        camera_available=not args.no_camera,
    )
    if args.no_camera:
        log.warning("Tắt camera (--no-camera) ⇒ không đo được độ cao tới mã ArUco: bỏ điều kiện độ cao nhả hàng")
    else:
        log.info("Điều kiện nhả hàng: độ cao tới mã ArUco ≤ %.2f m (mặc định, hệ thống gửi ngưỡng thì theo hệ thống) "
                 "trong %d frame liên tiếp, chờ tối đa %s",
                 settings.release_max_height_m, settings.release_height_frames,
                 f"{settings.release_height_timeout_s:g} giây" if settings.release_height_timeout_s else "không giới hạn")

    # Servo nhả hàng: tủ báo nắp đã mở ⇒ backend gửi lệnh nhả ⇒ quay servo ở luồng riêng (xem lockr_drone/release.py).
    releaser = None
    if settings.servo_release_enabled:
        import servo as servo_hw   # servo.py cạnh main.py: điều khiển MG996R qua lgpio / gpiozero / gpiod

        gpio = gpio_backend_available()   # gửi kèm báo cáo nhả hàng để nhật ký biết servo chạy bằng thư viện nào
        if gpio is None:
            log.error("SERVO_RELEASE_ENABLED=true nhưng Python đang chạy không có lgpio/gpiozero/gpiod — lệnh nhả "
                      "hàng sẽ báo lỗi. Tạo venv bằng --system-site-packages hoặc cài python3-lgpio (README § Servo).")
        else:
            log.info("Servo nhả hàng: GPIO%d, mở %.0f°, khoá %.0f°, giữ %.1f giây (thư viện %s)",
                     settings.servo_gpio_pin, settings.servo_open_angle, settings.servo_lock_angle,
                     settings.servo_hold_s, gpio)
        releaser = ServoReleaser(
            move=lambda angle: servo_hw.set_servo_angle(angle, pin=settings.servo_gpio_pin,
                                                        hold_s=settings.servo_move_s),
            open_angle=settings.servo_open_angle,
            lock_angle=settings.servo_lock_angle,
            hold_s=settings.servo_hold_s,
            attempts=settings.servo_release_attempts,
        )

    def run_release() -> None:
        result = releaser.release()
        if recorder is not None:
            recorder.event("PARCEL_RELEASE", INFO if result.ok else CRITICAL,
                           "Servo đã nhả hàng" if result.ok else f"Servo không nhả được hàng: {result.error}",
                           ok=result.ok, attempts=result.attempts, error=result.error, warning=result.warning)
        tracker.release_finished(result.ok, result.attempts, result.error, result.warning,
                                 releaser.details(result, settings.servo_gpio_pin, gpio))

    def run_servo_test(test_req: dict) -> None:
        try:
            import servo as servo_hw

            test_gpio = gpio_backend_available()
            raw_hold = test_req.get("holdSeconds")
            try:
                hold_s = max(0.5, min(15.0, float(raw_hold))) if raw_hold is not None else settings.servo_hold_s
            except (TypeError, ValueError):
                hold_s = settings.servo_hold_s
            log.info("Bắt đầu xoay thử servo: GPIO%d, mở %.0f°, khoá %.0f°, giữ %.1f giây (thư viện %s)",
                     settings.servo_gpio_pin, settings.servo_open_angle, settings.servo_lock_angle,
                     hold_s, test_gpio or "none")
            test_releaser = ServoReleaser(
                move=lambda angle: servo_hw.set_servo_angle(angle, pin=settings.servo_gpio_pin,
                                                            hold_s=settings.servo_move_s),
                open_angle=settings.servo_open_angle,
                lock_angle=settings.servo_lock_angle,
                hold_s=hold_s,
                attempts=settings.servo_release_attempts,
            )
            result = test_releaser.release()
            tracker.servo_test_finished(
                test_req, result.ok, result.attempts, result.error, result.warning,
                test_releaser.details(result, settings.servo_gpio_pin, test_gpio),
            )
        except Exception as exc:
            log.exception("Lỗi chạy xoay thử servo: %s", exc)
            tracker.servo_test_finished(test_req, False, 0, f"{type(exc).__name__}: {exc}")

    def publish_delivery(payload: dict) -> bool:
        if publisher is None:
            print(json.dumps(payload, ensure_ascii=False), flush=True)
            return True
        if publisher.publish_delivery_event(payload):
            log.info("Đã gửi %s (mission=%s order=%s locker=%s aruco=%s)", payload.get("eventType"),
                     payload.get("missionId"), payload.get("orderId"), payload.get("lockerId"),
                     payload.get("arucoMarkerId"))
            return True
        log.warning("Không gửi được %s (MQTT chưa kết nối) — sẽ thử lại theo hẹn giờ",
                    payload.get("eventType"))
        return False

    # Khởi động camera streamer ngầm tích hợp ArUco Vision (phát tại /stream.mjpg và /api/status)
    camera_server = None
    quick_tunnel = None
    if not args.no_camera:
        camera_server = CameraStreamerServer(
            port=args.camera_port,
            state=state,
            settings=settings,
            on_marker_detected=publish_delivery,
            tracker=tracker,
        )
        camera_server.start()
        # F1-G16: camera ra Internet qua Cloudflare Tunnel (link ký có hạn do backend cấp).
        if settings.camera_tunnel == "quick" and settings.effective_camera_stream_secret:
            quick_tunnel = tunnel.QuickTunnel(args.camera_port)
            quick_tunnel.start()
        tunnel.configure(settings.camera_public_url, quick_tunnel)

    if publisher is not None:
        publisher.delivery_command_listener = tracker.handle_command
        publisher.on_connected = tracker.request_target_now
        publisher.start()

    reader = MavlinkReader(state, settings.mavlink_port, settings.mavlink_baud, settings.message_rate_hz,
                           recorder=recorder, blackbox_rate_hz=settings.blackbox_rate_hz)
    reader.start()
    if uploader is not None:
        uploader.start()

    # Mốc ghi vào hộp đen khi đổi (so với nhịp trước).
    last_delivery_state = None
    last_mqtt_connected = None

    def record_milestones() -> None:
        nonlocal last_delivery_state, last_mqtt_connected
        delivery = tracker.snapshot()
        recorder.set_mission(delivery.get("targetMissionId"), delivery.get("targetOrderId"))
        if delivery["state"] != last_delivery_state:
            if last_delivery_state is not None:
                severity = (CRITICAL if delivery["state"] == "RELEASE_FAILED"
                            else WARNING if delivery["state"] == "FAILED" else INFO)
                recorder.event("DELIVERY_STATE", severity, delivery.get("message"),
                               state=delivery["state"], previous=last_delivery_state,
                               orderId=delivery.get("targetOrderId"), lockerId=delivery.get("targetLockerId"),
                               markerId=delivery.get("targetMarkerId"),
                               markerHeightM=delivery.get("markerHeightM"),
                               releaseHeightM=delivery.get("releaseHeightM"),
                               releaseMaxHeightM=delivery.get("releaseMaxHeightM"))
            last_delivery_state = delivery["state"]
        if publisher is not None and publisher.connected != last_mqtt_connected:
            if last_mqtt_connected is not None:
                if publisher.connected:
                    recorder.event("MQTT_CONNECTED", INFO, "Có lại kết nối máy chủ (MQTT)")
                else:
                    recorder.event("MQTT_DISCONNECTED", WARNING, "Mất kết nối máy chủ (MQTT)")
            last_mqtt_connected = publisher.connected

    # Sự kiện độ cao nhả hàng (RELEASE_HEIGHT_WAITING / RELEASE_HEIGHT_REACHED): ghi hộp đen một lần, gửi backend
    # để ghi nhật ký giao tiếp; mất MQTT thì giữ lại gửi vòng sau.
    recorded_height_events: set[str] = set()

    def flush_height_events() -> None:
        while True:
            event = tracker.due_event()
            if event is None:
                return
            if recorder is not None and event["messageId"] not in recorded_height_events:
                recorded_height_events.add(event["messageId"])
                reached = event["eventType"] == "RELEASE_HEIGHT_REACHED"
                height = event.get("heightM")
                limit = event.get("releaseMaxHeightM")
                text = (f"Độ cao tới mã ArUco {height:.2f} m ≤ {limit:.2f} m — bắt đầu nhả hàng" if reached
                        else f"Nắp đã mở — chờ hạ độ cao tới mã ArUco xuống ≤ {limit:.2f} m mới nhả hàng"
                        + (f" (hiện {height:.2f} m)" if height is not None else ""))
                recorder.event(event["eventType"], INFO, text, orderId=event.get("orderId"),
                               lockerId=event.get("lockerId"), markerId=event.get("arucoMarkerId"),
                               heightM=height, releaseMaxHeightM=limit,
                               releaseMethod=event.get("releaseMethod"), waitedSeconds=event.get("waitedSeconds"))
            if publisher is not None and not (publisher.connected and publish_delivery(event)):
                tracker.event_failed(event)
                return
            if publisher is None:
                publish_delivery(event)

    sequence = sent = dropped = 0
    last_summary = time.monotonic()
    try:
        while not stop.wait(settings.publish_interval_s):
            tracker.tick()
            if recorder is not None:
                try:
                    record_milestones()
                    recorder.tick()
                except Exception:
                    log.exception("Hộp đen lỗi trong nhịp chính")
            if releaser is not None and tracker.claim_release():
                threading.Thread(target=run_release, name="servo-release", daemon=True).start()
            try:
                flush_height_events()
            except Exception:
                log.exception("Lỗi gửi / ghi sự kiện độ cao nhả hàng")
            servo_test_req = tracker.claim_servo_test()
            if servo_test_req is not None:
                threading.Thread(target=run_servo_test, args=(servo_test_req,), name="servo-test", daemon=True).start()
            if publisher is not None and publisher.connected:
                request = tracker.due_target_request()
                if request:
                    publish_delivery(request)
                # Kết quả nhả hàng (servo hoặc giả lập demo): báo backend để đóng nắp.
                report = tracker.due_drop_report()
                if report and not publish_delivery(report):
                    tracker.drop_report_failed()
                servo_report = tracker.due_servo_test_report()
                if servo_report and not publish_delivery(servo_report):
                    tracker.servo_test_report_failed(servo_report)
            elif publisher is None:
                report = tracker.due_drop_report()
                if report:
                    publish_delivery(report)
                servo_report = tracker.due_servo_test_report()
                if servo_report:
                    publish_delivery(servo_report)
            sequence += 1
            snapshot = state.snapshot()
            payload = build_payload(
                snapshot, settings.drone_id, sequence,
                settings.heartbeat_timeout_s, settings.stale_after_s,
                aruco=camera_server.capture.vision_telemetry() if camera_server is not None else None,
            )
            if publisher is None:
                print(json.dumps(payload, ensure_ascii=False), flush=True)
            elif publisher.publish_telemetry(payload):
                sent += 1
            else:
                dropped += 1
            # Một dòng mỗi phút để log không trôi mà vẫn thấy bridge còn sống.
            if publisher is not None and time.monotonic() - last_summary >= SUMMARY_EVERY_S:
                log.info("mqtt=%s mavlink=%s · đã gửi %d, bỏ %d (không có kết nối broker)",
                         "connected" if publisher.connected else "disconnected",
                         link_state(snapshot, settings.heartbeat_timeout_s), sent, dropped)
                publisher.publish_discovery()
                sent = dropped = 0
                last_summary = time.monotonic()
            if args.count and sequence >= args.count:
                break
    finally:
        reader.stop()
        if uploader is not None:
            uploader.stop()
        if recorder is not None:
            recorder.shutdown()
        if quick_tunnel is not None:
            quick_tunnel.stop()
        if camera_server is not None:
            camera_server.stop()
        if publisher is not None:
            publisher.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
