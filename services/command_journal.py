"""Nhật ký lệnh phần cứng đã nhận theo `commandId`, giữ qua khởi động lại tiến trình.

Backend gửi lệnh QoS 1 và gửi lại khi chưa thấy kết quả, nên Pi có thể nhận cùng một lệnh nhiều lần. Trước đây
Pi chỉ nhớ trong RAM: tiến trình khởi động lại (mất điện, cập nhật, lệnh restart) là quên, nên một lệnh nắp còn
hạn có thể chạy motor lần hai. Ở đây bản ghi "đang chạy" được ghi ra đĩa TRƯỚC khi motor / relay chạy, kết quả
ghi đè khi xong; bản ghi quá `keep_s` giây thì bỏ.

`path` rỗng ⇒ chỉ nhớ trong RAM (test, công cụ giả lập). Không ghi được file thì vẫn nhớ trong RAM và ghi log:
đĩa lỗi không được làm khách không mở được ô.
"""
import json
import os
import threading
import time
from typing import Optional

from utils.logger import get_logger

logger = get_logger("CommandJournal")


class CommandJournal:
    def __init__(self, path: Optional[str], keep_s: float):
        self.path = path or None
        self.keep_s = keep_s
        self._lock = threading.Lock()
        self._entries = self._load()
        # Khoá do tiến trình trước ghi: lệnh đó có thể đã chạy dở khi tiến trình dừng.
        self._earlier = set(self._entries)

    def _load(self) -> dict:
        if not self.path:
            return {}
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            logger.error(f"Không đọc được nhật ký lệnh {self.path}: {e} — bắt đầu nhật ký mới")
            return {}
        if not isinstance(data, dict):
            return {}
        return {k: v for k, v in data.items() if isinstance(v, dict) and isinstance(v.get("at"), (int, float))}

    def _save(self):
        if not self.path:
            return
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._entries, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except OSError as e:
            logger.error(f"Không ghi được nhật ký lệnh {self.path}: {e} — chỉ nhớ trong RAM")

    def _prune(self, now: float):
        for key in [k for k, v in self._entries.items() if now - v["at"] > self.keep_s]:
            del self._entries[key]
            self._earlier.discard(key)

    def claim(self, key: str) -> Optional[dict]:
        """Lệnh mới ⇒ ghi "đang chạy" (ra đĩa) rồi trả None. Lệnh đã nhận ⇒ trả
        `{"payload": kết quả đã gửi hoặc None nếu chưa xong, "earlier": True nếu do tiến trình trước nhận}`."""
        with self._lock:
            now = time.time()
            self._prune(now)
            entry = self._entries.get(key)
            if entry is not None:
                return {"payload": entry.get("payload"), "earlier": key in self._earlier}
            self._entries[key] = {"at": now, "payload": None}
            self._save()
            return None

    def done(self, key: str, payload: Optional[dict]):
        """Ghi kết quả đã gửi cho lệnh `key` để bản gửi lại nhận đúng kết quả đó."""
        with self._lock:
            self._entries[key] = {"at": time.time(), "payload": payload}
            self._earlier.discard(key)
            self._save()
