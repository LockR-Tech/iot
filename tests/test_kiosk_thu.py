"""Test offline cho bảng thử kiosk ảo (tests/kiosk-thu) — không gọi API, không nối MQTT thật.

Chạy: uv run python -m unittest tests.test_kiosk_thu
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "kiosk-thu"))

import bang_dieu_khien  # noqa: E402
import cua_o  # noqa: E402
import kich_ban  # noqa: E402
from cau_hinh import CauHinh  # noqa: E402
from phien_thu import Nhin, PhienThu, tinh_mo_dong  # noqa: E402


# ---------------------------------------------------------------- MQTT giả
class _Info:
    def wait_for_publish(self, timeout=None):
        return True


class FakeClient:
    tat_ca: list["FakeClient"] = []

    def __init__(self, ten):
        self.ten = ten
        self.gui: list[tuple[str, dict]] = []
        self.will = None
        self.ngat = False
        FakeClient.tat_ca.append(self)

    def reconnect_delay_set(self, *a): pass
    def connect_async(self, *a): pass
    def loop_start(self): pass
    def loop_stop(self): pass
    def subscribe(self, *a, **k): pass
    def unsubscribe(self, *a, **k): pass

    def will_set(self, topic, payload, qos=0):
        self.will = (topic, json.loads(payload))

    def publish(self, topic, payload, qos=0):
        self.gui.append((topic, json.loads(payload)))
        self.payload_cuoi = payload
        return _Info()

    def disconnect(self):
        self.ngat = True


def _tao_client_gia(broker_url, ten, keepalive):
    return FakeClient(ten), "localhost", 1883, keepalive


class _Msg:
    def __init__(self, topic, payload):
        self.topic = topic
        self.payload = payload.encode() if isinstance(payload, str) else payload


def tin_tu(locker, slot, hw):
    return _Msg(f"cabinet/{locker}/locker/{slot}/status",
                json.dumps({"slotIndex": slot, "boxId": 99, "hwState": hw, "doorOpen": hw == "OPEN",
                            "timestamp": f"t{time.time()}"}))


class CuaOTest(unittest.TestCase):
    def setUp(self):
        FakeClient.tat_ca.clear()
        p = mock.patch.object(cua_o, "_tao_client", _tao_client_gia)
        p.start()
        self.addCleanup(p.stop)
        self.log = []
        self.cua = cua_o.CuaO("tcp://localhost:1883", lambda *a: self.log.append(a[0]))
        self.cua.chon_tu(800011)
        self.xem = FakeClient.tat_ca[0]

    def test_chan_tu_that_nhan_moi_tu_ao(self):
        for sai in (7, "7", 0, -3, "abc", None):
            with self.assertRaises(ValueError):
                self.cua.chon_tu(sai)
        with self.assertRaises(ValueError, msg="tủ thật nhận ra cả theo mã tủ"):
            self.cua.chon_tu(12345, "cab-tu01")
        for dung in (1, 4, 6, 800011, 800013):
            self.cua.chon_tu(dung)
            self.assertEqual(self.cua.locker_id, dung)

    def _cho(self, dieu_kien, giay=3):
        han = time.time() + giay
        while time.time() < han and not dieu_kien():
            time.sleep(0.02)
        return dieu_kien()

    def _dong_vai(self):
        for ten, gt in (("TRE_MO_GIAY", 0), ("TU_DONG_SAU_GIAY", 0.2)):
            p = mock.patch.object(cua_o, ten, gt)
            p.start()
            self.addCleanup(p.stop)
        self.cua.chon_tu(4, "CAB-A", tu_tra_loi=True)
        self.assertTrue(self.cua.tu_tra_loi)

    @staticmethod
    def lenh_mo(locker, slot, cmd="c1"):
        return _Msg(f"cabinet/{locker}/command/open", json.dumps({"commandId": cmd, "boxId": 55, "slotIndex": slot}))

    def test_tu_co_may_gia_lap_thi_khong_tra_loi_lenh(self):
        self.cua._khi_co_tin(self.xem, None, self.lenh_mo(800011, 2))
        time.sleep(0.2)
        self.assertEqual(self.xem.gui, [])

    def test_dong_vai_bo_dieu_khien_mo_roi_tu_dong(self):
        self._dong_vai()
        self.cua._khi_co_tin(self.xem, None, self.lenh_mo(4, 2))
        self.assertTrue(self._cho(lambda: len(self.xem.gui) >= 3), self.xem.gui)
        (t_kq, kq), (t_mo, mo), (t_dong, dong) = self.xem.gui[:3]
        self.assertEqual((t_kq, kq["commandId"], kq["status"], kq["hwState"]),
                         ("cabinet/4/command/open/result", "c1", "SUCCESS", "OPEN"))
        self.assertEqual((t_mo, mo["hwState"]), ("cabinet/4/locker/2/status", "OPEN"))
        self.assertEqual((t_dong, dong["hwState"]), ("cabinet/4/locker/2/status", "CLOSED"))
        # Tin cửa đóng vai tủ quay về được tính là tin của TỦ (không phải "công cụ giữ cửa").
        self.cua._khi_co_tin(self.xem, None, _Msg(t_mo, json.dumps(mo)))
        self.assertEqual(self.cua.trang_thai_o(2)["nguon"], "tu")

    def test_dong_vai_dang_giu_cua_thi_khong_bao_dong(self):
        self._dong_vai()
        self.cua.giu(2, 55)
        giu = FakeClient.tat_ca[-1]
        self.cua._khi_co_tin(self.xem, None, self.lenh_mo(4, 2))
        self.assertTrue(self._cho(lambda: len(self.xem.gui) >= 2))
        self.cua._khi_co_tin(self.xem, None, _Msg("cabinet/4/locker/2/status", json.dumps(self.xem.gui[1][1])))
        self.assertTrue(self.cua.giu_o(2), "tin mở của tủ làm công cụ bắt đầu giữ cửa")
        time.sleep(0.4)
        self.assertEqual([p["hwState"] for _, p in self.xem.gui[1:]], ["OPEN"], "đang giữ thì không tự báo đóng")
        self.assertTrue(self.cua.tha(dong=True))
        self.assertEqual(giu.gui[-1][1]["hwState"], "CLOSED")

    def test_thoi_dong_vai_khi_co_bo_dieu_khien_khac(self):
        self._dong_vai()
        self.cua._khi_co_tin(self.xem, None, self.lenh_mo(4, 2))
        self.assertTrue(self._cho(lambda: len(self.xem.gui) >= 1))
        topic, _ = self.xem.gui[0]
        self.cua._khi_co_tin(self.xem, None, _Msg(topic, self.xem.payload_cuoi if len(self.xem.gui) == 1
                                                  else json.dumps(self.xem.gui[0][1])))
        self.cua._khi_co_tin(self.xem, None, _Msg(topic, self.cua._kq_minh[-1]))  # tin của mình quay về (2 lần)
        self.cua._khi_co_tin(self.xem, None, _Msg(topic, self.cua._kq_minh[-1]))
        self.assertTrue(self.cua.tu_tra_loi, "tin trả lời của chính công cụ không tính")
        self.cua._khi_co_tin(self.xem, None, _Msg("cabinet/4/command/open/result",
                                                  json.dumps({"commandId": "c1", "status": "SUCCESS"})))
        self.assertFalse(self.cua.tu_tra_loi, "bộ điều khiển khác trả lời ⇒ thôi đóng vai")
        so = len(self.xem.gui)
        self.cua._khi_co_tin(self.xem, None, self.lenh_mo(4, 3, "c2"))
        time.sleep(0.3)
        self.assertEqual(len(self.xem.gui), so)

    def test_nhuong_khi_thay_heartbeat_roi_tra_loi_lai_khi_im(self):
        self._dong_vai()
        self.cua._khi_co_tin(self.xem, None, _Msg("cabinet/4/heartbeat", json.dumps({"status": "ONLINE"})))
        self.assertFalse(self.cua.tu_tra_loi, "có máy giả lập khác (heartbeat không MAC) ⇒ nhường")
        self.cua._khi_co_tin(self.xem, None, self.lenh_mo(4, 2))
        time.sleep(0.2)
        self.assertEqual(self.xem.gui, [])
        self.cua._khac_luc -= cua_o.KHAC_IM_GIAY + 1  # máy kia im đủ lâu
        self.assertTrue(self.cua.tu_tra_loi)
        self.cua._khi_co_tin(self.xem, None, self.lenh_mo(4, 2, "c3"))
        self.assertTrue(self._cho(lambda: len(self.xem.gui) >= 1))
        self.assertEqual(self.xem.gui[0][1]["commandId"], "c3")
        self.assertTrue(any("trở lại" in x for x in self.log))

    def test_heartbeat_tu_khac_khong_tinh(self):
        self._dong_vai()
        self.cua._khi_co_tin(self.xem, None, _Msg("cabinet/800011/heartbeat", json.dumps({"status": "ONLINE"})))
        self.assertTrue(self.cua.tu_tra_loi)

    def test_doi_tu_thi_thoi_dong_vai(self):
        self._dong_vai()
        self.cua.chon_tu(800011)
        self.assertFalse(self.cua.tu_tra_loi)

    def test_giu_cua_bao_lai_mo_khi_may_gia_lap_dong(self):
        self.cua.giu(5, 99)
        giu = FakeClient.tat_ca[-1]
        self.assertEqual(giu.will[0], "cabinet/800011/locker/5/status")
        self.assertEqual(giu.will[1]["hwState"], "CLOSED", "di chúc phải là tin đóng cửa")
        self.cua._khi_co_tin(self.xem, None, tin_tu(800011, 5, "OPEN"))
        self.assertTrue(self.cua.giu_o(5))
        self.cua._khi_co_tin(self.xem, None, tin_tu(800011, 5, "CLOSED"))  # máy giả lập tự đóng
        han = time.time() + 3
        while time.time() < han and len(giu.gui) < 3:
            time.sleep(0.05)
        self.assertGreaterEqual(len(giu.gui), 1)
        self.assertTrue(all(p["hwState"] == "OPEN" for _, p in giu.gui))
        # Tin của chính công cụ quay về (broker gửi lại) không làm báo lại lần nữa.
        so_truoc = len(giu.gui)
        self.cua._khi_co_tin(self.xem, None, _Msg("cabinet/800011/locker/5/status", giu.payload_cuoi))
        time.sleep(0.2)
        self.assertEqual(self.cua.trang_thai_o(5)["nguon"], "cong-cu")
        self.assertEqual(len(giu.gui), so_truoc)

    def test_tha_bao_dong_va_ngat_binh_thuong(self):
        self.cua.giu(2, 99)
        giu = FakeClient.tat_ca[-1]
        self.assertTrue(self.cua.tha(dong=True))
        self.assertEqual(giu.gui[-1][1]["hwState"], "CLOSED")
        self.assertTrue(giu.ngat, "ngắt bình thường để broker bỏ di chúc")
        self.assertFalse(self.cua.dang_giu())
        self.assertFalse(self.cua.tha(), "thả lần hai không làm gì")

    def test_tin_tu_khac_va_o_khac_bi_bo_qua(self):
        self.cua.giu(5, 99)
        giu = FakeClient.tat_ca[-1]
        self.cua._khi_co_tin(self.xem, None, tin_tu(800001, 5, "OPEN"))
        self.cua._khi_co_tin(self.xem, None, tin_tu(800011, 4, "OPEN"))
        self.cua._khi_co_tin(self.xem, None, tin_tu(800011, 4, "CLOSED"))
        time.sleep(0.2)
        self.assertEqual(giu.gui, [])
        self.assertIsNone(self.cua.thong_tin_giu()["mo_luc"])

    def test_dong_sau_hen_gio_tu_mo_cua(self):
        hen = []
        with mock.patch.object(cua_o, "_hen_gio", lambda giay, ham, *a: hen.append((giay, ham, a))):
            self.cua.giu(3, 99, dong_sau=45)
            giu = FakeClient.tat_ca[-1]
            self.assertEqual([h[0] for h in hen], [cua_o.GIU_TOI_DA_GIAY], "chưa mở thì chưa hẹn giờ đóng")
            self.cua._khi_co_tin(self.xem, None, tin_tu(800011, 3, "OPEN"))
            self.assertEqual([h[0] for h in hen], [cua_o.GIU_TOI_DA_GIAY, 45])
            _, ham, args = hen[-1]
            ham(*args)  # hết 45 giây
        self.assertFalse(self.cua.dang_giu())
        self.assertEqual(giu.gui[-1][1]["hwState"], "CLOSED")
        self.assertTrue(giu.ngat)


class TinhMoDongTest(unittest.TestCase):
    def ev(self, *ds):
        return [{"hw": hw, "luc": luc, "nguon": "tu"} for hw, luc in ds]

    def test_chua_mo(self):
        self.assertEqual(tinh_mo_dong([], False), (None, None, False))
        self.assertEqual(tinh_mo_dong(self.ev(("CLOSED", 1)), False), (None, None, False))

    def test_mo_roi_dong(self):
        self.assertEqual(tinh_mo_dong(self.ev(("OPEN", 10), ("CLOSED", 16)), False), (10, 16, False))

    def test_dong_lot_qua_luc_giu_khong_tinh(self):
        evs = self.ev(("OPEN", 10), ("CLOSED", 16), ("OPEN", 16.05))
        self.assertEqual(tinh_mo_dong(evs, True), (10, None, True))
        self.assertEqual(tinh_mo_dong(evs, False), (10, None, True))
        # đang giữ mà đúng lúc tin "đóng" lọt qua: vẫn coi là mở
        self.assertEqual(tinh_mo_dong(self.ev(("OPEN", 10), ("CLOSED", 16)), True), (10, None, True))

    def test_mo_lai_lan_hai(self):
        evs = self.ev(("OPEN", 10), ("CLOSED", 50), ("OPEN", 80), ("CLOSED", 86))
        self.assertEqual(tinh_mo_dong(evs, False), (10, 86, False))


class KichBanTest(unittest.TestCase):
    def test_khai_bao_hop_le(self):
        self.assertEqual(kich_ban.kiem_hop_le(), [])

    def test_biet_muc_nao_can_tai_khoan_ktv(self):
        self.assertTrue(kich_ban.PHIEU_TAO.ve_phieu)
        self.assertTrue(kich_ban.KTV_DUOC_BAO.ve_phieu)
        self.assertTrue(kich_ban.KHONG_PHIEU_SAU_DONG.ve_phieu, "hàm 'hong' đọc phiếu cũng tính")
        self.assertFalse(kich_ban.Tay("tự nhìn").ve_phieu)
        self.assertFalse(kich_ban.Tu("ô trống", lambda r: r.o_trong).ve_phieu)
        co_phieu = {k.id for k in kich_ban.KICH_BAN if any(m.ve_phieu for m in k.mong_doi)}
        self.assertNotIn("ma-sai", co_phieu)
        self.assertIn("lay-quen-dong", co_phieu)

    def test_du_tinh_huong_lay_hang(self):
        ids = {k.id for k in kich_ban.KICH_BAN}
        for can in ("lay-dong-ngay", "lay-quen-dong", "lay-quen-quay-lai", "gui-dong-ngay", "gui-quen-dong",
                    "thue-cat-do", "thue-quen-dong", "thue-ket-thuc", "ma-sai"):
            self.assertIn(can, ids)

    def test_chi_dung_cho_trong_da_biet(self):
        biet = {"{o}", "{ma_gui}", "{ma_nhan}", "{ma_thue}", "{ma_sai}", "{moc}", "{ktv}"}
        import re
        for k in kich_ban.KICH_BAN:
            chu = " ".join(k.buoc + [m.ten + " " + m.goi_y for m in k.mong_doi])
            for cho in re.findall(r"\{[a-z_]+\}", chu):
                self.assertIn(cho, biet, f"{k.id}: chỗ trống lạ {cho}")

    def test_tinh_huong_quen_dong_co_nut_ktv_va_giu_cua(self):
        for k in kich_ban.KICH_BAN:
            if "quen-dong" in k.id:
                self.assertEqual(k.cua, "giu", k.id)
                self.assertTrue(k.nut_ktv, k.id)


def nhin(**kw):
    """Ảnh chụp ở thời điểm `bay_gio` = 1000 (giờ giả)."""
    with mock.patch("phien_thu.time.time", return_value=1000.0):
        kw.setdefault("san_sang_luc", 900)
        kw.setdefault("moc", 120)
        return Nhin(**kw)


def kiem(kb_id, ten_chua):
    kb = kich_ban.tim(kb_id)
    return next(m for m in kb.mong_doi if ten_chua in m.ten)


class HamKiemTest(unittest.TestCase):
    def test_lay_quen_dong(self):
        don_xong = kiem("lay-quen-dong", "Đơn chuyển Hoàn tất")
        self.assertTrue(don_xong.dat(nhin(don="COMPLETED", mo_luc=950, cua_mo=True)))
        self.assertFalse(don_xong.dat(nhin(don="STORING")))
        self.assertTrue(don_xong.hong(nhin(don="STORING", mo_luc=950, cua_mo=True)), "mở 50 giây mà đơn vẫn trong tủ")

        cho_kiem = kiem("lay-quen-dong", "Chờ kiểm tra")
        self.assertTrue(cho_kiem.dat(nhin(phieu={"id": 1}, o="PENDING_CHECK")))
        self.assertFalse(cho_kiem.dat(nhin(phieu={"id": 1}, o="AVAILABLE")))

        chan = kiem("lay-quen-dong", "KHÔNG hoàn tất được")
        self.assertTrue(chan.dat(nhin(chan_khi_cua_mo=True)))
        self.assertTrue(chan.hong(nhin(chan_khi_cua_mo=False)))
        self.assertFalse(chan.dat(nhin()) or chan.hong(nhin()))

        song_lai = kiem("lay-quen-dong", "hoạt động lại")
        self.assertTrue(song_lai.dat(nhin(phieu_xong=True, o="AVAILABLE")))
        self.assertFalse(song_lai.dat(nhin(phieu_xong=True, o="PENDING_CHECK")))

    def test_khong_phieu_khi_dong_ngay(self):
        k = kich_ban.KHONG_PHIEU_SAU_DONG
        self.assertTrue(k.dat(nhin(mo_luc=900, dong_luc=906, cua_mo=False)))
        self.assertFalse(k.dat(nhin(mo_luc=900, dong_luc=990, cua_mo=False)), "mới đóng 10 giây")
        self.assertTrue(k.hong(nhin(mo_luc=900, dong_luc=906, phieu={"id": 3})))

    def test_quen_roi_quay_lai_truoc_moc(self):
        k = kiem("lay-quen-quay-lai", "Không tạo phiếu")
        self.assertTrue(k.dat(nhin(mo_luc=800, dong_luc=845, moc=120)))   # 200 s ≥ 120 + 40
        self.assertFalse(k.dat(nhin(mo_luc=900, dong_luc=945, moc=120)))  # mới 100 s
        self.assertTrue(k.hong(nhin(mo_luc=900, phieu={"id": 1})))

    def test_gui_quen_dong(self):
        o_van_dung = kiem("gui-quen-dong", "vẫn Đang dùng")
        self.assertTrue(o_van_dung.dat(nhin(phieu={"id": 1}, don="STORING", o="OCCUPIED")))
        tb = kiem("gui-quen-dong", "Người gửi nhận")
        self.assertTrue(tb.dat(nhin(kh_tb=[{"id": 1}])))
        self.assertFalse(tb.dat(nhin()))

    def test_thue_mo_lai_khong_ket_thuc(self):
        k = kiem("thue-quen-dong", "KHÔNG kết thúc")
        self.assertFalse(k.dat(nhin(mo_luc=950, don="STORING", cua_mo=True)), "cửa còn mở: chưa chấm")
        self.assertTrue(k.dat(nhin(mo_luc=950, dong_luc=980, don="STORING")))
        self.assertTrue(k.hong(nhin(mo_luc=950, don="COMPLETED")))

    def test_ma_sai(self):
        k = kiem("ma-sai", "Không ô nào mở")
        self.assertTrue(k.dat(nhin(san_sang_luc=960)))
        self.assertFalse(k.dat(nhin(san_sang_luc=990)))
        self.assertTrue(k.hong(nhin(co_o_nao_mo=True)))


class CauHinhTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "cfg.json"
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("LOCKR_DEMO_PASSWORD", None)

    def test_tu_choi_tu_that(self):
        cfg = CauHinh(self.path)
        self.assertTrue(cfg.cap_nhat({"locker_id": 7}))
        self.assertEqual(cfg.cap_nhat({"locker_id": 4}), [])
        self.assertEqual(cfg.get("locker_id"), 4)

    def test_nhan_tai_khoan_that_tu_choi_sai_dinh_dang_va_tu_gui(self):
        cfg = CauHinh(self.path)
        self.assertTrue(cfg.cap_nhat({"nguoi_gui": "khong phai email"}))
        self.assertTrue(cfg.cap_nhat({"ktv": ["abc"]}))
        self.assertTrue(cfg.cap_nhat({"nguoi_nhan": cfg.get("nguoi_gui").upper()}), "cùng tài khoản (khác hoa thường)")
        self.assertFalse(self.path.exists(), "lỗi thì không ghi file")
        self.assertEqual(cfg.cap_nhat({"nguoi_gui": " Ai.Do@Example.com ", "nguoi_nhan": "090 000.0001",
                                       "ktv": ["ktv@example.com", "ktv@example.com", ""]}), [])
        self.assertEqual((cfg.get("nguoi_gui"), cfg.get("nguoi_nhan"), cfg.get("ktv")),
                         ("ai.do@example.com", "0900000001", ["ktv@example.com"]))
        self.assertEqual(cfg.cap_nhat({"ktv": []}), [], "không bắt buộc có KTV")

    def test_mat_khau_rieng_tung_tai_khoan(self):
        cfg = CauHinh(self.path)
        gui = cfg.get("nguoi_gui")
        self.assertEqual(cfg.cap_nhat({"mat_khau": "chung", "nguoi_nhan": "ban@example.com",
                                       "mat_khau_rieng": {"Ban@Example.com": "rieng", gui: ""}}), [])
        self.assertEqual(cfg.mat_khau("ban@example.com"), "rieng")
        self.assertEqual(cfg.mat_khau(gui), "chung", "ô trống = dùng mật khẩu chung")
        cong_khai = cfg.cong_khai()
        self.assertEqual(cong_khai["co_mat_khau_rieng"], ["ban@example.com"])
        self.assertNotIn("rieng", json.dumps(cong_khai).replace("co_mat_khau_rieng", ""))
        self.assertEqual(CauHinh(self.path).mat_khau("ban@example.com"), "rieng", "đọc lại từ file")
        # Bỏ tài khoản khỏi cài đặt ⇒ xoá luôn mật khẩu của nó khỏi file.
        self.assertEqual(cfg.cap_nhat({"nguoi_nhan": "khac@example.com"}), [])
        self.assertNotIn('"rieng"', self.path.read_text(encoding="utf-8"))

    def test_thieu_mat_khau(self):
        cfg = CauHinh(self.path)
        self.assertEqual(cfg.thieu_mat_khau(), cfg.cac_tai_khoan())
        cfg.cap_nhat({"mat_khau_rieng": {cfg.get("nguoi_gui"): "x"}})
        self.assertNotIn(cfg.get("nguoi_gui"), cfg.thieu_mat_khau())
        cfg.cap_nhat({"mat_khau": "chung"})
        self.assertEqual(cfg.thieu_mat_khau(), [])

    def test_luu_mat_khau_nhung_khong_tra_ve(self):
        cfg = CauHinh(self.path)
        self.assertEqual(cfg.cap_nhat({"mat_khau": "bi-mat", "locker_id": 800005}), [])
        cong_khai = json.dumps(cfg.cong_khai())
        self.assertNotIn("bi-mat", cong_khai)
        self.assertTrue(cfg.cong_khai()["co_mat_khau"])
        cfg2 = CauHinh(self.path)
        self.assertEqual(cfg2.mat_khau(), "bi-mat")
        self.assertEqual(cfg2.get("locker_id"), 800005)


class _CuaGia:
    ket_noi = True
    tu_tra_loi = False
    locker_id = None

    def chon_tu(self, locker_id, ma=None, tu_tra_loi=None):
        self.locker_id = cua_o.kiem_tu(locker_id, ma)
        if tu_tra_loi is not None:
            self.tu_tra_loi = tu_tra_loi

    def su_kien(self, slot, sau): return []
    def giu_o(self, slot): return False
    def thong_tin_giu(self): return None
    def dang_giu(self): return False
    def tha(self, dong=True): return False
    def dong_tat_ca(self): pass


class PhienThuTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.phien = PhienThu(cfg=CauHinh(Path(tmp.name) / "c.json"), cua=_CuaGia(), api=mock.Mock())

    def test_chon_o_thuong_trong_dang_dong(self):
        so_do = {"cells": [
            {"id": 1, "boxNumber": 1, "cellType": "DRONE", "status": "AVAILABLE"},
            {"id": 4, "boxNumber": 4, "cellType": "STANDARD", "status": "AVAILABLE", "doorOpen": True},
            {"id": 5, "boxNumber": 5, "cellType": "STANDARD", "status": "OCCUPIED"},
            {"id": 7, "boxNumber": 7, "cellType": "STANDARD", "status": "AVAILABLE", "hwState": "CLOSED"},
            {"id": 6, "boxNumber": 6, "cellType": "STANDARD", "status": "AVAILABLE", "hwState": "OPEN"},
            {"id": 9, "boxNumber": 9, "cellType": "STANDARD", "status": "AVAILABLE"},
        ]}
        self.assertEqual(self.phien._chon_o(so_do)["boxNumber"], 7)
        self.phien._o_vua_don[7] = time.time()
        self.assertEqual(self.phien._chon_o(so_do)["boxNumber"], 9, "ô vừa dọn (cửa còn đang đóng) để sau")

    def test_het_o_bao_loi_de_hieu(self):
        from phien_thu import LoiChuanBi
        with self.assertRaises(LoiChuanBi):
            self.phien._chon_o({"cells": [{"id": 5, "boxNumber": 5, "cellType": "STANDARD", "status": "PENDING_CHECK"}]})
        with self.assertRaisesRegex(LoiChuanBi, "không có ô THƯỜNG nào"):
            self.phien._chon_o({"cells": [{"id": 1, "boxNumber": 1, "cellType": "DRONE", "status": "AVAILABLE"}]})

    def test_thong_bao_moi_co_id_thap_hon_du_lieu_seed_van_duoc_tinh(self):
        # Thông báo demo seed có id ~902000, thông báo thật mới tạo id ~26000: không so theo "id lớn nhất".
        from phien_thu import Luot
        luot = Luot(kich_ban.tim("gui-quen-dong"), 1)
        luot.loai, luot.order_id, luot.phieu = "gui", 555, {"id": 98}
        cfg = self.phien.cfg
        hop = {cfg.get("nguoi_gui"): [{"id": 902314, "title": "Cũ"}],
               **{e: [{"id": 902313, "title": "Bạn được giao ticket"}] for e in cfg.get("ktv")}}
        tk = lambda email: mock.Mock(thong_bao=lambda role=None: list(hop.get(email, [])))  # noqa: E731
        with mock.patch.object(self.phien, "tai_khoan", side_effect=tk):
            for email in self.phien._tk_theo_doi_tb(luot):
                luot.tb_truoc[email] = self.phien._tb_hien_co(email)
            hop[cfg.get("nguoi_gui")].insert(0, {"id": 26170, "title": "Cửa ô chưa đóng", "referenceId": 555})
            hop["ktv.tu2@demo.lockr.test"].insert(0, {"id": 26168, "title": "Cửa ô chưa đóng", "referenceId": 98})
            hop["ktv.tu3@demo.lockr.test"].insert(0, {"id": 26100, "title": "Cửa ô chưa đóng", "referenceId": 12})
            self.phien._cap_nhat_tb(luot)
        self.assertEqual([t["id"] for t in luot.kh_tb], [26170])
        self.assertEqual([t["id"] for t in luot.ktv_tb], [26168], "chỉ thông báo gắn đúng phiếu của lượt này")

    def test_danh_sach_tu_bo_tu_that_va_biet_ktv_co_trong_cai_dat(self):
        self.phien._id_ktv = {800011}
        self.phien.api.ds_tu.return_value = [
            {"id": 7, "code": "CAB-TU01", "acceptingOrders": True, "online": False, "assignedTechnicianId": 17},
            {"id": 99, "code": "cab-tu01", "acceptingOrders": True},  # tủ thật tạo lại với id khác
            {"id": 3, "code": "CAB-B", "acceptingOrders": False, "orderPauseReason": "MAINTENANCE",
             "assignedTechnicianId": 800011},
            {"id": 6, "code": "CAB-C", "acceptingOrders": True, "online": None, "assignedTechnicianId": 17},
            {"id": 4, "code": "CAB-A", "acceptingOrders": True, "online": None, "assignedTechnicianId": 800011},
            {"id": 800011, "code": "TU-1", "acceptingOrders": True, "online": True, "assignedTechnicianId": 800011},
        ]
        ds = self.phien.doc_cac_tu()
        self.assertEqual([t["id"] for t in ds], [4, 6, 800011, 3], "tủ nhận đơn trước, rồi theo mã tủ")
        self.assertEqual([t["ktv_co"] for t in ds], [True, False, True, True])
        self.assertEqual(ds[-1]["ly_do"], "đang bảo trì / ngừng hoạt động")
        self.assertIs(self.phien.ktv_tu_trong_cai_dat(6), False)
        self.assertEqual([t["id"] for t in self.phien.trang_thai()["tu"]], [4, 6, 800011, 3])

    def test_dong_vai_bo_dieu_khien_khi_tu_khong_online(self):
        self.phien.api.so_do_tu.return_value = {"code": "CAB-A", "online": None}
        self.phien.chon_tu_theo_api(4)
        self.assertTrue(self.phien.cua.tu_tra_loi)
        self.phien.api.so_do_tu.return_value = {"code": "TU-1", "online": True}
        self.phien.chon_tu_theo_api(800011)
        self.assertFalse(self.phien.cua.tu_tra_loi)
        self.phien.api.so_do_tu.return_value = {"code": "CAB-TU01", "online": False}
        with self.assertRaises(ValueError):
            self.phien.chon_tu_theo_api(55)  # mã tủ thật ⇒ từ chối dù id khác
        with self.assertRaises(ValueError):
            self.phien.chon_tu_theo_api(7)

    def _chuan_bi_toi_mat_khau(self, kb_id, ktv_co, nhan_don=True):
        from phien_thu import LoiChuanBi, Luot
        self.phien.cfg.cap_nhat({"locker_id": 6})
        self.phien.ds_tu = [{"id": 6, "code": "L6", "ktv_co": ktv_co, "ktv_ten": "KTV Sáu", "nhan_don": nhan_don}]
        self.phien.api.cai_dat_cong_khai.return_value = {}
        self.phien.api.so_do_tu.return_value = {"code": "L6", "online": None, "acceptingOrders": nhan_don,
                                                "orderPauseReason": None if nhan_don else "MAINTENANCE"}
        luot = Luot(kich_ban.tim(kb_id), 1)
        with self.assertRaises(LoiChuanBi) as loi:
            self.phien._chuan_bi(luot)  # chưa có mật khẩu ⇒ dừng trước khi tạo đơn
        return luot, str(loi.exception)

    def test_ktv_ngoai_cai_dat_thi_muc_ve_phieu_thanh_tu_nhin(self):
        luot, loi = self._chuan_bi_toi_mat_khau("lay-quen-dong", ktv_co=False)
        self.assertIn("Chưa có mật khẩu cho", loi)
        self.assertTrue(luot.ktv_ngoai)
        self.assertEqual(len(luot.luu_y), 1)
        self.assertIn("KTV Sáu", luot.luu_y[0])
        self.assertIn("như vận hành thật", luot.luu_y[0])
        self.assertTrue(self.phien.cua.tu_tra_loi, "tủ không online ⇒ công cụ đóng vai bộ điều khiển")
        from kich_ban import PHIEU_TAO
        tu_dong = {k.ten: self.phien.tu_dong(luot, k) for k in luot.kb.mong_doi}
        self.assertTrue(PHIEU_TAO.tu_dong)
        self.assertFalse(tu_dong[PHIEU_TAO.ten], "phiếu tới KTV ngoài cài đặt ⇒ người thử tự nhìn")
        self.assertTrue(any(tu_dong.values()), "mục không cần phiếu (đơn, ô) vẫn tự chấm")
        self.phien.luot = luot
        ds = self.phien.trang_thai()["luot"]["kiem"]
        self.assertTrue(any(not k["tu_dong"] and "app KTV" in k["goi_y"] for k in ds))
        self.phien.danh_dau(next(i for i, k in enumerate(ds) if not k["tu_dong"]), True)  # tự nhìn ⇒ bấm được

        luot, _ = self._chuan_bi_toi_mat_khau("lay-quen-dong", ktv_co=True)
        self.assertFalse(luot.ktv_ngoai)
        self.assertEqual(luot.luu_y, [])
        self.assertTrue(all(self.phien.tu_dong(luot, k) == k.tu_dong for k in luot.kb.mong_doi))

    def test_tai_khoan_ngoai_danh_sach_gia_lap_thanh_toan_bao_ro(self):
        from lockr_api import ApiError
        from phien_thu import LoiChuanBi, Luot
        p = self.phien
        p.cfg.cap_nhat({"locker_id": 6, "mat_khau": "x"})
        p.ds_tu = [{"id": 6, "code": "L6", "ktv_co": True, "ktv_ten": "", "nhan_don": True}]
        p.cua.tu_tra_loi = False
        p.api.so_do_tu.return_value = {"cells": [{"id": 61, "boxNumber": 1, "cellType": "STANDARD",
                                                  "status": "AVAILABLE", "hwState": "CLOSED"}]}
        p.api.cai_dat_cong_khai.return_value = {"app.payment.simulation-enabled": "true"}
        chu = mock.Mock(email="toi@example.com", user_id=1)
        chu.tao_don_thue.return_value = {"id": 99, "orderCode": "T99"}
        chu.thanh_toan_gia_lap.side_effect = ApiError(
            403, "PAYMENT_SIMULATION_NOT_ALLOWED", "Tài khoản #1 chưa có trong danh sách \"Tài khoản được giả lập\"")
        p.tai_khoan = lambda email: chu
        luot = Luot(kich_ban.tim("thue-cat-do"), 1)
        with self.assertRaises(LoiChuanBi) as loi:
            p._chuan_bi(luot)
        self.assertIn("toi@example.com", str(loi.exception))
        self.assertIn("tài khoản demo", str(loi.exception))
        self.assertEqual([d["order_id"] for d in p.don_da_tao], [99], "đơn đã tạo vẫn được ghi để dọn")

    def test_tu_khong_nhan_don_bao_ro_ly_do(self):
        _, loi = self._chuan_bi_toi_mat_khau("lay-dong-ngay", ktv_co=True, nhan_don=False)
        self.assertIn("bảo trì", loi)

    def test_dang_nhap_hong_khong_thu_lai_lien_tuc(self):
        from lockr_api import ApiError
        goi = []

        def dang_nhap(tk, mk):
            goi.append(tk)
            raise ApiError(400, "AUTH_INVALID", "sai")
        self.phien.api.dang_nhap.side_effect = dang_nhap
        self.phien.doc_cac_tu = lambda: []  # đổi cài đặt sẽ đọc lại danh sách tủ — không cần ở đây
        self.phien.cfg.cap_nhat({"mat_khau": "x"})
        for _ in range(3):
            with self.assertRaises(ApiError):
                self.phien.tai_khoan("ai@example.com")
        self.assertEqual(goi, ["ai@example.com"], "chỉ thử đăng nhập một lần")
        self.phien.doi_cau_hinh({"mat_khau": "y"})
        with self.assertRaises(ApiError):
            self.phien.tai_khoan("ai@example.com")
        self.assertEqual(goi, ["ai@example.com"] * 2, "đổi cài đặt thì thử lại")

    def test_trang_thai_khong_lo_mat_khau(self):
        self.phien.cfg.cap_nhat({"mat_khau": "bi-mat"})
        self.assertNotIn("bi-mat", json.dumps(self.phien.trang_thai(), default=str))


class BangDieuKhienTest(unittest.TestCase):
    """Máy chủ cục bộ chỉ nhận yêu cầu JSON từ chính trang (chặn trang web lạ gọi vào)."""

    def setUp(self):
        self.phien = mock.Mock()
        self.phien.trang_thai.return_value = {"ok": 1}
        self.phien.dung.return_value = None
        kiosk = mock.Mock()
        kiosk.dang_chay.return_value = False
        kiosk.dang_bat, kiosk.loi = False, ""
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), bang_dieu_khien.tao_handler(self.phien, kiosk, 1))
        self.cong = self.server.server_address[1]
        self.server.RequestHandlerClass = bang_dieu_khien.tao_handler(self.phien, kiosk, self.cong)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def goi(self, path, body=None, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.cong}{path}",
                                     data=None if body is None else body.encode(),
                                     method="GET" if body is None else "POST", headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_trang_thai_va_trang_chu(self):
        st, raw = self.goi("/api/trang-thai")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["ok"], 1)
        st, raw = self.goi("/")
        self.assertEqual(st, 200)
        self.assertIn(b"Lock.R", raw)

    def test_khong_ra_ngoai_thu_muc_web(self):
        st, _ = self.goi("/../kich_ban.py")
        self.assertEqual(st, 404)

    def test_post_phai_la_json(self):
        st, _ = self.goi("/api/dung", "x=1", {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(st, 403)
        self.phien.dung.assert_not_called()
        st, _ = self.goi("/api/dung", "{}", {"Content-Type": "application/json"})
        self.assertEqual(st, 200)
        self.phien.dung.assert_called_once()

    def test_host_la_bi_chan(self):
        st, _ = self.goi("/api/trang-thai", headers={"Host": "evil.example:80"})
        self.assertEqual(st, 403)


if __name__ == "__main__":
    unittest.main()
