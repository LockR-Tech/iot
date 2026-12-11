import { useEffect, useState } from 'react';
import { Cpu, Server, Wifi, WifiOff } from 'lucide-react';
import * as api from '../api';
import { useT } from '../i18n/LangContext.jsx';

const POLL_MS = 5000;

/** Thanh sóng 0–100 % ⇒ nhãn + màu: ≥ 70 mạnh, ≥ 45 khá, còn lại yếu. */
export function signalLevel(signal) {
  if (signal == null) return { key: 'display.signalUnknown', cls: 'muted' };
  if (signal >= 70) return { key: 'display.signalStrong', cls: 'good' };
  if (signal >= 45) return { key: 'display.signalFair', cls: 'fair' };
  return { key: 'display.signalWeak', cls: 'weak' };
}

/**
 * Màn kỹ thuật admin bật từ web (Điều khiển tủ › Mạng & màn hình › "Màn trạng thái kỹ thuật"): KTV đứng ở tủ xem
 * Wi-Fi đang dùng + độ mạnh sóng, MAC / IP / firmware, các tủ Pi đang phục vụ. Không có thao tác nào.
 */
export default function StatusScreen() {
  const { t } = useT();
  const [info, setInfo] = useState(null);
  const [state, setState] = useState(null);
  const [net, setNet] = useState(null);

  useEffect(() => {
    let ignore = false;
    const load = async () => {
      const [i, s, n] = await Promise.allSettled([api.getSystemInfo(), api.getSystemState(), api.getNetwork()]);
      if (ignore) return;
      if (i.status === 'fulfilled') setInfo(i.value);
      if (s.status === 'fulfilled') setState(s.value);
      if (n.status === 'fulfilled') setNet(n.value);
    };
    load();
    const timer = setInterval(load, POLL_MS);
    return () => { ignore = true; clearInterval(timer); };
  }, []);

  const level = signalLevel(net?.signal);
  const cabinets = Array.isArray(state?.cabinets) ? state.cabinets : [];

  return (
    <div className="kiosk-wrap">
      <div className="setup-card display-card">
        <div className="setup-head">
          <Server size={30} />
          <div>
            <h1>{t('display.statusTitle')}</h1>
            <p>{t('display.statusDesc')}</p>
          </div>
        </div>

        <div className="display-grid">
          <section className="display-box">
            <h2>{net?.connected ? <Wifi size={18} /> : <WifiOff size={18} />} {t('display.wifi')}</h2>
            {net?.available === false ? (
              <p className="display-muted">{t('display.wifiUnavailable')}</p>
            ) : net?.connected ? (
              <>
                <div className="display-big">{net.ssid || net.connection}</div>
                <div className={`signal-bar ${level.cls}`}>
                  <span style={{ width: `${Math.max(4, net.signal ?? 0)}%` }} />
                </div>
                <dl>
                  <dt>{t('display.signal')}</dt><dd>{net.signal != null ? `${net.signal}% · ${t(level.key)}` : t(level.key)}</dd>
                  <dt>{t('display.band')}</dt><dd>{[net.band, net.channel != null ? t('display.channel', { n: net.channel }) : null].filter(Boolean).join(' · ') || '—'}</dd>
                  <dt>IP</dt><dd>{net.ip || '—'}</dd>
                  <dt>{t('display.autoSwitch')}</dt><dd>{net.autoSwitch ? t('display.on') : t('display.off')}</dd>
                </dl>
              </>
            ) : (
              <p className="display-muted">{net ? t('display.wifiDisconnected') : t('common.loading')}</p>
            )}
          </section>

          <section className="display-box">
            <h2><Cpu size={18} /> {t('display.controller')}</h2>
            <dl>
              <dt>MAC</dt><dd className="mono">{info?.macAddress || '—'}</dd>
              <dt>IP</dt><dd>{info?.ipAddress || '—'}</dd>
              <dt>Firmware</dt><dd>{info?.version || '—'}</dd>
              <dt>{t('display.cabinets')}</dt>
              <dd>{cabinets.length ? cabinets.map(c => `${c.name || c.id} (#${c.id})`).join(', ') : t('display.noCabinet')}</dd>
            </dl>
          </section>
        </div>

        <div className="setup-foot">{t('display.statusFoot')}</div>
      </div>
    </div>
  );
}
