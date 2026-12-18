"""Camera Streamer tích hợp nhận diện mã ArUco cho Drone (MJPEG Stream).
Hỗ trợ cả Raspberry Pi CSI Camera (Picamera2 trên Pi 5) và USB Camera (OpenCV V4L2).
Tự động phát video tại http://0.0.0.0:8080/stream.mjpg cho Web Admin và App KTV xem trực tiếp kèm HUD.
Mỗi frame: dò mọi mã ArUco khi có nhiệm vụ, chuyển cho `DeliveryTracker` — chỉ mã của ô đích trong nhiệm vụ đang giao,
ổn định đủ lâu, mới thành MARKER_DETECTED gửi backend (backend gửi lệnh mở nắp trượt cho tủ).
"""
import io
import json
import logging
import os
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlsplit

from lockr_drone import camera_token, tunnel

log = logging.getLogger("camera")

try:
    from picamera2 import Picamera2
    PICAMERA2_AVAILABLE = True
except Exception:
    PICAMERA2_AVAILABLE = False

try:
    import cv2
    import numpy as np
    OPENCV_AVAILABLE = True
except Exception:
    OPENCV_AVAILABLE = False


class CameraCapture:
    def __init__(self, device_index=0, width=640, height=480, fps=30, on_marker_detected=None,
                 tracker=None, dictionary="DICT_4X4_50", marker_size_m=0.08, jpeg_quality=60,
                 tunnel_width=480, tunnel_height=360, tunnel_jpeg_quality=48):
        self.device_index = device_index
        self.width = width
        self.height = height
        self.fps = max(5, int(fps))
        self.jpeg_quality = max(30, min(95, int(jpeg_quality)))
        self.tunnel_width = max(160, int(tunnel_width))
        self.tunnel_height = max(120, int(tunnel_height))
        self.tunnel_jpeg_quality = max(25, min(90, int(tunnel_jpeg_quality)))
        self.picam2 = None
        self.cap = None
        self.lock = threading.Lock()
        self.frame_cond = threading.Condition(self.lock)
        self.current_frame = None
        self.current_tunnel_frame = None
        self._pending_tunnel_frame = None
        self._tunnel_clients = 0
        self.frame_seq = 0
        self.running = False
        self.mode = "none"
        # on_marker_detected(payload): gửi bản tin MARKER_DETECTED mà tracker quyết định.
        self.on_marker_detected = on_marker_detected
        self.tracker = tracker
        self.dictionary_name = dictionary
        self.marker_size_m = marker_size_m

        # Trạng thái hiển thị (đọc từ tracker mỗi frame) & HUD
        self.state = tracker.state if tracker else "NO_TARGET"
        self.status_message = tracker.message if tracker else "Chưa có bộ theo dõi nhiệm vụ"
        self.last_detected_id = None
        self.cur_x = None
        self.cur_y = None
        self.cur_z = None
        # Lần cuối thấy mã (id, pose, monotonic) — telemetry 1 Hz đọc lại, không mất số vì một frame trượt mã.
        self._last_seen = None

        # ArUco Detector
        self.detector = None
        self.camera_matrix = None
        self.dist_coeffs = None
        self.object_points = None
        self._calibration = None          # (ma trận, hệ số méo, (rộng, cao) lúc hiệu chuẩn)
        self._intrinsics_size = None      # kích thước khung hình ứng với camera_matrix hiện tại
        self._init_aruco()

    def _init_aruco(self):
        if not OPENCV_AVAILABLE:
            return
        try:
            dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, self.dictionary_name))
            parameters = cv2.aruco.DetectorParameters()
            self.detector = cv2.aruco.ArucoDetector(dictionary, parameters)

            marker_size_m = self.marker_size_m  # cạnh marker in trên ô tủ (ARUCO_MARKER_SIZE_M)
            half = marker_size_m / 2.0
            self.object_points = np.array([
                [-half,  half, 0.0],
                [ half,  half, 0.0],
                [ half, -half, 0.0],
                [-half, -half, 0.0]
            ], dtype=np.float32)

            calib_file = os.getenv("CAMERA_CALIBRATION_FILE",
                                   "/home/lockr/aruco_landing/calibration/camera_calibration.npz")
            self._calibration = None
            if os.path.exists(calib_file):
                calib = np.load(calib_file)
                size = None
                if "image_width" in calib.files and "image_height" in calib.files:
                    size = (int(calib["image_width"]), int(calib["image_height"]))
                self._calibration = (np.asarray(calib["camera_matrix"], dtype=np.float64),
                                     np.asarray(calib["dist_coeffs"], dtype=np.float64), size)
                log.info("Đã tải camera calibration từ %s (đo ở %s)", calib_file,
                         f"{size[0]}x{size[1]}" if size else "độ phân giải không ghi")
            self._set_intrinsics(self.width, self.height)
            log.info("Khởi tạo bộ nhận diện ArUco %s thành công", self.dictionary_name)
        except Exception as e:
            log.warning("Không thể khởi tạo ArUco detector: %s", e)
            self.detector = None

    @staticmethod
    def _find_csi_camera_num():
        """Trả về index camera CSI trong Picamera2, bỏ qua camera USB (uvcvideo)."""
        if not PICAMERA2_AVAILABLE:
            return None
        try:
            infos = Picamera2.global_camera_info() or []
        except Exception as e:
            log.debug("Không lấy được danh sách Picamera2: %s", e)
            return None
        for idx, info in enumerate(infos):
            cam_id = str(info.get("Id", "")).lower()
            model = str(info.get("Model", "")).lower()
            if "usb" in cam_id or "uvc" in cam_id or "usb" in model:
                continue
            return info.get("Num", idx)
        return None

    def _open_csi_camera(self) -> bool:
        csi_num = self._find_csi_camera_num()
        if csi_num is None:
            return False
        picam = None
        try:
            picam = Picamera2(csi_num)
            frame_us = max(16667, int(1_000_000 // max(1, self.fps)))
            video_config = picam.create_video_configuration(
                main={"size": (self.width, self.height), "format": "RGB888"},
                buffer_count=4,
                controls={
                    "FrameRate": self.fps,
                    "FrameDurationLimits": (frame_us, frame_us),
                },
            )
            picam.configure(video_config)
            picam.start()
            self.picam2 = picam
            self.mode = "picamera2"
            log.info("Đã mở camera CSI #%s qua Picamera2 (%dx%d @ %d fps)",
                     csi_num, self.width, self.height, self.fps)
            return True
        except Exception as e:
            log.warning("Không mở được Picamera2 CSI: %s. Thử OpenCV...", e)
            if picam is not None:
                try:
                    picam.close()
                except Exception:
                    pass
            self.picam2 = None
            return False

    def _open_usb_camera(self) -> bool:
        if not OPENCV_AVAILABLE:
            return False

        candidates = []
        for idx in (self.device_index, 0, 1, 2, 3):
            if idx not in candidates:
                candidates.append(idx)

        v4l2_backend = getattr(cv2, "CAP_V4L2", None)
        for idx in candidates:
            for fmt in ("MJPG", "YUYV"):
                cap = None
                try:
                    cap = cv2.VideoCapture(idx, v4l2_backend) if v4l2_backend is not None else cv2.VideoCapture(idx)
                    if not cap.isOpened():
                        cap.release()
                        continue

                    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fmt))
                    cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                    cap.set(cv2.CAP_PROP_FPS, self.fps)
                    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

                    got_frame = False
                    for _ in range(5):
                        ret, frame = cap.read()
                        if ret and frame is not None and frame.size > 0:
                            got_frame = True
                            break
                        time.sleep(0.05)

                    if got_frame:
                        actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                        actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                        self.cap = cap
                        self.mode = "opencv"
                        log.info("Đã mở camera USB qua OpenCV V4L2 (/dev/video%d, %s, %dx%d @ %d fps)",
                                 idx, fmt, actual_w, actual_h, self.fps)
                        return True

                    cap.release()
                except Exception as e:
                    log.debug("Thử mở USB camera /dev/video%d (%s) thất bại: %s", idx, fmt, e)
                    if cap is not None:
                        try:
                            cap.release()
                        except Exception:
                            pass

        self.cap = None
        return False

    def _open_camera(self) -> bool:
        if self._open_csi_camera():
            return True
        if self._open_usb_camera():
            return True
        self.mode = "none"
        return False

    def start(self):
        self.running = True

        if not self._open_camera():
            log.info("Chạy chế độ camera mẫu/chờ (standby test pattern), sẽ tự thử kết nối lại.")

        t = threading.Thread(target=self._capture_loop, daemon=True, name="camera-capture")
        t.start()

    def _capture_loop(self):
        consecutive_failures = 0
        last_reconnect_attempt = time.monotonic()
        frame_interval = 1.0 / max(1, self.fps)

        while self.running:
            loop_t0 = time.monotonic()
            frame_bytes = None

            # Capture từ Picamera2
            if self.mode == "picamera2" and self.picam2:
                try:
                    # "RGB888" của Picamera2 đã xếp byte theo B,G,R — đúng thứ tự OpenCV,
                    # không cvtColor nữa (đảo kênh làm da người thành xanh tím).
                    frame_bgr = self.picam2.capture_array()
                    if OPENCV_AVAILABLE:
                        frame_bytes = self._process_frame_and_annotate(frame_bgr)
                    else:
                        mem = io.BytesIO()
                        self.picam2.capture_file(mem, format="jpeg")
                        frame_bytes = mem.getvalue()
                    consecutive_failures = 0
                except Exception as ex:
                    consecutive_failures += 1
                    log.debug("Lỗi capture Picamera2: %s", ex)

            # Capture từ OpenCV USB
            elif self.mode == "opencv" and self.cap and self.cap.isOpened():
                try:
                    ret, frame_bgr = self.cap.read()
                    if ret and frame_bgr is not None and frame_bgr.size > 0:
                        frame_bytes = self._process_frame_and_annotate(frame_bgr)
                        consecutive_failures = 0
                    else:
                        consecutive_failures += 1
                except Exception as ex:
                    consecutive_failures += 1
                    log.debug("Lỗi capture OpenCV: %s", ex)

                if consecutive_failures >= 15:
                    log.warning("Mất tín hiệu camera USB (%d frame lỗi liên tiếp) — đang mở lại...",
                                consecutive_failures)
                    try:
                        self.cap.release()
                    except Exception:
                        pass
                    self.cap = None
                    self.mode = "none"
                    consecutive_failures = 0
                    last_reconnect_attempt = 0.0

            elif self.mode == "none":
                now = time.monotonic()
                if now - last_reconnect_attempt >= 3.0:
                    last_reconnect_attempt = now
                    self._open_camera()

            # Fallback nếu chưa có camera
            is_fallback = frame_bytes is None
            if is_fallback:
                frame_bytes = self._generate_fallback_jpeg()
                tunnel_bytes = frame_bytes
            else:
                tunnel_bytes = self._pending_tunnel_frame or frame_bytes
                self._pending_tunnel_frame = None

            with self.frame_cond:
                self.current_frame = frame_bytes
                self.current_tunnel_frame = tunnel_bytes
                self.frame_seq += 1
                self.frame_cond.notify_all()

            # Chỉ ngủ phần thời gian còn dư của chu kỳ frame: khi Picamera2/V4L2 tự giữ nhịp
            # theo cảm biến thì không cộng thêm độ trễ giả tạo.
            target_interval = 0.2 if is_fallback else frame_interval
            remaining = target_interval - (time.monotonic() - loop_t0)
            if remaining > 0.001:
                time.sleep(remaining)

    def _set_intrinsics(self, width, height):
        """Ma trận camera cho đúng kích thước khung hình đang xử lý.

        File hiệu chuẩn đo ở độ phân giải khác khung hình (vd. 1280×960 trong khi camera chạy 640×480) thì fx, fy, cx, cy
        phải nhân theo tỉ lệ. Dùng nguyên ma trận gốc thì tâm ảnh rơi ra ngoài khung, mô hình méo bị đẩy ra vùng không
        hợp lệ ⇒ độ cao tới mã sai gấp đôi khi ở xa và ra số ÂM khi ở gần. Hệ số méo không phụ thuộc độ phân giải."""
        self._intrinsics_size = (int(width), int(height))
        if getattr(self, "_calibration", None) is not None:
            matrix, dist, size = self._calibration
            matrix = matrix.copy()
            if size and size != self._intrinsics_size:
                sx, sy = width / float(size[0]), height / float(size[1])
                if abs(sx - sy) > 0.01:
                    log.warning("Khung hình %dx%d khác tỉ lệ ảnh hiệu chuẩn %dx%d — độ cao tới mã chỉ gần đúng",
                                width, height, size[0], size[1])
                matrix[0, :] *= sx
                matrix[1, :] *= sy
                matrix[2, :] = (0.0, 0.0, 1.0)
                log.info("Đổi tỉ lệ ma trận camera từ %dx%d sang %dx%d (fx=%.1f, cx=%.1f, cy=%.1f)",
                         size[0], size[1], width, height, matrix[0, 0], matrix[0, 2], matrix[1, 2])
            self.camera_matrix = matrix
            self.dist_coeffs = dist
            return
        focal = width * 0.8
        self.camera_matrix = np.array([[focal, 0, width / 2.0], [0, focal, height / 2.0], [0, 0, 1]], dtype=np.float64)
        self.dist_coeffs = np.zeros((4, 1), dtype=np.float64)

    def _marker_pose(self, image_points):
        """Vị trí mã so với camera (x, y, z mét; z = độ cao khi camera nhìn thẳng xuống) từ 4 góc trên ảnh.

        Cách chính: solvePnP (đúng cả khi mã nghiêng). Kết quả không hợp lệ (z ≤ 0, không hữu hạn) thì dùng mô hình
        lỗ kim Z ≈ f·L/l — f tiêu cự (pixel), L cạnh mã thật (ARUCO_MARKER_SIZE_M), l cạnh mã trên ảnh (pixel)."""
        ok, _rvec, tvec = cv2.solvePnP(self.object_points, image_points, self.camera_matrix, self.dist_coeffs,
                                       flags=cv2.SOLVEPNP_IPPE_SQUARE)
        # OpenCV 4 trả tvec (3,1), OpenCV 5 trả (3,) — làm phẳng cho cả hai.
        t = np.asarray(tvec, dtype=float).reshape(-1) if ok else None
        if t is None or t.size != 3 or not np.all(np.isfinite(t)) or t[2] <= 0:
            side = float(np.mean([np.linalg.norm(image_points[j] - image_points[(j + 1) % 4]) for j in range(4)]))
            if side < 1.0:
                return None
            fx, fy = float(self.camera_matrix[0, 0]), float(self.camera_matrix[1, 1])
            cx, cy = float(self.camera_matrix[0, 2]), float(self.camera_matrix[1, 2])
            z = fx * self.marker_size_m / side
            u, v = image_points.mean(axis=0)
            t = np.array([(u - cx) * z / fx, (v - cy) * z / fy, z])
        return (-float(t[1]), float(t[0]), float(t[2]))

    def _process_frame_and_annotate(self, frame_bgr):
        detections = []          # [(id, (x, y, z))] — mọi marker thấy trong frame
        corners = None
        ids = None

        # Luôn dò ArUco để hiển thị khung nhận diện + khoảng cách ngay cả khi chưa có nhiệm vụ;
        # DeliveryTracker tự chặn gửi lệnh mở nắp khi chưa có mục tiêu (NO_TARGET).
        if self.detector is not None:
            try:
                frame_h, frame_w = frame_bgr.shape[:2]
                if (frame_w, frame_h) != self._intrinsics_size:
                    self._set_intrinsics(frame_w, frame_h)   # camera trả khung khác kích thước đã xin
                gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
                corners, ids, _ = self.detector.detectMarkers(gray)
                if ids is not None and len(ids) > 0:
                    # OpenCV 4: ids (N,1), corners[i] (1,4,2); OpenCV 5: ids (N,), corners[i] (4,2).
                    flat_ids = np.asarray(ids).reshape(-1)
                    for i in range(len(flat_ids)):
                        pose = self._marker_pose(np.asarray(corners[i], dtype=np.float32).reshape(4, 2))
                        detections.append((int(flat_ids[i]), pose))
            except Exception as e:
                log.debug("Lỗi xử lý ArUco: %s", e)

        # Quyết định gửi nằm trong tracker: đúng mã ô đích, ổn định đủ lâu, một lần mỗi lần tiếp cận.
        payload = self.tracker.observe(detections) if self.tracker else None
        if payload and self.on_marker_detected:
            threading.Thread(target=self.on_marker_detected, args=(payload,), daemon=True).start()

        target_id = self.tracker.target.marker_id if self.tracker and self.tracker.target else None
        shown = next((d for d in detections if d[0] == target_id), detections[0] if detections else None)
        with self.lock:
            self.last_detected_id = shown[0] if shown else None
            pose = shown[1] if shown else None
            self.cur_x, self.cur_y, self.cur_z = pose if pose else (None, None, None)
            if pose:
                self._last_seen = (shown[0], pose, time.monotonic())
            if self.tracker:
                self.state = self.tracker.state
                self.status_message = self.tracker.message
            need_tunnel_encode = self._tunnel_clients > 0
        found_id = self.last_detected_id

        # Vẽ HUD trực tiếp lên khung hình xem live
        draw_frame = frame_bgr.copy()
        if ids is not None and len(ids) > 0:
            cv2.aruco.drawDetectedMarkers(draw_frame, corners, ids)

        self._draw_hud(draw_frame, found_id)

        # Bản gọn cho Cloudflare Tunnel (giảm 2–3x dung lượng để mượt hơn trên Wi-Fi/Internet).
        self._pending_tunnel_frame = None
        if need_tunnel_encode:
            if self.tunnel_width < draw_frame.shape[1] or self.tunnel_height < draw_frame.shape[0]:
                small = cv2.resize(draw_frame, (self.tunnel_width, self.tunnel_height), interpolation=cv2.INTER_AREA)
            else:
                small = draw_frame
            ok_t, buf_t = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, self.tunnel_jpeg_quality])
            if ok_t:
                self._pending_tunnel_frame = buf_t.tobytes()

        ret_enc, buffer = cv2.imencode(".jpg", draw_frame, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
        return buffer.tobytes() if ret_enc else None

    @staticmethod
    def _draw_pill(frame, x1, y1, x2, y2, bg_color=(20, 20, 20), alpha=0.65):
        h, w = frame.shape[:2]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w, x2), min(h, y2)
        if x2 > x1 and y2 > y1:
            sub = frame[y1:y2, x1:x2]
            color_block = np.full(sub.shape, bg_color, dtype=np.uint8)
            cv2.addWeighted(color_block, alpha, sub, 1.0 - alpha, 0, sub)

    def _draw_hud(self, frame, found_id):
        h, w, _ = frame.shape

        # 1. Subtle Drone Targeting Reticle (Center crosshair)
        cx, cy = w // 2, h // 2
        reticle_color = (130, 130, 130)
        cv2.line(frame, (cx - 24, cy), (cx - 7, cy), reticle_color, 1, cv2.LINE_AA)
        cv2.line(frame, (cx + 7, cy), (cx + 24, cy), reticle_color, 1, cv2.LINE_AA)
        cv2.line(frame, (cx, cy - 24), (cx, cy - 7), reticle_color, 1, cv2.LINE_AA)
        cv2.line(frame, (cx, cy + 7), (cx, cy + 24), reticle_color, 1, cv2.LINE_AA)

        # 2. Top-Left: Minimal Cam Label
        cam_label = "DRONE CAM"
        (lw, _), _ = cv2.getTextSize(cam_label, cv2.FONT_HERSHEY_SIMPLEX, 0.42, 1)
        self._draw_pill(frame, 12, 10, 34 + lw + 10, 34, bg_color=(20, 20, 20), alpha=0.7)
        cv2.circle(frame, (23, 22), 4, (0, 255, 0), -1, cv2.LINE_AA)
        cv2.putText(frame, cam_label, (34, 26),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, (220, 220, 220), 1, cv2.LINE_AA)

        # 3. Top-Right: Clean Status Pill
        state_configs = {
            "NO_TARGET":    ("NO MISSION",       (160, 160, 160)), # Grey
            "SCANNING":     ("SCANNING",         (0, 215, 255)),   # Amber
            "STABILIZING":  ("TARGET LOCKING",   (0, 255, 255)),   # Yellow
            "REQUEST_SENT": ("REQUEST SENT",     (0, 255, 255)),   # Yellow
            "VALIDATED":    ("TARGET VERIFIED",  (0, 255, 0)),     # Green
            "LID_OPENING":  ("LID OPENING",      (255, 180, 50)),  # Light Blue
            "LID_OPEN":     ("LID OPEN",         (255, 180, 50)),  # Light Blue
            "DESCENDING":   ("DESCEND TO RELEASE", (0, 215, 255)), # Amber
            "RELEASING":    ("RELEASING CARGO",  (0, 165, 255)),   # Orange
            "DROPPING":     ("DROPPING CARGO",   (0, 165, 255)),   # Orange
            "DROP_REPORTED": ("DROP REPORTED",   (0, 165, 255)),   # Orange
            "LID_CLOSING":  ("LID CLOSING",      (255, 180, 50)),  # Light Blue
            "COMPLETED":   ("COMPLETED",        (0, 255, 0)),     # Green
            "FAILED":       ("FAILED",           (0, 0, 255)),     # Red
            "RELEASE_FAILED": ("RELEASE FAILED", (0, 0, 255)),     # Red
        }
        label, state_color = state_configs.get(self.state, (self.state, (200, 200, 200)))

        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.42, 1)
        pill_pad_x, pill_pad_y = 10, 6
        rx2 = w - 12
        rx1 = rx2 - tw - pill_pad_x * 2
        ry1 = 10
        ry2 = ry1 + th + pill_pad_y * 2

        self._draw_pill(frame, rx1, ry1, rx2, ry2, bg_color=(20, 20, 20), alpha=0.7)
        cv2.rectangle(frame, (rx1, ry1), (rx2, ry2), state_color, 1, cv2.LINE_AA)
        cv2.putText(frame, label, (rx1 + pill_pad_x, ry1 + th + pill_pad_y - 2),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, state_color, 1, cv2.LINE_AA)

        snap = self.tracker.snapshot() if self.tracker else {}
        target = snap.get("targetMarkerId")
        max_h = snap.get("releaseMaxHeightM")

        # 4. Độ cao tới mã ArUco (Top Center) — chỉ khi thấy mã. Mã ô đích: xanh khi đã dưới ngưỡng nhả hàng,
        # vàng khi còn cao; mã khác giữ màu cũ.
        if self.cur_z is not None:
            mid = found_id if found_id is not None else self.last_detected_id
            pose_text = f"MARKER #{mid} | HEIGHT: {self.cur_z:.2f}m | X: {self.cur_x:+.2f}m Y: {self.cur_y:+.2f}m"
            pose_color = (0, 255, 180)
            if max_h and target is not None and mid == target:
                pose_text += f" | RELEASE <= {max_h:.2f}m"
                pose_color = (0, 230, 0) if self.cur_z <= max_h else (0, 215, 255)
            (pw, ph), _ = cv2.getTextSize(pose_text, cv2.FONT_HERSHEY_SIMPLEX, 0.42, 1)
            px1 = max(12, (w - pw) // 2 - 10)
            py1 = 40
            px2 = min(w - 12, (w + pw) // 2 + 10)
            py2 = py1 + ph + 12

            self._draw_pill(frame, px1, py1, px2, py2, bg_color=(15, 25, 20), alpha=0.75)
            cv2.rectangle(frame, (px1, py1), (px2, py2), pose_color, 1, cv2.LINE_AA)
            cv2.putText(frame, pose_text, (px1 + 10, py1 + ph + 5),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.42, pose_color, 1, cv2.LINE_AA)

        # 5. Bottom Center Toast — trạng thái nhiệm vụ (ASCII: font HERSHEY không có dấu tiếng Việt)
        bottom_msg = {
            "NO_TARGET": "No delivery mission - lid requests disabled",
            "SCANNING": f"Searching for marker #{target}",
            "STABILIZING": f"Marker #{target} locking {snap.get('stableFrames')}/{snap.get('requiredFrames')}",
            "REQUEST_SENT": f"Marker #{target} confirmed - lid request sent",
            "VALIDATED": "Server sent OPEN to locker - waiting for locker",
            "LID_OPENING": "Locker accepted command - lid moving",
            "DROP_REPORTED": "Drop reported - waiting for server",
            "LID_CLOSING": "Drop done - locker closing lid",
            "COMPLETED": "Delivery completed - lid closed",
            "FAILED": "Lid request failed - see status",
            "RELEASING": "Lid open - servo releasing cargo",
            "RELEASE_FAILED": "Servo release failed - cargo still on drone",
        }.get(self.state)
        if self.state == "LID_OPEN":
            confirmed = snap.get("lidConfirmation") != "STEP_COUNT"
            bottom_msg = "Lid open (limit switch)" if confirmed else "Lid moved full travel (no limit switch)"
        elif self.state == "DESCENDING":
            now_h = snap.get("markerHeightM")
            seen = f"now {now_h:.2f}m" if now_h is not None else f"marker #{target} not in view"
            bottom_msg = (f"Lid open - descend below {max_h or 0:.2f}m to release ({seen}, "
                          f"{snap.get('heightOkFrames')}/{snap.get('requiredHeightFrames')})")
        elif self.state == "DROPPING":
            drop = snap.get("dropSimulationSeconds") or 0
            left = max(0.0, float(drop) - snap.get("secondsInState", 0))
            bottom_msg = f"Lid open - simulated cargo drop {left:.1f}s"

        if bottom_msg:
            (bw, bh), _ = cv2.getTextSize(bottom_msg, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
            bx1 = (w - bw) // 2 - 12
            by1 = h - 36
            bx2 = (w + bw) // 2 + 12
            by2 = h - 14

            self._draw_pill(frame, bx1, by1, bx2, by2, bg_color=(15, 15, 15), alpha=0.8)
            cv2.putText(frame, bottom_msg, (bx1 + 12, by2 - 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)

    def handle_delivery_command(self, data: dict):
        """Lệnh backend gửi drone — trạng thái nằm ở tracker, camera chỉ hiển thị."""
        if self.tracker:
            self.tracker.handle_command(data)

    VISION_FRESH_S = 1.0   # mã không thấy quá chừng này giây ⇒ telemetry báo không thấy mã (heightM null)

    def vision_telemetry(self, now: float | None = None) -> dict:
        """Nhóm `aruco` của bản tin telemetry: độ cao tới mã ArUco camera đang thấy (ưu tiên mã ô đích) và điều kiện
        độ cao nhả hàng — web admin / app KTV hiển thị cạnh khung camera."""
        now = time.monotonic() if now is None else now
        with self.lock:
            last = self._last_seen
        snap = self.tracker.snapshot() if self.tracker else {}
        visible = last is not None and now - last[2] <= self.VISION_FRESH_S
        marker_id, pose = (last[0], last[1]) if visible else (None, None)
        target = snap.get("targetMarkerId")
        max_h = snap.get("releaseMaxHeightM")
        height = round(float(pose[2]), 3) if pose else None
        return {
            "visible": visible,
            "markerId": marker_id,
            "targetMarkerId": target,
            "isTarget": visible and target is not None and marker_id == target,
            "heightM": height,
            "offsetXM": round(float(pose[0]), 3) if pose else None,
            "offsetYM": round(float(pose[1]), 3) if pose else None,
            "ageMs": None if last is None else int((now - last[2]) * 1000),
            "markerSizeM": self.marker_size_m,
            "releaseMaxHeightM": max_h,
            "heightOk": bool(max_h and height is not None and marker_id == target and 0 < height <= max_h),
            "releaseHeightM": snap.get("releaseHeightM"),
            "deliveryState": snap.get("state"),
        }

    def _generate_fallback_jpeg(self):
        if OPENCV_AVAILABLE:
            img = np.zeros((self.height, self.width, 3), dtype=np.uint8)
            cv2.putText(img, "LOCK.R DRONE CAMERA", (50, 150), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
            cv2.putText(img, time.strftime("%H:%M:%S"), (50, 220), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 255, 255), 2)
            cv2.putText(img, "STANDBY", (50, 300), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 200, 0), 2)
            _, buf = cv2.imencode(".jpg", img)
            return buf.tobytes()
        return b""

    def register_tunnel_client(self, delta: int):
        with self.lock:
            self._tunnel_clients = max(0, self._tunnel_clients + delta)

    def get_frame(self, tunnel: bool = False):
        with self.lock:
            if tunnel and self.current_tunnel_frame:
                return self.current_tunnel_frame
            return self.current_frame

    def wait_for_frame(self, last_seq: int, timeout: float = 1.0, tunnel: bool = False):
        """Chờ khung hình mới hơn `last_seq` để phát ngay khi có, không gửi trùng và không trễ vì sleep."""
        with self.frame_cond:
            if self.frame_seq == last_seq and self.running:
                self.frame_cond.wait(timeout=timeout)
            frame = self.current_tunnel_frame if (tunnel and self.current_tunnel_frame) else self.current_frame
            return frame, self.frame_seq

    def stop(self):
        with self.frame_cond:
            self.running = False
            self.frame_cond.notify_all()
        if self.picam2:
            try:
                self.picam2.stop()
            except Exception:
                pass
        if self.cap:
            try:
                self.cap.release()
            except Exception:
                pass


class StreamHandler(BaseHTTPRequestHandler):
    camera_capture = None
    state = None
    settings = None
    port = 8080

    def log_message(self, format, *args):
        pass

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()

    @classmethod
    def get_status_data(cls):
        import uuid
        import socket

        hostname = socket.gethostname()
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
        except Exception:
            ip = "127.0.0.1"

        mac = ":".join(f"{(uuid.getnode() >> ele) & 0xff:02X}" for ele in range(40, -1, -8))
        drone_id = getattr(cls.settings, "drone_id", "DRONE-S550-07") if cls.settings else "DRONE-S550-07"

        flight_mode = None
        armed = None
        landed_state = None
        gps_fix = None
        gps_sats = None
        battery_pct = None
        voltage = None
        current = None
        mavlink_status = "disconnected"

        if cls.state:
            snapshot = cls.state.snapshot()
            heartbeat_age = snapshot.get("heartbeat_age_ms")
            if heartbeat_age is not None and heartbeat_age < 5000:
                mavlink_status = "connected"
            elif snapshot.get("serial_open"):
                mavlink_status = "connecting"

            # Chỉ đọc các thông số bay/pin khi Pixhawk thực sự có kết nối MAVLink
            if mavlink_status == "connected":
                groups = snapshot.get("groups", {})
                flight_grp = groups.get("flight", ({}, None))[0]
                battery_grp = groups.get("battery", ({}, None))[0]
                gps_grp = groups.get("gps", ({}, None))[0]
                landed_grp = groups.get("landed", ({}, None))[0]

                flight_mode = flight_grp.get("mode")
                if "armed" in flight_grp:
                    armed = bool(flight_grp.get("armed"))
                landed_state = landed_grp.get("landedState")
                gps_fix = gps_grp.get("fixType")
                gps_sats = gps_grp.get("satellites")
                if battery_grp.get("percent") is not None:
                    battery_pct = battery_grp.get("percent")
                if battery_grp.get("voltageV") is not None:
                    voltage = battery_grp.get("voltageV")
                if battery_grp.get("currentA") is not None:
                    current = battery_grp.get("currentA")

        vision_data = {}
        if cls.camera_capture:
            with cls.camera_capture.lock:
                vision_data = {
                    "visionState": cls.camera_capture.state,
                    "statusMessage": cls.camera_capture.status_message,
                    "lastMarkerId": cls.camera_capture.last_detected_id,
                    "distanceM": cls.camera_capture.cur_z,
                }
            vision_data["height"] = cls.camera_capture.vision_telemetry()
            if cls.camera_capture.tracker:
                vision_data["delivery"] = cls.camera_capture.tracker.snapshot()

        return {
            "id": 1,
            "droneId": drone_id,
            "droneCode": drone_id,
            "macAddress": mac,
            "ipAddress": ip,
            "hostname": hostname,
            "online": True,
            "cameraOnline": True,
            "cameraStreamUrl": f"http://{ip}:{cls.port}/stream.mjpg",
            "cameraPublicUrl": tunnel.public_camera_url(),
            "firmwareVersion": "LockR-OS v1.2 (Bookworm)",
            "mavlinkStatus": mavlink_status,
            "flightMode": flight_mode,
            "armed": armed,
            "landedState": landed_state,
            "gpsFixType": gps_fix,
            "gpsSatellites": gps_sats,
            "batteryPercent": battery_pct,
            "voltageV": voltage,
            "currentA": current,
            "arucoVision": vision_data,
            "lastSeenAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }

    def _authorize(self, query: str):
        """Lượt đi qua Cloudflare Tunnel phải mang link ký còn hạn (F1-G16); lượt trong LAN giữ như cũ.
        Trả (được phép, hạn link — None khi không giới hạn)."""
        if not camera_token.is_tunnel_request(self.headers):
            return True, None
        settings = self.settings
        secret = (
            getattr(settings, "effective_camera_stream_secret", "")
            or getattr(settings, "camera_stream_secret", "")
            or getattr(settings, "device_key", "")
        ) if settings else ""
        drone_id = getattr(settings, "drone_id", "") if settings else ""
        max_ttl = getattr(settings, "camera_max_link_ttl_s", camera_token.DEFAULT_MAX_TTL_S) if settings else 3600
        ok, reason, exp = camera_token.check(query, secret, drone_id, max_ttl_s=max_ttl)
        if not ok:
            log.info("Từ chối xem camera qua tunnel (%s)", reason)
            self.send_response(403)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"camera link {reason}".encode("utf-8"))
            return False, None
        return True, exp

    def do_GET(self):
        parts = urlsplit(self.path)
        path = parts.path or "/"
        allowed, expires_at = self._authorize(parts.query)
        if not allowed:
            return
        # Qua tunnel chỉ mở luồng / ảnh; trang trạng thái (MAC, IP, …) chỉ trong LAN.
        if path in ("/status", "/api/status") and camera_token.is_tunnel_request(self.headers):
            self.send_response(404)
            self.end_headers()
            return
        if path in ("/stream.mjpg", "/"):
            is_tunnel = camera_token.is_tunnel_request(self.headers)
            try:
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                if is_tunnel:
                    # Giữ bộ đệm gửi TCP nhỏ để không dồn hàng chục khung cũ gây trễ hình khi Wi-Fi chậm.
                    self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 32768)
            except Exception:
                pass
            self.send_response(200)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            if is_tunnel and self.camera_capture:
                self.camera_capture.register_tunnel_client(1)
            try:
                last_seq = -1
                while True:
                    # Link ký hết hạn ⇒ đóng luồng; app / web đã xin link mới trước lúc này.
                    if expires_at is not None and time.time() > expires_at:
                        break
                    if not self.camera_capture:
                        time.sleep(0.1)
                        continue
                    frame, seq = self.camera_capture.wait_for_frame(last_seq, timeout=1.0, tunnel=is_tunnel)
                    if not self.camera_capture.running:
                        break
                    if frame and seq != last_seq:
                        last_seq = seq
                        packet = (
                            f"--frame\r\n"
                            f"Content-Type: image/jpeg\r\n"
                            f"Content-Length: {len(frame)}\r\n\r\n"
                        ).encode("ascii") + frame + b"\r\n"
                        self.wfile.write(packet)
                        self.wfile.flush()
            except (ConnectionResetError, BrokenPipeError, OSError):
                pass
            finally:
                if is_tunnel and self.camera_capture:
                    self.camera_capture.register_tunnel_client(-1)
        elif path == "/snapshot.jpg":
            frame = self.camera_capture.get_frame() if self.camera_capture else None
            if frame:
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(frame)))
                self.end_headers()
                self.wfile.write(frame)
            else:
                self.send_response(503)
                self.end_headers()
        elif path in ("/status", "/api/status"):
            self.send_response(200)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            data = self.get_status_data()
            self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()


class CameraStreamerServer:
    def __init__(self, port=8080, state=None, settings=None, on_marker_detected=None, tracker=None):
        self.port = port
        self.state = state
        self.settings = settings
        self.capture = CameraCapture(
            width=getattr(settings, "camera_width", 640),
            height=getattr(settings, "camera_height", 480),
            fps=getattr(settings, "camera_fps", 30),
            jpeg_quality=getattr(settings, "camera_jpeg_quality", 60),
            tunnel_width=getattr(settings, "camera_tunnel_width", 480),
            tunnel_height=getattr(settings, "camera_tunnel_height", 360),
            tunnel_jpeg_quality=getattr(settings, "camera_tunnel_jpeg_quality", 48),
            on_marker_detected=on_marker_detected,
            tracker=tracker,
            dictionary=getattr(settings, "aruco_dictionary", "DICT_4X4_50"),
            marker_size_m=getattr(settings, "aruco_marker_size_m", 0.08),
        )
        self.httpd = None
        self.thread = None

    def start(self):
        self.capture.start()
        StreamHandler.camera_capture = self.capture
        StreamHandler.state = self.state
        StreamHandler.settings = self.settings
        StreamHandler.port = self.port
        try:
            self.httpd = ThreadingHTTPServer(("", self.port), StreamHandler)
            self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="camera-http")
            self.thread.start()
            log.info("Camera live stream đang mở tại http://0.0.0.0:%d/stream.mjpg (Threading)", self.port)
        except Exception as e:
            log.warning("Không thể khởi động camera server port %d: %s", self.port, e)

    def handle_delivery_command(self, data: dict):
        if self.capture:
            self.capture.handle_delivery_command(data)

    def stop(self):
        self.capture.stop()
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
