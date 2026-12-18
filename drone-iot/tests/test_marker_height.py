"""Độ cao tới mã ArUco từ ảnh: ma trận camera phải khớp độ phân giải khung hình đang xử lý.

Lỗi 18/12: file hiệu chuẩn đo ở 1280×960 nhưng camera chạy 640×480, code dùng nguyên ma trận gốc ⇒ mã cách 15 cm
báo −0,17 m, mã cách 1 m báo 1,74 m. Bỏ qua nếu máy không có OpenCV.

    python -m unittest tests.test_marker_height -v
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

try:
    import cv2
    import numpy as np
except Exception:  # pragma: no cover - máy không có OpenCV
    cv2 = None

# Số hiệu chuẩn thật của camera Pi drone (calibrate.py, ChArUco 7×5, đo ở 1280×960).
CALIB_K = [[841.7035989138035, 0.0, 666.4015008700899], [0.0, 836.5125782019799, 525.6088264541098], [0.0, 0.0, 1.0]]
CALIB_D = [[0.07206592010705391, -3.0953600693924885, 0.010973270219714826, -0.00411425951109373, 25.056460280044]]


@unittest.skipIf(cv2 is None, "cần opencv-contrib-python")
class MarkerHeightTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.calib = os.path.join(cls.tmp.name, "camera_calibration.npz")
        np.savez(cls.calib, camera_matrix=np.array(CALIB_K), dist_coeffs=np.array(CALIB_D),
                 image_width=1280, image_height=960)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def camera(self, width=640, height=480):
        from lockr_drone.camera import CameraCapture
        with mock.patch.dict(os.environ, {"CAMERA_CALIBRATION_FILE": self.calib}):
            return CameraCapture(width=width, height=height, marker_size_m=0.08)

    def image_points(self, camera, x, y, z):
        """4 góc mã 8 cm đặt song song ảnh tại (x, y, z) mét, chiếu qua camera thật ở 640×480."""
        real = np.array(CALIB_K, dtype=float)
        real[:2] *= 0.5
        pts, _ = cv2.projectPoints(camera.object_points, np.zeros(3), np.array([x, y, z], dtype=float), real,
                                   np.array(CALIB_D, dtype=float))
        return pts.reshape(4, 2).astype(np.float32)

    def test_calibration_from_a_larger_image_is_scaled_to_the_frame(self):
        camera = self.camera()
        self.assertAlmostEqual(camera.camera_matrix[0, 0], 841.70 / 2, places=1)
        self.assertAlmostEqual(camera.camera_matrix[0, 2], 666.40 / 2, places=1)
        self.assertAlmostEqual(camera.camera_matrix[1, 2], 525.61 / 2, places=1)

    def test_height_matches_the_real_distance_near_and_far(self):
        camera = self.camera()
        checked = 0
        for z in (0.15, 0.3, 0.5, 1.0, 2.0):
            for dx, dy in ((0.0, 0.0), (0.05 * z, 0.04 * z), (-0.15 * z, 0.1 * z)):
                pts = self.image_points(camera, dx, dy, z)
                if (pts < 0).any() or (pts[:, 0] >= 640).any() or (pts[:, 1] >= 480).any():
                    continue                    # mã nằm ngoài khung hình
                checked += 1
                pose = camera._marker_pose(pts)
                self.assertIsNotNone(pose)
                self.assertGreater(pose[2], 0, f"độ cao âm ở {z} m")
                self.assertAlmostEqual(pose[2], z, delta=z * 0.03, msg=f"sai độ cao ở {z} m lệch ({dx}, {dy})")
        self.assertGreaterEqual(checked, 12)

    def test_frame_of_another_size_rescales_the_matrix(self):
        camera = self.camera()
        frame = np.full((960, 1280, 3), 255, dtype=np.uint8)
        camera._process_frame_and_annotate(frame)
        self.assertEqual(camera._intrinsics_size, (1280, 960))
        self.assertAlmostEqual(camera.camera_matrix[0, 0], 841.70, places=1)

    def test_invalid_solvepnp_result_falls_back_to_the_pinhole_formula(self):
        camera = self.camera()
        pts = self.image_points(camera, 0.0, 0.0, 0.4)
        with mock.patch.object(cv2, "solvePnP", return_value=(True, np.zeros(3), np.array([0.0, 0.0, -0.2]))):
            pose = camera._marker_pose(pts)
        side = np.mean([np.linalg.norm(pts[j] - pts[(j + 1) % 4]) for j in range(4)])
        self.assertAlmostEqual(pose[2], camera.camera_matrix[0, 0] * 0.08 / side, places=6)   # Z ≈ f·L/l
        self.assertAlmostEqual(pose[2], 0.4, delta=0.02)

    def test_without_calibration_file_the_default_matrix_follows_the_frame(self):
        from lockr_drone.camera import CameraCapture
        with mock.patch.dict(os.environ, {"CAMERA_CALIBRATION_FILE": os.path.join(self.tmp.name, "none.npz")}):
            camera = CameraCapture(width=640, height=480)
        self.assertAlmostEqual(camera.camera_matrix[0, 0], 512.0)
        self.assertAlmostEqual(camera.camera_matrix[0, 2], 320.0)


if __name__ == "__main__":
    unittest.main()
