import { Wrench } from 'lucide-react';
import { useT } from '../i18n/LangContext.jsx';

/**
 * Admin chọn "Tạm ngưng phục vụ" cho kiosk trên web (Điều khiển tủ › Mạng & màn hình): khách không thao tác được,
 * màn hiện lời nhắn của admin. Admin chọn lại "Màn khách" thì kiosk tự quay về trong vài giây.
 */
export default function MaintenanceScreen({ message }) {
  const { t } = useT();
  return (
    <div className="kiosk-wrap">
      <div className="setup-card display-card">
        <div className="setup-head">
          <Wrench size={32} />
          <div>
            <h1>{t('display.maintenanceTitle')}</h1>
            <p>{t('display.maintenanceDesc')}</p>
          </div>
        </div>
        {message ? <div className="display-message">{message}</div> : null}
        <div className="setup-foot">{t('display.maintenanceFoot')}</div>
      </div>
    </div>
  );
}
