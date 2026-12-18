// Tình trạng kết nối kiosk thấy được, dùng chung giữa màn khách (KioskScreen tải tủ mỗi 3 giây) và thanh trên
// (App) — trước đây nhãn "Online" viết cứng, mất mạng vẫn báo Online.
//   server:  true = lần tải tủ gần nhất thành công trong STALE_MS · false = quá STALE_MS không tải được · null = chưa biết
//   cabinet: `online` của tủ theo máy chủ (bộ điều khiển còn tín hiệu) · null = chưa biết
import { useSyncExternalStore } from 'react';

export const STALE_MS = 15000;

let state = { server: null, cabinet: null };
const listeners = new Set();

export function setConnection(patch) {
  const next = { ...state, ...patch };
  if (next.server === state.server && next.cabinet === state.cabinet) return;
  state = next;
  listeners.forEach(l => l());
}

const subscribe = (l) => { listeners.add(l); return () => listeners.delete(l); };
const snapshot = () => state;

export function useConnection() {
  return useSyncExternalStore(subscribe, snapshot, snapshot);
}
