/**
 * api.js – HTTP calls to:
 *   BACKEND_API  : laundry-locker-microservices (orders, auth, lockers)
 *   LOCAL_API    : smart-laundry-locker-iot FastAPI (system state, MQTT logs)
 */

import { getLang } from './i18n/core.js';

// docker-compose maps the gateway to host port 18080 (API_GATEWAY_PORT).
//
// VITE_API_URL='' (chuỗi rỗng, không phải unset) => dùng đường dẫn tương đối '/api/...',
// đi qua proxy '/api' của chính Vite dev server (xem vite.config.js) thay vì gọi thẳng từ
// trình duyệt. Bắt buộc khi kiosk chạy trên localhost và trỏ về API production: gọi thẳng
// cross-origin từ trình duyệt bị CORS chặn (production không whitelist localhost), còn
// Vite proxy chuyển tiếp phía server nên trình duyệt chỉ thấy same-origin, không dính CORS.
// `||` sẽ coi '' là falsy nên phải so sánh với undefined tường minh.
// Mặc định dùng chuỗi rỗng '' => dùng đường dẫn tương đối '/api/...',
// đi qua proxy '/api' của Vite dev server (xem vite.config.js) trỏ về backend production https://api.locker-drone.tech.
// Tránh lỗi CORS và không phụ thuộc vào gateway local port 18080 khi test Kiosk.
const BACKEND = import.meta.env.VITE_API_URL || '';
const LOCAL   = import.meta.env.VITE_LOCAL_API_URL || 'http://localhost:8000';

async function req(base, method, path, body = null, token = null, headers = null) {
  const url = `${base}${path}`;
  const opts = {
    method,
    // Ngôn ngữ đang hiện trên kiosk ⇒ backend trả câu thông báo/lỗi tiếng Anh khi `en` (F3-G15). Chỉ là
    // header của từng request: kiosk KHÔNG gọi PUT /api/user/language, ngôn ngữ đã lưu của tài khoản giữ nguyên.
    headers: { 'Content-Type': 'application/json', 'X-App-Language': getLang(), ...headers },
  };
  if (token) opts.headers['Authorization'] = `Bearer ${token}`;
  if (body)  opts.body = JSON.stringify(body);

  try {
    const res  = await fetch(url, opts);
    const data = await res.json();
    return data;
  } catch (err) {
    console.error(`[API] ❌ ${method} ${url}`, err);
    throw err;
  }
}

// Shorthand helpers
const be  = (m, p, b, t, h) => req(BACKEND, m, p, b, t, h);
const loc = (m, p, b, t) => req(LOCAL,   m, p, b, t);

// ─── Auth ────────────────────────────────────────────────────
export const sendOtp           = (email)              => be('POST', '/api/auth/email/send-otp', { email });
export const verifyOtp         = (email, otp)         => be('POST', '/api/auth/email/verify-otp', { email, otp });
export const phoneLogin        = (idToken)            => be('POST', '/api/auth/firebase', { idToken });
export const kioskQuickRegister= (tempToken)          => be('POST', '/api/auth/kiosk/quick-register', { tempToken });

// ─── Promotions ──────────────────────────────────────────────
// Phản hồi: { code, valid, reason, promotion }. Gửi lockerId để mã chỉ áp dụng ở tủ khác bị từ chối,
// orderTotal để backend kiểm đơn tối thiểu.
export const validatePromotionCode = (code, token, lockerId, orderTotal) => {
  const q = new URLSearchParams();
  if (lockerId != null) q.set('lockerId', lockerId);
  if (orderTotal != null) q.set('orderTotal', orderTotal);
  const qs = q.toString();
  return be('GET', `/api/promotions/validate/${encodeURIComponent(code.toUpperCase())}${qs ? `?${qs}` : ''}`, null, token);
};
// Quy tắc nghiệp vụ công khai admin cấu hình (giá thuê, số giờ gợi ý…): { "<key>": giá trị }.
export const getPublicSettings = (scope)               => be('GET', `/api/settings/${scope}/public`);

// ─── Lockers / Boxes ─────────────────────────────────────────
export const getLockerById     = (lockerId, token)    => be('GET', `/api/lockers/${lockerId}`, null, token);
export const getAllLockers     = (token)              => be('GET', '/api/lockers', null, token);
// Layout (public GET): cells with id/boxNumber/status/cellType — the kiosk's
// source of truth for mapping the box number a customer keys in to a boxId.
export const getLockerLayout   = (lockerId)           => be('GET', `/api/lockers/${lockerId}/layout`);
export const getAvailableBoxes = (lockerId, token)    => be('GET', `/api/lockers/${lockerId}/boxes/available`, null, token);
export const getAllBoxes        = (lockerId, token)    => be('GET', `/api/lockers/${lockerId}/boxes`, null, token);
export const lockerEventsUrl    = (lockerId)           => `${BACKEND}/api/notifications/public/lockers/${encodeURIComponent(lockerId)}/events`;
// Báo sự cố tủ / ô (cùng endpoint app mobile dùng): { title, description, boxId? }. Cần đăng nhập —
// server ghi người báo từ JWT; khách báo thì ô chuyển PENDING_CHECK chờ KTV kiểm tra.
export const reportLocker      = (token, lockerId, data) => be('POST', `/api/lockers/${lockerId}/report`, data, token);

// ─── Orders ──────────────────────────────────────────────────
// createRentalOrder: dùng endpoint /api/orders/rental — gateway gắn X-User-Id từ JWT
// → đơn hàng sẽ được liên kết đúng với user, hiển thị trong mobile app
export const createRentalOrder = (token, data)        => be('POST', '/api/orders/rental', data, token);
// Đơn gửi hàng cho người khác (cùng endpoint app mobile): { lockerId, boxId, receiverPhone, receiverEmail,
// receiverName?, note?, promotionCode?, storageHours? }. Server tự tính tiền, từ chối gửi cho chính mình
// (SEND_TO_SELF); mã trả về lúc tạo là mã BỎ HÀNG một lần, mã lấy hàng chỉ gửi cho người nhận sau khi bỏ hàng.
export const createSendOrder   = (token, data)        => be('POST', '/api/orders/send', data, token);
export const confirmOrder      = (token, orderId)     => be('PUT', `/api/orders/${orderId}/confirm`, null, token);
export const getOrderStatus    = (orderId, token)     => be('GET', `/api/orders/${orderId}/status`, null, token);
export const getMyOrders       = (token)              => be('GET', '/api/orders/my-orders', null, token);
export const cancelOrder       = (token, orderId)     => be('PUT', `/api/orders/${orderId}/cancel`, null, token);

// ─── Payments / Ví ───────────────────────────────────────────
// Cùng checkout với app mobile; số tiền server tự lấy từ đơn, kiosk không gửi.
// WALLET: trừ ví ngay (thiếu tiền ⇒ code WALLET_INSUFFICIENT). SEPAY: tạo giao dịch PENDING,
// trả qrCodeUrl (ảnh VietQR) + referenceId (nội dung chuyển khoản); tiền chỉ được ghi nhận qua webhook SePay.
export const checkoutSepay     = (token, orderId)     => be('POST', '/api/payments/checkout', { orderId, method: 'SEPAY' }, token);
export const getPayment        = (token, paymentId)   => be('GET', `/api/payments/${paymentId}`, null, token);
// Chỉ khi admin bật giả lập thanh toán (test): coi như đã nhận `amount` đồng (bỏ trống = đủ số) cho giao dịch.
export const simulatePayment   = (token, { paymentId, amount }) => be('POST', '/api/payments/simulate', { paymentId, ...(amount ? { amount } : {}) }, token);

// ─── IoT (public) ────────────────────────────────────────────
export const unlockBox         = (lockerId, pinCode, boxId, actionType) => be('POST', '/api/iot/unlock', { lockerId, pinCode, boxId, actionType });
export const unlockWithCode    = (lockerId, accessCode)         => be('POST', '/api/iot/unlock-with-code', { lockerId, code: accessCode });
// Sau khi ô đã mở bằng mã: xác nhận bỏ hàng / kết thúc thuê ngay tại tủ (không cần đăng nhập,
// backend chỉ nhận khi ô của đơn vừa được mở thành công).
export const confirmDropWithCode = (lockerId, accessCode)       => be('POST', '/api/iot/confirm-drop-with-code', { lockerId, code: accessCode });
export const endRentalWithCode   = (lockerId, accessCode)       => be('POST', '/api/iot/end-rental-with-code', { lockerId, code: accessCode });
// F2-G19 — trả phí quá hạn tại kiosk bằng chính mã lấy hàng (không đăng nhập; số tiền do máy chủ tính từ đơn).
export const overdueFeeCheckout  = (lockerId, accessCode)       => be('POST', '/api/iot/overdue-fee/checkout', { lockerId, code: accessCode });
export const overdueFeeStatus    = (lockerId, accessCode)       => be('POST', '/api/iot/overdue-fee/status', { lockerId, code: accessCode });
export const overdueFeeSimulate  = (lockerId, accessCode)       => be('POST', '/api/iot/overdue-fee/simulate', { lockerId, code: accessCode });
// Người thuê đã đăng nhập trên kiosk kết thúc lượt thuê.
export const endRental         = (token, orderId)     => be('POST', `/api/orders/${orderId}/pickup-storage`, null, token);
export const pickupOrder       = (orderId, token)     => be('POST', '/api/iot/pickup', { orderId }, token);

// ─── Local FastAPI (IoT Gateway) ─────────────────────────────
export const getSystemInfo     = ()                   => loc('GET', '/system/info');
export const getSystemState    = ()                   => loc('GET', '/system/state');
export const getRecentLogs     = (limit = 50)         => loc('GET', `/logs/recent?limit=${limit}`);
export const getMqttConfig     = ()                   => loc('GET', '/config/mqtt');
export const saveMqttConfig    = (cfg)                => loc('POST', '/config/mqtt', cfg);
export const clearCabinetSetup = ()                   => loc('POST', '/setup/clear');
export const healthCheck       = ()                   => loc('GET', '/health');
// Màn kiosk admin chọn từ web; `showing` = màn đang hiện (customer | status | maintenance | setup).
export const getKioskDisplay   = (showing)            => loc('GET', `/kiosk/display${showing ? `?showing=${encodeURIComponent(showing)}` : ''}`);
// Wi-Fi đang dùng của Pi (màn trạng thái kỹ thuật).
export const getNetwork        = ()                   => loc('GET', '/network');
