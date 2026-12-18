import { useState, useEffect, useRef } from 'react';
import { Monitor } from 'lucide-react';
import KioskScreen from './screens/KioskScreen';
import SetupScreen from './screens/SetupScreen';
import StatusScreen from './screens/StatusScreen';
import MaintenanceScreen from './screens/MaintenanceScreen';
import VirtualKeyboard from './components/VirtualKeyboard';
import * as api from './api';
import { useT } from './i18n/LangContext.jsx';
import { useConnection } from './connection.js';

const SETUP_POLL_MS = 5000;
const DISPLAY_POLL_MS = 3000;

/**
 * Pi chưa phục vụ tủ nào ⇒ hiện mã QR gán bộ điều khiển (F3-G12). `null` = chưa biết (không đọc được API
 * cục bộ, vd chạy kiosk trên máy dev) ⇒ giữ màn khách như trước.
 */
function usePairingState() {
  const [configured, setConfigured] = useState(null);
  const [info, setInfo] = useState(null);

  useEffect(() => {
    let ignore = false;
    const poll = async () => {
      try {
        const state = await api.getSystemState();
        if (ignore || typeof state?.isConfigured !== 'boolean') return;
        setConfigured(state.isConfigured);
        if (!state.isConfigured) {
          const system = await api.getSystemInfo();
          if (!ignore) setInfo(system);
        }
      } catch { /* API cục bộ chưa sẵn sàng — thử lại lần sau */ }
    };
    poll();
    const timer = setInterval(poll, SETUP_POLL_MS);
    return () => {
      ignore = true;
      clearInterval(timer);
    };
  }, []);

  return { configured, info };
}

/**
 * Màn kiosk admin chọn từ web (lệnh MQTT `kiosk` ⇒ `GET /kiosk/display` của Pi, services/kiosk_display.py):
 * `mode` customer | status | maintenance, kèm lời nhắn. Lệnh một lần là bộ đếm tăng dần — ghi nhớ bộ đếm lúc mở
 * trang, chỉ làm khi bộ đếm đổi: `reloadSeq` tải lại trang, `homeSeq` về màn chính, `langSeq` đổi ngôn ngữ.
 * Gửi kèm màn đang hiện (`showing`) để admin biết kiosk còn chạy và đang hiện gì.
 */
function useKioskDisplay(showing, setLang) {
  const [display, setDisplay] = useState({ mode: 'customer', message: '' });
  const [homeKey, setHomeKey] = useState(0);
  const seen = useRef(null);
  const showingRef = useRef(showing);
  showingRef.current = showing;

  useEffect(() => {
    let ignore = false;
    const poll = async () => {
      try {
        const d = await api.getKioskDisplay(showingRef.current);
        if (ignore || !d || typeof d.mode !== 'string') return;
        const prev = seen.current;
        seen.current = { reloadSeq: d.reloadSeq, homeSeq: d.homeSeq, langSeq: d.langSeq };
        if (prev) {
          if (d.reloadSeq !== prev.reloadSeq) {
            window.location.reload();
            return;
          }
          if (d.homeSeq !== prev.homeSeq) setHomeKey(k => k + 1);
          if (d.langSeq !== prev.langSeq && (d.lang === 'vi' || d.lang === 'en')) setLang(d.lang);
        }
        setDisplay({ mode: d.mode, message: d.message || '' });
      } catch { /* API cục bộ chưa sẵn sàng (hoặc chạy kiosk trên máy dev) — giữ màn hiện tại */ }
    };
    poll();
    const timer = setInterval(poll, DISPLAY_POLL_MS);
    return () => { ignore = true; clearInterval(timer); };
  }, [setLang]);

  return { display, homeKey };
}

export default function App() {
  const [time, setTime] = useState(new Date());
  const { configured, info } = usePairingState();
  const { t, lang, locale, setLang } = useT();
  const [showing, setShowing] = useState('customer');
  const { display, homeKey } = useKioskDisplay(showing, setLang);
  // Nhãn kết nối theo dữ liệu thật: không tải được tủ từ máy chủ ⇒ "Mất kết nối"; máy chủ báo bộ điều khiển
  // của tủ mất tín hiệu ⇒ "Tủ mất kết nối"; còn lại (kể cả lúc chưa biết) ⇒ "Online".
  const conn = useConnection();
  const connKey = conn.server === false ? 'app.offline' : conn.cabinet === false ? 'app.cabinetOffline' : 'app.online';
  // Pi chưa gán tủ thì luôn hiện mã QR gán (admin chưa điều khiển được tủ nào qua Pi này).
  const screen = configured === false ? 'setup'
    : display.mode === 'status' || display.mode === 'maintenance' ? display.mode : 'customer';
  useEffect(() => setShowing(screen), [screen]);

  useEffect(() => {
    const timer = setInterval(() => setTime(new Date()), 1000);
    return () => clearInterval(timer);
  }, []);

  const timeStr = time.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' });
  // Tiếng Anh ghi tên tháng (27 Nov 2026) để khách nước ngoài không nhầm ngày/tháng.
  const dateStr = time.toLocaleDateString(locale, { day: '2-digit', month: lang === 'en' ? 'short' : '2-digit', year: 'numeric' });

  return (
    <div className="app-shell">
      {/* ─── Header ─── */}
      <div className="top-bar">
        <div className="top-bar-brand">
          <Monitor size={18} /> Lock.R IoT
        </div>
        <div className="top-bar-status">
          <div className={`status-pill ${connKey === 'app.online' ? 'online' : 'offline'}`} data-conn={connKey}>
            <div className={`dot ${connKey === 'app.online' ? 'green' : 'red'}`}></div> {t(connKey)}
          </div>
          <div className="top-bar-clock">
            {timeStr} • {dateStr}
          </div>
        </div>
      </div>

      <div className="layout">
        {/* ─── Main View ─── */}
        <div className="main-content">
          {screen === 'setup' ? <SetupScreen info={info} />
            : screen === 'status' ? <StatusScreen />
            : screen === 'maintenance' ? <MaintenanceScreen message={display.message} />
            : <KioskScreen key={homeKey} />}
        </div>
      </div>

      <VirtualKeyboard />
    </div>
  );
}
