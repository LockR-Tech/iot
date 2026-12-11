"""Wi-Fi của Pi trên bảng /service (tab Cấu hình → Wi-Fi), qua NetworkManager (`nmcli`).

- Lưu mạng mới **không chuyển ngay**: Pi tự vào mạng đó khi mạng hiện tại không có (đem tủ sang chỗ
  mới) — cách an toàn nhất.
- "Chuyển ngay" chạy `scripts/wifi_switch.py` tách rời bằng `systemd-run` (vẫn chạy khi phiên SSH của
  người đang bấm bị cắt): thử mạng mới, không có IP / không tới được gateway trong thời hạn ⇒ tự quay
  về mạng cũ; kết quả ghi ra file để bảng hiện lại khi vào được Pi.

Admin web cũng điều khiển Wi-Fi từ xa qua lệnh MQTT `cabinet/{lockerId}/command/wifi` (mqtt-contract
§ 2.1): xem mạng đang dùng + độ mạnh sóng, chuyển mạng, lưu/xoá mạng, bật tự chuyển sang mạng mạnh hơn
(`services/wifi_auto.py`). Mật khẩu gửi qua broker được mã hoá bằng khoá RSA riêng của Pi (`WifiSecret`).

Mọi lệnh truyền tham số dạng danh sách (không qua shell); tên mạng/mật khẩu được kiểm tra trước.
"""
import base64
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from utils.logger import get_logger

logger = get_logger("Wifi")

IFACE = "wlan0"
SWITCH_SCRIPT = str(Path(__file__).parent.parent / "scripts" / "wifi_switch.py")
RESULT_FILE = str(Path(__file__).parent.parent / "config" / "wifi_switch_result.json")
KEY_FILE = str(Path(__file__).parent.parent / "config" / "wifi_key.pem")
SWITCH_TRIGGERS = ("manual", "admin", "auto")
_PRINTABLE = re.compile(r"^[^\x00-\x1f\x7f]+$")


def _split_terse(line: str) -> list:
    """Tách một dòng `nmcli -t` theo dấu `:` không bị escape (`\\:`)."""
    parts, cur, esc = [], [], False
    for ch in line:
        if esc:
            cur.append(ch)
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def _band(freq: str):
    """`2462 MHz` ⇒ `2.4 GHz`; `5180 MHz` ⇒ `5 GHz`."""
    digits = "".join(ch for ch in freq if ch.isdigit())
    if not digits:
        return None
    mhz = int(digits)
    return "2.4 GHz" if mhz < 3000 else "5 GHz" if mhz < 5925 else "6 GHz"


def check_ssid(ssid) -> str:
    if not isinstance(ssid, str) or not 1 <= len(ssid.encode("utf-8")) <= 32 or not _PRINTABLE.match(ssid):
        raise ValueError("Tên Wi-Fi (SSID) phải từ 1 tới 32 byte, không có ký tự điều khiển")
    return ssid


def check_password(password) -> str:
    if password in (None, ""):
        return ""
    if not isinstance(password, str) or not 8 <= len(password) <= 63 or not _PRINTABLE.match(password):
        raise ValueError("Mật khẩu Wi-Fi WPA phải từ 8 tới 63 ký tự")
    return password


def check_priority(priority) -> int:
    if not isinstance(priority, int) or isinstance(priority, bool) or not -999 <= priority <= 999:
        raise ValueError("Độ ưu tiên phải là số nguyên từ -999 tới 999 (cao hơn được chọn trước)")
    return priority


class WifiManager:
    def __init__(self, run: Optional[Callable] = None, iface: str = IFACE,
                 switch_script: str = SWITCH_SCRIPT, result_file: str = RESULT_FILE,
                 clock: Callable[[], float] = time.monotonic):
        self._run = run or subprocess.run
        self.iface = iface
        self.switch_script = switch_script
        self.result_file = result_file
        # Lúc (time.monotonic) lần chuyển mạng gần nhất bắt đầu — bộ tự chuyển chờ hết thời gian nghỉ.
        self.last_switch_started = None
        self._clock = clock

    def _nmcli(self, *args, sudo: bool = False, timeout: int = 30) -> str:
        cmd = (["sudo", "-n"] if sudo else []) + ["nmcli", *args]
        try:
            done = self._run(cmd, capture_output=True, text=True, timeout=timeout)
        except FileNotFoundError:
            raise RuntimeError("Máy này không có NetworkManager (nmcli)")
        except subprocess.TimeoutExpired:
            raise RuntimeError("nmcli không trả lời kịp")
        if done.returncode != 0:
            raise RuntimeError((done.stderr or done.stdout or f"nmcli lỗi {done.returncode}").strip())
        return done.stdout

    # ─── đọc ───

    def saved(self) -> list:
        out = []
        for line in self._nmcli("-t", "-f", "NAME,TYPE,AUTOCONNECT,AUTOCONNECT-PRIORITY,ACTIVE",
                                "connection", "show").splitlines():
            name, ctype, auto, prio, active = (_split_terse(line) + [""] * 5)[:5]
            if ctype != "802-11-wireless":
                continue
            try:
                ssid = self._nmcli("-g", "802-11-wireless.ssid", "connection", "show", name).strip() or name
            except RuntimeError:
                ssid = name
            out.append({"name": name, "ssid": ssid, "autoconnect": auto == "yes",
                        "priority": int(prio) if prio.lstrip("-").isdigit() else 0, "active": active == "yes"})
        return sorted(out, key=lambda n: (not n["active"], -n["priority"], n["name"]))

    def status(self) -> dict:
        ip = ""
        try:
            for line in self._nmcli("-t", "-f", "IP4.ADDRESS", "device", "show", self.iface).splitlines():
                ip = ip or _split_terse(line)[-1].split("/")[0]
        except RuntimeError:
            pass
        last = None
        try:
            last = json.loads(Path(self.result_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        return {"saved": self.saved(), "ip": ip, "lastSwitch": last}

    def scan(self) -> list:
        seen, out = set(), []
        for line in self._nmcli("-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list",
                                "--rescan", "yes", timeout=40).splitlines():
            ssid, signal, security = (_split_terse(line) + [""] * 3)[:3]
            if ssid and ssid not in seen:
                seen.add(ssid)
                out.append({"ssid": ssid, "signal": int(signal) if signal.isdigit() else 0, "security": security})
        return sorted(out, key=lambda n: -n["signal"])

    def visible(self, rescan: bool = False) -> list:
        """Mạng đang nhìn thấy, mỗi SSID một dòng (giữ sóng mạnh nhất), mạng đang dùng rồi mạnh trước.

        `rescan=False` đọc danh sách NetworkManager đang giữ (không làm rớt sóng, dùng cho heartbeat);
        `True` bắt quét lại (vài giây)."""
        best = {}
        for line in self._nmcli("-t", "-f", "IN-USE,SSID,SIGNAL,CHAN,FREQ,SECURITY", "device", "wifi", "list",
                                "--rescan", "yes" if rescan else "no", timeout=40 if rescan else 15).splitlines():
            in_use, ssid, signal, chan, freq, security = (_split_terse(line) + [""] * 6)[:6]
            if not ssid:
                continue
            net = {"ssid": ssid, "signal": int(signal) if signal.isdigit() else 0,
                   "channel": int(chan) if chan.isdigit() else None,
                   "band": _band(freq), "security": security, "inUse": in_use.strip() == "*"}
            old = best.get(ssid)
            if old is None or net["inUse"] or (not old["inUse"] and net["signal"] > old["signal"]):
                best[ssid] = net
        return sorted(best.values(), key=lambda n: (not n["inUse"], -n["signal"]))

    def brief(self) -> dict:
        """Mạng đang dùng, gọn (2 lệnh nmcli, không quét lại) — gửi kèm heartbeat cho admin web."""
        connection, ip = "", ""
        try:
            for line in self._nmcli("-t", "-f", "GENERAL.CONNECTION,IP4.ADDRESS", "device", "show",
                                    self.iface, timeout=10).splitlines():
                key, value = (line.split(":", 1) + [""])[:2]
                if key == "GENERAL.CONNECTION":
                    connection = value.strip()
                elif key.startswith("IP4.ADDRESS") and not ip:
                    ip = value.split("/")[0].strip()
        except RuntimeError:
            pass
        current = None
        try:
            current = next((n for n in self.visible() if n["inUse"]), None)
        except RuntimeError:
            pass
        return {"connected": bool(connection) or current is not None,
                "connection": connection or None,
                "ssid": current["ssid"] if current else None,
                "signal": current["signal"] if current else None,
                "band": current["band"] if current else None,
                "channel": current["channel"] if current else None,
                "ip": ip or None}

    def last_switch(self):
        try:
            return json.loads(Path(self.result_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    # ─── ghi ───

    def add(self, ssid, password=None, priority: int = 10) -> dict:
        """Lưu (hoặc cập nhật) mạng; không chuyển sang ngay."""
        ssid, password, priority = check_ssid(ssid), check_password(password), check_priority(priority)
        exists = any(n["name"] == ssid for n in self.saved())
        settings = ["connection.autoconnect", "yes", "connection.autoconnect-priority", str(priority)]
        if password:
            settings += ["wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", password]
        if exists:
            self._nmcli("connection", "modify", ssid, *settings, sudo=True)
        else:
            self._nmcli("connection", "add", "type", "wifi", "ifname", self.iface, "con-name", ssid,
                        "ssid", ssid, *settings, sudo=True)
        logger.warning(f"Wi-Fi '{ssid}' {'updated' if exists else 'saved'} (priority {priority})")
        return {"saved": True, "name": ssid, "updated": exists}

    def set_priority(self, name, priority) -> dict:
        self._known(name)
        self._nmcli("connection", "modify", name, "connection.autoconnect-priority",
                    str(check_priority(priority)), sudo=True)
        return {"name": name, "priority": priority}

    def delete(self, name) -> dict:
        net = self._known(name)
        if net["active"]:
            raise ValueError("Không xoá được mạng đang dùng — chuyển sang mạng khác trước")
        self._nmcli("connection", "delete", name, sudo=True)
        logger.warning(f"Wi-Fi '{name}' deleted")
        return {"deleted": name}

    def switch(self, name, trigger: str = "manual") -> dict:
        """Chuyển sang mạng `name`, tự quay về mạng đang dùng nếu không vào được. Chạy tách rời.

        `trigger`: manual (bảng /service) · admin (admin web qua MQTT) · auto (tự chuyển sang mạng mạnh hơn)."""
        if trigger not in SWITCH_TRIGGERS:
            trigger = "manual"
        self._known(name)
        current = next((n["name"] for n in self.saved() if n["active"]), None)
        if current == name:
            raise ValueError("Pi đang dùng mạng này rồi")
        if current is None:
            raise ValueError("Không biết mạng đang dùng nên không quay về được — dùng 'Lưu Wi-Fi' rồi để Pi tự vào")
        try:
            Path(self.result_file).unlink()
        except OSError:
            pass
        try:
            done = self._run(["sudo", "-n", "systemd-run", "--collect", "--quiet", "--unit", "lockr-wifi-switch",
                              "python3", self.switch_script, name, current, self.result_file, "45", trigger],
                             capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as e:
            raise RuntimeError(f"Không chạy được lệnh chuyển mạng: {e}")
        if done.returncode != 0:
            raise RuntimeError((done.stderr or f"systemd-run lỗi {done.returncode}").strip())
        self.last_switch_started = self._clock()
        logger.warning(f"Wi-Fi switch {current} -> {name} started by {trigger} (auto-revert)")
        return {"switching": True, "from": current, "to": name, "trigger": trigger}

    def _known(self, name) -> dict:
        net = next((n for n in self.saved() if n["name"] == name), None)
        if net is None:
            raise KeyError(f"Không có mạng đã lưu tên {name}")
        return net


class WifiSecret:
    """Khoá RSA-2048 riêng của Pi để admin web gửi mật khẩu Wi-Fi qua broker MQTT mà không lộ.

    Pi gửi khoá công khai (SPKI DER, base64) trong kết quả lệnh `wifi` `status`; iot-service mã hoá mật khẩu
    bằng RSA-OAEP (SHA-256, MGF1 SHA-256) và gửi `passwordEnc`. Khoá bí mật nằm ở `config/wifi_key.pem`
    (quyền 600, không commit), tạo lần đầu cần dùng.
    """

    def __init__(self, key_file: str = KEY_FILE):
        self.key_file = key_file
        self._key = None
        self._lock = threading.Lock()

    def _private_key(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        with self._lock:
            if self._key is None:
                path = Path(self.key_file)
                try:
                    self._key = serialization.load_pem_private_key(path.read_bytes(), password=None)
                except (OSError, ValueError):
                    self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
                    pem = self._key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption())
                    path.parent.mkdir(parents=True, exist_ok=True)
                    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    with os.fdopen(fd, "wb") as f:
                        f.write(pem)
                    logger.warning(f"Wi-Fi key pair created at {path}")
            return self._key

    def public_key_b64(self) -> str:
        from cryptography.hazmat.primitives import serialization
        der = self._private_key().public_key().public_bytes(serialization.Encoding.DER,
                                                            serialization.PublicFormat.SubjectPublicKeyInfo)
        return base64.b64encode(der).decode("ascii")

    def decrypt(self, token) -> str:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        try:
            raw = base64.b64decode(token, validate=True)
            plain = self._private_key().decrypt(raw, padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()),
                                                                  algorithm=hashes.SHA256(), label=None))
            return plain.decode("utf-8")
        except Exception:
            raise ValueError("Không giải mã được mật khẩu Wi-Fi — tải lại trang rồi nhập lại")
