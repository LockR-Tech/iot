"""Màn hình kiosk trên Pi do admin điều khiển từ xa (lệnh MQTT `cabinet/{lockerId}/command/kiosk`, mqtt-contract
§ 2.1). Trạng thái lưu ở `config/kiosk_display.json` nên giữ qua khởi động lại; kiosk (`ui/`) hỏi
`GET /kiosk/display` trên API cục bộ mỗi vài giây và làm theo.

- `mode`: màn kiosk hiện —
    `customer`    màn khách (mặc định),
    `status`      màn kỹ thuật: trạng thái ô, Wi-Fi, nhật ký MQTT (KTV đứng ở tủ xem),
    `maintenance` "Tủ tạm ngưng phục vụ" kèm lời nhắn của admin — khách không thao tác được.
- `action` (làm một lần): `reload` tải lại trang kiosk · `home` bỏ phiên khách đang dở, về màn chính ·
  `lang` đổi ngôn ngữ mặc định (`lang`: vi | en).

Mỗi action tăng một bộ đếm (`reloadSeq`, `homeSeq`, `langSeq`); kiosk ghi nhớ bộ đếm lúc mở trang và chỉ làm khi
bộ đếm đổi, nên tải lại trang không lặp vô hạn.

Kiosk gửi kèm màn đang hiện (`showing`) khi hỏi ⇒ admin thấy kiosk còn chạy không và đang hiện màn gì.
"""
import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from utils.logger import get_logger

logger = get_logger("KioskDisplay")

CONFIG_FILE = str(Path(__file__).parent.parent / "config" / "kiosk_display.json")
MODES = ("customer", "status", "maintenance")
ACTIONS = ("reload", "home", "lang")
LANGS = ("vi", "en")
SHOWING = ("customer", "status", "maintenance", "setup")
MESSAGE_MAX = 200
# Kiosk hỏi mỗi ~3 giây; quá chừng này không thấy hỏi thì coi như màn kiosk không chạy.
KIOSK_STALE_S = 20


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class KioskDisplay:
    def __init__(self, config_file: str = CONFIG_FILE, clock=time.time):
        self.config_file = config_file
        self._clock = clock
        self._lock = threading.Lock()
        self._state = {"mode": "customer", "message": "", "lang": None,
                       "reloadSeq": 0, "homeSeq": 0, "langSeq": 0, "updatedAt": None}
        self._seen_at: Optional[float] = None
        self._showing: Optional[str] = None
        try:
            stored = json.loads(Path(config_file).read_text(encoding="utf-8"))
            if stored.get("mode") in MODES:
                self._state["mode"] = stored["mode"]
            if isinstance(stored.get("message"), str):
                self._state["message"] = stored["message"][:MESSAGE_MAX]
            if stored.get("lang") in LANGS:
                self._state["lang"] = stored["lang"]
            for key in ("reloadSeq", "homeSeq", "langSeq"):
                if isinstance(stored.get(key), int):
                    self._state[key] = stored[key]
            self._state["updatedAt"] = stored.get("updatedAt")
        except (OSError, ValueError, AttributeError):
            pass

    def state(self) -> dict:
        """Trạng thái gửi cho admin (kết quả lệnh `kiosk` và `panel`)."""
        with self._lock:
            seen = self._seen_at
            age = None if seen is None else max(0, int(self._clock() - seen))
            return {**self._state, "kioskOnline": age is not None and age <= KIOSK_STALE_S,
                    "kioskSeenSecondsAgo": age, "showing": self._showing}

    def display(self, showing: Optional[str] = None) -> dict:
        """Kiosk hỏi: ghi nhận kiosk còn chạy + màn đang hiện, trả về màn nó phải hiện."""
        with self._lock:
            self._seen_at = self._clock()
            if showing in SHOWING:
                self._showing = showing
            return dict(self._state)

    def apply(self, data: dict) -> dict:
        """Lệnh của admin: {mode?, message?, action?, lang?}. Sai ⇒ ValueError, không đổi gì."""
        if not isinstance(data, dict):
            raise ValueError("Lệnh kiosk phải là object")
        mode, message, action, lang = data.get("mode"), data.get("message"), data.get("action"), data.get("lang")
        if mode is None and action is None:
            raise ValueError("Thiếu mode hoặc action")
        if mode is not None and mode not in MODES:
            raise ValueError(f"mode phải là một trong {', '.join(MODES)}")
        if message is not None and (not isinstance(message, str) or len(message) > MESSAGE_MAX):
            raise ValueError(f"Lời nhắn tối đa {MESSAGE_MAX} ký tự")
        if action is not None and action not in ACTIONS:
            raise ValueError(f"action phải là một trong {', '.join(ACTIONS)}")
        if action == "lang" and lang not in LANGS:
            raise ValueError("Ngôn ngữ phải là vi hoặc en")
        with self._lock:
            if mode is not None:
                self._state["mode"] = mode
                if message is not None:
                    self._state["message"] = message.strip()
            elif message is not None:
                self._state["message"] = message.strip()
            if action == "reload":
                self._state["reloadSeq"] += 1
            elif action == "home":
                self._state["homeSeq"] += 1
            elif action == "lang":
                self._state["lang"] = lang
                self._state["langSeq"] += 1
            self._state["updatedAt"] = _now()
            try:
                Path(self.config_file).parent.mkdir(parents=True, exist_ok=True)
                Path(self.config_file).write_text(json.dumps(self._state, ensure_ascii=False), encoding="utf-8")
            except OSError as e:
                logger.error(f"Không lưu được trạng thái kiosk: {e}")
        logger.warning(f"Kiosk display ← admin: mode={self._state['mode']} action={action}")
        return self.state()
