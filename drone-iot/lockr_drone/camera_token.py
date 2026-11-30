"""Link xem camera có chữ ký và hạn dùng (F1-G16).

Camera Pi ra Internet qua Cloudflare Tunnel. Backend Lock.R (order-service `DroneCameraLinkSigner`) chỉ cấp link cho
người được xem đơn đó: `?drone=<mã drone>&exp=<giây Unix>&sig=<hex HMAC-SHA256("<mã drone>|<exp>")>` bằng khoá chung
`DRONE_CAMERA_STREAM_SECRET`. Pi kiểm lại ở đây trước khi phát.

Mọi lượt đi qua tunnel (Cloudflare luôn gắn header `Cf-Connecting-Ip`) đều phải có link hợp lệ; lượt trong mạng LAN
(trang phần cứng của admin, debug) giữ như cũ.
"""
import hashlib
import hmac
import time
from urllib.parse import parse_qs

# Link quá dài hạn thì không nhận, kể cả chữ ký đúng (backend cấp 10 phút).
DEFAULT_MAX_TTL_S = 3600
# Lệch giờ giữa Pi và server chấp nhận được.
CLOCK_SKEW_S = 60


def signature(secret: str, drone_id: str, exp: int) -> str:
    return hmac.new(secret.encode("utf-8"), f"{drone_id}|{exp}".encode("utf-8"), hashlib.sha256).hexdigest()


def is_tunnel_request(headers) -> bool:
    """Lượt xem đi qua Cloudflare (tunnel) — Cloudflare luôn gắn các header này, người gọi không gỡ được."""
    return any(headers.get(name) for name in ("Cf-Connecting-Ip", "Cf-Ray", "CF-Connecting-IP"))


def check(query: str, secret: str, drone_id: str, now: float | None = None,
          max_ttl_s: int = DEFAULT_MAX_TTL_S) -> tuple[bool, str, int | None]:
    """(hợp lệ, lý do, exp). Lý do: ok | no_secret | missing | wrong_drone | expired | too_long | bad_signature."""
    if not secret:
        return False, "no_secret", None
    params = parse_qs(query or "", keep_blank_values=True)
    drone = (params.get("drone") or [""])[0]
    exp_raw = (params.get("exp") or [""])[0]
    sig = (params.get("sig") or [""])[0].lower()
    if not drone or not exp_raw or not sig:
        return False, "missing", None
    if drone != drone_id:
        return False, "wrong_drone", None
    try:
        exp = int(exp_raw)
    except ValueError:
        return False, "missing", None
    now = time.time() if now is None else now
    if exp < now - CLOCK_SKEW_S:
        return False, "expired", exp
    if exp > now + max_ttl_s + CLOCK_SKEW_S:
        return False, "too_long", exp
    if not hmac.compare_digest(signature(secret, drone_id, exp), sig):
        return False, "bad_signature", exp
    return True, "ok", exp
