// Firebase KHÔNG cho gửi SMS OTP từ trang mở ở `localhost` (tài liệu phone-auth: "localhost is not allowed as a
// hosted domain for the purposes of phone auth") — số thật bị trả auth/invalid-app-credential, riêng số thử vẫn chạy
// nên rất dễ tưởng là ổn. `127.0.0.1` (có trong Authorized domains) thì gửi được. ~/kiosk.sh trên Pi mở
// http://localhost:3002/, nên bản build tự chuyển sang 127.0.0.1 cùng cổng, giữ nguyên đường dẫn và tham số.
//
// Chỉ làm ở bản build (`vite preview` trên tủ); `npm run dev` giữ nguyên để không đổi origin của CORS khi trỏ
// backend chạy trên máy. Thử gọi 127.0.0.1 trước: không trả lời thì đứng yên ở localhost, kiosk vẫn dùng được
// (tab Email, nhập mã) thay vì hiện trang lỗi của Chromium.
export function canonicalUrl(href) {
  const url = new URL(href);
  if (url.hostname !== 'localhost') return null;
  url.hostname = '127.0.0.1';
  return url.href;
}

export async function redirectToCanonicalHost() {
  const target = canonicalUrl(window.location.href);
  if (!target) return;
  try {
    await fetch(target, { mode: 'no-cors', cache: 'no-store', signal: AbortSignal.timeout(3000) });
  } catch {
    console.warn('[kiosk] 127.0.0.1 không trả lời — giữ localhost, đăng nhập bằng số điện thoại sẽ bị Firebase từ chối');
    return;
  }
  window.location.replace(target);
}
