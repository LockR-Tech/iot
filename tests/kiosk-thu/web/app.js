'use strict';
// Bảng thử kiosk ảo — giao diện. Hỏi trạng thái mỗi giây (/api/trang-thai), gửi thao tác bằng POST JSON.

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
// **chữ đậm** = nút trên kiosk; số trong ** ** = mã ⇒ hiện kiểu mã.
const md = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, (_, x) => (/^\d{4,}$/.test(x) ? `<code>${x}</code>` : `<b>${x}</b>`));

let S = null;            // trạng thái mới nhất từ máy chủ
let lech = 0;            // giờ máy chủ − giờ trình duyệt (giây)
let kioskSrc = '';
let osk = localStorage.getItem('kiosk-thu-osk') === '1';
let logOpen = false;
let anBanner = false;
let daMoCaiDat = false;
const nay = () => Date.now() / 1000 + lech;

const MA_CHINH = { 'khong': 'ma_sai', 'gui-cho-bo': 'ma_gui', 'gui-trong-tu': 'ma_nhan', 'thue-cho-cat': 'ma_thue', 'thue-dang-thue': 'ma_thue' };
const TEN_MA = {
  ma_gui: ['Mã gửi hàng', 'người gửi gõ để bỏ hàng'],
  ma_nhan: ['Mã lấy hàng', 'người nhận gõ để lấy hàng'],
  ma_thue: ['Mã thuê ô', 'người thuê gõ để mở ô'],
  ma_sai: ['Mã sai', 'không thuộc đơn nào'],
};
const MAU_NHAN = (t) => (/quên/i.test(t) ? 'tag-warn' : /đóng cửa ngay|đóng trước/i.test(t) ? 'tag-ok' : /phiếu/i.test(t) ? 'tag-violet' : /sai/i.test(t) ? 'tag-bad' : 'tag-blue');

function dongHo(giay) {
  if (giay == null || !isFinite(giay)) return '—';
  const am = giay < 0;
  giay = Math.max(0, Math.floor(Math.abs(giay)));
  const m = Math.floor(giay / 60), s = giay % 60;
  return (am ? '−' : '') + m + ':' + String(s).padStart(2, '0');
}
function thoiLuong(giay) {
  giay = Math.round(giay || 0);
  const m = Math.floor(giay / 60), s = giay % 60;
  return m && s ? `${m} phút ${s} giây` : m ? `${m} phút` : `${s} giây`;
}

// Chỉ ghi lại HTML khi nội dung đổi — giữ nút bấm, chỗ cuộn, hover ổn định.
function setHTML(el, html) {
  if (el && el._h !== html) { el.innerHTML = html; el._h = html; }
}

function toast(text, kieu = '') {
  const el = document.createElement('div');
  el.className = 'toast ' + kieu;
  el.textContent = text;
  $('#toasts').appendChild(el);
  setTimeout(() => el.remove(), kieu === 'bad' ? 7000 : 4000);
}

async function post(path, body = {}) {
  const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok || d.loi) throw new Error(d.loi || 'HTTP ' + r.status);
  return d;
}

async function lam(path, body, thanhCong) {
  try {
    const d = await post(path, body);
    if (d.tin) toast(d.tin, /^SAI/.test(d.tin) ? 'bad' : 'ok');
    else if (thanhCong) toast(thanhCong, 'ok');
    hoi();
    return d;
  } catch (e) {
    toast(e.message, 'bad');
    return null;
  }
}

// ------------------------------------------------------------------ hỏi trạng thái
let hoiHen = null;
async function hoi() {
  clearTimeout(hoiHen);
  try {
    const r = await fetch('/api/trang-thai', { cache: 'no-store' });
    S = await r.json();
    lech = S.bay_gio - Date.now() / 1000;
    ve();
  } catch {
    $('#chipKiosk').innerHTML = '<i class="dot off"></i>Mất kết nối công cụ';
  }
  hoiHen = setTimeout(hoi, 1000);
}

// ------------------------------------------------------------------ vẽ
function ve() {
  const cfg = S.cau_hinh;
  const tu = (S.tu || []).find((t) => String(t.id) === String(cfg.locker_id));
  const chipTu = $('#chipTu');
  const A = S.tu_ao || {};
  const tenTu = `Tủ ${(tu && tu.code) || cfg.locker_id}`;
  if (A.che_do === 'tu-ao') {
    const tt = !A.chay ? 'đã dừng' : A.gan ? 'Hoạt động' : A.gan === false ? 'chưa gán' : A.noi ? 'đang kiểm…' : 'đang nối…';
    chipTu.innerHTML = `<i class="dot ${!A.chay || A.gan === false ? 'off' : A.gan ? 'on' : 'wait'}"></i>${esc(tenTu)} · tủ ảo ${tt}`;
    chipTu.title = `Phần mềm bộ điều khiển thật (main.py) đang chạy trên máy này, chỉ phần cứng là giả. MAC ảo ${A.mac || '—'}.`;
  } else if (A.che_do === 'gan-vao') {
    chipTu.innerHTML = `<i class="dot on"></i>${esc(tenTu)} · bộ điều khiển VM`;
    chipTu.title = 'Tủ đã có bộ điều khiển khác (máy giả lập trên VM): công cụ không chạy thêm, chỉ giữ cửa khi cần.';
  } else if (A.che_do === 'xem') {
    chipTu.innerHTML = `<i class="dot off"></i>${esc(tenTu)} · máy khác đang chạy`;
    chipTu.title = 'Một máy khác đang chạy tủ ảo của tủ này — chọn tủ khác trong ⚙ Cài đặt.';
  } else {
    chipTu.textContent = `${tenTu} · đang chuẩn bị…`;
    chipTu.title = '';
  }
  veNguonDon(cfg.chuan_bi_don || 'tu-dat');
  $('#chipMqtt').innerHTML = `<i class="dot ${S.mqtt ? 'on' : 'off'}"></i>Cửa ô (MQTT) ${S.mqtt ? 'đã nối' : 'chưa nối'}`;
  const k = S.kiosk || {};
  $('#chipKiosk').innerHTML = `<i class="dot ${k.chay ? 'on' : k.dang_bat ? 'wait' : 'off'}"></i>Kiosk ${k.chay ? 'đang chạy' : k.dang_bat ? 'đang bật…' : 'chưa chạy'}`;
  const conDo = $('#soConDo');
  conDo.hidden = !S.don_con_do;
  conDo.textContent = S.don_con_do;

  if (!daMoCaiDat && (cfg.thieu_mat_khau || []).length) { daMoCaiDat = true; moCaiDat(true); }
  // Hộp Cài đặt mở trước khi danh sách tủ tải xong (lần đầu dùng) ⇒ vẽ lại ô chọn tủ khi danh sách về / đổi.
  if ($('#hopCaiDat').open && tuDaVe !== JSON.stringify(S.tu || [])) veChonTu($('#chonTu').value || cfg.locker_id);

  veBanner();
  veDanhSach();
  veKiosk();
  const L = S.luot;
  veMa(L);
  veCua(L);
  veKtv(L);
  veTrangThai(L);
  veCotPhai(L);
  tich();
}

function veNguonDon(v) {
  document.querySelectorAll('#nguonDon [data-nguon]').forEach((b) => b.classList.toggle('on', b.dataset.nguon === v));
  $('#nguonDonGhiChu').textContent = v === 'tu-dat'
    ? 'Bạn đặt đơn, thanh toán, nhận mã trên app / web như khách; công cụ tìm đơn mới của tài khoản trong ⚙ Cài đặt ở tủ này.'
    : 'Công cụ tạo đơn bằng tài khoản trong ⚙ Cài đặt, thanh toán giả lập và cấp mã giúp bạn (nhanh).';
}

function veBanner() {
  const A = S.tu_ao || {};
  const g = $('#bannerGan');
  g.hidden = !(A.che_do === 'tu-ao' && A.chay && A.gan === false);
  if (!g.hidden) {
    setHTML(g, `<b>⚠ Tủ ảo chạy rồi nhưng tủ vẫn "Mất kết nối" — app sẽ không cho đặt đơn ở tủ này.</b>
      <span>Bộ điều khiển ảo <code>${esc(A.mac)}</code> chưa được gán vào tủ. Admin gán MỘT lần: web admin › Thiết bị → ${esc(A.mac)} → Gán vào tủ (bỏ thử mở từng ô). Trong lúc chờ: chọn <b>Công cụ tạo giúp</b> ở cột trái.</span>`);
  }
  const b = $('#bannerOKet');
  const L = S.luot;
  const ket = (S.o_ket || []).filter((o) => !(L && L.so_o === o.so_o && (L.cua.giu || L.giai_doan === 'san-sang')));
  if (!ket.length || anBanner) { b.hidden = true; return; }
  b.hidden = false;
  setHTML(b, `<b>⚠ Máy chủ đang ghi cửa ${ket.map((o) => '#' + o.so_o).join(', ')} của tủ là MỞ.</b>
    <span>Thường do lần trước công cụ bị tắt ngang khi đang giữ cửa. Báo đóng để ô dùng lại được.</span>
    ${ket.map((o) => `<button class="btn btn-sm btn-warn" data-act="bao-dong" data-o="${o.so_o}">Báo đóng ô #${o.so_o}</button>`).join('')}
    <button class="btn btn-sm" data-act="tim-o-ket">Kiểm tra lại</button>
    <button class="btn btn-sm" data-act="an-banner">Ẩn</button>`);
}

function veDanhSach() {
  const L = S.luot;
  const dangChay = L && ['chuan-bi', 'san-sang'].includes(L.giai_doan) ? L.kb : null;
  let html = '';
  let nhom = '';
  for (const kb of S.kich_ban) {
    if (kb.nhom !== nhom) { nhom = kb.nhom; html += `<div class="group-label">${esc(nhom)}</div>`; }
    const tags = [`<span class="tag tag-time">⏱ ${esc(kb.thoi_gian)}</span>`]
      .concat(kb.nhan.map((n) => `<span class="tag ${MAU_NHAN(n)}">${esc(n)}</span>`)).join('');
    html += `<button class="scenario ${dangChay === kb.id ? 'active' : ''}" data-kb="${esc(kb.id)}">
      <span class="s-run">${dangChay === kb.id ? '● Đang chạy' : '▶ Chạy'}</span>
      <div class="s-title">${esc(kb.ten)}</div>
      <div class="s-sum">${esc(kb.tom_tat)}</div>
      <div class="s-meta">${tags}</div>
    </button>`;
  }
  setHTML($('#dsKichBan'), html);
}

function veKiosk() {
  const k = S.kiosk || {};
  const ov = $('#kioskOverlay');
  const url = S.kiosk_url ? S.kiosk_url + (osk ? '&osk=1' : '') : '';
  $('#btnTabMoi').href = url || '#';
  if (k.chay && url) {
    ov.hidden = true;
    if (kioskSrc !== url) { kioskSrc = url; $('#kiosk').src = url; }
    return;
  }
  ov.hidden = false;
  if (k.loi && !k.dang_bat) {
    setHTML($('#kioskOverlayText'), `<div>Không bật được kiosk</div><div style="font-weight:400;font-size:12.5px;max-width:520px;white-space:pre-wrap">${esc(k.loi)}</div>
      <button class="btn btn-sm" data-act="bat-kiosk" style="margin-top:8px">Thử bật lại</button>`);
    ov.querySelector('.spinner').hidden = true;
  } else {
    ov.querySelector('.spinner').hidden = false;
    setHTML($('#kioskOverlayText'), 'Đang bật kiosk…<div style="font-weight:400;font-size:12.5px;margin-top:4px">Lần đầu có thể mất 1–3 phút để cài thư viện.</div>');
  }
}

function veMa(L) {
  const el = $('#dsMa');
  if (!L || L.giai_doan === 'loi') { setHTML(el, '<p class="empty-mini">Chạy một tình huống để có mã.</p>'); return; }
  const kb = S.kich_ban.find((x) => x.id === L.kb) || {};
  const chinh = MA_CHINH[kb.chuan_bi];
  const ds = [];
  // Tình huống lấy hàng: công cụ đã dùng mã gửi để bỏ hàng giúp — chỉ hiện mã lấy hàng cho đỡ nhầm.
  if (L.loai === 'gui') ds.push(...(kb.chuan_bi === 'gui-trong-tu' ? ['ma_nhan'] : ['ma_gui', 'ma_nhan']));
  if (L.loai === 'thue') ds.push('ma_thue');
  if (kb.chuan_bi === 'khong') ds.push('ma_sai');
  if (!ds.length) { setHTML(el, '<p class="empty-mini">Đang dựng dữ liệu…</p>'); return; }
  const html = ds.map((key) => {
    const v = L.ma[key];
    const [ten, mo_ta] = TEN_MA[key];
    const cho = key === 'ma_nhan' ? 'Có sau khi người gửi bỏ hàng' : 'Đang tạo…';
    return `<div class="code ${key === chinh ? 'main' : ''}">
      <div class="c-body"><div class="c-label">${ten} · ${mo_ta}${key === chinh ? ' · <b>dùng ở bước 1</b>' : ''}</div>
      <div class="c-val ${v ? '' : 'wait'}">${v ? esc(v) : cho}</div></div>
      ${v ? `<button class="btn btn-sm" data-act="chep" data-ma="${esc(v)}" title="Chép mã rồi dán vào kiosk (Ctrl+V)">
        <svg viewBox="0 0 24 24" class="ic"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a1 1 0 0 1 1-1h10"/></svg>Chép</button>` : ''}
    </div>`;
  }).join('');
  setHTML(el, html);
}

const IC_MO = '<svg viewBox="0 0 24 24" class="ic"><path d="M3 21h18M5 21V4a1 1 0 0 1 1-1h7v18M13 3l6 2v16"/><circle cx="10.5" cy="12" r="1"/></svg>';
const IC_DONG = '<svg viewBox="0 0 24 24" class="ic"><path d="M4 21h16M6 21V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v17"/><circle cx="14.5" cy="12" r="1"/></svg>';

function cuaKhac(boQua) {
  // Cửa đang mở ngoài ô của lượt thử (VD bạn tự dùng tủ ảo bằng app): nút Đóng cửa cho từng ô = khách đóng cửa.
  const A = S.tu_ao || {};
  const mo = (A.cua_mo || []).filter((o) => o !== boQua);
  let html = '';
  if (mo.length) {
    html += `<div class="door-others"><span class="muted">${boQua ? 'Ô khác đang mở' : 'Đang mở'}:</span>
      ${mo.map((o) => `<button class="btn btn-sm btn-danger" data-act="dong-o" data-o="${o}">${IC_DONG} Đóng cửa ô #${o}</button>`).join('')}</div>`;
  }
  if (A.che_do === 'tu-ao' && !A.chay) {
    html += `<div class="door-others"><span class="muted">Bộ điều khiển tủ ảo đã dừng.</span>
      <button class="btn btn-sm btn-primary" data-act="cua" data-viec="bat-tu-ao">Bật lại tủ ảo</button></div>`;
  }
  return html;
}

function veCua(L) {
  const el = $('#cuaNoiDung');
  const A = S.tu_ao || {};
  $('#cuaTieuDe').textContent = L && L.so_o ? `Cửa ô #${L.so_o}` : 'Cửa ô';
  if (!L || L.giai_doan === 'loi' || !L.so_o) {
    const goc = !L || L.giai_doan === 'loi'
      ? (A.che_do === 'tu-ao'
        ? 'Tủ ảo dùng như tủ thật: ô mở bằng mã trên kiosk hay app thì cửa <b>mở</b> tới khi bạn bấm <b>Đóng cửa</b> (= khách đóng cửa). Để cửa mở = khách quên đóng.'
        : 'Chưa có ô nào trong lượt thử.')
      : L.giai_doan === 'chuan-bi' ? 'Đang chọn ô…'
        : 'Tình huống này không dùng ô cụ thể — công cụ chỉ xem có ô nào của tủ mở hay không.';
    setHTML(el, `<p class="empty-mini">${goc}</p>${cuaKhac(null)}`);
    return;
  }
  const c = L.cua;
  const trang = c.mo ? 'open' : c.mo_luc ? 'closed' : 'idle';
  const pill = { open: `${IC_MO} MỞ`, closed: `${IC_DONG} ĐÓNG`, idle: `${IC_DONG} Chưa mở` }[trang];
  const gio = trang === 'open' ? `<span class="door-time" data-t="tu" data-v="${c.mo_luc}"></span><span class="muted">từ lúc mở</span>`
    : trang === 'closed' ? `<span class="muted">đã đóng được</span> <span class="door-time" data-t="tu" data-v="${c.dong_luc || ''}"></span>`
      : '<span class="muted">Chờ bạn gõ mã trên kiosk</span>';
  let cheDo;
  if (c.giu) {
    cheDo = c.giu.mo_luc
      ? (c.giu.dong_sau ? `Công cụ đang <b>giữ cửa mở</b> (khách quên đóng) — tự đóng sau <b data-t="con" data-v="${c.giu.mo_luc + c.giu.dong_sau}"></b>.`
        : 'Công cụ đang <b>giữ cửa mở</b> (khách quên đóng) tới khi bạn bấm <b>Đóng cửa</b>.')
      : `Ô mở là công cụ <b>giữ cửa mở</b> (khách quên đóng)${c.giu.dong_sau ? `, ${c.giu.dong_sau} giây sau tự đóng` : ''}.`;
  } else {
    cheDo = A.che_do === 'tu-ao'
      ? 'Trong lượt thử, cửa tủ ảo <b>tự đóng</b> khoảng 6 giây sau khi ô mở (= khách đóng cửa ngay).'
      : 'Máy giả lập tủ <b>tự đóng cửa</b> khoảng 6 giây sau khi ô mở (= khách đóng cửa ngay).';
  }
  let thanh = '';
  if (c.mo_luc && !L.phieu && (c.mo || c.giu)) {
    const tong = c.phieu_den - c.mo_luc;
    thanh = `<div><div class="progress"><div class="win" style="left:${(L.moc / tong) * 100}%;right:0"></div><div class="bar" data-t="thanh" data-v="${c.mo_luc}" data-tong="${tong}"></div></div>
      <div class="progress-label"><span>Cửa mở</span><span>mốc ${esc(thoiLuong(L.moc))}</span><span>phiếu trước ~${esc(thoiLuong(tong))}</span></div></div>`;
  }
  let nut = '';
  if (c.giu) nut = `<button class="btn btn-danger" data-act="cua" data-viec="dong">${IC_DONG} Đóng cửa ô #${L.so_o}</button>`;
  else if (L.giai_doan === 'san-sang') nut = `<button class="btn" data-act="cua" data-viec="giu" title="Lần mở tới của ô này: công cụ giữ cửa mở tới khi bạn bấm Đóng cửa">Giữ mở lần mở tới</button>`;
  setHTML(el, `<div class="door">
    <div class="door-top"><span class="door-pill ${trang}">${pill}</span>${gio}</div>
    <div class="door-mode">${cheDo}</div>
    ${thanh}
    ${nut ? `<div class="door-actions">${nut}</div>` : ''}
  </div>${cuaKhac(L.so_o)}`);
}

function veKtv(L) {
  const the = $('#theKtv');
  if (!L || !L.nut_ktv || L.giai_doan === 'loi') { the.hidden = true; return; }
  the.hidden = false;
  const p = L.phieu;
  let info;
  if (L.ktv_ngoai) {
    setHTML($('#ktvNoiDung'), `<div class="ktv"><div class="ktv-info"><b>Phiếu giao cho KTV phụ trách tủ${L.ktv_ten ? ' — ' + esc(L.ktv_ten) : ''}.</b>
      <div class="muted">Họ nhận thông báo và xử lý trên app KTV như vận hành thật. Công cụ chưa có tài khoản KTV này trong ⚙ Cài đặt nên không theo dõi / bấm thay được.</div></div></div>`);
    return;
  }
  if (!p) info = `<b>Chưa có phiếu "Cửa ô quên đóng".</b><div class="muted">Phiếu tự tạo khi cửa mở quá mốc ${esc(thoiLuong(L.moc))} (hệ thống quét 30 giây một lần).</div>`;
  else info = `<b>Phiếu RPT-${esc(p.id)}</b> · ${esc(p.title)}<div class="muted">${esc(p.ten_status)} · thấy bằng ${esc(p.ktv)}</div>`;
  if (L.chan_khi_cua_mo === true) info += '<div style="color:var(--ok);font-weight:600;margin-top:4px">✔ Máy chủ đã chặn hoàn tất khi cửa còn mở</div>';
  if (L.chan_khi_cua_mo === false) info += '<div style="color:var(--bad);font-weight:600;margin-top:4px">✘ Máy chủ cho hoàn tất khi cửa còn mở (lỗi)</div>';
  const coPhieu = p && !L.phieu_xong;
  const nut1 = `<button class="btn btn-warn" data-act="ktv" data-viec="thu-khi-mo" ${coPhieu && L.cua.giu && L.cua.mo ? '' : 'disabled'}
      title="Gọi API hoàn tất phiếu lúc cửa còn mở — máy chủ phải từ chối">KTV thử hoàn tất (cửa còn mở)</button>`;
  const nut2 = `<button class="btn btn-ok" data-act="ktv" data-viec="hoan-tat" ${coPhieu && !L.cua.mo ? '' : 'disabled'}
      title="KTV đã đóng cửa và kiểm tra ô — hoàn tất phiếu (không cần ảnh)">KTV hoàn tất phiếu</button>`;
  setHTML($('#ktvNoiDung'), `<div class="ktv"><div class="ktv-info">${info}</div>${L.phieu_xong ? '<span class="tag tag-ok">Phiếu đã hoàn tất</span>' : nut1 + nut2}</div>`);
}

function veTrangThai(L) {
  const el = $('#dongTrangThai');
  if (!L || !L.loai) { setHTML(el, ''); return; }
  const p = L.phieu;
  const o = (k, v, s, title = '') => `<div class="stat" title="${esc(title)}"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s}</div></div>`;
  setHTML(el, [
    o('Đơn', esc(L.ten_don), esc(L.order_code || '')),
    o(`Ô #${esc(L.so_o ?? '?')}`, esc(L.ten_o), esc(L.o_ly_do || ''), L.o_ly_do),
    L.ktv_ngoai && !p ? o('Phiếu cửa', 'Xem app KTV', 'KTV phụ trách chưa có trong Cài đặt')
      : o('Phiếu cửa', p ? `RPT-${esc(p.id)}` : 'Chưa có', p ? esc(p.ten_status) : 'chỉ có khi cửa mở quá mốc'),
    o('Thông báo "Cửa ô chưa đóng"', `Khách ${L.kh_tb} · KTV ${L.ktv_tb}`, 'mới trong lượt này'),
  ].join(''));
}

const PHASE = {
  'chuan-bi': ['phase-prep', '<span class="spinner dark"></span> Đang dựng dữ liệu'],
  'san-sang': ['phase-ready', '● Sẵn sàng — làm trên kiosk'],
  'loi': ['phase-err', '✘ Không dựng được dữ liệu'],
  'dung': ['phase-stop', '■ Đã dừng'],
};

function veCotPhai(L) {
  const cot = $('#cotPhai');
  if (!L) {
    setHTML(cot, `<div class="card welcome">
      <h3>Bắt đầu thử</h3>
      <div class="muted">Chỉ phần cứng tủ là giả: máy này chạy đúng phần mềm bộ điều khiển của Pi và kiosk trong repo, nối API production. Đơn, mã, thông báo, phiếu đi như vận hành thật. Dùng được mọi tủ trừ tủ thật CAB-TU01.</div>
      <ol>
        <li>Dùng ngay như tủ thật: đặt đơn trên app ở tủ này, gõ mã trên kiosk, rồi <b>Đóng cửa</b> ở mục Cửa ô — hoặc chọn một <b>tình huống</b> ở cột trái để công cụ hướng dẫn và tự chấm.</li>
        <li>Làm theo <b>các bước</b> hiện ở đây: gõ mã trên kiosk, bấm nút như khách thật.</li>
        <li>Cửa ô do công cụ điều khiển: tự đóng (khách đóng ngay) hoặc <b>giữ mở</b> (khách quên đóng).</li>
        <li>Xem <b>kết quả mong đợi</b>: mục có nhãn TỰ KIỂM được chấm theo dữ liệu máy chủ; mục TỰ NHÌN bạn bấm Đúng / Sai.</li>
      </ol>
      <div class="hint">Tình huống quên đóng cửa cần chờ qua mốc "Báo cửa ô quên đóng sau" (admin đặt, hiện khoảng 2 phút) — cứ để đó, công cụ tự theo dõi.</div>
    </div>${logHTML()}`);
    return;
  }
  const kb = S.kich_ban.find((x) => x.id === L.kb) || {};
  const [cls, nhan] = PHASE[L.giai_doan] || ['phase-stop', L.giai_doan];
  const dangChay = ['chuan-bi', 'san-sang'].includes(L.giai_doan);
  let html = `<div class="card run-head">
    <div><span class="phase ${cls}">${nhan}</span></div>
    <div><div class="run-title">${esc(kb.ten)}</div><div class="run-sub">${esc(kb.tom_tat)}</div></div>
    <div class="run-actions">
      <button class="btn btn-primary btn-sm" data-act="chay" data-kb="${esc(L.kb)}">↻ Chạy lại từ đầu</button>
      ${dangChay ? '<button class="btn btn-sm" data-act="dung">■ Dừng</button>' : ''}
    </div>
  </div>`;

  if (L.giai_doan === 'chuan-bi' || L.giai_doan === 'loi') {
    html += `<div class="section"><div class="section-head"><h3>Dựng dữ liệu</h3></div><div class="card" style="padding:10px 14px"><ul class="prep">
      ${L.tien_do.map((t, i) => `<li>${i === L.tien_do.length - 1 && L.giai_doan === 'chuan-bi' ? '<span class="spinner dark"></span>' : '<span class="okc">✓</span>'} ${md(t)}</li>`).join('')}
      ${!L.tien_do.length ? '<li><span class="spinner dark"></span> Đang bắt đầu…</li>' : ''}
    </ul>${L.giai_doan === 'loi' ? `<div class="err-box" style="margin-top:8px">${esc(L.loi)}</div>` : ''}</div></div>`;
  }

  if (L.giai_doan === 'chuan-bi' && (L.huong_dan_dat || []).length) {
    html += `<div class="note run-note"><b>Làm trên app để có đơn cho tình huống này:</b><ol class="steps">${L.huong_dan_dat.map((b) => `<li>${md(b)}</li>`).join('')}</ol>
      <div class="muted">Công cụ tự thấy đơn mới (kiểm 3 giây một lần) rồi chuyển sang các bước bên dưới.</div></div>`;
  }
  if ((L.luu_y || []).length) {
    html += L.luu_y.map((c) => `<div class="note run-note">ℹ ${esc(c)}</div>`).join('');
  }

  html += `<div class="section"><div class="section-head"><h3>Các bước</h3></div><ol class="steps">${L.buoc.map((b) => `<li>${md(b)}</li>`).join('')}</ol></div>`;

  if (L.giai_doan !== 'loi') {
    const dat = L.kiem.filter((k) => k.kq === 'dat').length;
    const truot = L.kiem.filter((k) => k.kq === 'truot').length;
    html += `<div class="section"><div class="section-head"><h3>Kết quả mong đợi</h3>
      <span class="count">${dat}/${L.kiem.length} đạt${truot ? ` · <span style="color:var(--bad)">${truot} sai</span>` : ''}</span></div><ul class="checks">
      ${L.kiem.map((k, i) => {
        const cls2 = k.kq === 'dat' ? 'pass' : k.kq === 'truot' ? 'fail' : 'wait';
        const ico = k.kq === 'dat' ? '✓' : k.kq === 'truot' ? '✕' : (k.tu_dong ? '…' : '?');
        const nut = k.tu_dong ? '' : `<div class="mark">
          <button class="y ${k.kq === 'dat' ? 'on' : ''}" data-act="danh-dau" data-i="${i}" data-v="1" title="Đúng như mong đợi">Đúng</button>
          <button class="n ${k.kq === 'truot' ? 'on' : ''}" data-act="danh-dau" data-i="${i}" data-v="0" title="Không đúng">Sai</button></div>`;
        return `<li class="check ${cls2}"><span class="ico">${ico}</span>
          <div><div class="kind ${k.tu_dong ? 'auto' : ''}">${k.tu_dong ? 'Tự kiểm' : 'Tự nhìn'}</div><div class="t">${esc(k.ten)}</div>${k.goi_y ? `<div class="h">${esc(k.goi_y)}</div>` : ''}</div>${nut}</li>`;
      }).join('')}</ul></div>`;

    if (L.dong_thoi_gian.length) {
      const goc = L.san_sang_luc || L.bat_dau;
      html += `<div class="section"><div class="section-head"><h3>Diễn biến</h3><span class="count">tính từ lúc sẵn sàng</span></div>
        <div class="card" style="padding:12px 12px 2px"><ul class="timeline">${L.dong_thoi_gian.map((e) =>
          `<li class="${esc(e.loai)}"><span class="tm">+${dongHo(e.luc - goc)}</span>${esc(e.text)}</li>`).join('')}</ul></div></div>`;
    }
  }
  html += logHTML();
  setHTML(cot, html);
}

function logHTML() {
  const ds = (S.nhat_ky || []).slice(-120);
  return `<div class="section"><details class="log-wrap" ${logOpen ? 'open' : ''}><summary>Nhật ký công cụ (${ds.length})</summary>
    <div class="log">${ds.map((l) => `<div class="${esc(l.muc)}">${new Date(l.luc * 1000).toLocaleTimeString('vi-VN')} ${esc(l.text)}</div>`).join('') || '<div>—</div>'}</div></details></div>`;
}

// Đồng hồ chạy mỗi nửa giây, không vẽ lại cả khối.
function tich() {
  const t = nay();
  document.querySelectorAll('[data-t="tu"]').forEach((el) => { el.textContent = el.dataset.v ? dongHo(t - Number(el.dataset.v)) : '—'; });
  document.querySelectorAll('[data-t="con"]').forEach((el) => { el.textContent = dongHo(Number(el.dataset.v) - t); });
  document.querySelectorAll('[data-t="thanh"]').forEach((el) => {
    const pct = Math.min(100, Math.max(0, ((t - Number(el.dataset.v)) / Number(el.dataset.tong)) * 100));
    el.style.width = pct + '%';
  });
}
setInterval(() => S && tich(), 500);

// ------------------------------------------------------------------ kiosk co giãn
function coGian() {
  const stage = $('#kioskStage');
  const w = stage.clientWidth - 28;
  const h = Math.max(240, window.innerHeight * 0.62);
  const k = Math.min(1, w / 1024, h / 600);
  const f = $('#kioskFrame');
  f.style.width = Math.floor(1024 * k) + 'px';
  f.style.height = Math.floor(600 * k) + 'px';
  $('#kiosk').style.transform = `scale(${k})`;
}
new ResizeObserver(coGian).observe($('#kioskStage'));
window.addEventListener('resize', coGian);

// ------------------------------------------------------------------ bấm
document.addEventListener('click', async (ev) => {
  const kbBtn = ev.target.closest('.scenario');
  if (kbBtn) { chay(kbBtn.dataset.kb); return; }
  const el = ev.target.closest('[data-act]');
  if (!el || el.disabled) return;
  const act = el.dataset.act;
  if (act === 'chay') chay(el.dataset.kb, true);
  else if (act === 'dung') lam('/api/dung', {}, 'Đã dừng lượt thử.');
  else if (act === 'cua') { el.disabled = true; await lam('/api/cua', { viec: el.dataset.viec }); }
  else if (act === 'ktv') { el.disabled = true; await lam('/api/ktv', { viec: el.dataset.viec }); }
  else if (act === 'danh-dau') {
    const i = Number(el.dataset.i);
    const daChon = el.classList.contains('on');
    await lam('/api/danh-dau', { i, dung: daChon ? null : el.dataset.v === '1' });
  } else if (act === 'chep') {
    try { await navigator.clipboard.writeText(el.dataset.ma); toast(`Đã chép mã ${el.dataset.ma} — bấm vào ô nhập trên kiosk rồi Ctrl+V.`, 'ok'); }
    catch { toast('Trình duyệt không cho chép — gõ tay mã này.', 'bad'); }
  } else if (act === 'bao-dong') lam('/api/cua', { viec: 'bao-dong', so_o: Number(el.dataset.o) });
  else if (act === 'dong-o') lam('/api/cua', { viec: 'dong-o', so_o: Number(el.dataset.o) });
  else if (act === 'nguon-don') { veNguonDon(el.dataset.nguon); lam('/api/cai-dat', { chuan_bi_don: el.dataset.nguon }); }
  else if (act === 'tim-o-ket') lam('/api/tim-o-ket', {}, 'Đã kiểm tra lại cửa các ô.');
  else if (act === 'an-banner') { anBanner = true; $('#bannerOKet').hidden = true; }
  else if (act === 'bat-kiosk') lam('/api/bat-kiosk', {}, 'Đang bật lại kiosk…');
});

document.addEventListener('toggle', (ev) => {
  if (ev.target.matches && ev.target.matches('details.log-wrap')) logOpen = ev.target.open;
}, true);

async function chay(id, laiTuDau = false) {
  const L = S && S.luot;
  if (L && L.giai_doan === 'san-sang') {
    const kb = S.kich_ban.find((x) => x.id === L.kb);
    const hoiLai = laiTuDau && L.kb === id
      ? `Chạy lại "${kb.ten}" từ đầu? Đơn của lượt hiện tại sẽ được dọn (huỷ / lấy ra / kết thúc thuê).`
      : `Đang chạy "${kb ? kb.ten : L.kb}". Dừng lượt này và chạy tình huống mới? Đơn của lượt cũ sẽ được dọn.`;
    if (!confirm(hoiLai)) return;
  }
  if (!S.cau_hinh.co_mat_khau && id && (S.kich_ban.find((x) => x.id === id) || {}).chuan_bi !== 'khong') {
    moCaiDat(true);
    return;
  }
  await lam('/api/chay', { id });
}

$('#btnTaiLai').addEventListener('click', () => { kioskSrc = ''; $('#kiosk').src = 'about:blank'; setTimeout(hoi, 50); });
$('#oskToggle').checked = osk;
$('#oskToggle').addEventListener('change', (e) => { osk = e.target.checked; localStorage.setItem('kiosk-thu-osk', osk ? '1' : '0'); kioskSrc = ''; hoi(); });
$('#btnDonDep').addEventListener('click', async () => {
  if (!confirm('Dọn mọi đơn thử còn dở do công cụ tạo (huỷ đơn chưa bỏ hàng, lấy hàng ra, kết thúc thuê) và hoàn tất phiếu thử còn mở?')) return;
  const d = await lam('/api/don-dep', {});
  if (d) toast(d.ds.length ? d.ds.join('\n') : 'Không còn gì để dọn.', 'ok');
});

// ------------------------------------------------------------------ cài đặt
const VAI = { gui: 'Người gửi / người thuê', nhan: 'Người nhận', ktv: 'KTV tủ' };

function dongTaiKhoan(vai, tk) {
  const cfg = S.cau_hinh;
  const daLuu = tk && (cfg.co_mat_khau_rieng || []).includes(tk);
  return `<div class="acc-row" data-vai="${vai}">
    <span class="acc-role">${VAI[vai]}</span>
    <input class="acc-id" type="text" value="${esc(tk || '')}" placeholder="Email hoặc số điện thoại" autocomplete="off" spellcheck="false">
    <input class="acc-pw" type="password" autocomplete="new-password"
      placeholder="${daLuu ? 'Đã lưu — trống = giữ nguyên' : 'Trống = dùng mật khẩu chung'}">
    ${vai === 'ktv' ? '<button type="button" class="icon-btn" data-xoa-tk title="Bỏ tài khoản KTV này" aria-label="Bỏ">✕</button>' : '<span></span>'}
  </div>`;
}

function moCaiDat(lanDau = false) {
  const cfg = S.cau_hinh;
  veChonTu(cfg.locker_id);
  $('#dsTaiKhoan').innerHTML = dongTaiKhoan('gui', cfg.nguoi_gui) + dongTaiKhoan('nhan', cfg.nguoi_nhan)
    + (cfg.ktv || []).map((k) => dongTaiKhoan('ktv', k)).join('');
  const mk = $('#oMatKhau');
  mk.value = '';
  mk.disabled = cfg.mat_khau_tu_bien_moi_truong;
  mk.placeholder = cfg.mat_khau_tu_bien_moi_truong ? 'Đang lấy từ biến môi trường LOCKR_DEMO_PASSWORD'
    : cfg.co_mat_khau ? 'Đã lưu — trống = giữ nguyên' : 'VD mật khẩu chung của các tài khoản demo';
  $('#caiDatGhiChu').innerHTML = (lanDau ? '<b>Lần đầu dùng:</b> nhập tài khoản và mật khẩu để công cụ tạo đơn thử — tài khoản demo (mật khẩu chung, hỏi trưởng nhóm) hoặc tài khoản thật của bạn. ' : '')
    + `Cấu hình lưu ở <code>${esc(cfg.file)}</code> trên máy này.`;
  $('#loiCaiDat').hidden = true;
  $('#ketQuaTaiKhoan').innerHTML = '';
  $('#hopCaiDat').showModal();
}

$('#btnThemKtv').addEventListener('click', () => {
  $('#dsTaiKhoan').insertAdjacentHTML('beforeend', dongTaiKhoan('ktv', ''));
  const o = $('#dsTaiKhoan').querySelectorAll('.acc-id');
  o[o.length - 1].focus();
});
$('#dsTaiKhoan').addEventListener('click', (e) => {
  const nut = e.target.closest('[data-xoa-tk]');
  if (nut) nut.closest('.acc-row').remove();
});

// Ô chọn tủ: tủ nhận đơn trước, tủ không nhận đơn (chỉ thử mã sai) sau.
const NHOM_TU = [
  ['nhan', 'Nhận đơn mới'],
  ['khong-don', 'Không nhận đơn mới — chỉ thử "Nhập mã sai"'],
];
function moTaTu(t) {
  if (!t) return 'Chưa đọc được danh sách tủ — kiểm tra mạng rồi mở lại Cài đặt.';
  const ds = [t.online
    ? 'Đang có bộ điều khiển trả lời (máy giả lập trên VM, hoặc máy khác đang chạy tủ ảo này — khi đó chờ người kia tắt).'
    : 'Tủ ảo: chọn tủ này thì máy bạn chạy bộ điều khiển thật của Pi (main.py) với phần cứng giả, MAC ảo cố định — '
      + 'khoá, cảm biến cửa là giả, còn lại (lệnh mở ô, đơn, thông báo, phiếu) đi qua production như tủ thật. '
      + 'Tủ phải được admin gán MAC ảo một lần (web admin › Thiết bị) thì app mới cho đặt đơn.'];
  if (!t.nhan_don) ds.push(`Tủ ${t.ly_do || 'không nhận đơn mới'}: chỉ chạy được "Nhập mã sai".`);
  const ktv = `KTV phụ trách: ${t.ktv_ten || 'chưa có'}`;
  if (t.ktv_co === true) ds.push(`${ktv} — có tài khoản trong danh sách bên dưới: công cụ tự theo dõi và hoàn tất phiếu.`);
  else if (t.ktv_co === false) ds.push(`${ktv} — chưa có tài khoản trong danh sách bên dưới: phiếu và thông báo vẫn tới KTV đó như vận hành thật, các mục kiểm về phiếu thành Tự nhìn.`);
  else ds.push(`${ktv}.`);
  return ds.join(' ');
}
let tuDaVe = '';
function veChonTu(chon) {
  const ds = S.tu || [];
  tuDaVe = JSON.stringify(ds);
  const nhan = (t) => `${t.code || t.id}${t.name ? ' · ' + t.name : ''} (${t.id})${t.online ? ' · đang có bộ điều khiển' : ' · tủ ảo chạy trên máy này'}`;
  let html = NHOM_TU.map(([k, ten]) => {
    const nhom = ds.filter((t) => (t.nhan_don ? 'nhan' : 'khong-don') === k);
    return nhom.length ? `<optgroup label="${esc(ten)}">${nhom.map((t) =>
      `<option value="${t.id}" ${String(t.id) === String(chon) ? 'selected' : ''}>${esc(nhan(t))}</option>`).join('')}</optgroup>` : '';
  }).join('');
  if (!ds.some((t) => String(t.id) === String(chon))) html = `<option value="${esc(chon)}" selected>Tủ ${esc(chon)}</option>` + html;
  $('#chonTu').innerHTML = html;
  $('#tuGhiChu').textContent = moTaTu(ds.find((t) => String(t.id) === String(chon)));
}
$('#chonTu').addEventListener('change', (e) => {
  $('#tuGhiChu').textContent = moTaTu((S.tu || []).find((t) => String(t.id) === e.target.value));
});

async function luuCaiDat() {
  const f = $('#formCaiDat');
  const dong = [...$('#dsTaiKhoan').querySelectorAll('.acc-row')].map((r) => ({
    vai: r.dataset.vai, tk: r.querySelector('.acc-id').value.trim(), mk: r.querySelector('.acc-pw').value,
  }));
  const lay = (vai) => (dong.find((d) => d.vai === vai) || {}).tk || '';
  const body = {
    locker_id: Number(f.locker_id.value), nguoi_gui: lay('gui'), nguoi_nhan: lay('nhan'),
    ktv: dong.filter((d) => d.vai === 'ktv' && d.tk).map((d) => d.tk),
    mat_khau_rieng: Object.fromEntries(dong.filter((d) => d.tk && d.mk).map((d) => [d.tk, d.mk])),
  };
  if (f.mat_khau.value) body.mat_khau = f.mat_khau.value;
  try {
    const d = await post('/api/cai-dat', body);
    if (!d.ok) { $('#loiCaiDat').hidden = false; $('#loiCaiDat').textContent = d.loi_ds.join('\n'); return false; }
    f.mat_khau.value = '';
    $('#dsTaiKhoan').querySelectorAll('.acc-pw').forEach((o) => { o.value = ''; o.placeholder = 'Đã lưu — trống = giữ nguyên'; });
    await hoi();
    return true;
  } catch (e) {
    $('#loiCaiDat').hidden = false; $('#loiCaiDat').textContent = e.message;
    return false;
  }
}

$('#btnCaiDat').addEventListener('click', () => moCaiDat());
// Enter trong ô nhập = Lưu (không đóng hộp thoại khi chưa lưu được).
$('#formCaiDat').addEventListener('submit', async (ev) => {
  if (ev.submitter && ev.submitter.value === 'huy') return;
  ev.preventDefault();
  if (await luuCaiDat()) { $('#hopCaiDat').close(); toast('Đã lưu cài đặt.', 'ok'); }
});
$('#btnLuu').addEventListener('click', async () => { if (await luuCaiDat()) { $('#hopCaiDat').close(); toast('Đã lưu cài đặt.', 'ok'); } });
$('#btnKiemTk').addEventListener('click', async (e) => {
  const btn = e.currentTarget;
  if (!(await luuCaiDat())) return;
  btn.disabled = true;
  $('#ketQuaTaiKhoan').innerHTML = '<span class="muted">Đang đăng nhập thử…</span>';
  try {
    const d = await post('/api/kiem-tai-khoan', {});
    $('#ketQuaTaiKhoan').innerHTML = d.ds.map((x) => x.ok
      ? `<div class="ok">✓ ${esc(x.email)}${x.ten ? ' — ' + esc(x.ten) : ''}${(x.vai_tro || []).length ? ` <span class="muted">(${esc(x.vai_tro.join(', '))})</span>` : ''}</div>`
      : `<div class="bad">✕ ${esc(x.email)} — ${esc(x.loi)}</div>`).join('');
    setTimeout(() => veChonTu($('#chonTu').value), 2500); // nhãn KTV của tủ cập nhật sau khi đăng nhập KTV
  } catch (err) {
    $('#ketQuaTaiKhoan').innerHTML = `<div class="bad">${esc(err.message)}</div>`;
  }
  btn.disabled = false;
});

hoi();
