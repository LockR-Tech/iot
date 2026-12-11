"""Tự chuyển Wi-Fi của Pi sang mạng đã lưu có sóng mạnh hơn hẳn mạng đang dùng.

Admin bật/tắt và chỉnh ngưỡng trên web (lệnh MQTT `wifi` `action: auto`, mqtt-contract § 2.1); cấu hình lưu
ở `config/wifi_auto.json` nên giữ qua khởi động lại. Mặc định TẮT.

Mỗi `intervalSeconds` Pi quét lại sóng. Chỉ chuyển khi đủ cả:
- mạng kia đã lưu trên Pi (Pi có mật khẩu) và còn tự kết nối (autoconnect);
- sóng mạng kia ≥ `minSignal` % và hơn mạng đang dùng ≥ `marginPercent` điểm %;
- điều đó đúng `CONFIRM_ROUNDS` lần quét liên tiếp (tránh chuyển vì sóng chập chờn);
- đã qua `COOLDOWN_S` giây kể từ lần chuyển mạng gần nhất (tự động hay bằng tay).

Chuyển bằng `WifiManager.switch(..., trigger="auto")`: mạng mới không có Internet tới gateway thì tự quay về.
Pi chưa vào mạng nào thì để NetworkManager tự nối như cũ.

⚠ Trên Pi tủ TU01 có timer cũ `wifi-prefer.timer` luôn kéo về "TH HOUSE P1" — bật tính năng này thì tắt timer đó
(`sudo systemctl disable --now wifi-prefer.timer`), không hai bên sẽ giành nhau.
"""
import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from utils.logger import get_logger

logger = get_logger("WifiAuto")

CONFIG_FILE = str(Path(__file__).parent.parent / "config" / "wifi_auto.json")
DEFAULTS = {"enabled": False, "marginPercent": 20, "minSignal": 50, "intervalSeconds": 60}
LIMITS = {"marginPercent": (5, 60), "minSignal": (20, 95), "intervalSeconds": (30, 900)}
CONFIRM_ROUNDS = 2
COOLDOWN_S = 600


def pick_better(current_name: Optional[str], visible: list, saved: list,
                margin: int, min_signal: int) -> Optional[dict]:
    """Mạng đã lưu nên chuyển sang, hoặc None.

    visible: [{ssid, signal, inUse}] (WifiManager.visible) · saved: [{name, ssid, autoconnect, active}].
    Sóng mạng đang dùng lấy từ dòng `inUse` (không có thì coi như 0)."""
    if not current_name:
        return None
    signal_of = {n["ssid"]: n["signal"] for n in visible}
    current_signal = next((n["signal"] for n in visible if n.get("inUse")), 0)
    best = None
    for net in saved:
        if net["name"] == current_name or not net.get("autoconnect", True):
            continue
        signal = signal_of.get(net["ssid"])
        if signal is None or signal < min_signal or signal - current_signal < margin:
            continue
        if best is None or signal > best["signal"]:
            best = {"name": net["name"], "ssid": net["ssid"], "signal": signal, "currentSignal": current_signal}
    return best


def check_config(changes) -> dict:
    """Kiểm tra phần admin gửi; trả về dict chỉ gồm khoá hợp lệ. Sai ⇒ ValueError (không đổi gì)."""
    if not isinstance(changes, dict):
        raise ValueError("Cấu hình tự chuyển Wi-Fi phải là object")
    out = {}
    for key, value in changes.items():
        if key == "enabled":
            if not isinstance(value, bool):
                raise ValueError("enabled phải là true/false")
            out[key] = value
        elif key in LIMITS:
            low, high = LIMITS[key]
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                raise ValueError(f"{key} phải là số nguyên từ {low} tới {high}")
            out[key] = value
        else:
            raise ValueError(f"Không có thiết lập {key}")
    return out


class WifiAutoSwitcher:
    def __init__(self, wifi, config_file: str = CONFIG_FILE, clock: Callable[[], float] = time.monotonic):
        self.wifi = wifi
        self.config_file = config_file
        self._clock = clock
        self._lock = threading.Lock()
        self._config = dict(DEFAULTS)
        self._streak_name = None
        self._streak = 0
        self._last_check = None
        self._last_decision = None
        self._candidate = None
        self._last_auto_switch = None
        self._running = False
        self._wake = threading.Event()
        self._thread = None
        try:
            stored = json.loads(Path(config_file).read_text(encoding="utf-8"))
            self._config.update(check_config({k: v for k, v in stored.items() if k in DEFAULTS}))
        except (OSError, ValueError):
            pass

    # ─── cấu hình ───

    def config(self) -> dict:
        with self._lock:
            return dict(self._config)

    def update(self, changes) -> dict:
        valid = check_config(changes)
        with self._lock:
            self._config.update(valid)
            Path(self.config_file).parent.mkdir(parents=True, exist_ok=True)
            Path(self.config_file).write_text(json.dumps(self._config), encoding="utf-8")
            self._streak_name, self._streak = None, 0
            if not self._config["enabled"]:
                self._candidate = None
                self._last_decision = "Đang tắt tự chuyển Wi-Fi"
        logger.warning(f"Wi-Fi auto-switch config: {self._config}")
        self._wake.set()   # bật lên thì kiểm tra ngay, không chờ hết chu kỳ
        return self.state()

    def state(self) -> dict:
        with self._lock:
            return {**self._config, "confirmRounds": CONFIRM_ROUNDS, "cooldownSeconds": COOLDOWN_S,
                    "lastCheckAt": self._last_check, "lastDecision": self._last_decision,
                    "candidate": self._candidate}

    # ─── một lượt kiểm tra ───

    def _decide(self, text: str, candidate=None) -> str:
        with self._lock:
            self._last_check = datetime.now(timezone.utc).isoformat()
            self._last_decision = text
            self._candidate = candidate
        return text

    def tick(self) -> str:
        cfg = self.config()
        if not cfg["enabled"]:
            return self._decide("Đang tắt tự chuyển Wi-Fi")
        try:
            visible = self.wifi.visible(rescan=True)
            saved = self.wifi.saved()
        except RuntimeError as e:
            return self._decide(f"Không đọc được Wi-Fi: {e}")
        current = next((n["name"] for n in saved if n["active"]), None)
        if current is None:
            self._streak_name, self._streak = None, 0
            return self._decide("Pi chưa vào mạng đã lưu nào — để NetworkManager tự nối")
        cand = pick_better(current, visible, saved, cfg["marginPercent"], cfg["minSignal"])
        if cand is None:
            self._streak_name, self._streak = None, 0
            return self._decide(f"Đang dùng {current} — chưa thấy mạng đã lưu nào mạnh hơn hẳn")
        self._streak = self._streak + 1 if self._streak_name == cand["name"] else 1
        self._streak_name = cand["name"]
        found = f"{cand['ssid']} {cand['signal']}% mạnh hơn {current} {cand['currentSignal']}%"
        if self._streak < CONFIRM_ROUNDS:
            return self._decide(f"Thấy {found} — chờ lần quét sau để chắc chắn", cand)
        last = max([t for t in (self.wifi.last_switch_started, self._last_auto_switch) if t is not None],
                   default=None)
        if last is not None and self._clock() - last < COOLDOWN_S:
            wait = int(COOLDOWN_S - (self._clock() - last))
            return self._decide(f"Thấy {found} — vừa chuyển mạng, chờ thêm {wait} giây", cand)
        try:
            self.wifi.switch(cand["name"], trigger="auto")
        except (ValueError, KeyError, RuntimeError) as e:
            return self._decide(f"Thấy {found} nhưng không chuyển được: {e}", cand)
        self._last_auto_switch = self._clock()
        self._streak_name, self._streak = None, 0
        logger.warning(f"Wi-Fi auto-switch: {found}")
        return self._decide(f"Đã tự chuyển: {found} (mạng mới lỗi thì tự quay về)", cand)

    # ─── vòng lặp nền ───

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="WifiAutoSwitch")
        self._thread.start()

    def stop(self):
        self._running = False
        self._wake.set()

    def _loop(self):
        self._wake.wait(30)   # để mạng ổn định sau khi khởi động
        while self._running:
            self._wake.clear()
            if self.config()["enabled"]:
                try:
                    self.tick()
                except Exception as e:   # không để luồng chết vì một lượt lỗi
                    logger.error(f"Wi-Fi auto-switch check failed: {e}")
            self._wake.wait(self.config()["intervalSeconds"])
