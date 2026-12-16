import { useState, useEffect, useCallback, useRef } from 'react';
import * as api from '../api';
import {
  countFreeRentableBoxes,
  isDroneCell,
  mergeBoxesWithLayout,
  reportBoxStatus,
  resolveBoxVisualState,
  resolveEffectiveStatus,
} from '../utils/boxStatus.js';
import { sendPhoneOtp, toE164Vn, phoneAuthMessage } from '../firebase';
import {
  Lock, Package, Smartphone, Mail, ArrowLeft, MapPin,
  CheckCircle, KeyRound, Hash, User, CreditCard,
  Unlock, Home, Loader2, Circle, ClipboardList,
  Wifi, ChevronRight, ShieldCheck, X,
  Clock, LogOut, AlertTriangle, Drone, Luggage, QrCode, RefreshCw, FlaskConical,
  CalendarDays, Minus, Plus, Info, XCircle, Wrench, Send
} from 'lucide-react';
import { QRCodeSVG } from 'qrcode.react';
import boxStack3d from '../assets/illustrations/box_stack_3d.png';
import mobilePay3d from '../assets/illustrations/mobile_pay_3d.png';
import deliveryAnimation from '../assets/illustrations/delivery_animation.json';
// Cùng minh hoạ drone 3D với thẻ đơn giao hàng trong app mobile (AppLottieAssets.drone).
import drone3dAnimation from '../assets/illustrations/drone_3d.json';
import lockrLogo from '../assets/logo.png';
// Icon "Báo sự cố" 3D của app mobile (AppLottieAssets.baoSuCo).
import baoSuCo3dAnimation from '../assets/illustrations/bao_su_co_3d.json';
import LottieAnimation from '../components/LottieAnimation';
import { useT, tStatic, setLang, formatMoney } from '../i18n/LangContext.jsx';
import { translate } from '../i18n/core.js';
import { setConnection, STALE_MS } from '../connection.js';
import { subscribeLockerEvents } from '../utils/realtime.js';


// ============================================
// Config
// ============================================
const urlParams = new URLSearchParams(window.location.search);

const LOCKER_CODE = urlParams.get('lockerCode') || import.meta.env.VITE_LOCKER_CODE || 'LOC-01-001';
const INITIAL_LOCKER_ID = parseInt(urlParams.get('lockerId') || import.meta.env.VITE_LOCKER_ID || '1', 10);
// Kiosk gắn liền một tủ (Pi của CAB-TU01): KHÔNG cho khách đổi sang tủ khác, cũng không tự nhảy sang tủ đầu
// danh sách khi không thấy tủ đã cấu hình. Chạy thử trên laptop muốn chọn tủ: thêm ?chonTu=1 vào địa chỉ
// hoặc đặt VITE_LOCKER_SELECTABLE=true.
const LOCKER_SELECTABLE = urlParams.get('chonTu') === '1' || import.meta.env.VITE_LOCKER_SELECTABLE === 'true';
const AUTO_HOME_SEC = 20;
// F3-G26 — cửa ô quên đóng. Sau khi mở ô, màn hoàn tất theo dõi cảm biến cửa của ô đó (qua sơ đồ tủ tải mỗi
// 3 giây): cửa còn mở ⇒ dừng đếm ngược, nhắc "Vui lòng đóng cửa ô" và kêu bíp. Giữ tối đa bằng mốc "Báo cửa ô
// quên đóng sau" của admin (máy chủ báo KTV đúng lúc đó), rồi báo khách là đã gọi KTV và tự về như cũ.
// Tủ không có cảm biến cửa / không đọc được trạng thái ⇒ giữ nguyên cách cũ.
const DOOR_WAIT_DEFAULT_SEC = 120;
const DOOR_CLOSED_HOME_SEC = 5;
const DOOR_BEEP_EVERY_SEC = 4;
// Màn "Ô đã mở" (bỏ hàng xong chưa / kết thúc hay tiếp tục thuê) chờ khách bấm. Khách bỏ đi không bấm thì màn
// không được nằm lại cho người sau: không chạm màn hình AFTER_OPEN_IDLE_SEC giây (cửa đã đóng: AUTO_HOME_SEC
// giây) ⇒ tự về màn chính, như bấm "Để sau" / "tiếp tục thuê" — đơn giữ nguyên. Cửa còn mở thì nhắc đóng cửa
// như màn hoàn tất và không tự về cho tới mốc báo KTV.
const AFTER_OPEN_IDLE_SEC = 60;
// Quy tắc admin chỉnh được (mốc cửa quên đóng…) đọc lại định kỳ để kiosk chạy lâu không giữ số cũ.
const SETTINGS_REFRESH_MS = 5 * 60 * 1000;
// Đơn của khách (hộp "Quản lý ô") tải lại định kỳ: khách kết thúc / gia hạn thuê trên app thì kiosk cũng thấy.
const MY_ORDERS_REFRESH_MS = 15000;

// Lý do tủ không nhận thuê / gửi mới lúc này (khoá i18n) hoặc null. Theo dữ liệu tủ tải mỗi 3 giây:
// máy chủ báo tủ tạm ngưng nhận đơn (`acceptingOrders=false` + `orderPauseReason`), bộ điều khiển mất tín hiệu
// (`online=false`), hoặc kiosk không gọi được máy chủ. Trước đây kiosk bỏ qua các trường này: khách chọn ô, điền
// đơn xong mới bị máy chủ từ chối (LOCKER_NO_TECHNICIAN…), hoặc trả tiền rồi mà ô không mở được.
function rentBlockOf(lockerInfo, serverOk) {
  if (!serverOk) return 'block.offline';
  if (!lockerInfo) return null;
  if (lockerInfo.acceptingOrders === false) {
    const reason = String(lockerInfo.orderPauseReason || '').toUpperCase();
    return ['MAINTENANCE', 'INSTALLING', 'NO_TECHNICIAN'].includes(reason) ? `block.${reason}` : 'block.paused';
  }
  if (lockerInfo.online === false) return 'block.cabinetOffline';
  return null;
}

// Số ô trống khách thuê được — cùng cách đếm với màn chọn ô: AVAILABLE, cửa không đang mở, không phải ô drone.
// Màn chính trước đây dùng `availableBoxes` của máy chủ (đếm cả ô đang mở cửa) nên hai màn lệch nhau.
function freeCellCount(cells) {
  return countFreeRentableBoxes(cells);
}

let doorAudio = null;
// Bíp hai tiếng ngắn bằng Web Audio (không cần file âm thanh). Tủ không có loa / trình duyệt chặn ⇒ im lặng.
function beepDoor() {
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return;
    doorAudio = doorAudio || new Ctx();
    if (doorAudio.state === 'suspended') doorAudio.resume();
    const start = doorAudio.currentTime;
    [0, 0.3].forEach(offset => {
      const osc = doorAudio.createOscillator();
      const gain = doorAudio.createGain();
      osc.type = 'square';
      osc.frequency.value = 880;
      gain.gain.setValueAtTime(0.0001, start + offset);
      gain.gain.exponentialRampToValueAtTime(0.2, start + offset + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, start + offset + 0.2);
      osc.connect(gain).connect(doorAudio.destination);
      osc.start(start + offset);
      osc.stop(start + offset + 0.22);
    });
  } catch { /* không phát được âm thanh */ }
}

// ============================================
// App
// ============================================
export default function KioskScreen() {
  const [activeLockerId, setActiveLockerId] = useState(INITIAL_LOCKER_ID);
  const [allLockers, setAllLockers] = useState([]);

  const [screen, setScreen] = useState('home');
  const [history, setHistory] = useState(['home']);
  const [jwt, setJwt] = useState('');
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  const [loginMethod, setLoginMethod] = useState('phone');
  const [tempToken, setTempToken] = useState('');
  const [userName, setUserName] = useState('');
  const [selectedBox, setSelectedBox] = useState(null);
  const [orderId, setOrderId] = useState(null);
  const [orderPin, setOrderPin] = useState('');
  const [orderCode, setOrderCode] = useState('');
  const [totalPrice, setTotalPrice] = useState(0);
  // Màn thông tin đơn: 'RENTAL' (thuê ô cất đồ cho mình) hay 'SEND' (gửi hàng cho người khác, F2-G16).
  const [orderKind, setOrderKind] = useState('RENTAL');
  // Người nhận của đơn gửi vừa tạo ({ phone, email, name }) — màn trả tiền / bỏ hàng báo mã đi về đâu.
  const [sendReceiver, setSendReceiver] = useState(null);
  const [successTitle, setSuccessTitle] = useState('');
  const [successMsg, setSuccessMsg] = useState('');
  const [successExtra, setSuccessExtra] = useState(null);
  const [countdown, setCountdown] = useState(0);
  const [lockerInfo, setLockerInfo] = useState(null);
  // Đăng nhập xong đi đâu: 'boxes' (gửi đồ / thuê tủ) hay 'report' (báo ô tủ hư).
  const [afterLogin, setAfterLogin] = useState('boxes');
  // Ô chọn sẵn khi mở màn báo hỏng từ hộp "Quản lý ô" (null = khách tự chọn trên sơ đồ).
  const [reportBoxId, setReportBoxId] = useState(null);
  const cdRef = useRef(null);
  // F3-G26: trạng thái cửa của ô vừa mở trên màn hoàn tất — null (chưa thấy mở / không có cảm biến),
  // 'open' (đang chờ đóng), 'closed' (đã đóng sau khi mở), 'timeout' (mở quá lâu, đã báo KTV).
  const [doorState, setDoorState] = useState(null);
  const doorStateRef = useRef(null);
  const secRef = useRef(0);
  const doorOpenSecRef = useRef(0);
  const [doorWaitSec, setDoorWaitSec] = useState(DOOR_WAIT_DEFAULT_SEC);
  const [realtimeSeq, setRealtimeSeq] = useState(0);
  // Lần tải tủ thành công gần nhất (ms) và cờ "còn gọi được máy chủ" suy ra từ nó.
  const lastOkRef = useRef(Date.now());
  const [serverOk, setServerOk] = useState(true);

  // Mốc "Báo cửa ô quên đóng sau" admin đặt (công khai) — kiosk chờ đúng bằng mốc máy chủ báo KTV.
  useEffect(() => {
    let alive = true;
    api.getPublicSettings('iot').then(res => {
      const v = Number(res?.data?.['app.iot.door-left-open-alert-seconds']);
      if (alive && res?.success && Number.isFinite(v) && v > 0) setDoorWaitSec(v);
    }).catch(() => { /* giữ mặc định */ });
    return () => { alive = false; };
  }, []);

  // Danh sách tủ cho ô chọn tủ — chỉ khi được phép chọn tủ (chạy thử), kiosk cố định một tủ thì bỏ qua.
  useEffect(() => {
    if (!LOCKER_SELECTABLE) return;
    (async () => {
      try {
        const res = await api.getAllLockers();
        if (res.success && res.data) {
          const list = res.data.content || res.data;
          setAllLockers(list);
          if (list.length > 0 && !list.find(l => l.id === activeLockerId)) {
            setActiveLockerId(list[0].id);
          }
        }
      } catch (err) { console.error('Failed to fetch lockers', err); }
    })();
  }, []);

  // Fetch locker info + layout (realtime SSE push + visibility resync + adaptive fallback polling)
  useEffect(() => {
    let ignore = false;
    if (!activeLockerId) return;

    let sseLive = false;
    let inFlight = false;
    let queued = false;
    let lastFetchAt = 0;

    // Lỗi mạng / máy chủ trước đây bị bỏ qua lặng lẽ: sơ đồ giữ dữ liệu cũ mãi mà vẫn báo "Online". Giờ ghi lại
    // lần tải được gần nhất; quá STALE_MS không tải được ⇒ báo mất kết nối (thanh trên + màn chính + màn chọn ô).
    const fetchLockerData = async () => {
      if (ignore) return;
      if (inFlight) {
        queued = true;
        return;
      }
      inFlight = true;
      lastFetchAt = Date.now();
      try {
        const res = await api.getLockerById(activeLockerId, jwt || undefined);
        if (ignore || !res.success || !res.data) return;
        let boxes = [];
        try {
          const lay = await api.getLockerLayout(activeLockerId);
          if (lay.success && Array.isArray(lay.data?.cells)) boxes = lay.data.cells;
        } catch { /* layout is best-effort */ }
        if (ignore) return;
        lastOkRef.current = Date.now();
        setServerOk(true);
        setConnection({ server: true, cabinet: typeof res.data.online === 'boolean' ? res.data.online : null });
        setLockerInfo({ ...res.data, boxes });
      } catch { /* mạng chập chờn — đồng hồ kiểm bên dưới báo khi quá lâu */ }
      finally {
        inFlight = false;
        if (queued && !ignore) {
          queued = false;
          fetchLockerData();
        }
      }
    };
    const triggerRealtimeSync = () => {
      if (ignore) return;
      fetchLockerData();
      setRealtimeSeq(s => s + 1);
    };
    const checkStale = () => {
      if (Date.now() - lastOkRef.current > STALE_MS) {
        setServerOk(false);
        setConnection({ server: false });
      }
    };

    setLockerInfo(null);
    lastOkRef.current = Date.now();
    fetchLockerData();

    const unsubscribeSse = subscribeLockerEvents(api.lockerEventsUrl(activeLockerId), {
      onEvent: triggerRealtimeSync,
      onStatusChange: (live) => { sseLive = live; },
    });

    const onVisibleOrFocus = () => {
      if (document.visibilityState === 'hidden') return;
      triggerRealtimeSync();
    };
    window.addEventListener('focus', onVisibleOrFocus);
    document.addEventListener('visibilitychange', onVisibleOrFocus);

    const intervalId = setInterval(() => {
      checkStale();
      const pollMs = sseLive ? 6000 : 2500;
      if (Date.now() - lastFetchAt >= pollMs) {
        fetchLockerData();
      }
    }, 2500);

    return () => {
      ignore = true;
      unsubscribeSse();
      window.removeEventListener('focus', onVisibleOrFocus);
      document.removeEventListener('visibilitychange', onVisibleOrFocus);
      clearInterval(intervalId);
    };
  }, [jwt, activeLockerId]);

  // Mốc "Báo cửa ô quên đóng sau" admin có thể đổi bất cứ lúc nào ⇒ đọc lại vài phút một lần (trước chỉ đọc lúc mở).
  useEffect(() => {
    const id = setInterval(() => {
      api.getPublicSettings('iot').then(res => {
        const v = Number(res?.data?.['app.iot.door-left-open-alert-seconds']);
        if (res?.success && Number.isFinite(v) && v > 0) setDoorWaitSec(v);
      }).catch(() => { /* giữ mốc cũ */ });
    }, SETTINGS_REFRESH_MS);
    return () => clearInterval(id);
  }, []);

  // Tủ đang nhận đơn mới không: tạm ngưng (bảo trì / đang lắp / chưa có KTV — acceptingOrders=false) hoặc bộ điều
  // khiển mất tín hiệu (online=false) hoặc kiosk không gọi được máy chủ ⇒ khoá thuê / gửi mới, chỉ còn mở ô bằng mã.
  const rentBlock = rentBlockOf(lockerInfo, serverOk);

  // Navigate
  const go = useCallback((s) => {
    console.log(`%c[NAV] → ${s}`, 'color:#c084fc;font-weight:bold');
    setScreen(s);
    setHistory(h => [...h, s]);
  }, []);

  const back = useCallback(() => {
    setHistory(h => {
      if (h.length <= 1) return h;
      const newH = h.slice(0, -1);
      setScreen(newH[newH.length - 1]);
      return newH;
    });
  }, []);

  const goHome = useCallback(() => {
    console.log('%c[NAV] → home (reset)', 'color:#c084fc;font-weight:bold');
    setJwt(''); setEmail(''); setPhone(''); setLoginMethod('phone'); setTempToken(''); setUserName('');
    setSelectedBox(null); setOrderId(null);
    setOrderPin(''); setOrderCode(''); setTotalPrice(0);
    setOrderKind('RENTAL'); setSendReceiver(null);
    setAfterLogin('boxes'); setReportBoxId(null);
    setScreen('home'); setHistory(['home']);
    if (cdRef.current) clearInterval(cdRef.current);
  }, []);

  // Khách xong lượt (màn thành công tự về / bấm "Về màn hình chính") ⇒ khách sau bắt đầu bằng tiếng Việt.
  // Nút "Quay lại" giữa chừng (goHome) giữ ngôn ngữ đang chọn.
  const finishSession = useCallback(() => {
    setLang('vi');
    goHome();
  }, [goHome]);

  const showSuccess = useCallback((title, msg, extra = null) => {
    setSuccessTitle(title);
    setSuccessMsg(msg);
    setSuccessExtra(extra);
    doorStateRef.current = null;
    doorOpenSecRef.current = 0;
    setDoorState(null);
    go('success');
    // Màn có mã mở ô: để lâu hơn cho khách kịp ghi / chụp lại mã.
    secRef.current = extra?.orderPin ? AUTO_HOME_SEC * 2 : AUTO_HOME_SEC;
    setCountdown(secRef.current);
    if (cdRef.current) clearInterval(cdRef.current);
    cdRef.current = setInterval(() => {
      // Cửa ô vừa mở còn đang mở ⇒ dừng đếm ngược, nhắc đóng cửa (F3-G26).
      if (doorStateRef.current === 'open') {
        doorOpenSecRef.current++;
        if (doorOpenSecRef.current % DOOR_BEEP_EVERY_SEC === 0) beepDoor();
        return;
      }
      secRef.current--;
      setCountdown(secRef.current);
      if (secRef.current <= 0) { clearInterval(cdRef.current); finishSession(); }
    }, 1000);
  }, [go, finishSession]);

  // F3-G26: theo dõi cửa ô vừa mở theo sơ đồ tủ (tải lại mỗi 3 giây). Chỉ màn hoàn tất sau khi mở cửa
  // (`watchDoor`) mới theo dõi; ô chưa từng báo cảm biến (hwState rỗng) thì bỏ qua.
  useEffect(() => {
    if (screen !== 'success' || !successExtra?.watchDoor || successExtra.boxNumber == null) return;
    const cell = lockerInfo?.boxes?.find(c => String(c.boxNumber) === String(successExtra.boxNumber));
    if (!cell || !cell.hwState) return;
    const open = cell.doorOpen === true;
    const prev = doorStateRef.current;
    if (open && prev !== 'open' && prev !== 'timeout') {
      doorStateRef.current = 'open';
      setDoorState('open');
      beepDoor();
    } else if (!open && (prev === 'open' || prev === 'timeout')) {
      doorStateRef.current = 'closed';
      setDoorState('closed');
      secRef.current = Math.min(secRef.current, DOOR_CLOSED_HOME_SEC);
      setCountdown(secRef.current);
    }
  }, [screen, successExtra, lockerInfo]);

  // Cửa mở quá mốc admin ⇒ thôi giữ màn: máy chủ đã báo KTV, khách được báo và màn tự về như cũ.
  useEffect(() => {
    if (doorState !== 'open') return undefined;
    const id = setInterval(() => {
      if (doorStateRef.current === 'open' && doorOpenSecRef.current >= doorWaitSec) {
        doorStateRef.current = 'timeout';
        setDoorState('timeout');
        secRef.current = Math.max(secRef.current, AUTO_HOME_SEC);
        setCountdown(secRef.current);
      }
    }, 1000);
    return () => clearInterval(id);
  }, [doorState, doorWaitSec]);

  return (
    <div className="kiosk-wrap">
      {screen === 'home' && <HomeScreen go={go} startLogin={(next) => { setAfterLogin(next); go('login'); }} lockerInfo={lockerInfo} rentBlock={rentBlock} activeLockerId={activeLockerId} setActiveLockerId={setActiveLockerId} allLockers={allLockers} />}
      {screen === 'login' && <LoginScreen go={go} goHome={goHome} purpose={afterLogin} email={email} setEmail={setEmail} phone={phone} setPhone={setPhone} loginMethod={loginMethod} setLoginMethod={setLoginMethod} />}
      {screen === 'otp' && <OtpScreen go={go} next={afterLogin} back={back} email={email} setJwt={setJwt} setTempToken={setTempToken} setUserName={setUserName} />}
      {screen === 'phone-otp' && <PhoneOtpScreen go={go} next={afterLogin} back={back} phone={phone} setJwt={setJwt} setTempToken={setTempToken} setUserName={setUserName} />}
      {screen === 'register' && <RegisterScreen go={go} next={afterLogin} goHome={goHome} tempToken={tempToken} setJwt={setJwt} setUserName={setUserName} />}
      {screen === 'boxes' && <BoxSelectionScreen go={go} goHome={goHome} jwt={jwt} userName={userName} selectedBox={selectedBox} setSelectedBox={setSelectedBox} lockerInfo={lockerInfo} rentBlock={rentBlock} activeLockerId={activeLockerId} realtimeSeq={realtimeSeq} onReportBox={(boxId) => { setReportBoxId(boxId); go('report'); }} />}
      {screen === 'report' && <ReportScreen goHome={goHome} jwt={jwt} userName={userName} lockerInfo={lockerInfo} activeLockerId={activeLockerId} initialBoxId={reportBoxId} realtimeSeq={realtimeSeq} showSuccess={showSuccess} />}
      {screen === 'order-info' && <OrderInfoScreen go={go} back={back} jwt={jwt} selectedBox={selectedBox} setSelectedBox={setSelectedBox} lockerInfo={lockerInfo} rentBlock={rentBlock} setOrderId={setOrderId} setOrderPin={setOrderPin} setOrderCode={setOrderCode} setTotalPrice={setTotalPrice} activeLockerId={activeLockerId} orderKind={orderKind} setOrderKind={setOrderKind} ownContact={loginMethod === 'email' ? { email } : { phone }} setSendReceiver={setSendReceiver} />}
      {screen === 'payment' && <PaymentScreen go={go} goHome={goHome} jwt={jwt} orderId={orderId} orderPin={orderPin} orderCode={orderCode} totalPrice={totalPrice} selectedBox={selectedBox} showSuccess={showSuccess} activeLockerId={activeLockerId} pinContact={loginMethod === 'email' ? { method: 'email', value: email } : { method: 'phone', value: phone }} lockerInfo={lockerInfo} doorWaitSec={doorWaitSec} finishSession={finishSession} orderKind={orderKind} sendReceiver={sendReceiver} />}
      {screen === 'staff' && <StaffScreen goHome={goHome} showSuccess={showSuccess} lockerInfo={lockerInfo} activeLockerId={activeLockerId} doorWaitSec={doorWaitSec} finishSession={finishSession} />}
      {screen === 'success' && <SuccessScreen goHome={finishSession} title={successTitle} msg={successMsg} extra={successExtra} countdown={countdown} doorState={doorState} />}
      <DialogHost />
    </div>
  );
}

// ============================================
// Shared Components
// ============================================
function Header({ onBack, title, children }) {
  return (
    <div className="header">
      <button className="back-btn" onClick={onBack}><ArrowLeft size={20} /></button>
      <h2>{title}</h2>
      {children && <div className="header-right">{children}</div>}
    </div>
  );
}

function Msg({ type, text }) {
  if (!text) return null;
  return <div className={`msg msg-${type}`}>{text}</div>;
}

// Hộp thoại kiosk thay alert()/confirm() của trình duyệt (hộp xám "localhost says" lạc giao diện và
// lộ địa chỉ máy). Gọi được từ bất kỳ đâu: `notify(...)` trả Promise khi bấm OK, `ask(...)` trả true/false.
let dialogListener = null;
const openDialog = (opts) => new Promise(resolve => {
  if (dialogListener) dialogListener({ ...opts, resolve });
  else resolve(opts.confirm ? window.confirm(opts.message) : (window.alert(opts.message), true));
});
const notify = (message, opts = {}) => openDialog({ message, ...opts });
const ask = (message, opts = {}) => openDialog({ message, confirm: true, ...opts });
// Màn tự về trong lúc hộp thoại còn mở (khách bỏ đi giữa chừng) ⇒ đóng hộp thoại như bấm "Huỷ", người sau
// không bấm hộ được.
let dialogCloser = null;
const closeDialog = () => dialogCloser?.(false);

const DIALOG_TONES = {
  info: { Icon: Info, titleKey: 'dialog.info' },
  success: { Icon: CheckCircle, titleKey: 'dialog.success' },
  warn: { Icon: AlertTriangle, titleKey: 'dialog.warn' },
  error: { Icon: XCircle, titleKey: 'dialog.error' },
};

function DialogHost() {
  const [dialog, setDialog] = useState(null);
  const dialogRef = useRef(null);
  dialogRef.current = dialog;
  const { t } = useT();
  useEffect(() => {
    dialogListener = setDialog;
    dialogCloser = (value) => {
      const open = dialogRef.current;
      if (!open) return;
      setDialog(null);
      open.resolve(value);
    };
    return () => { dialogListener = null; dialogCloser = null; };
  }, []);
  if (!dialog) return null;
  const tone = DIALOG_TONES[dialog.tone] ? dialog.tone : 'info';
  const { Icon } = DIALOG_TONES[tone];
  const close = (value) => { setDialog(null); dialog.resolve(value); };
  return (
    <div className="modal-overlay kiosk-dialog-overlay" onClick={() => close(false)}>
      <div className={`kiosk-dialog tone-${tone}`} role="alertdialog" aria-modal="true" onClick={e => e.stopPropagation()}>
        <div className="kiosk-dialog-icon"><Icon size={30} /></div>
        <h3>{dialog.title || t(DIALOG_TONES[tone].titleKey)}</h3>
        <p>{dialog.message}</p>
        <div className="kiosk-dialog-actions">
          {dialog.confirm && (
            <button className="btn btn-secondary" onClick={() => close(false)}>{dialog.cancelText || t('dialog.cancel')}</button>
          )}
          <button className="btn btn-primary" autoFocus onClick={() => close(true)}>
            {dialog.confirmText || (dialog.confirm ? t('dialog.agree') : t('dialog.understood'))}
          </button>
        </div>
      </div>
    </div>
  );
}

// Mã mở ô của lượt thuê + lời nhắc giữ mã. Thuê bằng email: backend gửi ngay thư có đủ thông tin lượt
// thuê lúc đơn được thanh toán (OrderService#notifyRenterOrderPaid). Thuê bằng SĐT: không có thư nên
// nhắc khách ghi lại mã, mã vẫn xem lại được trong app.
function PinNotice({ pin, contact, compact = false }) {
  const { t } = useT();
  if (!pin) return null;
  const byEmail = contact?.method === 'email' && contact.value;
  return (
    <div className={`pin-notice ${compact ? 'compact' : ''}`}>
      <div className="pin-notice-label"><KeyRound size={14} /> {t('pin.label')}</div>
      <div className="pin-notice-code">{pin}</div>
      <div className={`pin-notice-badge ${byEmail ? 'email' : 'phone'}`}>
        {byEmail ? <Mail size={18} /> : <AlertTriangle size={18} />}
        <span>
          {byEmail ? (
            <>{t('pin.email', { email: <strong>{contact.value}</strong> })}</>
          ) : (
            <>{t(contact?.value ? 'pin.phoneWithAccount' : 'pin.phone', {
              note: <strong>{t('pin.phoneNote')}</strong>,
              phone: <strong>{contact?.value}</strong>,
            })}</>
          )}
        </span>
      </div>
    </div>
  );
}

// Đơn gửi hàng (F2-G16): kiosk tự mở ô sau khi trả tiền nên người gửi không cần mã nào — không hiện mã bỏ
// hàng. Mã lấy hàng chỉ được cấp (và gửi riêng cho người nhận, F2-G14) khi người gửi bấm "Đã bỏ hàng xong":
// nhắc rõ điều đó, bỏ đi không bấm thì người nhận chưa có mã.
function SendDropNotice({ receiverEmail, compact = false }) {
  const { t } = useT();
  return (
    <div className={`pin-notice send-drop-notice ${compact ? 'compact' : ''}`}>
      <div className="pin-notice-badge email">
        <Mail size={18} />
        <span>{t('send.dropNote', {
          done: <strong>{t('after.dropDone')}</strong>,
          email: <strong>{maskEmail(receiverEmail) || t('send.receiverShort')}</strong>,
        })}</span>
      </div>
    </div>
  );
}

function Btn({ children, onClick, loading, disabled, variant = 'primary', style, id }) {
  const { t } = useT();
  return (
    <button id={id} className={`btn btn-${variant}`} onClick={onClick} disabled={loading || disabled} style={style}>
      {loading ? <><Loader2 size={18} className="spinner" style={{ border: 'none', animation: 'spin 0.6s linear infinite' }} /> {t('common.processing')}</> : children}
    </button>
  );
}

// ============================================
// HOME
// ============================================
// Chọn ngôn ngữ — chỉ ở màn chính: vài màn lưu sẵn câu đã dịch trong state nên không đổi giữa chừng.
const LANG_OPTIONS = [['vi', 'VI'], ['en', 'EN']];

function HomeScreen({ go, startLogin, lockerInfo, rentBlock, activeLockerId, setActiveLockerId, allLockers }) {
  const { t, lang, setLang: chooseLang } = useT();
  const free = rentBlock ? 0 : (freeCellCount(lockerInfo?.boxes) ?? lockerInfo?.availableBoxes);
  // Tủ không nhận đơn mới lúc này ⇒ thẻ thuê / gửi mờ đi, bấm thì báo lý do (mở ô bằng mã vẫn dùng được).
  const startRent = () => {
    if (rentBlock) notify(t(rentBlock), { tone: 'warn', title: t('block.title') });
    else startLogin('boxes');
  };
  return (
    <div className="screen screen-home-split">
      <div className="home-left">
        <div className="kiosk-hero-3d">
          <div className="hero-brand-badge">
            <span className={`dot ${rentBlock === 'block.offline' ? 'red' : 'green'}`}></span> {t('home.badge')}
          </div>
          <div className="hero-3d-visual">
            <img src={lockrLogo} alt="Lock.R" className="hero-logo-img" />
          </div>
          <div style={{ textAlign: 'center' }}>
            <h1 style={{ fontSize: 36, fontWeight: 900, letterSpacing: -0.5, margin: '0 0 8px 0', background: 'linear-gradient(135deg, #0f172a 0%, #2563eb 100%)', WebkitBackgroundClip: 'text', WebkitTextFillColor: 'transparent' }}>
              Lock.R
            </h1>
            <p style={{ fontSize: 14, color: 'var(--text-secondary)', margin: 0, fontWeight: 500, maxWidth: 300, lineHeight: 1.5 }}>
              {t('home.tagline')}
            </p>
          </div>
        </div>
        <div className="footer">Powered by Lock.R IoT System</div>

        {/* Báo ô tủ hư: nút tròn 3D như nút "Báo sự cố" trên app (không chiếm chỗ của 2 thẻ chính).
            Cần đăng nhập vì backend ghi người báo (REPORTER_REQUIRED). */}
        <button className="home-report-fab" onClick={() => startLogin('report')} aria-label={t('report.title')}>
          <span className="home-report-fab-circle">
            <LottieAnimation animationData={baoSuCo3dAnimation} className="home-report-fab-lottie" />
          </span>
          <span className="home-report-fab-label">{t('home.report')}</span>
        </button>
      </div>

      <div className="home-right">
        {LOCKER_SELECTABLE && allLockers.length > 0 && (
          <div className="home-config">
            <MapPin size={18} color="var(--accent)" />
            <select
              value={activeLockerId}
              onChange={e => setActiveLockerId(parseInt(e.target.value, 10))}
              className="locker-select"
            >
              {allLockers.map(loc => (
                <option key={loc.id} value={loc.id}>
                  {loc.name} - {loc.code}
                </option>
              ))}
            </select>
          </div>
        )}

        {lockerInfo && (
          <div className="locker-info-card">
            <div className="locker-name">
              {lockerInfo.storeName || lockerInfo.name}
            </div>
            <div className="locker-address">{lockerInfo.address}</div>
            {lockerInfo.totalBoxes != null && (
              <div className="locker-stats">
                <span className="stat-available"><CheckCircle size={14} style={{ marginRight: 4, verticalAlign: -2 }} />{t('home.free', { n: free ?? '—' })}</span>
                <span className="stat-total">{t('home.total', { n: lockerInfo.totalBoxes })}</span>
              </div>
            )}
          </div>
        )}

        {rentBlock ? (
          <div className="home-status blocked" data-block={rentBlock}>
            <AlertTriangle size={16} />
            {t(rentBlock)}
          </div>
        ) : (
          <div className="home-status">
            <Wifi size={16} />
            {t('home.ready')}
          </div>
        )}

        <div className="kiosk-action-cards">
          {/* Card 1: Mở tủ */}
          <div className="card-3d-action primary" onClick={() => go('staff')}>
            <div className="card-3d-thumb">
              <LottieAnimation animationData={drone3dAnimation} className="card-3d-lottie" />
            </div>
            <div className="card-3d-body">
              <div className="card-3d-title">
                {t('home.open.title')} <ChevronRight size={18} color="var(--accent)" />
              </div>
              <div className="card-3d-subtitle">
                {t('home.open.subtitle')}
              </div>
              <div className="card-3d-badge blue">
                <KeyRound size={12} /> {t('home.open.badge')}
              </div>
            </div>
          </div>

          {/* Card 2: Gửi đồ / Thuê tủ */}
          <div className={`card-3d-action secondary ${rentBlock ? 'blocked' : ''}`} onClick={startRent} aria-disabled={Boolean(rentBlock)}>
            <div className="card-3d-thumb">
              <img src={boxStack3d} alt={t('home.rent.alt')} />
            </div>
            <div className="card-3d-body">
              <div className="card-3d-title">
                {t('home.rent.title')} <ChevronRight size={18} color="#059669" />
              </div>
              <div className="card-3d-subtitle">
                {t('home.rent.subtitle')}
              </div>
              {rentBlock ? (
                <div className="card-3d-badge amber">
                  <AlertTriangle size={12} /> {t('home.rent.paused')}
                </div>
              ) : (
                <div className="card-3d-badge green">
                  <Package size={12} /> {t('home.rent.badge', { n: free ?? t('home.rent.many') })}
                </div>
              )}
            </div>
          </div>

        </div>
      </div>

      <div className="lang-toggle" role="group" aria-label={t('lang.label')}>
        {LANG_OPTIONS.map(([code, label]) => (
          <button key={code} type="button" data-lang={code} aria-pressed={lang === code}
            className={lang === code ? 'active' : ''} onClick={() => chooseLang(code)}>
            {label}
          </button>
        ))}
      </div>
    </div>
  );
}


// ============================================
// LOGIN (Phone / Email OTP)
// ============================================
function LoginScreen({ go, goHome, purpose = 'boxes', email, setEmail, phone, setPhone, loginMethod, setLoginMethod }) {
  const { t } = useT();
  const [loading, setLoading] = useState(false);
  const [msg, setMsg] = useState('');

  const handleSendEmail = async () => {
    if (!email || !email.includes('@')) { setMsg(t('login.invalidEmail')); return; }
    setLoading(true); setMsg('');
    try {
      console.log('%c[LOGIN] Sending email OTP to:', 'color:#fbbf24', email);
      const res = await api.sendOtp(email);
      if (res.success) go('otp');
      else setMsg(res.message || t('login.sendError'));
    } catch { setMsg(t('common.serverError')); }
    setLoading(false);
  };

  const handleSendPhone = async () => {
    if (!phone || phone.length < 9) { setMsg(t('login.invalidPhone')); return; }
    setLoading(true); setMsg('');
    try {
      window.confirmationResult = await sendPhoneOtp(toE164Vn(phone));
      go('phone-otp');
    } catch (err) {
      console.error('Firebase phone OTP error:', err);
      setMsg(phoneAuthMessage(err));
    }
    setLoading(false);
  };

  return (
    <div className="screen">
      <Header onBack={goHome} title={purpose === 'report' ? t('login.titleReport') : t('login.title')} />
      {purpose === 'report' && (
        <p className="login-purpose"><Wrench size={15} /> {t('login.reportPurpose')}</p>
      )}
      <div className="login-tabs">
        <div className={`login-tab ${loginMethod === 'phone' ? 'active' : ''}`} onClick={() => { setLoginMethod('phone'); setMsg(''); }}>
          <Smartphone size={16} /> {t('login.phone')}
        </div>
        <div className={`login-tab ${loginMethod === 'email' ? 'active' : ''}`} onClick={() => { setLoginMethod('email'); setMsg(''); }}>
          <Mail size={16} /> {t('login.email')}
        </div>
      </div>

      {loginMethod === 'phone' ? (
        <>
          <p className="subtitle">{t('login.phoneHint')}</p>
          <div className="form-group">
            <label>{t('login.phone')}</label>
            <input className="input" type="tel" value={phone} onChange={e => setPhone(e.target.value.replace(/[^0-9+]/g, ''))}
              placeholder="0901234567" inputMode="tel" autoComplete="tel"
              onKeyDown={e => e.key === 'Enter' && handleSendPhone()} />
          </div>
          <Btn onClick={handleSendPhone} loading={loading}><Smartphone size={18} /> {t('login.sendOtp')}</Btn>
        </>
      ) : (
        <>
          <p className="subtitle">{t('login.emailHint')}</p>
          <div className="form-group">
            <label>{t('login.email')}</label>
            <input className="input" type="email" value={email} onChange={e => setEmail(e.target.value)}
              placeholder="example@gmail.com" autoComplete="email" onKeyDown={e => e.key === 'Enter' && handleSendEmail()} />
          </div>
          <Btn onClick={handleSendEmail} loading={loading}><Mail size={18} /> {t('login.sendOtp')}</Btn>
        </>
      )}
      {msg && <Msg type="error" text={msg} />}
    </div>
  );
}

// ============================================
// GỬI LẠI MÃ OTP — dùng chung cho OTP số điện thoại và email
// ============================================
const RESEND_COOLDOWN_SEC = 60;

/**
 * Nút "Gửi lại mã" có đếm ngược: mã vừa gửi xong thì phải chờ RESEND_COOLDOWN_SEC giây mới gửi lại được
 * (tránh spam SMS/email và bị Firebase chặn too-many-requests). onResend() trả true nếu gửi thành công.
 */
function ResendCode({ onResend }) {
  const { t } = useT();
  const [left, setLeft] = useState(RESEND_COOLDOWN_SEC);
  const [sending, setSending] = useState(false);

  useEffect(() => {
    if (left <= 0) return undefined;
    const t = setTimeout(() => setLeft(s => s - 1), 1000);
    return () => clearTimeout(t);
  }, [left]);

  const resend = async () => {
    setSending(true);
    const ok = await onResend();
    setSending(false);
    if (ok) setLeft(RESEND_COOLDOWN_SEC);
  };

  return (
    <Btn variant="secondary" onClick={resend} loading={sending} disabled={left > 0} style={{ marginTop: 12 }}>
      <RefreshCw size={18} /> {left > 0 ? t('otp.resendIn', { s: left }) : t('otp.resend')}
    </Btn>
  );
}

// ============================================
// PHONE OTP (Firebase verification)
// ============================================
function PhoneOtpScreen({ go, next = 'boxes', back, phone, setJwt, setTempToken, setUserName }) {
  const { t } = useT();
  const [otp, setOtp] = useState('');
  const [loading, setLoading] = useState(false);
  const [msg, setMsg] = useState('');
  const [info, setInfo] = useState('');

  const handleResend = async () => {
    setMsg(''); setInfo('');
    try {
      window.confirmationResult = await sendPhoneOtp(toE164Vn(phone));
      setOtp('');
      setInfo(t('otp.phoneResent'));
      return true;
    } catch (err) {
      console.error('Firebase phone OTP resend error:', err);
      setMsg(phoneAuthMessage(err));
      return false;
    }
  };

  const handleVerify = async () => {
    if (otp.length !== 6) { setMsg(t('otp.need6')); return; }
    setLoading(true); setMsg('');
    try {
      const confirmation = window.confirmationResult;
      if (!confirmation) { setMsg(t('otp.sessionExpired')); setLoading(false); return; }

      const userCredential = await confirmation.confirm(otp);
      const idToken = await userCredential.user.getIdToken();
      console.log('%c[AUTH] Firebase phone verified, sending to backend', 'color:#fbbf24');

      const res = await api.phoneLogin(idToken);
      if (res.success && res.data) {
        if (res.data.newUser || res.data.isNewUser) {
          setTempToken(res.data.tempToken);
          go('register');
        } else {
          setJwt(res.data.accessToken);
          const name = res.data.userInfo?.fullName || phone;
          setUserName(name);
          go(next);
        }
      } else {
        setMsg(res.message || t('otp.loginError'));
      }
    } catch (err) {
      console.error('Phone OTP verify error:', err);
      setInfo('');
      setMsg(phoneAuthMessage(err));
    }
    setLoading(false);
  };

  return (
    <div className="screen">
      <Header onBack={back} title={t('otp.title')} />
      <p className="subtitle">
        {t('otp.sentTo', { target: <strong>{phone}</strong> })}
      </p>
      <div className="form-group">
        <label>{t('otp.label')}</label>
        <input className="input" value={otp} onChange={e => setOtp(e.target.value.replace(/\D/g, '').slice(0, 6))}
          placeholder="123456" maxLength={6} inputMode="numeric"
          style={{ textAlign: 'center', fontSize: 24, letterSpacing: 8, fontWeight: 700 }}
          onKeyDown={e => e.key === 'Enter' && handleVerify()} />
      </div>
      <Btn onClick={handleVerify} loading={loading}><CheckCircle size={18} /> {t('common.confirm')}</Btn>
      <ResendCode onResend={handleResend} />
      {msg && <Msg type="error" text={msg} />}
      {info && !msg && <Msg type="success" text={info} />}
    </div>
  );
}

// ============================================
// OTP
// ============================================
function OtpScreen({ go, next = 'boxes', back, email, setJwt, setTempToken, setUserName }) {
  const { t } = useT();
  const [otp, setOtp] = useState('');
  const [loading, setLoading] = useState(false);
  const [msg, setMsg] = useState('');
  const [info, setInfo] = useState('');

  const handleResend = async () => {
    setMsg(''); setInfo('');
    try {
      const res = await api.sendOtp(email);
      if (res.success) {
        setOtp('');
        setInfo(t('otp.emailResent'));
        return true;
      }
      setMsg(res.message || t('otp.resendError'));
    } catch { setMsg(t('common.serverError')); }
    return false;
  };

  const handleVerify = async () => {
    if (otp.length !== 6) { setMsg(t('otp.need6')); return; }
    setLoading(true); setMsg(''); setInfo('');
    try {
      const res = await api.verifyOtp(email, otp);
      if (res.success && res.data) {
        if (res.data.newUser || res.data.isNewUser) {
          setTempToken(res.data.tempToken);
          go('register');
        } else {
          setJwt(res.data.accessToken);
          const name = res.data.userInfo?.fullName || email;
          setUserName(name);
          go(next);
        }
      } else {
        setMsg(res.message || t('otp.invalid'));
      }
    } catch { setMsg(t('common.serverError')); }
    setLoading(false);
  };

  return (
    <div className="screen">
      <Header onBack={back} title={t('otp.title')} />
      <p className="subtitle">
        {t('otp.sentTo', { target: <strong>{email}</strong> })}
      </p>
      <p className="otp-inbox-hint"><Mail size={16} /> {t('otp.emailCheckInbox')}</p>
      <div className="form-group">
        <label>{t('otp.label')}</label>
        <input className="input" value={otp} onChange={e => setOtp(e.target.value.replace(/\D/g, '').slice(0, 6))}
          placeholder="123456" maxLength={6} inputMode="numeric"
          style={{ textAlign: 'center', fontSize: 24, letterSpacing: 8, fontWeight: 700 }}
          onKeyDown={e => e.key === 'Enter' && handleVerify()} />
      </div>
      <Btn onClick={handleVerify} loading={loading}><CheckCircle size={18} /> {t('common.confirm')}</Btn>
      <ResendCode onResend={handleResend} />
      {msg && <Msg type="error" text={msg} />}
      {info && !msg && <Msg type="success" text={info} />}
    </div>
  );
}

// ============================================
// REGISTER (Kiosk Quick Register — API 1.4)
// ============================================
function RegisterScreen({ go, next = 'boxes', goHome, tempToken, setJwt, setUserName }) {
  const { t } = useT();
  const [loading, setLoading] = useState(false);
  const [msg, setMsg] = useState('');
  const reqSent = useRef(false);

  useEffect(() => {
    if (reqSent.current) return;
    reqSent.current = true;

    (async () => {
      setLoading(true); setMsg('');
      try {
        const res = await api.kioskQuickRegister(tempToken);
        if (res.success && res.data) {
          setJwt(res.data.accessToken);
          setUserName(tStatic('register.guest'));
          go(next);
        } else {
          setMsg(res.message || tStatic('register.error'));
        }
      } catch {
        setMsg(t('common.serverError'));
      }
      setLoading(false);
    })();
  }, [tempToken, setJwt, setUserName, go, next]);

  return (
    <div className="screen">
      <Header onBack={goHome} title={t('register.title')} />
      {loading && (
        <div style={{ textAlign: 'center', padding: 40 }}>
          <Loader2 size={36} className="spinner" style={{ border: 'none', animation: 'spin 0.6s linear infinite', color: 'var(--accent)' }} />
          <p style={{ color: 'var(--text-secondary)', marginTop: 16, fontSize: 14 }}>{t('register.creating')}</p>
        </div>
      )}
      {msg && <Msg type="error" text={msg} />}
      {msg && <Btn onClick={goHome} variant="secondary" style={{ marginTop: 16 }}><ArrowLeft size={18} /> {t('common.back')}</Btn>}
    </div>
  );
}

// ============================================
// BOX SELECTION
// ============================================
// Vị trí từng ô theo bố cục thật của tủ (rowIndex/colIndex từ /layout), giống app mobile: ô XL cao 2 hàng.
// Thiếu toạ độ hoặc hai ô trùng chỗ thì trả null, lưới tự xếp nối tiếp như cũ.
function boxPlacement(boxes) {
  if (!boxes.length || boxes.some(b => !Number.isInteger(b.rowIndex) || !Number.isInteger(b.colIndex))) return null;
  const minRow = Math.min(...boxes.map(b => b.rowIndex));
  const minCol = Math.min(...boxes.map(b => b.colIndex));
  const taken = new Set();
  const place = new Map();
  let cols = 0;
  let rows = 0;
  for (const b of boxes) {
    const row = b.rowIndex - minRow + 1;
    const col = b.colIndex - minCol + 1;
    const span = b.cellType === 'XL' ? 2 : 1;
    for (let r = row; r < row + span; r++) {
      if (taken.has(`${r}:${col}`)) return null;
      taken.add(`${r}:${col}`);
    }
    place.set(b.boxId, { gridColumn: col, gridRow: `${row} / span ${span}` });
    cols = Math.max(cols, col);
    rows = Math.max(rows, row + span - 1);
  }
  // Ô lưới không có cửa tủ (vd chỗ đặt màn hình cảm ứng của CAB-TU01) ⇒ vẽ tấm panel thay vì để trống.
  const empty = [];
  for (let r = 1; r <= rows; r++) {
    for (let c = 1; c <= cols; c++) if (!taken.has(`${r}:${c}`)) empty.push({ r, c });
  }
  // Ô drone nằm dưới bãi đáp trên nóc ⇒ vẽ dải "Bãi đáp drone" phủ đúng các cột đó.
  const droneCols = boxes.filter(b => b.cellType === 'DRONE').map(b => b.colIndex - minCol + 1);
  const pad = droneCols.length ? [Math.min(...droneCols), Math.max(...droneCols)] : null;
  return { cols, rows, place, empty, pad };
}

/** Khung tủ giống tủ thật: thân màu than chì, bãi đáp drone trên nóc, ô lưới không có cửa (chỗ màn hình) thành tấm Lock.R. */
function Cabinet({ layout, children }) {
  const { t } = useT();
  if (!layout) return <div className="box-grid auto">{children}</div>;
  return (
    <div className="cabinet" style={{ '--cols': layout.cols, '--rows': layout.rows }}>
      {layout.pad && (
        <div className="cabinet-roof">
          <div className="landing-pad" style={{ gridColumn: `${layout.pad[0]} / ${layout.pad[1] + 1}` }}>
            <Drone size={13} /> {t('cabinet.landingPad')}
          </div>
        </div>
      )}
      <div className="cabinet-body">
        <div className="box-grid by-layout">
          {layout.empty.map(({ r, c }) => (
            <div key={`panel-${r}-${c}`} className="cabinet-panel" style={{ gridRow: r, gridColumn: c }}>
              <strong>Lock<span>.</span>R</strong>
              <small><Smartphone size={11} /> {t('cabinet.screen')}</small>
            </div>
          ))}
          {children}
        </div>
      </div>
    </div>
  );
}

/** Nội dung một cửa ô: số ô lớn, biểu tượng loại ô, nhãn trạng thái có đèn báo. */
function DoorFace({ box, statusText, selected }) {
  const { t } = useT();
  const isDrone = box.cellType === 'DRONE' || box.type === 'DRONE';
  const isBig = ['LUGGAGE', 'XL'].includes(box.cellType) || box.type === 'LUGGAGE';
  const Icon = isDrone ? Drone : isBig ? Luggage : Package;
  return (
    <>
      <span className="door-head">
        <span className="box-number"><small>{t('door.prefix')}</small>{box.boxNumber}</span>
        <Icon className="door-icon" size={20} />
      </span>
      {isBig && <span className="door-kind">{t('door.big')}</span>}
      {isDrone && <span className="door-kind">{t('door.drone')}</span>}
      <span className="box-status"><i className="led" />{statusText}</span>
      {selected && <CheckCircle className="door-check" size={22} />}
    </>
  );
}

// Màn chọn ô hỏi lại trạng thái ô mỗi 5 giây (màn cha đã hỏi thông tin tủ mỗi 3 giây).
const BOX_REFRESH_MS = 5000;

// Chú thích = đúng các lớp màu cửa ô trên sơ đồ (boxClass + "selected"). Thêm lớp màu mới cho ô thì thêm dòng ở đây,
// để chú thích không thiếu trạng thái như trước (ô "Đã đặt" có màu tím mà chú thích không có).
const BOX_LEGEND = [
  ['available', 'boxes.legend.free'],
  ['selected', 'boxes.legend.selected'],
  ['rented', 'boxes.legend.inUse'],
  ['booked', 'boxes.legend.booked'],
  ['yours', 'boxes.legend.yours'],
  ['drone', 'boxes.legend.drone'],
  ['pending-check', 'boxes.legend.pendingCheck'],
  ['out-of-service', 'boxes.legend.outOfService'],
  ['cleaning', 'boxes.legend.cleaning'],
  ['fault', 'boxes.legend.fault'],
];

function BoxSelectionScreen({ go, goHome, jwt, userName, selectedBox, setSelectedBox, lockerInfo, rentBlock, activeLockerId, realtimeSeq, onReportBox }) {
  const { t } = useT();
  const [boxes, setBoxes] = useState([]);
  const [myOrders, setMyOrders] = useState([]);
  const [loading, setLoading] = useState(true);
  const [msg, setMsg] = useState('');
  
  // Manage Box State
  const [manageBox, setManageBox] = useState(null); // { box, order }
  const [manageLoading, setManageLoading] = useState(false);

  const isActiveManageableOrder = (order) => {
    if (!order) return false;
    const status = String(order.status || '').toUpperCase();
    const lockerId = order.lockerId ?? order.locker?.id;
    const hasCredential = Boolean(order.pinCode);
    const isPaid = Boolean(order.isPaid || String(order.paymentStatus || '').toUpperCase() === 'PAID');
    // Đơn INITIALIZED chỉ cho phép quản lý khi ĐÃ THANH TOÁN; đơn chưa thanh toán không được coi là ô của bạn
    const validStatus = status === 'INITIALIZED' ? isPaid : ['STORING', 'RETURNED'].includes(status);
    return validStatus
      && lockerId === activeLockerId
      && hasCredential;
  };

  // Số thứ tự lượt tải: lượt cũ về sau lượt mới thì bỏ, không để trạng thái cũ đè trạng thái mới.
  const fetchSeqRef = useRef(0);
  const myOrdersRef = useRef([]);
  useEffect(() => { myOrdersRef.current = myOrders; }, [myOrders]);

  // `silent`: lượt cập nhật định kỳ — không hiện "Đang tải", không xoá/hiện lỗi, không tải lại đơn của khách
  // trừ khi `withOrders: true` (có tín hiệu realtime đổi trạng thái tủ/đơn).
  const fetchData = useCallback(async ({ silent = false, withOrders = false } = {}) => {
    const seq = ++fetchSeqRef.current;
    if (!silent) { setLoading(true); setMsg(''); }
    try {
      const [boxesRes, ordersRes, layoutRes] = await Promise.all([
        api.getAllBoxes(activeLockerId, jwt),
        jwt && (!silent || withOrders) ? api.getMyOrders(jwt) : Promise.resolve(null),
        api.getLockerLayout(activeLockerId)
      ]);
      if (seq !== fetchSeqRef.current) return;

      const boxesList = boxesRes.success && Array.isArray(boxesRes.data) ? boxesRes.data : [];
      const layoutCells = layoutRes.success && Array.isArray(layoutRes.data?.cells) ? layoutRes.data.cells : [];
      if (boxesList.length > 0 || layoutCells.length > 0) {
        const mergedBoxes = mergeBoxesWithLayout(boxesList, layoutCells);
        setBoxes(mergedBoxes);
        // Nếu sơ đồ mới báo ô của một đơn từng quản lý vừa về AVAILABLE/FAULT/OUT_OF_SERVICE,
        // tải lại ngay danh sách đơn thay vì đợi chu kỳ 15s để tránh lệch "Ô của bạn".
        if (silent && jwt && myOrdersRef.current.length > 0) {
          const staleOwned = mergedBoxes.some(b => {
            const st = resolveEffectiveStatus(b);
            if (['RESERVED', 'BOOKED', 'OCCUPIED', 'RENTED', 'IN_USE', 'STORING'].includes(st)) {
              return false;
            }
            return myOrdersRef.current.some(o =>
              isActiveManageableOrder(o) && (o.sendBoxId === b.boxId || o.receiveBoxId === b.boxId)
            );
          });
          if (staleOwned) {
            api.getMyOrders(jwt)
              .then(res => { if (res?.success && Array.isArray(res.data)) setMyOrders(res.data); })
              .catch(() => {});
          }
        }
      } else if (!silent) {
        setMsg(boxesRes.message || t('boxes.loadError'));
      }

      if (ordersRes?.success && Array.isArray(ordersRes.data)) {
        setMyOrders(ordersRes.data);
      }
    } catch (e) {
      if (!silent) setMsg(t('common.serverErrorAlt'));
    } finally {
      if (!silent) setLoading(false);
    }
  }, [activeLockerId, jwt]);

  // Tải ngay khi vào màn, rồi cập nhật trạng thái ô định kỳ: trước đây chỉ tải một lần nên đứng lâu ở màn này
  // thì sơ đồ lệch với tủ thật (ô vừa được đặt qua app vẫn hiện "Trống", ô vừa trả vẫn hiện "Đã đặt"…).
  useEffect(() => {
    fetchData();
    const id = setInterval(() => fetchData({ silent: true }), BOX_REFRESH_MS);
    return () => clearInterval(id);
  }, [fetchData]);

  // Tín hiệu SSE từ máy chủ (cửa mở/đóng, đơn thay đổi, KTV xử lý ô…) ⇒ đồng bộ ngay sơ đồ + đơn của khách.
  useEffect(() => {
    if (!realtimeSeq) return;
    fetchData({ silent: true, withOrders: Boolean(jwt) });
  }, [realtimeSeq, fetchData, jwt]);

  // Đơn của khách cũng đổi ở nơi khác (kết thúc / gia hạn thuê trên app, KTV xử lý) ⇒ tải lại định kỳ, không chỉ
  // lúc vào màn: trước đây ô vẫn hiện "Của bạn" và bấm mở / kết thúc thì báo lỗi.
  useEffect(() => {
    if (!jwt) return undefined;
    const id = setInterval(async () => {
      try {
        const res = await api.getMyOrders(jwt);
        if (res?.success && Array.isArray(res.data)) setMyOrders(res.data);
      } catch { /* lượt sau */ }
    }, MY_ORDERS_REFRESH_MS);
    return () => clearInterval(id);
  }, [jwt]);

  // Hộp "Quản lý ô" giữ bản chụp đơn: đơn vừa xong / không còn của khách ⇒ đóng hộp và báo; còn thì cập nhật
  // theo bản mới (mã, trạng thái).
  useEffect(() => {
    if (!manageBox || manageLoading) return;
    const fresh = myOrders.find(o => o.id === manageBox.order.id);
    if (!fresh || !isActiveManageableOrder(fresh)) {
      setManageBox(null);
      notify(t('manage.gone', { n: manageBox.box.boxNumber }), { tone: 'info' });
    } else if (fresh !== manageBox.order) {
      setManageBox(m => (m ? { ...m, order: fresh } : m));
    }
  }, [myOrders]); // eslint-disable-line react-hooks/exhaustive-deps

  // Ô đang chọn không còn trống (người khác vừa đặt, ô báo lỗi…) ⇒ bỏ chọn và báo khách chọn ô khác.
  useEffect(() => {
    if (!selectedBox) return;
    const current = boxes.find(b => (b.boxId ?? b.id) === selectedBox.boxId);
    if (current && (resolveEffectiveStatus(current) !== 'AVAILABLE' || current.doorOpen === true || isDroneCell(current))) {
      setSelectedBox(null);
      notify(t('boxes.selectedGone', { n: selectedBox.boxNumber }), { tone: 'warn' });
    }
  }, [boxes]); // eslint-disable-line react-hooks/exhaustive-deps

  // Handle Box Click
  const handleBoxClick = (box, isAvail, ownerOrder) => {
    if (ownerOrder) {
      setManageBox({ box, order: ownerOrder });
    } else if (isAvail) {
      setSelectedBox({ ...box, boxId: box.boxId ?? box.id });
    }
  };

  const unlockManageBox = async () => {
    setManageLoading(true);
    try {
      const pinCode = manageBox.order.pinCode;
      if (!pinCode) {
        notify(t('manage.noPin'), { tone: 'warn' });
        return;
      }
      const unlockRes = await api.unlockBox(
        activeLockerId,
        pinCode,
        manageBox.box.boxId,
        'PICKUP',
      );
      if (unlockRes.success && unlockRes.data?.accepted) {
        notify(unlockRes.data?.message || t('manage.opened'), { tone: 'success', title: t('manage.openedTitle', { n: manageBox.box.boxNumber }) });
      } else {
        notify(unlockRes.data?.message || unlockRes.message || t('manage.openFail'), { tone: 'error' });
      }
    } catch (e) {
      notify(t('common.netRetry'), { tone: 'error', title: t('common.netTitle') });
    } finally {
      setManageLoading(false);
    }
  };

  const endManageBox = async () => {
    const order = manageBox.order;
    if (String(order.type || '').toUpperCase() !== 'RENTAL') {
      notify(t('manage.rentalOnly'), { tone: 'warn' });
      return;
    }
    if (!(await ask(t('manage.endAsk'), { tone: 'warn', title: t('end.title'), confirmText: t('end.confirm'), cancelText: t('end.cancel') }))) return;
    // Lỗi trạng thái đơn của backend là câu tiếng Anh chung chung ⇒ thay bằng câu của kiosk; lỗi khác (chưa trả phí
    // quá giờ, ô đang chờ KTV…) backend đã viết cho khách đọc nên giữ nguyên.
    const failText = (res) => (res?.code === 'ORDER_STATUS_INVALID' ? null : res?.data?.message || res?.message) || t('manage.endFail');
    setManageLoading(true);
    try {
      // Đơn thuê đã trả tiền mà chưa bấm "đã cất đồ" vẫn là INITIALIZED (ô hiện "Đã đặt"), trong khi backend chỉ
      // kết thúc thuê từ STORING/RETURNED ⇒ trước đây báo "Order status does not allow this action". Chốt bước
      // cất đồ trước (PUT /confirm, như nút xác nhận sau khi bỏ đồ), rồi mới kết thúc thuê.
      if (String(order.status || '').toUpperCase() === 'INITIALIZED') {
        const confirmRes = await api.confirmOrder(jwt, order.id);
        if (!confirmRes.success) {
          notify(failText(confirmRes), { tone: 'error' });
          return;
        }
      }
      const res = await api.endRental(jwt, order.id);
      if (res.success) {
        notify(t('manage.ended'), { tone: 'success', title: t('manage.endedTitle') });
        setManageBox(null);
        await fetchData();
      } else {
        notify(failText(res), { tone: 'error' });
        // Bước cất đồ có thể đã chốt (đơn sang "đang thuê") ⇒ tải lại để hộp quản lý / sơ đồ đúng trạng thái mới.
        await fetchData();
      }
    } catch (e) {
      notify(t('common.netRetry'), { tone: 'error', title: t('common.netTitle') });
    } finally {
      setManageLoading(false);
    }
  };

  // Gia hạn chỉ làm được trên app (thanh toán phần giờ thêm). Ủy quyền người khác lấy hộ đã bỏ khỏi hệ thống.
  const extendOnApp = () => {
    notify(t('manage.extendOnApp'), { tone: 'info', title: t('manage.extendOnAppTitle') });
  };

  // Ưu tiên dữ liệu box vừa fetch trong màn hình này. `lockerInfo.boxes` từ
  // parent chỉ poll best-effort mỗi 3s, có thể chậm hơn sau khi vừa đặt tủ.
  const displayBoxes = boxes.length > 0
    ? boxes
    : mergeBoxesWithLayout([], lockerInfo?.boxes);

  // Tính số ô trống hiện tại để hiển thị
  // Ô DRONE chỉ nhận hàng drone thả (backend: DRONE_CELL_RESTRICTED) nên không tính là ô trống để thuê.
  const availableCount = countFreeRentableBoxes(displayBoxes) ?? 0;
  const layout = boxPlacement(displayBoxes);
  // Không có toạ độ thật thì xếp theo số ô cho dễ tìm.
  const orderedBoxes = layout ? displayBoxes : [...displayBoxes].sort((a, b) => (a.boxNumber ?? 0) - (b.boxNumber ?? 0));
  const selectedKind = selectedBox && (['LUGGAGE', 'XL'].includes(selectedBox.cellType) ? t('common.kindXl') : t('common.kindStd'));

  return (
    <div className="screen screen-boxes">
      <Header onBack={goHome} title={t('boxes.title')} />
      <div className="boxes-layout">
        <aside className="boxes-side">
          {userName && (
            <div className="user-chip"><User size={15} /><span>{userName}</span></div>
          )}

          {lockerInfo && (
            <div className="boxes-locker">
              <div className="boxes-locker-name">
                <MapPin size={16} color="var(--accent)" />
                <span>{lockerInfo.storeName || lockerInfo.name}</span>
              </div>
              {lockerInfo.address && <div className="boxes-locker-address">{lockerInfo.address}</div>}
              <div className="boxes-locker-meta">
                {lockerInfo.code && <span className="boxes-chip">{lockerInfo.code}</span>}
                <span className="boxes-chip green"><CheckCircle size={13} /> {t('boxes.free', { n: availableCount })}</span>
                {displayBoxes.length > 0 && <span className="boxes-chip muted">{t('boxes.count', { n: displayBoxes.length })}</span>}
              </div>
            </div>
          )}

          <div className="box-legend">
            {BOX_LEGEND.map(([cls, key]) => (
              <span key={cls}><i className={`lg ${cls}`} />{t(key)}</span>
            ))}
          </div>

          <div className={`box-picked ${selectedBox ? 'on' : ''}`}>
            {selectedBox
              ? <><Package size={18} /><span>{t('boxes.picked', { box: <strong>{t('common.boxN', { n: selectedBox.boxNumber })}</strong>, kind: selectedKind })}</span></>
              : <span>{t('boxes.pickHint', { free: <strong>{t('boxes.legend.free')}</strong> })}</span>}
          </div>

          {rentBlock && (
            <div className="boxes-block" data-block={rentBlock}><AlertTriangle size={16} /><span>{t(rentBlock)}</span></div>
          )}

          <Btn onClick={() => go('order-info')} disabled={!selectedBox || Boolean(rentBlock)}>
            {t('boxes.continue')} <ChevronRight size={18} />
          </Btn>
        </aside>

        <section className="boxes-main">
          {loading && displayBoxes.length === 0 && <p className="boxes-loading"><Loader2 size={20} style={{ animation: 'spin 0.6s linear infinite' }} />{t('common.loading')}</p>}
          {msg && !loading && <Msg type="error" text={msg} />}

          <Cabinet layout={layout}>
        {orderedBoxes.map(box => {
          const matchedOrder = myOrders.find(o =>
            isActiveManageableOrder(o)
            && (o.sendBoxId === box.boxId || o.receiveBoxId === box.boxId)
          );
          const visual = resolveBoxVisualState(box, matchedOrder);
          const sel = visual.isAvail && selectedBox?.boxId === box.boxId;

          return (
            <button key={box.boxId}
              onClick={() => handleBoxClick(box, visual.isAvail, visual.canManage ? visual.ownerOrder : null)}
              disabled={!visual.isAvail && !visual.canManage}
              style={layout?.place.get(box.boxId)}
              className={`box-item ${visual.boxClass} ${sel ? 'selected' : ''}`}>
              <DoorFace box={box} statusText={sel ? t('boxes.status.selected') : t(visual.statusKey)} selected={sel} />
            </button>
          );
        })}
          </Cabinet>
        </section>
      </div>

      {/* MANAGE BOX MODAL */}
      {manageBox && (
        <div className="modal-overlay">
          <div className="modal-content manage-box-modal">
            <button className="close-btn" onClick={() => setManageBox(null)} disabled={manageLoading}><X size={20}/></button>
            <h3 style={{marginTop: 8, marginBottom: 12}}>{t('manage.title', { n: manageBox.box.boxNumber })}</h3>
            <div className="qr-container">
               <QRCodeSVG value={manageBox.order.qrToken || 'qr-placeholder'} size={110} />
               <div className="pin-code-display">
                 {(manageBox.order.pinCode || '').split('').map((char, i) => <span key={i}>{char}</span>)}
                </div>
               <p style={{fontSize: 12, color: 'var(--text-muted)'}}>{t('manage.qrHint')}</p>
            </div>
            
            <div className="manage-actions">
               <Btn onClick={unlockManageBox} disabled={manageLoading} style={{marginBottom: 8}}><Unlock size={18}/> {t('manage.open')}</Btn>
               <Btn onClick={extendOnApp} variant="secondary" disabled={manageLoading}><Clock size={18}/> {t('manage.extend')}</Btn>
               <Btn onClick={endManageBox} variant="secondary" disabled={manageLoading}><LogOut size={18}/> {t('manage.end')}</Btn>
               <Btn onClick={() => onReportBox?.(manageBox.box.boxId)} variant="secondary" disabled={manageLoading}><AlertTriangle size={18}/> {t('manage.report')}</Btn>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

// Đơn gửi hàng (F2-G16): người nhận bắt buộc SĐT + email (backend cũng kiểm), cùng mẫu với app mobile
// (send_parcel_page.dart). Gửi hàng chỉ dùng ô thường — giá gửi luôn tính theo ô STANDARD ở server.
const SEND_PHONE_RE = /^0\d{9}$/;
const SEND_EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
// Số điện thoại về dạng 0xxxxxxxxx để so với số đăng nhập (khách có thể gõ +84… / 84…).
const normalizeVnPhone = (value) => {
  const digits = String(value || '').replace(/\D/g, '');
  return digits.startsWith('84') && digits.length === 11 ? `0${digits.slice(2)}` : digits;
};
// F2-G18: gửi hàng nhận cả ô tiêu chuẩn lẫn ô vali (XL); chỉ ô drone là không nhận.
const isSendCell = (box) => String(box?.cellType || '').toUpperCase() !== 'DRONE';
// Màn kiosk ai đi ngang cũng thấy ⇒ chỉ hiện một phần email người nhận.
const maskEmail = (email) => {
  const value = String(email || '').trim();
  const at = value.indexOf('@');
  if (at < 1) return value;
  const name = value.slice(0, at);
  return `${name.slice(0, Math.min(2, name.length - 1) || 1)}***${value.slice(at)}`;
};

// Mã giảm giá dùng chung cho đơn thuê và đơn gửi: kiểm với server theo tổng tiền hiện tại, tính lại phần
// giảm mỗi khi tổng đổi; không còn đạt đơn tối thiểu thì báo và không trừ.
function usePromo({ jwt, activeLockerId, subtotal }) {
  const { t } = useT();
  const [code, setCode] = useState('');
  const [applied, setApplied] = useState(false);
  const [discount, setDiscount] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [detail, setDetail] = useState(null);

  const minOrder = Number(detail?.minOrderAmount) || 0;
  const belowMin = applied && minOrder > 0 && subtotal < minOrder;
  useEffect(() => {
    if (!applied || !detail || belowMin) { setDiscount(0); return; }
    let value = 0;
    if (detail.discountType === 'PERCENTAGE') {
      value = Math.round(subtotal * Number(detail.discountValue) / 100);
      if (detail.maxDiscountAmount) value = Math.min(value, Number(detail.maxDiscountAmount));
    } else if (detail.discountType === 'FIXED_AMOUNT') {
      value = Number(detail.discountValue);
    }
    setDiscount(Math.min(value, subtotal));
  }, [applied, detail, belowMin, subtotal]);

  const reset = () => { setApplied(false); setError(''); setDiscount(0); setDetail(null); };
  const apply = async () => {
    const trimmed = code.trim();
    if (!trimmed) return;
    setLoading(true); reset();
    try {
      // Backend trả { code, valid, reason, promotion } — trước đây đọc nhầm cả gói là voucher nên mã
      // nào cũng hiện "đã áp dụng".
      const res = await api.validatePromotionCode(trimmed, jwt, activeLockerId, subtotal);
      const result = res?.data;
      if (res?.success && result?.valid && result.promotion) {
        setDetail(result.promotion);
        setApplied(true);
      } else {
        setError(result?.reason || res?.message || t('order.promoInvalid'));
      }
    } catch {
      setError(t('order.promoCheckError'));
    }
    setLoading(false);
  };
  const edit = (value) => {
    setCode(value.toUpperCase());
    if (applied || error) reset();
  };
  const clear = () => { setCode(''); reset(); };
  return {
    code, applied, discount, loading, error, detail, minOrder, belowMin, apply, edit, clear,
    // Mã gửi kèm khi tạo đơn: chỉ mã đã kiểm hợp lệ và còn đạt đơn tối thiểu.
    usable: applied && !belowMin && code.trim() ? code.trim() : undefined,
  };
}

function PromoBlock({ promo, fmt }) {
  const { t } = useT();
  return (
    <div className="order-block">
      <div className="order-block-title"><CreditCard size={16} /> {t('order.promo')} <span className="order-optional">{t('order.optional')}</span></div>
      <div className="promo-row">
        <input className="input" value={promo.code} onChange={e => promo.edit(e.target.value)}
          placeholder={t('order.promoPlaceholder')} style={{ textTransform: 'uppercase' }} disabled={promo.applied || promo.loading} />
        {!promo.applied ? (
          <button className="btn btn-primary promo-btn" onClick={promo.apply} disabled={!promo.code.trim() || promo.loading}>
            {promo.loading ? <Loader2 size={18} style={{ animation: 'spin 0.6s linear infinite' }} /> : t('order.apply')}
          </button>
        ) : (
          <button className="btn btn-secondary promo-btn" onClick={promo.clear}>
            <X size={18} /> {t('order.removePromo')}
          </button>
        )}
      </div>
      {promo.error && <div className="promo-msg error"><AlertTriangle size={14} /> {promo.error}</div>}
      {promo.applied && promo.detail && (
        <div className={`promo-msg ${promo.belowMin ? 'warn' : 'ok'}`}>
          <CheckCircle size={14} />
          <span>
            {t(promo.belowMin ? 'order.promoBelowMin' : 'order.promoApplied', {
              title: <strong>{promo.detail.title || promo.detail.name}</strong>,
              min: fmt(promo.minOrder),
              amount: fmt(promo.discount),
            })}
          </span>
        </div>
      )}
    </div>
  );
}

// Chọn loại đơn ngay trên đầu màn thông tin đơn: thuê ô cho mình hay gửi hàng cho người khác.
function OrderKindSwitch({ kind, onChange }) {
  const { t } = useT();
  return (
    <div className="order-kind-switch" role="tablist" aria-label={t('orderKind.label')}>
      <button role="tab" aria-selected={kind === 'RENTAL'} className={kind === 'RENTAL' ? 'active' : ''} onClick={() => onChange('RENTAL')}>
        <Package size={16} /> {t('orderKind.rental')}
      </button>
      <button role="tab" aria-selected={kind === 'SEND'} className={kind === 'SEND' ? 'active' : ''} onClick={() => onChange('SEND')}>
        <Send size={16} /> {t('orderKind.send')}
      </button>
    </div>
  );
}

// ============================================
// ORDER INFO
// ============================================
function OrderInfoScreen({ go, back, jwt, selectedBox, setSelectedBox, lockerInfo, rentBlock, setOrderId, setOrderPin, setOrderCode, setTotalPrice, activeLockerId, orderKind = 'RENTAL', setOrderKind, ownContact, setSendReceiver }) {
  const { t, lang } = useT();
  const isSend = orderKind === 'SEND';
  const [note, setNote] = useState('');
  const [hours, setHours] = useState(4);

  const [loading, setLoading] = useState(false);
  const [msg, setMsg] = useState('');
  // Lỗi máy chủ báo gửi cho chính mình (SEND_TO_SELF) — hiện cạnh ô người nhận, kèm nút chuyển sang thuê ô.
  const [selfError, setSelfError] = useState('');
  // Đang tạo đơn / đã tạo xong: ô chuyển sang "Đã giữ chỗ" là do chính đơn này ⇒ thôi theo dõi ô.
  const creatingRef = useRef(false);

  // Khách ở màn này lâu nhất (gõ người nhận, mã giảm giá) mà trước đây không kiểm lại ô đã chọn. Theo sơ đồ tủ tải
  // mỗi 3 giây: ô vừa bị đặt qua app / báo lỗi / cửa đang mở ⇒ báo và quay về màn chọn ô.
  useEffect(() => {
    if (!selectedBox || creatingRef.current) return;
    const cell = lockerInfo?.boxes?.find(c => String(c.boxNumber) === String(selectedBox.boxNumber));
    if (!cell) return;
    if (resolveEffectiveStatus(cell) !== 'AVAILABLE' || cell.doorOpen === true) {
      creatingRef.current = true;
      notify(t('boxes.selectedGone', { n: selectedBox.boxNumber }), { tone: 'warn' });
      setSelectedBox?.(null);
      back();
    }
  }, [lockerInfo]); // eslint-disable-line react-hooks/exhaustive-deps

  // Người nhận của đơn gửi hàng.
  const [rcvPhone, setRcvPhone] = useState('');
  const [rcvEmail, setRcvEmail] = useState('');
  const [rcvName, setRcvName] = useState('');
  const [sendTried, setSendTried] = useState(false);

  // Giá thuê và số giờ gợi ý do admin cấu hình (scope order, công khai). Chỉ để hiển thị:
  // backend luôn tự tính tiền. API lỗi ⇒ giữ mặc định của catalog.
  const [rates, setRates] = useState({ standard: 5000, xl: 10000, standardDaily: 40000, xlDaily: 80000 });
  const [hoursOptions, setHoursOptions] = useState([2, 4, 8, 12, 24]);
  // Giới hạn giờ thuê admin cho — mặc định giống app mobile (BusinessConfig): 1–72 giờ.
  const [limits, setLimits] = useState({ min: 1, max: 72 });
  // Chọn theo ngày (giờ luôn là bội của 24) như app mobile, hay theo giờ (dưới 1 ngày).
  const [byDay, setByDay] = useState(false);
  // Đơn gửi: phí gửi đã gồm `included` giờ giữ hàng (tính từ lúc bỏ hàng), tối đa `max` giờ — mặc định
  // như catalog backend / BusinessConfig của mobile.
  const [sendCfg, setSendCfg] = useState({ baseFee: 15000, baseFeeXl: 30000, included: 48, max: 168, quick: [48, 72, 96, 168] });
  const [sendHours, setSendHours] = useState(48);
  useEffect(() => {
    let alive = true;
    api.getPublicSettings('order').then(res => {
      const s = res?.data;
      if (!alive || !res?.success || !s) return;
      // Giá ngày được phép bằng 0 (= chỉ tính theo giờ) nên không dùng `||`.
      const daily = (key, fallback) => {
        const v = Number(s[key]);
        return s[key] != null && Number.isFinite(v) && v >= 0 ? v : fallback;
      };
      setRates(r => ({
        standard: Number(s['app.order.rental-rate-standard']) || r.standard,
        xl: Number(s['app.order.rental-rate-xl']) || r.xl,
        standardDaily: daily('app.order.rental-daily-rate-standard', r.standardDaily),
        xlDaily: daily('app.order.rental-daily-rate-xl', r.xlDaily),
      }));
      const int = (key, fallback) => {
        const v = Number(s[key]);
        return Number.isInteger(v) && v >= 1 ? v : fallback;
      };
      let min = int('app.order.rental-min-hours', 1);
      let max = int('app.order.rental-max-hours', 72);
      if (min > max) { min = 1; max = 72; }
      setLimits({ min, max });
      const list = (raw) => (Array.isArray(raw) ? raw : String(raw ?? '').split(',')).map(Number);
      const quick = list(s['app.order.rental-quick-hours']).filter(h => Number.isInteger(h) && h >= min && h <= max);
      if (quick.length) setHoursOptions(quick);
      // Mở màn ở chế độ theo giờ ⇒ số giờ mặc định kẹp dưới 1 ngày như mobile.
      const hourModeMax = max >= 24 ? Math.max(min, 23) : max;
      setByDay(false);
      setHours(Math.min(Math.max(int('app.order.rental-default-hours', 4), min), hourModeMax));
      // Cùng cách đọc với BusinessConfig.fromSettings (mobile): mốc nhanh ngoài khoảng bị bỏ.
      const baseFee = daily('app.order.send-base-fee', 15000);
      // Ô vali có phí gửi riêng, đắt hơn ô thường (F2-G18).
      const baseFeeXl = daily('app.order.send-base-fee-xl', 30000);
      const included = int('app.order.send-pickup-hours-limit', 48);
      const sendMax = Math.max(included, int('app.order.send-storage-max-hours', 168));
      let sendQuick = list(s['app.order.send-storage-quick-hours']).filter(h => Number.isInteger(h) && h >= included && h <= sendMax);
      if (!sendQuick.length) sendQuick = [included];
      setSendCfg({ baseFee, baseFeeXl, included, max: sendMax, quick: sendQuick });
      setSendHours(included);
    }).catch(() => { /* giữ mặc định */ });
    return () => { alive = false; };
  }, []);

  // Cùng quy tắc với rent_locker_page.dart: theo giờ chỉ tới 23 giờ (khi được thuê ≥ 1 ngày),
  // theo ngày từ 1 tới số ngày tối đa = max giờ / 24.
  const maxDays = Math.floor(limits.max / 24);
  const maxHourMode = maxDays >= 1 ? Math.max(limits.min, 23) : limits.max;
  const hourQuick = hoursOptions.filter(h => h >= limits.min && h <= maxHourMode);
  const dayQuick = [1, 2, 3, 7].filter(d => d <= maxDays);
  const days = Math.max(1, Math.ceil(hours / 24));
  const clampHourMode = (h) => Math.min(Math.max(h, limits.min), maxHourMode);
  const setDays = (d) => setHours(Math.min(Math.max(d, 1), maxDays) * 24);
  const switchMode = (toDay) => {
    if (toDay === byDay) return;
    setByDay(toDay);
    setHours(toDay ? 24 : clampHourMode(hourQuick[0] ?? limits.min));
  };

  const isXl = selectedBox?.cellType === 'XL';
  const HOURLY_RATE = isXl ? rates.xl : rates.standard;
  // Giá 24 giờ, kẹp về tối đa 24 × giá giờ — cùng công thức OrderRules.rentalPrice ở server.
  const DAILY_RATE = Math.min(isXl ? rates.xlDaily : rates.standardDaily, HOURLY_RATE * 24);
  // Giá từng mức giờ — để khách so sánh ngay trên nút.
  const priceFor = (h) => (DAILY_RATE > 0
    ? Math.floor(h / 24) * DAILY_RATE + Math.min((h % 24) * HOURLY_RATE, DAILY_RATE)
    : h * HOURLY_RATE);
  // Giá gửi giữ h giờ = phí gửi của loại ô (ô vali có phí riêng, đắt hơn) + phần giờ vượt mức đã gồm tính
  // theo giá thuê của loại ô đang chọn — ô vali theo giá XL (F2-G18, OrderRules.sendStoragePrice ở server).
  const sendBaseFee = isXl ? sendCfg.baseFeeXl : sendCfg.baseFee;
  const sendPriceFor = (h) => sendBaseFee + priceFor(Math.max(0, h - sendCfg.included));
  const subtotal = isSend ? sendPriceFor(sendHours) : priceFor(hours);

  const promo = usePromo({ jwt, activeLockerId, subtotal });
  const total = Math.max(0, subtotal - promo.discount);
  const fmt = (p) => formatMoney(p, lang);

  // Đổi loại đơn: tổng tiền đổi hẳn ⇒ gỡ mã giảm giá đã áp (khách áp lại), xoá lỗi cũ.
  const changeKind = (kind) => {
    if (kind === orderKind) return;
    setOrderKind?.(kind);
    promo.clear();
    setMsg(''); setSelfError('');
  };

  // Kiểm người nhận ngay khi gõ. Gửi cho chính mình (trùng số / email đăng nhập) chặn luôn ở kiosk;
  // server vẫn kiểm lại theo tài khoản (SEND_TO_SELF) — vd đăng nhập bằng SĐT nhưng gõ email của mình.
  const phoneOk = SEND_PHONE_RE.test(rcvPhone.trim());
  const emailOk = SEND_EMAIL_RE.test(rcvEmail.trim());
  const ownPhone = normalizeVnPhone(ownContact?.phone);
  const ownEmail = String(ownContact?.email || '').trim().toLowerCase();
  const isSelf = (Boolean(ownPhone) && phoneOk && normalizeVnPhone(rcvPhone) === ownPhone)
    || (Boolean(ownEmail) && emailOk && rcvEmail.trim().toLowerCase() === ownEmail);
  const sendCellOk = isSendCell(selectedBox);
  const phoneErr = (sendTried || rcvPhone.trim().length >= 10) && !phoneOk
    ? t(rcvPhone.trim() ? 'send.phoneInvalid' : 'send.phoneRequired') : '';
  const emailErr = (sendTried || rcvEmail.includes('@')) && !emailOk
    ? t(rcvEmail.trim() ? 'send.emailInvalid' : 'send.emailRequired') : '';
  const selfText = isSelf ? t('send.selfError') : selfError;
  const editReceiver = (setter) => (e) => { setter(e.target.value); setSelfError(''); setMsg(''); };

  const handleCreate = async () => {
    if (!selectedBox) { setMsg(t('order.noBox')); return; }
    if (rentBlock) { setMsg(t(rentBlock)); return; }
    if (isSend) {
      setSendTried(true);
      if (!phoneOk || !emailOk || isSelf || !sendCellOk) return;
    }
    setLoading(true); setMsg(''); setSelfError('');
    creatingRef.current = true;
    try {
      let res;
      if (isSend) {
        // POST /api/orders/send — gateway gắn X-User-Id từ JWT (người gửi). Mã trong phản hồi là mã BỎ HÀNG.
        const receiver = { phone: rcvPhone.trim(), email: rcvEmail.trim(), name: rcvName.trim() };
        res = await api.createSendOrder(jwt, {
          lockerId: activeLockerId,
          boxId: selectedBox.boxId,
          receiverPhone: receiver.phone,
          receiverEmail: receiver.email,
          receiverName: receiver.name || undefined,
          note: note.trim() || undefined,
          promotionCode: promo.usable,
          storageHours: sendHours,
        });
        if (res.success && res.data) setSendReceiver?.(receiver);
      } else {
        // Dùng POST /api/orders/rental — gateway gắn X-User-Id từ JWT
        // → đơn hàng liên kết đúng với user, hiển thị trong "Đơn tủ" trên mobile
        res = await api.createRentalOrder(jwt, {
          lockerId: activeLockerId,
          boxId: selectedBox.boxId,   // LockerBoxSummary.boxId (không phải .id)
          // Giá thuê tính theo loại ô: chỉ XL có giá riêng, còn lại tính như STANDARD.
          cellType: selectedBox.cellType === 'XL' ? 'XL' : 'STANDARD',
          hours: hours,
          note: note || undefined,
          promotionCode: promo.usable,
        });
      }
      if (res.success && res.data) {
        setOrderId(res.data.id);
        setOrderPin(res.data.pinCode || '');
        setOrderCode(res.data.orderCode || '');
        setTotalPrice(res.data.totalPrice ?? total);
        go('payment');
        return;
      } else if (res.code === 'SEND_TO_SELF') {
        setSelfError(t('send.selfError'));
      } else {
        setMsg(res.data?.message || res.message || t('order.createError'));
      }
    } catch (e) {
      console.error('[ORDER] Error:', e);
      setMsg(t('common.serverError'));
    }
    creatingRef.current = false;
    setLoading(false);
  };

  const noteBlock = (
    <div className="order-block">
      <div className="order-block-title"><ClipboardList size={16} /> {t('order.note')} <span className="order-optional">{t('order.optional')}</span></div>
      <input className="input" value={note} onChange={e => setNote(e.target.value)} placeholder={t(isSend ? 'send.notePlaceholder' : 'order.notePlaceholder')} />
    </div>
  );

  const rentalForm = (
    <>
      {/* Số giờ thuê */}
      <div className="order-block">
        <div className="order-block-head">
          <div className="order-block-title"><Clock size={16} /> {t('order.duration')}</div>
          {maxDays >= 1 && (
            <div className="mode-toggle" role="tablist">
              <button className={!byDay ? 'active' : ''} onClick={() => switchMode(false)}><Clock size={15} /> {t('order.byHour')}</button>
              <button className={byDay ? 'active' : ''} onClick={() => switchMode(true)}><CalendarDays size={15} /> {t('order.byDay')}</button>
            </div>
          )}
        </div>

        <div className="hour-options">
          {(byDay ? dayQuick.map(d => d * 24) : hourQuick).map(h => (
            <button key={h} className={`hour-option ${hours === h ? 'active' : ''}`} onClick={() => setHours(h)}>
              <span className="hour-option-h">{byDay ? t('common.days', { n: h / 24 }) : t('common.hours', { n: h })}</span>
              <span className="hour-option-p">{fmt(priceFor(h))}</span>
            </button>
          ))}
        </div>

        <div className="duration-stepper">
          <button
            onClick={() => (byDay ? setDays(days - 1) : setHours(clampHourMode(hours - 1)))}
            disabled={byDay ? days <= 1 : hours <= limits.min}
            aria-label={byDay ? t('order.lessDay') : t('order.lessHour')}><Minus size={20} /></button>
          <div className="duration-stepper-value">
            <strong>{byDay ? t('common.days', { n: days }) : t('common.hours', { n: hours })}</strong>
            {byDay && <span>{t('common.hours', { n: days * 24 })}</span>}
          </div>
          <button
            onClick={() => (byDay ? setDays(days + 1) : setHours(clampHourMode(hours + 1)))}
            disabled={byDay ? days >= maxDays : hours >= maxHourMode}
            aria-label={byDay ? t('order.moreDay') : t('order.moreHour')}><Plus size={20} /></button>
        </div>
        <div className="order-rate">
          {DAILY_RATE > 0
            ? t('order.rateWithDaily', { hourly: fmt(HOURLY_RATE), daily: fmt(DAILY_RATE) })
            : t('order.rate', { hourly: fmt(HOURLY_RATE) })}
        </div>
      </div>

      <div className="order-row-2">
        {noteBlock}
        <PromoBlock promo={promo} fmt={fmt} />
      </div>
    </>
  );

  const sendForm = (
    <>
      {!sendCellOk && (
        <div className="promo-msg warn send-cell-warn" role="alert">
          <AlertTriangle size={14} />
          <span>{t('send.cellDrone', { box: <strong>{t('common.boxN', { n: selectedBox?.boxNumber })}</strong> })}</span>
        </div>
      )}

      {/* Người nhận */}
      <div className="order-block send-receiver">
        <div className="order-block-title"><User size={16} /> {t('send.receiver')}</div>
        <div className="send-fields">
          <label className="send-field">
            <span>{t('send.phone')} <em>*</em></span>
            <input className={`input ${phoneErr ? 'invalid' : ''}`} type="tel" inputMode="tel" maxLength={12}
              value={rcvPhone} onChange={editReceiver(v => setRcvPhone(v.replace(/[^0-9+]/g, '')))}
              placeholder={t('send.phonePlaceholder')} />
            {phoneErr && <small className="send-field-err">{phoneErr}</small>}
          </label>
          <label className="send-field">
            <span>{t('send.email')} <em>*</em></span>
            <input className={`input ${emailErr ? 'invalid' : ''}`} type="email" inputMode="email" autoCapitalize="off"
              value={rcvEmail} onChange={editReceiver(v => setRcvEmail(v.replace(/\s/g, '')))}
              placeholder={t('send.emailPlaceholder')} />
            {emailErr && <small className="send-field-err">{emailErr}</small>}
          </label>
          <label className="send-field wide">
            <span>{t('send.name')} <span className="order-optional">{t('order.optional')}</span></span>
            <input className="input" value={rcvName} onChange={editReceiver(setRcvName)} maxLength={100}
              placeholder={t('send.namePlaceholder')} />
          </label>
        </div>
        {selfText ? (
          <div className="promo-msg error send-self" role="alert">
            <AlertTriangle size={14} />
            <span>{selfText}</span>
            <button className="btn btn-secondary send-self-switch" onClick={() => changeKind('RENTAL')}>
              <Package size={16} /> {t('send.switchToRental')}
            </button>
          </div>
        ) : (
          <div className="order-rate">{t('send.receiverHint')}</div>
        )}
      </div>

      {/* Thời gian giữ hàng */}
      <div className="order-block send-hours">
        <div className="order-block-title"><Clock size={16} /> {t('send.storage')}</div>
        <div className="hour-options">
          {sendCfg.quick.map(h => (
            <button key={h} className={`hour-option ${sendHours === h ? 'active' : ''}`} onClick={() => setSendHours(h)}>
              <span className="hour-option-h">{t('common.hours', { n: h })}</span>
              <span className="hour-option-p">{fmt(sendPriceFor(h))}</span>
            </button>
          ))}
        </div>
        <div className="order-rate">
          {t('send.feeNote', { fee: fmt(sendBaseFee), n: sendCfg.included })}
        </div>
      </div>

      <div className="order-row-2">
        {noteBlock}
        <PromoBlock promo={promo} fmt={fmt} />
      </div>
    </>
  );

  const receiverLabel = rcvName.trim() || (phoneOk ? rcvPhone.trim() : '—');

  return (
    <div className={`screen screen-order ${isSend ? 'order-send' : 'order-rental'}`}>
      <Header onBack={back} title={t(isSend ? 'send.title' : 'order.title')}>
        <OrderKindSwitch kind={orderKind} onChange={changeKind} />
      </Header>
      <div className="order-layout">
        <section className="order-form">
          {isSend ? sendForm : rentalForm}
        </section>

        <aside className="order-summary">
          <div className="order-summary-title">{t(isSend ? 'send.summary' : 'order.summary')}</div>
          {selectedBox && (
            <div className="order-summary-box">
              <div className="order-summary-box-icon">
                {isSend ? <Send size={22} /> : isXl ? <Luggage size={22} /> : <Package size={22} />}
              </div>
              <div>
                <div className="order-summary-box-no">{t('common.boxN', { n: selectedBox.boxNumber })}</div>
                <div className="order-summary-box-kind">{isXl ? t('common.kindXl') : t('common.kindStd')}</div>
              </div>
            </div>
          )}
          <div className="order-summary-rows">
            {isSend ? (
              <>
                <div className="receiver"><span>{t('send.receiver')}</span><strong>{receiverLabel}</strong></div>
                <div><span>{t('send.storage')}</span><strong>{t('common.hours', { n: sendHours })}</strong></div>
                <div><span>{t('send.fee')}</span><strong>{fmt(subtotal)}</strong></div>
              </>
            ) : (
              <>
                <div><span>{t('order.duration')}</span><strong>{byDay ? `${t('common.days', { n: days })} (${t('common.hours', { n: hours })})` : t('common.hours', { n: hours })}</strong></div>
                <div><span>{t('order.rentFee')}</span><strong>{fmt(subtotal)}</strong></div>
              </>
            )}
            {promo.applied && promo.discount > 0 && (
              <div className="discount"><span>{t('order.discount')}</span><strong>-{fmt(promo.discount)}</strong></div>
            )}
          </div>
          <div className="order-summary-total">
            <span>{t('order.total')}</span>
            <strong>{fmt(total)}</strong>
          </div>
          <p className="order-summary-note">{t(isSend ? 'send.codeNote' : 'order.startNote')}</p>
          {rentBlock && (
            <div className="boxes-block" data-block={rentBlock}><AlertTriangle size={16} /><span>{t(rentBlock)}</span></div>
          )}
          {isSend ? (
            <Btn onClick={handleCreate} loading={loading} disabled={!sendCellOk || isSelf || Boolean(rentBlock)}><Send size={18} /> {t('send.submit')}</Btn>
          ) : (
            <Btn onClick={handleCreate} loading={loading} disabled={Boolean(rentBlock)}><ShieldCheck size={18} /> {t('order.submit')}</Btn>
          )}
          {msg && <Msg type="error" text={msg} />}
        </aside>
      </div>
    </div>
  );
}




// ============================================
// PAYMENT (chỉ chuyển khoản VietQR qua SePay)
// ============================================
// Chỉ mở ô khi server báo đơn đã PAID (GET /api/orders/{id}/status → isPaid): client không bao giờ
// tự coi là đã trả. Mã lỗi theo payment-service (PaymentService.checkout).
const PAY_ERROR_KEYS = {
  PAYMENT_METHOD_DISABLED: 'pay.err.PAYMENT_METHOD_DISABLED',
  PAYMENT_METHOD_INVALID: 'pay.err.PAYMENT_METHOD_INVALID',
  ORDER_LOOKUP_FAILED: 'pay.err.ORDER_LOOKUP_FAILED',
};
const payErrorText = (res, fallback) => (PAY_ERROR_KEYS[res?.code] && tStatic(PAY_ERROR_KEYS[res.code])) || res?.message || fallback;

const SEPAY_POLL_MS = 3000;               // hỏi trạng thái đơn mỗi 3 s
const SEPAY_WAIT_MS = 10 * 60 * 1000;     // chờ chuyển khoản tối đa 10 phút (bấm "Kiểm tra lại" để chờ tiếp)
const SEPAY_RECHECK_MS = 2 * 60 * 1000;   // "Kiểm tra lại" chờ thêm 2 phút (đơn chưa bị máy chủ huỷ)
const SEPAY_EXPIRED_POLL_MS = 5000;       // hết giờ vẫn hỏi thưa hơn: chuyển khoản tới muộn / máy chủ huỷ đơn
// Máy chủ tự huỷ đơn chưa trả sau `app.order.auto-cancel-unpaid-minutes` phút (admin chỉnh 1–180, mặc định 15)
// và nhả ô. Kiosk đếm ngược theo đúng mốc đó (tính từ lúc vào màn trả tiền, ngay sau khi tạo đơn), không phải
// 10 phút cố định — admin đặt dưới 10 phút thì trước đây đơn đã huỷ mà kiosk vẫn hiện mã QR.
const AUTO_CANCEL_UNPAID_DEFAULT_MIN = 15;
const CANCELED_HOME_SEC = 30;

function PaymentScreen({ go, goHome, jwt, orderId, orderPin, orderCode, totalPrice, selectedBox, showSuccess, activeLockerId, pinContact, lockerInfo, doorWaitSec, finishSession, orderKind = 'RENTAL', sendReceiver }) {
  const { t, lang } = useT();
  const isSend = orderKind === 'SEND';
  const [loading, setLoading] = useState('');
  const [msg, setMsg] = useState('');
  const [sepay, setSepay] = useState(null);                // giao dịch VietQR đang chờ: { paymentId, referenceId, amount, qrImage, qrText, payLink }
  const [sepayPhase, setSepayPhase] = useState('waiting'); // waiting | paid | expired | failed
  const [sepayDeadline, setSepayDeadline] = useState(0);
  const [qrImgFailed, setQrImgFailed] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [paidConfirmed, setPaidConfirmed] = useState(false);
  const [dropOpened, setDropOpened] = useState(false);
  const aliveRef = useRef(true);
  const openAfterPaidRef = useRef(null);
  // Nút "Giả lập thanh toán" (test) — chỉ hiện khi admin bật app.payment.simulation-enabled.
  const [simEnabled, setSimEnabled] = useState(false);
  const [simAmount, setSimAmount] = useState('');
  const [simulating, setSimulating] = useState(false);
  // Hạn trả tiền của đơn theo mốc tự huỷ của máy chủ; "Kiểm tra lại" thì chờ thêm (`rechecked`).
  const enteredAtRef = useRef(Date.now());
  const [autoCancelMin, setAutoCancelMin] = useState(AUTO_CANCEL_UNPAID_DEFAULT_MIN);
  const [rechecked, setRechecked] = useState(false);

  useEffect(() => {
    let alive = true;
    api.getPublicSettings('order')
      .then(res => {
        const v = Number(res?.data?.['app.order.auto-cancel-unpaid-minutes']);
        if (alive && res?.success && Number.isFinite(v) && v > 0) setAutoCancelMin(v);
      })
      .catch(() => {});
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    let alive = true;
    api.getPublicSettings('payment')
      .then(res => { if (alive) setSimEnabled(res?.data?.['app.payment.simulation-enabled'] === true); })
      .catch(() => {});
    return () => { alive = false; };
  }, []);

  // Khách rời màn (về trang chủ) giữa chừng thì không mở ô cho người đã đi.
  useEffect(() => {
    aliveRef.current = true;
    return () => { aliveRef.current = false; };
  }, []);

  const fmt = (p) => formatMoney(p, lang);

  // Thanh toán được ghi nhận bất đồng bộ (qua sự kiện payment → order), nên phải đợi đơn
  // thật sự PAID rồi mới mở ô — backend từ chối mở ô bỏ hàng khi đơn chưa thanh toán.
  const waitUntilPaid = async (timeoutMs = 15000) => {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline && aliveRef.current) {
      try {
        const res = await api.getOrderStatus(orderId, jwt);
        if (res.success && res.data?.isPaid) return true;
      } catch { /* thử lại */ }
      await new Promise(resolve => setTimeout(resolve, 1500));
    }
    return false;
  };

  // Mở ô để bỏ đồ; xác nhận "đã bỏ đồ" là bước riêng sau khi khách đặt đồ vào.
  const openForDrop = async () => {
    if (!aliveRef.current) return;
    const res = await api.unlockBox(activeLockerId, orderPin, selectedBox?.boxId, 'DROP_OFF');
    if (res.success && res.data?.accepted) {
      setDropOpened(true);
    } else {
      setMsg(res.data?.message || res.message || t('pay.openError'));
    }
  };

  // Server đã báo PAID: sang bước mở ô (mở lỗi thì còn nút "Mở ô tủ" để thử lại, không trả lại lần nữa).
  const openAfterPaid = async () => {
    if (!aliveRef.current) return;
    setPaidConfirmed(true);
    setLoading('open'); setMsg('');
    try {
      await openForDrop();
    } catch { setMsg(t('common.netError')); }
    setLoading('');
  };
  openAfterPaidRef.current = openAfterPaid;

  // Sau checkout (hoặc khi server báo đơn đã được trả trước đó): đợi server ghi nhận PAID rồi mới mở ô.
  const openWhenServerPaid = async () => {
    if (await waitUntilPaid()) {
      await openAfterPaid();
    } else if (aliveRef.current) {
      setMsg(t('pay.notPaidYet'));
    }
  };

  const startSepay = async () => {
    setLoading('SEPAY'); setMsg('');
    try {
      const res = await api.checkoutSepay(jwt, orderId);
      if (res.success && res.data) {
        const d = res.data;
        // qrCodeUrl thường là link ảnh VietQR; nếu server chỉ trả chuỗi QR thì tự vẽ bằng qrcode.react.
        const qr = typeof d.qrCodeUrl === 'string' ? d.qrCodeUrl.trim() : '';
        const qrIsImage = /^https?:\/\//i.test(qr);
        const next = {
          paymentId: d.id,
          referenceId: d.referenceId || '',
          amount: Number(d.amount ?? totalPrice) || 0,
          qrImage: qrIsImage ? qr : '',
          qrText: qrIsImage ? '' : qr,
          payLink: typeof d.paymentUrl === 'string' ? d.paymentUrl : '',
        };
        if (!next.qrImage && !next.qrText && !next.payLink) {
          setMsg(t('pay.qrFailOther'));
        } else {
          setQrImgFailed(false);
          setSepayPhase('waiting');
          setSepayDeadline(Date.now() + SEPAY_WAIT_MS);
          setNow(Date.now());
          setSepay(next);
        }
      } else if (res.code === 'ORDER_ALREADY_PAID') {
        await openWhenServerPaid();
      } else {
        setMsg(payErrorText(res, t('pay.qrFail')));
      }
    } catch { setMsg(t('common.netError')); }
    setLoading('');
  };

  // Chỉ có một cách trả (SePay) ⇒ vào màn là tạo mã VietQR ngay, đúng một lần (StrictMode chạy effect hai lần).
  const autoStartedRef = useRef(false);
  useEffect(() => {
    if (autoStartedRef.current) return;
    autoStartedRef.current = true;
    startSepay();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const [canceling, setCanceling] = useState(false);

  // Khách bấm Hủy hoặc Back: hủy đơn trên backend để giải phóng ô ngay lập tức
  const handleCancelPayment = async () => {
    if (canceling) return;
    setCanceling(true);
    if (orderId) {
      try {
        await api.cancelOrder(jwt, orderId);
        console.log('%c[PAYMENT] Canceled unpaid order and released box:', 'color:#f87171', orderId);
      } catch (err) {
        console.error('Failed to cancel order on exit:', err);
      }
    }
    setCanceling(false);
    goHome();
  };

  // Coi như vừa nhận `simAmount` đồng (trống = đủ số) cho giao dịch này; vòng hỏi trạng thái tự mở ô khi PAID.
  const simulateSepay = async () => {
    if (!sepay?.paymentId || simulating) return;
    setSimulating(true); setMsg('');
    try {
      const amount = Number(simAmount) > 0 ? Number(simAmount) : undefined;
      const res = await api.simulatePayment(jwt, { paymentId: sepay.paymentId, amount });
      if (!res?.success) setMsg(payErrorText(res, t('pay.simFail')));
    } catch { setMsg(t('common.netError')); }
    setSimulating(false);
  };

  const recheckSepay = () => {
    setMsg('');
    setRechecked(true);
    setSepayDeadline(Date.now() + SEPAY_RECHECK_MS);
    setNow(Date.now());
    setSepayPhase('waiting');
  };

  // Hạn chờ đang áp: lần đầu = sớm hơn giữa 10 phút và mốc máy chủ tự huỷ đơn; sau "Kiểm tra lại" = hạn mới.
  const orderExpiresAt = enteredAtRef.current + autoCancelMin * 60 * 1000;
  const waitUntil = rechecked ? sepayDeadline : Math.min(sepayDeadline, orderExpiresAt);

  // Hỏi tuần tự (xong lượt này mới hẹn lượt sau). Đơn PAID ⇒ mở ô; giao dịch FAILED (chuyển thiếu tiền) ⇒ báo lỗi;
  // đơn đã bị huỷ (máy chủ tự huỷ vì quá hạn trả, hoặc huỷ từ app) ⇒ dừng, thôi hiện mã QR. Hết giờ chờ vẫn hỏi
  // thưa hơn để bắt chuyển khoản tới muộn hoặc lúc máy chủ huỷ đơn.
  useEffect(() => {
    if (!sepay || (sepayPhase !== 'waiting' && sepayPhase !== 'expired')) return undefined;
    const every = sepayPhase === 'waiting' ? SEPAY_POLL_MS : SEPAY_EXPIRED_POLL_MS;
    let alive = true;
    let timer = null;
    const tick = async () => {
      let paid = false;
      let failed = false;
      let canceled = false;
      try {
        const st = await api.getOrderStatus(orderId, jwt);
        paid = Boolean(st?.success && st.data?.isPaid);
        canceled = !paid && Boolean(st?.success) && ['CANCELED', 'CANCELLED'].includes(String(st.data?.status || '').toUpperCase());
        if (!paid && !canceled && sepay.paymentId != null) {
          const p = await api.getPayment(jwt, sepay.paymentId);
          failed = Boolean(p?.success) && String(p.data?.status || '').toUpperCase() === 'FAILED';
        }
      } catch { /* mạng chập chờn: hỏi lại lượt sau */ }
      if (!alive) return;
      if (paid) { setSepayPhase('paid'); openAfterPaidRef.current?.(); return; }
      if (canceled) { setSepayPhase('canceled'); return; }
      if (failed) { setSepayPhase('failed'); return; }
      if (sepayPhase === 'waiting' && Date.now() >= waitUntil) { setSepayPhase('expired'); return; }
      timer = setTimeout(tick, every);
    };
    timer = setTimeout(tick, every);
    return () => { alive = false; clearTimeout(timer); };
  }, [sepay, sepayPhase, waitUntil, orderId, jwt]);

  // Đơn đã huỷ: khách có thể đã bỏ đi ⇒ tự về màn chính sau CANCELED_HOME_SEC giây.
  useEffect(() => {
    if (sepayPhase !== 'canceled') return undefined;
    const id = setTimeout(() => { closeDialog(); goHome(); }, CANCELED_HOME_SEC * 1000);
    return () => clearTimeout(id);
  }, [sepayPhase, goHome]);

  useEffect(() => {
    if (!sepay || sepayPhase !== 'waiting') return undefined;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [sepay, sepayPhase]);

  const boxNo = selectedBox?.boxNumber;

  if (dropOpened) {
    // Đơn gửi: màn hoàn tất chỉ có mã đơn + người nhận — không có mã (mã lấy hàng chỉ người nhận có).
    return (
      <AfterOpenPanel
        nextStep="CONFIRM_DROP"
        accessCode={orderPin}
        lockerId={activeLockerId}
        boxLabel={boxNo}
        showSuccess={showSuccess}
        goHome={goHome}
        pinNotice={isSend
          ? <SendDropNotice receiverEmail={sendReceiver?.email} compact />
          : <PinNotice pin={orderPin} contact={pinContact} compact />}
        successExtra={isSend
          ? { orderCode, receiver: maskEmail(sendReceiver?.email) }
          : { orderCode, orderPin, pinContact }}
        dropDoneMessage={isSend
          ? t('send.dropDone', { email: maskEmail(sendReceiver?.email) || t('send.receiverShort') })
          : t('pay.dropDone')}
        lockerInfo={lockerInfo}
        doorWaitSec={doorWaitSec}
        onIdle={finishSession} />
    );
  }

  if (paidConfirmed) {
    return (
      <div className="screen">
        <Header onBack={goHome} title={t('pay.title')} />
        <div style={{ maxWidth: 450, margin: '0 auto', width: '100%', display: 'flex', flexDirection: 'column', gap: 12 }}>
          <Msg type="success" text={t('pay.received', { order: orderCode || `#${orderId}` })} />
          {isSend
            ? <SendDropNotice receiverEmail={sendReceiver?.email} />
            : <PinNotice pin={orderPin} contact={pinContact} />}
          {loading === 'open' ? (
            <p className="polling-status" style={{ justifyContent: 'center', fontSize: 14 }}>
              <Loader2 size={16} style={{ animation: 'spin 0.6s linear infinite' }} />{t('pay.opening', { n: boxNo })}
            </p>
          ) : (
            <Btn onClick={openAfterPaid}><Unlock size={18} /> {t('pay.openBox', { n: boxNo })}</Btn>
          )}
          {msg && <Msg type="error" text={msg} />}
        </div>
      </div>
    );
  }

  if (sepay) {
    const left = Math.max(0, Math.ceil((waitUntil - now) / 1000));
    const canceled = sepayPhase === 'canceled';
    const mmss = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
    const showImage = Boolean(sepay.qrImage) && !qrImgFailed;
    const qrValue = showImage ? '' : (sepay.qrText || sepay.payLink);
    const viaLink = !showImage && !sepay.qrText && Boolean(sepay.payLink);

    return (
      <div className="screen">
        <Header onBack={canceled ? goHome : handleCancelPayment} title={t('pay.vietqr')} />
        <div className="vietqr-pay">
          <div className={`vietqr-code ${!canceled && (showImage || qrValue) ? '' : 'idle'}`}>
            {canceled ? (
              <><XCircle size={48} /><span>{t('pay.canceledQr')}</span></>
            ) : showImage ? (
              <img src={sepay.qrImage} alt={t('pay.qrAlt')} onError={() => setQrImgFailed(true)} />
            ) : qrValue ? (
              <QRCodeSVG value={qrValue} size={220} level="M" marginSize={2} />
            ) : (
              <><QrCode size={48} /><span>{t('pay.qrLoadFail')}</span></>
            )}
          </div>

          <div className="vietqr-info">
            <h3>{viaLink ? t('pay.scanLink') : t('pay.scanBank')}</h3>
            <div className="vietqr-field">
              <span>{t('pay.amount')}</span>
              <strong>{fmt(sepay.amount)}</strong>
            </div>
            {sepay.referenceId && (
              <div className="vietqr-field">
                <span>{t('pay.reference')}</span>
                <code>{sepay.referenceId}</code>
              </div>
            )}
            {!canceled && (
              <p className="vietqr-note">
                {t('pay.keepNote', { n: boxNo })}
              </p>
            )}

            {sepayPhase === 'waiting' && (
              <>
                <div className={`qr-login-timer ${left <= 60 ? 'warn' : ''}`}>
                  <Clock size={16} /> {t('pay.timeLeft', { time: <strong>{mmss}</strong> })}
                </div>
                <p className="polling-status"><Loader2 size={14} style={{ animation: 'spin 0.6s linear infinite' }} />{t('pay.waiting')}</p>
              </>
            )}
            {sepayPhase === 'paid' && (
              <p className="polling-status"><Loader2 size={14} style={{ animation: 'spin 0.6s linear infinite' }} />{t('pay.paidOpening')}</p>
            )}
            {sepayPhase === 'expired' && <Msg type="error" text={t('pay.expired')} />}
            {sepayPhase === 'failed' && <Msg type="error" text={t('pay.failed')} />}
            {canceled && <Msg type="error" text={t('pay.canceled')} />}
            {msg && <Msg type="error" text={msg} />}

            {simEnabled && sepay.paymentId != null && sepayPhase === 'waiting' && (
              <div className="vietqr-simulate">
                <input
                  type="number"
                  inputMode="numeric"
                  min="1"
                  placeholder={String(sepay.amount)}
                  value={simAmount}
                  onChange={e => setSimAmount(e.target.value)}
                  aria-label={t('pay.simAmount')}
                />
                <Btn variant="outline" onClick={simulateSepay} loading={simulating}>
                  <FlaskConical size={18} /> {t('pay.simulate')}
                </Btn>
              </div>
            )}

            <div className="vietqr-actions">
              {sepayPhase === 'expired' && <Btn onClick={recheckSepay}><RefreshCw size={18} /> {t('pay.recheck')}</Btn>}
              {canceled
                ? <Btn onClick={goHome}><Home size={18} /> {t('pay.backHome')}</Btn>
                : <Btn variant="secondary" onClick={handleCancelPayment} disabled={sepayPhase === 'paid'} loading={canceling}><X size={18} /> {t('pay.cancelRelease')}</Btn>}
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="screen">
      <Header onBack={handleCancelPayment} title={t('pay.title')} />
      <div style={{ maxWidth: 500, margin: '0 auto', width: '100%' }}>
        <div className="payment-3d-hero">
          <img src={mobilePay3d} alt="Payment" className="payment-3d-img" />
          <div>
            <h3 style={{ fontSize: 16, fontWeight: 800, margin: '0 0 4px 0', color: 'var(--text-primary)' }}>
              {t('pay.confirmTitle')}
            </h3>
            <p style={{ fontSize: 13, color: 'var(--text-secondary)', margin: 0 }}>
              {t('pay.confirmSub', { box: <strong>#{boxNo}</strong> })}
            </p>
          </div>
        </div>

        <div className="order-sum" style={{ marginBottom: 20 }}>
          <div className="order-row"><ClipboardList size={16} /> {t('pay.orderCode', { code: <strong>{orderCode}</strong> })}</div>
          <div className="order-row"><KeyRound size={16} /> {t('pay.backupPin', { pin: <strong>{orderPin}</strong> })}</div>
          <div className="order-row"><CreditCard size={16} /> {t('pay.fee', { fee: <strong style={{ color: 'var(--accent)', fontSize: 16 }}>{fmt(totalPrice)}</strong> })}</div>
          {selectedBox && <div className="order-row"><Package size={16} /> {t('pay.assignedBox', { box: <strong>#{selectedBox.boxNumber}</strong> })}</div>}
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {/* Màn tự tạo mã VietQR khi mở; nút này để tạo lại khi lần tạo trước lỗi. */}
          <Btn onClick={startSepay} loading={loading === 'SEPAY'} disabled={!!loading}>
            <QrCode size={18} /> {t('pay.vietqr')}
          </Btn>
          <Btn variant="outline" onClick={handleCancelPayment} loading={canceling} style={{ borderColor: '#ef4444', color: '#ef4444' }}>
            <X size={18} /> {t('pay.cancelBooking')}
          </Btn>
        </div>
        {msg && <Msg type="error" text={msg} />}
      </div>
    </div>
  );
}

// ============================================
// SAU KHI Ô MỞ BẰNG MÃ
// ============================================
// Backend trả `nextStep` khi mở ô: CONFIRM_DROP (vừa mở để bỏ hàng — hỏi đã bỏ xong chưa),
// RENTAL_ACCESS (ô đang thuê — dùng tiếp hay kết thúc thuê). Hai thao tác này chỉ dùng mã,
// backend chấp nhận vì ô của đơn vừa được mở thành công.
// Theo dõi màn "Ô đã mở": cửa ô (theo sơ đồ tủ tải lại mỗi 3 giây ở màn gốc; ô chưa từng báo cảm biến thì bỏ
// qua) và thời gian không ai chạm màn hình. Hết giờ ⇒ onTimeout(). Trả { door, left } để vẽ nhắc cửa + đếm ngược.
function useAfterOpenWatch({ lockerInfo, boxLabel, doorWaitSec, paused, onTimeout }) {
  const [door, setDoor] = useState(null);
  const [left, setLeft] = useState(AFTER_OPEN_IDLE_SEC);
  const doorRef = useRef(null);
  const leftRef = useRef(AFTER_OPEN_IDLE_SEC);
  const openSecRef = useRef(0);
  const pausedRef = useRef(paused);
  const timeoutRef = useRef(onTimeout);
  pausedRef.current = paused;
  timeoutRef.current = onTimeout;
  const setLeftTo = useCallback((n) => { leftRef.current = n; setLeft(n); }, []);

  const cell = lockerInfo?.boxes?.find(c => String(c.boxNumber) === String(boxLabel));
  const known = Boolean(cell?.hwState);
  const open = cell?.doorOpen === true;
  useEffect(() => {
    if (!known) return;
    const prev = doorRef.current;
    if (open && prev !== 'open' && prev !== 'timeout') {
      doorRef.current = 'open';
      openSecRef.current = 0;
      setDoor('open');
      beepDoor();
    } else if (!open && (prev === 'open' || prev === 'timeout')) {
      // Cửa đã đóng: khách lấy / cất đồ xong, có thể đã bỏ đi ⇒ rút ngắn còn AUTO_HOME_SEC.
      doorRef.current = 'closed';
      setDoor('closed');
      setLeftTo(Math.min(leftRef.current, AUTO_HOME_SEC));
    }
  }, [known, open, setLeftTo]);

  // Chạm / gõ phím ⇒ khách còn đứng đó: đếm lại từ đầu.
  useEffect(() => {
    const touch = () => {
      const base = doorRef.current === 'closed' || doorRef.current === 'timeout' ? AUTO_HOME_SEC : AFTER_OPEN_IDLE_SEC;
      if (leftRef.current < base) setLeftTo(base);
    };
    window.addEventListener('pointerdown', touch);
    window.addEventListener('keydown', touch);
    return () => {
      window.removeEventListener('pointerdown', touch);
      window.removeEventListener('keydown', touch);
    };
  }, [setLeftTo]);

  useEffect(() => {
    const id = setInterval(() => {
      // Cửa còn mở ⇒ không tự về, bíp nhắc; quá mốc admin (máy chủ đã báo KTV) ⇒ thôi giữ màn.
      if (doorRef.current === 'open') {
        openSecRef.current += 1;
        if (openSecRef.current % DOOR_BEEP_EVERY_SEC === 0) beepDoor();
        if (openSecRef.current >= doorWaitSec) {
          doorRef.current = 'timeout';
          setDoor('timeout');
          setLeftTo(AUTO_HOME_SEC);
        }
        return;
      }
      if (pausedRef.current || leftRef.current <= 0) return;
      setLeftTo(leftRef.current - 1);
      if (leftRef.current <= 0) timeoutRef.current?.();
    }, 1000);
    return () => clearInterval(id);
  }, [doorWaitSec, setLeftTo]);

  return { door, left };
}

function AfterOpenPanel({ nextStep, accessCode, lockerId, boxLabel, showSuccess, goHome, dropDoneMessage, pinNotice, successExtra, lockerInfo, doorWaitSec = DOOR_WAIT_DEFAULT_SEC, onIdle }) {
  const { t } = useT();
  const [loading, setLoading] = useState('');
  const [msg, setMsg] = useState('');
  const { door, left } = useAfterOpenWatch({
    lockerInfo, boxLabel, doorWaitSec, paused: Boolean(loading),
    onTimeout: () => { closeDialog(); (onIdle || goHome)(); },
  });
  const autoHome = (
    <p className="countdown">
      {door === 'open'
        ? t('doorWatch.waiting')
        : t(nextStep === 'CONFIRM_DROP' ? 'after.autoHomeDrop' : 'after.autoHomeRental',
          { n: <strong>{left}</strong>, count: left })}
    </p>
  );

  const run = async (key, action, title, message, extra = null) => {
    setLoading(key); setMsg('');
    try {
      const res = await action(lockerId, accessCode);
      if (res.success && res.data?.accepted) {
        showSuccess(title, message || res.data.message, { boxNumber: boxLabel, watchDoor: true, ...extra });
      } else {
        setMsg(res.data?.message || res.message || t('after.fail'));
      }
    } catch {
      setMsg(t('common.serverError'));
    }
    setLoading('');
  };

  const panel = { maxWidth: 450, margin: '0 auto', width: '100%', display: 'flex', flexDirection: 'column', gap: 12 };

  if (nextStep === 'CONFIRM_DROP') {
    return (
      <div className="screen">
        <Header onBack={goHome} title={t('after.title', { n: boxLabel })} />
        <p className="subtitle" style={{ textAlign: 'center' }}>
          {t('after.dropHint', { close: <strong>{t('after.dropHintClose')}</strong> })}
        </p>
        <div style={panel}>
          <DoorAlert state={door} n={boxLabel} />
          {pinNotice}
          <Btn onClick={() => run('drop', api.confirmDropWithCode, t('after.dropped'), dropDoneMessage, successExtra)} loading={loading === 'drop'}>
            <CheckCircle size={18} /> {t('after.dropDone')}
          </Btn>
          <Btn variant="secondary" onClick={goHome} disabled={!!loading}>
            {t('after.later')}
          </Btn>
          {msg && <Msg type="error" text={msg} />}
          {autoHome}
        </div>
      </div>
    );
  }

  // RENTAL_ACCESS: mở ô KHÔNG kết thúc thuê (backend chỉ kết thúc qua end-rental-with-code). Trước đây nút
  // chính là "Đóng cửa, tiếp tục thuê" (icon ổ khoá, tiêu đề "Đã mở khóa!") — khách tới lấy đồ bấm nút to
  // nhất, đơn nằm lại STORING. Giờ nút chính là kết thúc thuê, có hỏi lại; nút giữ thuê nói rõ đơn chưa xong.
  const endRental = async () => {
    if (!(await ask(t('after.endAsk'), {
      tone: 'warn', title: t('end.title'), confirmText: t('end.confirm'), cancelText: t('end.cancel'),
    }))) return;
    run('end', api.endRentalWithCode, t('after.ended'), t('after.endedMsg'));
  };

  return (
    <div className="screen">
      <Header onBack={goHome} title={t('after.title', { n: boxLabel })} />
      <p className="subtitle" style={{ textAlign: 'center' }}>
        {t('after.rentalHint', { end: <strong>{t('after.rentalHintEnd')}</strong> })}
      </p>
      <div style={panel}>
        <DoorAlert state={door} n={boxLabel} />
        <Btn onClick={endRental} loading={loading === 'end'}>
          <LogOut size={18} /> {t('after.endBtn')}
        </Btn>
        <Btn
          variant="secondary"
          onClick={() => showSuccess(
            t('after.stillTitle'),
            t('after.stillMsg'),
            { boxNumber: boxLabel, watchDoor: true },
          )}
          disabled={!!loading}>
          <Unlock size={18} /> {t('after.keepBtn')}
        </Btn>
        {msg && <Msg type="error" text={msg} />}
        {autoHome}
      </div>
    </div>
  );
}

const needsFollowUp = (nextStep) => nextStep === 'CONFIRM_DROP' || nextStep === 'RENTAL_ACCESS';

// ============================================
// REPORT (báo ô tủ hư)
// ============================================
// Khoá i18n của các lý do. Phiếu gửi lên server luôn bằng tiếng Việt (KTV/admin đọc cùng một kiểu câu như
// trước), dù khách đang xem tiếng Anh; chỉ phần "Mô tả thêm" là chữ khách tự gõ.
const REPORT_REASONS = [
  'report.reason.doorWontOpen',
  'report.reason.doorWontLock',
  'report.reason.damaged',
  'report.reason.dirty',
  'report.reason.screen',
  'report.reason.other',
];
const WHOLE_LOCKER = 'LOCKER';

function ReportScreen({ goHome, jwt, userName, lockerInfo, activeLockerId, initialBoxId, realtimeSeq, showSuccess }) {
  const { t } = useT();
  const [boxes, setBoxes] = useState([]);
  const [target, setTarget] = useState(initialBoxId ?? null);   // boxId | WHOLE_LOCKER | null
  const [reason, setReason] = useState('');   // khoá trong REPORT_REASONS
  const [detail, setDetail] = useState('');
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [msg, setMsg] = useState('');

  // Tải sơ đồ khi vào màn rồi cập nhật mỗi BOX_REFRESH_MS (trước chỉ tải một lần: ô vừa được KTV đưa vào bảo
  // trì vẫn chọn được, ô vừa có người báo vẫn hiện như chưa báo). Lượt định kỳ lỗi thì giữ sơ đồ, không báo lỗi.
  useEffect(() => {
    let alive = true;
    const load = (silent) => api.getLockerLayout(activeLockerId)
      .then(res => {
        if (!alive) return;
        if (res.success && Array.isArray(res.data?.cells)) {
          setBoxes(res.data.cells.map(c => ({ ...c, boxId: c.id ?? c.boxId })));
        } else if (!silent) setMsg(res.message || t('report.loadError'));
      })
      .catch(() => { if (alive && !silent) setMsg(t('report.net')); })
      .finally(() => { if (alive && !silent) setLoading(false); });
    load(false);
    const id = setInterval(() => load(true), BOX_REFRESH_MS);
    return () => { alive = false; clearInterval(id); };
  }, [activeLockerId]);

  useEffect(() => {
    if (!realtimeSeq || !activeLockerId) return undefined;
    let alive = true;
    api.getLockerLayout(activeLockerId)
      .then(res => {
        if (alive && res.success && Array.isArray(res.data?.cells)) {
          setBoxes(res.data.cells.map(c => ({ ...c, boxId: c.id ?? c.boxId })));
        }
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [realtimeSeq, activeLockerId]);

  const layout = boxPlacement(boxes);
  const ordered = layout ? boxes : [...boxes].sort((a, b) => (a.boxNumber ?? 0) - (b.boxNumber ?? 0));
  const targetBox = target && target !== WHOLE_LOCKER ? boxes.find(b => b.boxId === target) : null;
  const targetBlocked = Boolean(targetBox && reportBoxStatus(targetBox).blocked);

  // Ô đang chọn đang bảo trì (mở màn kèm sẵn ô đó, hoặc KTV vừa đưa ô vào bảo trì) ⇒ bỏ chọn và báo, để khách
  // chọn ô khác.
  useEffect(() => {
    if (!targetBlocked) return;
    setMsg(t('report.underMaintenance', { box: t('common.boxN', { n: targetBox.boxNumber }) }));
    setTarget(null);
  }, [targetBlocked]); // eslint-disable-line react-hooks/exhaustive-deps

  const pickBox = (box, st) => {
    if (st.blocked) {
      setMsg(t('report.underMaintenance', { box: t('common.boxN', { n: box.boxNumber }) }));
      return;
    }
    setMsg('');
    setTarget(box.boxId);
  };
  const whereIn = (lang) => (target === WHOLE_LOCKER
    ? translate(lang, 'report.whole')
    : targetBox ? translate(lang, 'common.boxN', { n: targetBox.boxNumber }) : null);
  const where = target === WHOLE_LOCKER ? t('report.whole') : targetBox ? t('common.boxN', { n: targetBox.boxNumber }) : null;
  const canSend = Boolean(target && reason) && !targetBlocked && !sending;

  const submit = async () => {
    if (!canSend) return;
    setSending(true); setMsg('');
    try {
      const note = detail.trim();
      const reasonVi = translate('vi', reason);
      const res = await api.reportLocker(jwt, activeLockerId, {
        title: `${whereIn('vi')}: ${reasonVi}`,
        description: note || reasonVi,
        ...(targetBox ? { boxId: targetBox.boxId } : {}),
      });
      if (res.success && res.data) {
        showSuccess(t('report.sent'), t('report.sentMsg'), {
          reportCode: res.data.id != null ? `RPT-${res.data.id}` : '',
          boxNumber: targetBox?.boxNumber,
          boxLabel: t('report.boxLabel'),
        });
      } else {
        setMsg(res.data?.message || res.message || t('report.sendFail'));
      }
    } catch {
      setMsg(t('common.netRetry'));
    }
    setSending(false);
  };

  return (
    <div className="screen screen-boxes">
      <Header onBack={goHome} title={t('report.title')} />
      <div className="boxes-layout">
        <aside className="boxes-side">
          {userName && <div className="user-chip"><User size={15} /><span>{userName}</span></div>}

          <div className="report-step-title"><span>1</span> {t('report.step1')}</div>

          <div className="report-step">
            <div className="report-step-title"><span>2</span> {t('report.step2')}</div>
            <div className="report-reasons">
              {REPORT_REASONS.map(r => (
                <button key={r} className={`report-reason ${reason === r ? 'active' : ''}`} onClick={() => setReason(r)}>{t(r)}</button>
              ))}
            </div>
            {/* input (không phải textarea): bàn phím ảo của kiosk chỉ nhận <input> */}
            <input className="input report-detail" type="text" maxLength={500} value={detail}
              onChange={e => setDetail(e.target.value)} placeholder={t('report.detail')} />
          </div>

          <div className={`box-picked ${where ? 'on' : ''}`}>
            {where
              ? <><AlertTriangle size={18} /><span>{t(reason ? 'report.pickedReason' : 'report.pickedNoReason', {
                where: <strong>{where}</strong>,
                reason: reason ? t(reason) : '',
              })}</span></>
              : <span>{t('report.hint', { whole: <strong>{t('report.wholeBtn')}</strong> })}</span>}
          </div>
          {msg && <Msg type="error" text={msg} />}
          <Btn onClick={submit} loading={sending} disabled={!canSend}><Send size={18} /> {t('report.send')}</Btn>
        </aside>

        <section className="boxes-main">
          <div className="report-locker">
            <span><MapPin size={15} color="var(--accent)" /> {lockerInfo ? `${lockerInfo.storeName || lockerInfo.name} · ${lockerInfo.code}` : t('report.diagram')}</span>
            <button className={`report-whole ${target === WHOLE_LOCKER ? 'active' : ''}`} onClick={() => setTarget(WHOLE_LOCKER)}>
              <Lock size={15} /> {t('report.wholeBtn')}
            </button>
          </div>
          {loading && <p className="boxes-loading"><Loader2 size={20} style={{ animation: 'spin 0.6s linear infinite' }} />{t('common.loading')}</p>}
          <Cabinet layout={layout}>
            {ordered.map(box => {
              const st = reportBoxStatus(box);
              const sel = target === box.boxId;
              return (
                <button key={box.boxId} style={layout?.place.get(box.boxId)}
                  className={`box-item report-box ${sel ? 'selected' : ''} ${st.cls || ''}`}
                  aria-disabled={st.blocked ? true : undefined}
                  onClick={() => pickBox(box, st)}>
                  <DoorFace box={box} selected={sel}
                    statusText={sel ? t('report.status.selected') : t(st.key)} />
                </button>
              );
            })}
          </Cabinet>
        </section>
      </div>
    </div>
  );
}

// ============================================
// STAFF
// ============================================
// ============================================
// TRẢ PHÍ QUÁ HẠN TẠI KIOSK (F2-G19)
// ============================================
// Mã lấy hàng đúng nhưng đơn quá hạn còn nợ phụ phí: trả bằng VietQR ngay tại tủ, không cần đăng nhập. Quyền đến
// từ chính mã (máy chủ kiểm mã của đơn ở đúng tủ này, có chống dò mã); số tiền do máy chủ tính từ đơn. Phí được
// ghi nhận (chuyển khoản tại đây, hoặc người gửi / người nhận trả trên app) ⇒ `onPaid` nhập lại mã để mở ô.
function OverduePayPanel({ lockerId, accessCode, onPaid, onBack }) {
  const { t, lang } = useT();
  const [pay, setPay] = useState(null);          // { amount, overtimeFee, orderCode, referenceId, qrImage, qrText, payLink }
  const [phase, setPhase] = useState('loading'); // loading | waiting | expired | paid | stopped | error
  const [msg, setMsg] = useState('');
  const [deadline, setDeadline] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const [qrImgFailed, setQrImgFailed] = useState(false);
  const [simEnabled, setSimEnabled] = useState(false);
  const [simulating, setSimulating] = useState(false);
  const paidRef = useRef(false);

  const fmt = (p) => formatMoney(p, lang);

  const finish = () => {
    if (paidRef.current) return;
    paidRef.current = true;
    setPhase('paid');
    setTimeout(() => onPaid(), 800);
  };

  const start = async () => {
    setPhase('loading'); setMsg('');
    try {
      const res = await api.overdueFeeCheckout(lockerId, accessCode);
      const d = res?.data;
      if (res?.success && d?.accepted && d.paid) { finish(); return; }
      if (res?.success && d?.accepted) {
        const qr = typeof d.qrCodeUrl === 'string' ? d.qrCodeUrl.trim() : '';
        const qrIsImage = /^https?:\/\//i.test(qr);
        const next = {
          amount: Number(d.amount) || 0,
          overtimeFee: Number(d.overtimeFee) || 0,
          orderCode: d.orderCode || '',
          referenceId: d.referenceId || '',
          qrImage: qrIsImage ? qr : '',
          qrText: qrIsImage ? '' : qr,
          payLink: typeof d.paymentUrl === 'string' ? d.paymentUrl : '',
        };
        if (!next.qrImage && !next.qrText && !next.payLink) {
          setPhase('error'); setMsg(t('pay.qrFailOther'));
          return;
        }
        setQrImgFailed(false);
        setPay(next);
        setDeadline(Date.now() + SEPAY_WAIT_MS);
        setNow(Date.now());
        setPhase('waiting');
        return;
      }
      setPhase('error');
      setMsg(d?.message || res?.message || t('overdue.failed'));
    } catch {
      setPhase('error');
      setMsg(t('common.netError'));
    }
  };

  // Vào màn là tạo mã VietQR ngay, đúng một lần (StrictMode chạy effect hai lần).
  const startedRef = useRef(false);
  useEffect(() => {
    if (startedRef.current) return;
    startedRef.current = true;
    start();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    let alive = true;
    api.getPublicSettings('payment')
      .then(res => { if (alive) setSimEnabled(res?.data?.['app.payment.simulation-enabled'] === true); })
      .catch(() => {});
    return () => { alive = false; };
  }, []);

  // Hỏi tuần tự: phí đã được trả ⇒ mở ô; đơn vướng việc khác (ô chờ KTV…) ⇒ dừng và báo; hết giờ chờ vẫn hỏi thưa
  // hơn để bắt chuyển khoản tới muộn.
  useEffect(() => {
    if (!pay || (phase !== 'waiting' && phase !== 'expired')) return undefined;
    const every = phase === 'waiting' ? SEPAY_POLL_MS : SEPAY_EXPIRED_POLL_MS;
    let alive = true;
    let timer = null;
    const tick = async () => {
      let res = null;
      try { res = await api.overdueFeeStatus(lockerId, accessCode); } catch { /* hỏi lại lượt sau */ }
      if (!alive) return;
      const d = res?.data;
      if (res?.success && d?.accepted && d.paid) { finish(); return; }
      if (res?.success && d?.accepted && d.reasonCode && d.reasonCode !== 'OVERTIME_FEE_UNPAID') {
        setPhase('stopped'); setMsg(d.message || t('staff.invalidOrExpired'));
        return;
      }
      if (phase === 'waiting' && Date.now() >= deadline) { setPhase('expired'); return; }
      timer = setTimeout(tick, every);
    };
    timer = setTimeout(tick, every);
    return () => { alive = false; clearTimeout(timer); };
  }, [pay, phase, deadline, lockerId, accessCode]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!pay || phase !== 'waiting') return undefined;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [pay, phase]);

  const simulate = async () => {
    if (simulating) return;
    setSimulating(true); setMsg('');
    try {
      const res = await api.overdueFeeSimulate(lockerId, accessCode);
      if (!(res?.success && res.data?.accepted)) setMsg(res?.data?.message || payErrorText(res, t('pay.simFail')));
    } catch { setMsg(t('common.netError')); }
    setSimulating(false);
  };

  const recheck = () => {
    setMsg('');
    setDeadline(Date.now() + SEPAY_RECHECK_MS);
    setNow(Date.now());
    setPhase('waiting');
  };

  if (!pay) {
    return (
      <div className="screen">
        <Header onBack={onBack} title={t('overdue.title')} />
        <div style={{ maxWidth: 450, margin: '0 auto', width: '100%', display: 'flex', flexDirection: 'column', gap: 12 }}>
          {phase === 'loading' && (
            <p className="polling-status" style={{ justifyContent: 'center', fontSize: 14 }}>
              <Loader2 size={16} style={{ animation: 'spin 0.6s linear infinite' }} />{t('overdue.preparing')}
            </p>
          )}
          {phase === 'paid' && <Msg type="success" text={t('overdue.paidOpening')} />}
          {msg && <Msg type="error" text={msg} />}
          {phase === 'error' && <Btn onClick={start}><RefreshCw size={18} /> {t('overdue.retry')}</Btn>}
          <Btn variant="secondary" onClick={onBack}><ArrowLeft size={18} /> {t('overdue.back')}</Btn>
        </div>
      </div>
    );
  }

  const left = Math.max(0, Math.ceil((deadline - now) / 1000));
  const mmss = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
  const showImage = Boolean(pay.qrImage) && !qrImgFailed;
  const qrValue = showImage ? '' : (pay.qrText || pay.payLink);
  const viaLink = !showImage && !pay.qrText && Boolean(pay.payLink);

  return (
    <div className="screen">
      <Header onBack={onBack} title={t('overdue.title')} />
      <div className="vietqr-pay">
        <div className={`vietqr-code ${showImage || qrValue ? '' : 'idle'}`}>
          {showImage ? (
            <img src={pay.qrImage} alt={t('pay.qrAlt')} onError={() => setQrImgFailed(true)} />
          ) : qrValue ? (
            <QRCodeSVG value={qrValue} size={220} level="M" marginSize={2} />
          ) : (
            <><QrCode size={48} /><span>{t('pay.qrLoadFail')}</span></>
          )}
        </div>

        <div className="vietqr-info">
          <p className="vietqr-note" style={{ marginTop: 0 }}>{t('overdue.intro')}</p>
          <h3>{viaLink ? t('pay.scanLink') : t('pay.scanBank')}</h3>
          {pay.orderCode && (
            <div className="vietqr-field">
              <span>{t('overdue.orderCode')}</span>
              <code>{pay.orderCode}</code>
            </div>
          )}
          {pay.overtimeFee > 0 && pay.overtimeFee !== pay.amount && (
            <div className="vietqr-field">
              <span>{t('overdue.fee')}</span>
              <strong>{fmt(pay.overtimeFee)}</strong>
            </div>
          )}
          <div className="vietqr-field">
            <span>{t('pay.amount')}</span>
            <strong>{fmt(pay.amount)}</strong>
          </div>
          {pay.referenceId && (
            <div className="vietqr-field">
              <span>{t('pay.reference')}</span>
              <code>{pay.referenceId}</code>
            </div>
          )}
          <p className="vietqr-note">{t('overdue.note')}</p>

          {phase === 'waiting' && (
            <>
              <div className={`qr-login-timer ${left <= 60 ? 'warn' : ''}`}>
                <Clock size={16} /> {t('pay.timeLeft', { time: <strong>{mmss}</strong> })}
              </div>
              <p className="polling-status"><Loader2 size={14} style={{ animation: 'spin 0.6s linear infinite' }} />{t('pay.waiting')}</p>
            </>
          )}
          {phase === 'paid' && (
            <p className="polling-status"><Loader2 size={14} style={{ animation: 'spin 0.6s linear infinite' }} />{t('overdue.paidOpening')}</p>
          )}
          {phase === 'expired' && <Msg type="error" text={t('pay.expired')} />}
          {msg && <Msg type="error" text={msg} />}

          {simEnabled && phase === 'waiting' && (
            <div className="vietqr-simulate">
              <Btn variant="outline" onClick={simulate} loading={simulating}>
                <FlaskConical size={18} /> {t('pay.simulate')}
              </Btn>
            </div>
          )}

          <div className="vietqr-actions">
            {phase === 'expired' && <Btn onClick={recheck}><RefreshCw size={18} /> {t('pay.recheck')}</Btn>}
            <Btn variant="secondary" onClick={onBack} disabled={phase === 'paid'}><ArrowLeft size={18} /> {t('overdue.back')}</Btn>
          </div>
        </div>
      </div>
    </div>
  );
}

function StaffScreen({ goHome, showSuccess, lockerInfo, activeLockerId, doorWaitSec, finishSession }) {
  const { t } = useT();
  const [code, setCode] = useState('');
  const [loading, setLoading] = useState(false);
  const [msg, setMsg] = useState('');
  // Mã chưa được kiểm tra (hệ thống bận / mất mạng), không phải mã sai: giữ mã để khách bấm 'Thử lại'.
  const [retryable, setRetryable] = useState(false);
  const [afterOpen, setAfterOpen] = useState(null);
  // F2-G19: mã đúng nhưng đơn quá hạn còn nợ phụ phí ⇒ giữ mã, hiện nút trả phí ngay tại kiosk.
  const [overdueCode, setOverdueCode] = useState('');
  const [payingOverdue, setPayingOverdue] = useState(false);

  // The backend answers with boxId; the kiosk knows the layout, so show the
  // human-friendly box number when it can.
  const boxNumberOf = (boxId) => {
    const box = lockerInfo?.boxes?.find(b => b.id === boxId);
    return box ? box.boxNumber : boxId;
  };

  // Chặn gửi trùng: tự gửi khi đủ 6 số + Enter của máy quét / bấm nút có thể tới cùng lúc.
  const submittingRef = useRef(false);

  const submitCode = async (typed) => {
    const accessCode = (typed ?? code).trim();
    if (accessCode.length < 6) {
      setMsg(t('staff.invalidCode'));
      return;
    }
    if (submittingRef.current) return;
    submittingRef.current = true;

    setLoading(true); setMsg(''); setRetryable(false); setOverdueCode('');
    try {
      console.log('%c[CODE] Unlocking with access code:', 'color:#fbbf24', accessCode);

      const res = await api.unlockWithCode(activeLockerId, accessCode);

      if (res.success && res.data?.accepted && needsFollowUp(res.data?.nextStep)) {
        setAfterOpen({
          nextStep: res.data.nextStep,
          code: accessCode,
          boxLabel: res.data?.boxId ? boxNumberOf(res.data.boxId) : '',
        });
      } else if (res.success && res.data?.accepted) {
        setTimeout(() => showSuccess(
          t('staff.unlocked'),
          t('staff.unlockedMsg'),
          {
            orderCode: res.data?.orderId ? t('staff.orderRef', { id: res.data.orderId }) : '',
            boxNumber: res.data?.boxId ? boxNumberOf(res.data.boxId) : t('staff.boxUnknown'),
            watchDoor: Boolean(res.data?.boxId),
          }
        ), 100);
      } else if (res.data?.reasonCode === 'ORDER_LOOKUP_UNAVAILABLE') {
        setRetryable(true);
        setMsg(res.data.message || t('staff.busy'));
      } else if (res.data?.reasonCode === 'OVERTIME_FEE_UNPAID') {
        // Mã đúng: giữ lại để trả phí rồi mở ô bằng chính mã này.
        setOverdueCode(accessCode);
        setMsg(res.data.message || t('staff.invalidOrExpired'));
      } else {
        setMsg(res.data?.message || res.message || t('staff.invalidOrExpired'));
        setTimeout(() => setCode(''), 2000);
      }
    } catch (err) {
      console.error('[CODE] Error:', err);
      setRetryable(true);
      setMsg(t('staff.netFail'));
    }
    submittingRef.current = false;
    setLoading(false);
  };

  if (payingOverdue && overdueCode) {
    return (
      <OverduePayPanel
        lockerId={activeLockerId}
        accessCode={overdueCode}
        onPaid={() => { setPayingOverdue(false); setOverdueCode(''); setMsg(''); submitCode(overdueCode); }}
        onBack={() => setPayingOverdue(false)} />
    );
  }

  if (afterOpen) {
    return (
      <AfterOpenPanel
        nextStep={afterOpen.nextStep}
        accessCode={afterOpen.code}
        lockerId={activeLockerId}
        boxLabel={afterOpen.boxLabel}
        showSuccess={showSuccess}
        goHome={goHome}
        lockerInfo={lockerInfo}
        doorWaitSec={doorWaitSec}
        onIdle={finishSession} />
    );
  }

  return (
    <div className="screen">
      <Header onBack={goHome} title={t('staff.title')} />
      <p className="subtitle" style={{ textAlign: 'center' }}>
        {t('staff.subtitle')}
      </p>
      {lockerInfo && (
        <div style={{ textAlign: 'center', marginTop: -12, marginBottom: 16, color: 'var(--text-secondary)', fontSize: 13 }}>
          {t('staff.current', {
            name: <strong style={{ color: 'var(--accent)' }}>{lockerInfo.name || lockerInfo.storeName}</strong>,
            code: lockerInfo.code,
          })}
        </div>
      )}

      <div className="form-group" style={{ marginTop: 24, marginBottom: 32, maxWidth: 450, marginLeft: 'auto', marginRight: 'auto', width: '100%' }}>
        <input
          className="input"
          value={code}
          onChange={e => {
            const value = e.target.value;
            setCode(value);
            setMsg('');
            setRetryable(false);
            setOverdueCode('');
            // Gõ đủ mã OTP/PIN 6 số là tự mở, không cần bấm "Mở khóa". Mã QR 'LLQR…' của máy quét
            // không phải số nên vẫn đợi Enter như cũ.
            if (/^\d{6}$/.test(value.trim())) submitCode(value);
          }}
          // Khách chỉ tự gõ PIN 6 số; mã QR 'LLQR…' do máy quét gõ như bàn phím thật,
          // nên bàn phím ảo hiện dạng số cho dễ bấm trên màn 7".
          inputMode="numeric"
          autoComplete="off"
          placeholder={t('staff.placeholder')}
          style={{
            textAlign: 'center',
            fontSize: 20,
            letterSpacing: 2,
            fontWeight: 700,
            padding: '20px'
          }}
          onKeyDown={e => e.key === 'Enter' && submitCode()}
          autoFocus
        />
      </div>

      <div style={{ maxWidth: 450, margin: '0 auto', width: '100%' }}>
        <Btn onClick={() => submitCode()} loading={loading} disabled={code.length < 6}>
          {retryable
            ? <><RefreshCw size={18} /> {t('staff.retry')}</>
            : <><Unlock size={18} /> {t('staff.unlock')}</>}
        </Btn>
        {msg && <Msg type={retryable ? 'info' : 'error'} text={msg} />}
        {overdueCode && (
          <div style={{ marginTop: 12 }}>
            <Btn onClick={() => setPayingOverdue(true)}><CreditCard size={18} /> {t('overdue.payHere')}</Btn>
          </div>
        )}
      </div>
    </div>
  );
}

// ============================================
// SUCCESS SCREEN (Redesigned)
// ============================================
// Khung nhắc cửa ô (F3-G26) — dùng chung cho màn hoàn tất và màn "Ô đã mở".
// state: null | 'open' (chờ đóng) | 'closed' (đã đóng sau khi mở) | 'timeout' (mở quá mốc, đã báo KTV).
function DoorAlert({ state, n }) {
  const { t } = useT();
  if (state === 'open') {
    return (
      <div className="door-alert door-alert-open" role="alert">
        <AlertTriangle size={22} />
        <div>
          <strong>{t('doorWatch.closeTitle', { n })}</strong>
          <span>{t('doorWatch.closeHint')}</span>
        </div>
      </div>
    );
  }
  if (state === 'closed') {
    return (
      <div className="door-alert door-alert-closed" role="status">
        <CheckCircle size={22} />
        <div><strong>{t('doorWatch.closed', { n })}</strong></div>
      </div>
    );
  }
  if (state === 'timeout') {
    return (
      <div className="door-alert door-alert-timeout" role="alert">
        <Wrench size={22} />
        <div>
          <strong>{t('doorWatch.stillOpen', { n })}</strong>
          <span>{t('doorWatch.techNotified')}</span>
        </div>
      </div>
    );
  }
  return null;
}

function SuccessScreen({ goHome, title, msg, extra, countdown, doorState }) {
  const { t } = useT();
  const hasCard = Boolean(extra && (extra.orderCode || extra.reportCode || extra.boxNumber || extra.orderPin || extra.receiver));
  const doorBox = extra?.boxNumber;
  return (
    // Có thẻ thông tin ⇒ 2 cột (màn 1024×600 không đủ cao để xếp dọc hoạt ảnh + tiêu đề + thẻ mã + nút).
    <div className={`screen success-screen ${hasCard ? 'has-card' : ''}`}>
      <div className="success-main">
        <div className="lottie-success-wrap">
          <LottieAnimation animationData={deliveryAnimation} className="lottie-player-inner" />
        </div>
        <h2 className="success-title">{title}</h2>
        <p className="success-msg">{msg}</p>
        <DoorAlert state={doorState} n={doorBox} />
        <div className="success-actions">
          <Btn onClick={goHome} variant="primary"><Home size={20} /> {t('success.home')}</Btn>
          <p className="countdown">
            {doorState === 'open'
              ? t('doorWatch.waiting')
              : t('success.countdown', { n: <strong>{countdown}</strong>, count: countdown })}
          </p>
        </div>
      </div>

      {hasCard && (
        <div className="extra-card success-card">
          {extra.orderCode && (
            <div className="success-row"><span>{t('success.orderCode')}</span><strong>{extra.orderCode}</strong></div>
          )}
          {extra.reportCode && (
            <div className="success-row"><span>{t('success.reportCode')}</span><strong>{extra.reportCode}</strong></div>
          )}
          {extra.receiver && (
            <div className="success-row"><span>{t('success.receiver')}</span><strong>{extra.receiver}</strong></div>
          )}
          {extra.boxNumber && (
            <div className="success-row"><span>{(extra.boxLabel || t('success.boxOpened')).replace(/:$/, '')}</span><strong className="box">{t('common.boxHash', { n: extra.boxNumber })}</strong></div>
          )}
          {extra.orderPin && extra.pinContact && (
            <PinNotice pin={extra.orderPin} contact={extra.pinContact} compact />
          )}
          {extra.orderPin && !extra.pinContact && (
            <div className="success-pin">
              <span>{t('success.pinHint')}</span>
              <div className="pin-notice-code">{extra.orderPin}</div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
