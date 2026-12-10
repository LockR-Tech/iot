'use strict';
// Bảng thử kiosk ảo — giao diện. Hỏi trạng thái mỗi giây (api/trang-thai), gửi thao tác bằng POST JSON.
// Đường dẫn TƯƠNG ĐỐI: trang chạy được cả ở http://127.0.0.1:3010/ lẫn sau Nginx ở /thu-kiosk/ trên VM.
// Trạm thử trên VM (S.tram.che_do === 'vm'): mỗi trình duyệt tự nhớ tủ đang thử (?tu= / localStorage) và gửi kèm
// `tu` trong mọi yêu cầu; `ai` = mã ngẫu nhiên của trình duyệt, để biết lượt đang chạy có phải của mình không.

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
// **chữ đậm** = nút trên kiosk / app; số trong ** ** = mã ⇒ hiện kiểu mã.
const md = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, (_, x) => (/^\d{4,}$/.test(x) ? `<code>${x}</code>` : `<b>${x}</b>`));

let S = null;            // trạng thái mới nhất từ máy chủ
let TRAM = false;        // đang dùng trạm thử trên VM (nhiều tủ, nhiều người)
let TU = new URLSearchParams(location.search).get('tu') || localStorage.getItem('kiosk-thu-tu') || '';
const AI = localStorage.getItem('kiosk-thu-ai') || Math.random().toString(36).slice(2, 12);
localStorage.setItem('kiosk-thu-ai', AI);
let lech = 0;            // giờ máy chủ − giờ trình duyệt (giây)
let kioskSrc = '';
let osk = localStorage.getItem('kiosk-thu-osk') === '1';
let logOpen = false;
let anBanner = false;
const nay = () => Date.now() / 1000 + lech;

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
  const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tu: TU || null, ai: AI, ...body }) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok || d.loi) throw new Error(d.loi || 'HTTP ' + r.status);
  return d;
}

async function lam(path, body, thanhCong) {
  try {
    const d = await post(path, body);
    if (d.tin) toast(d.tin, 'ok');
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
    const r = await fetch('api/trang-thai' + (TU ? '?tu=' + encodeURIComponent(TU) : ''), { cache: 'no-store' });
    S = await r.json();
    TRAM = !!(S.tram && S.tram.che_do === 'vm');
    if (!TRAM) TU = S.cau_hinh.locker_id == null ? '' : String(S.cau_hinh.locker_id);
    lech = S.bay_gio - Date.now() / 1000;
    ve();
  } catch {
    $('#chipKiosk').innerHTML = '<i class="dot off"></i>Mất kết nối công cụ';
  }
  hoiHen = setTimeout(hoi, 1000);
}

// ------------------------------------------------------------------ vẽ
function tuDangChon() {
  return (S.tu || []).find((t) => String(t.id) === String(S.cau_hinh.locker_id));
}

function ve() {
  const A = S.tu_ao || {};
  const tu = tuDangChon();
  const chip = $('#chipTu');
  if (S.cau_hinh.locker_id == null) {
    chip.innerHTML = '<i class="dot off"></i>Chưa chọn tủ';
    chip.title = '';
  } else if (S.dang_doi_tu) {
    chip.innerHTML = '<i class="dot wait"></i>Tủ ảo đang khởi động…';
  } else if (A.che_do === 'tu-ao') {
    const tt = !A.chay ? 'đã dừng' : A.gan ? 'Hoạt động' : A.gan === false ? 'chưa gán' : A.noi ? 'đang kiểm…' : 'đang nối…';
    chip.innerHTML = `<i class="dot ${!A.chay || A.gan === false ? 'off' : A.gan ? 'on' : 'wait'}"></i>Tủ ảo ${tt}`;
    chip.title = `Phần mềm bộ điều khiển thật (main.py) đang chạy trên ${TRAM ? 'trạm thử (máy chủ)' : 'máy này'}, chỉ khoá và cảm biến cửa là giả. MAC ${A.mac || '—'}.`;
  } else if (A.che_do === 'ban') {
    chip.innerHTML = '<i class="dot off"></i>Tủ đang bận';
    chip.title = S.ly_do_ban || '';
  } else {
    chip.innerHTML = '<i class="dot wait"></i>Đang chuẩn bị…';
  }
  const k = S.kiosk || {};
  $('#chipKiosk').innerHTML = `<i class="dot ${k.chay ? 'on' : k.dang_bat ? 'wait' : 'off'}"></i>Kiosk ${k.chay ? (TRAM ? 'sẵn sàng' : 'đang chạy') : k.dang_bat ? 'đang bật…' : 'chưa chạy'}`;
  document.body.classList.toggle('tram', TRAM);

  veChonTu(tu);
  veBanner();
  veDanhSach();
  veKiosk();
  const L = S.luot;
  veCua(L);
  veCotPhai(L);
  tich();
}

// Ô chọn tủ: tủ nhận đơn trước, tủ không nhận đơn (chỉ thử mã sai) sau. Không vẽ lại khi đang mở.
let tuDaVe = '';
function veChonTu() {
  const sel = $('#chonTu');
  const chon = S.cau_hinh.locker_id;
  const khoa = JSON.stringify([S.tu, chon]);
  if (khoa === tuDaVe || document.activeElement === sel) return;
  tuDaVe = khoa;
  const ds = S.tu || [];
  const TT = { 'hoat-dong': '', 'chua-gan': ' — chưa gán bộ điều khiển', 'ban': ' — đang bận', 'dang-bat': ' — đang khởi động', 'tat': ' — chưa chạy' };
  const nhan = (t) => `${t.code || t.id}${t.name ? ' · ' + t.name : ''}`
    + (TRAM ? (TT[t.tinh_trang] ?? '') + (t.dang_thu ? ' · có người đang thử' : '')
      : (t.online && String(t.id) !== String(chon) ? ' — đang có bộ điều khiển trả lời' : ''));
  const nhom = [['Nhận đơn mới', ds.filter((t) => t.nhan_don)], ['Không nhận đơn mới (chỉ thử "Nhập mã sai")', ds.filter((t) => !t.nhan_don)]];
  let html = chon == null ? '<option value="" selected>— Chọn tủ ảo để thử —</option>' : '';
  if (!ds.length) html += `<option value="${esc(chon ?? '')}" selected>${chon == null ? 'Đang tải danh sách tủ…' : 'Tủ ' + esc(chon)}</option>`;
  html += nhom.map(([ten, ts]) => (ts.length ? `<optgroup label="${esc(ten)}">${ts.map((t) =>
    `<option value="${t.id}" ${String(t.id) === String(chon) ? 'selected' : ''}>${esc(nhan(t))}</option>`).join('')}</optgroup>` : '')).join('');
  sel.innerHTML = html;
}

function veBanner() {
  const A = S.tu_ao || {};
  const b = $('#bannerTu');
  let html = '';
  if (S.cau_hinh.locker_id == null) {
    html = TRAM
      ? `<b>Chọn tủ ảo để thử ở ô "Tủ" phía trên.</b><span>Mọi tủ trừ tủ thật CAB-TU01 — ${S.tram.hoat_dong || 0}/${S.tram.so_tu || 0} tủ ảo đang "Hoạt động" trên trạm thử. Mỗi tủ chạy đúng phần mềm bộ điều khiển của Pi, chỉ khoá và cảm biến cửa là giả.</span>`
      : '<b>Chọn tủ ảo để thử ở ô "Tủ" phía trên.</b><span>Mọi tủ trừ tủ thật CAB-TU01. Máy này sẽ chạy bộ điều khiển của tủ đó, với khoá và cảm biến cửa giả.</span>';
  } else if (A.che_do === 'ban' && S.ly_do_ban) {
    html = `<b>⚠ ${esc(S.ly_do_ban)}</b>`;
  } else if (A.che_do === 'tu-ao' && A.chay && A.gan === false) {
    html = `<b>⚠ Tủ ảo chạy rồi nhưng tủ vẫn "Mất kết nối" — app sẽ không cho đặt đơn ở tủ này.</b>
      <span>Bộ điều khiển ảo <code>${esc(A.mac)}</code> chưa được gán vào tủ. Admin gán MỘT lần: web admin › Thiết bị → ${esc(A.mac)} → Gán vào tủ (bỏ chọn thử mở từng ô). Trong lúc chờ, chọn tủ khác.</span>`;
  } else if (!S.dang_doi_tu && S.ly_do_ban) {
    html = `<b>⚠ ${esc(S.ly_do_ban)}</b>`;
  }
  b.hidden = !html;
  setHTML(b, html);

  const o = $('#bannerOKet');
  const ket = S.o_ket || [];
  if (!ket.length || anBanner) { o.hidden = true; return; }
  o.hidden = false;
  setHTML(o, `<b>⚠ Máy chủ đang ghi cửa ${ket.map((x) => '#' + x.so_o).join(', ')} của tủ là MỞ.</b>
    <span>Thường do lần trước bảng thử bị tắt ngang khi đang giữ cửa. Báo đóng để ô dùng lại được.</span>
    ${ket.map((x) => `<button class="btn btn-sm btn-warn" data-act="bao-dong" data-o="${x.so_o}">Báo đóng ô #${x.so_o}</button>`).join('')}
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
    const on = dangChay === kb.id;
    const nhanChay = on ? (L.giai_doan === 'chuan-bi' ? '● Chờ bắt đầu' : '● Đang chạy') : '▶ Chạy';
    html += `<button class="scenario ${on ? 'active' : ''}" data-kb="${esc(kb.id)}">
      <span class="s-run">${nhanChay}</span>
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
  const spin = ov.querySelector('.spinner');
  if (k.loi && !k.dang_bat) {
    setHTML($('#kioskOverlayText'), `<div>Không bật được kiosk</div><div style="font-weight:400;font-size:12.5px;max-width:520px;white-space:pre-wrap">${esc(k.loi)}</div>
      ${TRAM ? '' : '<button class="btn btn-sm" data-act="bat-kiosk" style="margin-top:8px">Thử bật lại</button>'}`);
    spin.hidden = true;
  } else if (S.cau_hinh.locker_id == null) {
    setHTML($('#kioskOverlayText'), 'Chọn tủ ở ô "Tủ" phía trên để bật kiosk của tủ đó.');
    spin.hidden = true;
  } else {
    spin.hidden = false;
    setHTML($('#kioskOverlayText'), TRAM ? 'Đang tải kiosk…'
      : 'Đang bật kiosk…<div style="font-weight:400;font-size:12.5px;margin-top:4px">Lần đầu có thể mất 1–3 phút để cài thư viện.</div>');
  }
}

const IC_MO = '<svg viewBox="0 0 24 24" class="ic"><path d="M3 21h18M5 21V4a1 1 0 0 1 1-1h7v18M13 3l6 2v16"/><circle cx="10.5" cy="12" r="1"/></svg>';
const IC_DONG = '<svg viewBox="0 0 24 24" class="ic"><path d="M4 21h16M6 21V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v17"/><circle cx="14.5" cy="12" r="1"/></svg>';

function cuaKhac(boQua) {
  // Cửa đang mở ngoài ô của tình huống: nút Đóng cửa cho từng ô (= khách đóng cửa).
  const A = S.tu_ao || {};
  const mo = (A.cua_mo || []).filter((o) => o !== boQua);
  let html = '';
  if (mo.length) {
    html += `<div class="door-others"><span class="muted">${boQua ? 'Ô khác đang mở' : 'Đang mở'}:</span>
      ${mo.map((o) => `<button class="btn btn-sm btn-danger" data-act="dong-o" data-o="${o}">${IC_DONG} Đóng cửa ô #${o}</button>`).join('')}</div>`;
  }
  if (S.cau_hinh.locker_id != null && !S.dang_doi_tu && A.che_do === 'tu-ao' && !A.chay) {
    html += `<div class="door-others"><span class="muted">Bộ điều khiển tủ ảo đã dừng.</span>
      <button class="btn btn-sm btn-primary" data-act="cua" data-viec="bat-tu-ao">Bật lại tủ ảo</button></div>`;
  }
  return html;
}

function veCua(L) {
  const el = $('#cuaNoiDung');
  const A = S.tu_ao || {};
  const theoDoi = L && L.giai_doan === 'san-sang';
  $('#cuaTieuDe').textContent = theoDoi && L.so_o ? `Cửa ô #${L.so_o}${L.vong > 1 ? ` · vòng ${L.vong}` : ''}` : 'Cửa ô';
  if (!(theoDoi && L.so_o)) {
    // Chưa có ô của tình huống: cho biết lần mở tới cửa sẽ thế nào, và cho bật / tắt "giữ mở" khi dùng tự do.
    let dong;
    if (theoDoi) {
      dong = `<p class="door-mode">Chờ ô mở trên kiosk — <b>${esc(L.cua.mo_ta)}</b>.</p>`;
    } else if (L && L.giai_doan === 'chuan-bi' && L.tu_bat_dau && A.hen_giu) {
      dong = `<p class="door-mode">Đang chuẩn bị: mở ô vì việc khác thì cửa tự đóng; <b>${esc(L.cua.mo_ta)}</b> và tình huống tự bắt đầu.</p>`;
    } else if (A.giu) {
      dong = `<p class="door-mode">Đang <b>giữ cửa ô #${A.giu.so_o} mở</b> (khách quên đóng).</p>
        <div class="door-actions"><button class="btn btn-danger" data-act="cua" data-viec="dong">${IC_DONG} Đóng cửa ô #${A.giu.so_o}</button></div>`;
    } else if (A.hen_giu) {
      dong = `<p class="door-mode">Ô mở tới sẽ được <b>GIỮ MỞ</b> tới khi bạn bấm Đóng cửa (khách quên đóng).</p>
        <div class="door-actions"><button class="btn" data-act="cua" data-viec="huy-giu">Thôi, để cửa tự đóng</button></div>`;
    } else {
      dong = `<p class="door-mode">Ô mở trên kiosk hay app thì cửa <b>tự đóng sau khoảng ${A.tu_dong_sau || 6} giây</b> (khách đóng cửa ngay).</p>
        ${A.chay ? '<div class="door-actions"><button class="btn" data-act="cua" data-viec="giu" title="Ô nào mở tiếp theo thì giữ cửa mở tới khi bạn bấm Đóng cửa">Giữ mở lần mở tới</button></div>' : ''}`;
    }
    setHTML(el, `<div class="door">${dong}</div>${cuaKhac(null)}`);
    return;
  }
  const c = L.cua;
  const giu = A.giu && A.giu.so_o === L.so_o ? A.giu : null;
  const trang = c.mo ? 'open' : c.mo_luc ? 'closed' : 'idle';
  const pill = { open: `${IC_MO} MỞ`, closed: `${IC_DONG} ĐÓNG`, idle: `${IC_DONG} Chưa mở` }[trang];
  const gio = trang === 'open' ? `<span class="door-time" data-t="tu" data-v="${c.mo_luc}"></span><span class="muted">từ lúc mở</span>`
    : trang === 'closed' ? `<span class="muted">đã đóng được</span> <span class="door-time" data-t="tu" data-v="${c.dong_luc || ''}"></span>`
      : '';
  let cheDo;
  if (giu) {
    cheDo = giu.dong_sau ? `Bảng thử đang <b>giữ cửa mở</b> — tự đóng sau <b data-t="con" data-v="${giu.mo_luc + giu.dong_sau}"></b>.`
      : 'Bảng thử đang <b>giữ cửa mở</b> (khách quên đóng) tới khi bạn bấm <b>Đóng cửa</b>.';
  } else {
    cheDo = esc(c.sau || `Các lần mở sau: cửa tự đóng sau khoảng ${A.tu_dong_sau || 6} giây như khách bình thường.`);
  }
  let thanh = '';
  if (c.mo_luc && c.mo && giu && !giu.dong_sau) {
    const tong = c.phieu_den - c.mo_luc;
    thanh = `<div><div class="progress"><div class="win" style="left:${(L.moc / tong) * 100}%;right:0"></div><div class="bar" data-t="thanh" data-v="${c.mo_luc}" data-tong="${tong}"></div></div>
      <div class="progress-label"><span>Cửa mở</span><span>mốc ${esc(thoiLuong(L.moc))}</span><span>phiếu trước ~${esc(thoiLuong(tong))}</span></div></div>`;
  }
  const nut = giu ? `<div class="door-actions"><button class="btn btn-danger" data-act="cua" data-viec="dong">${IC_DONG} Đóng cửa ô #${L.so_o}</button></div>` : '';
  const o = `<div class="door-box"><span class="muted">Ô #${L.so_o} trên hệ thống:</span> <b>${esc(L.ten_o)}</b>${L.o_ly_do ? ` <span class="muted">(${esc(L.o_ly_do)})</span>` : ''}</div>`;
  setHTML(el, `<div class="door">
    <div class="door-top"><span class="door-pill ${trang}">${pill}</span>${gio}</div>
    <div class="door-mode">${cheDo}</div>
    ${thanh}${o}${nut}
  </div>${cuaKhac(L.so_o)}`);
}

const PHASE = {
  'chuan-bi': ['phase-prep', '● Chuẩn bị'],
  'san-sang': ['phase-ready', '● Đang thử — làm trên kiosk'],
  'loi': ['phase-err', '✘ Chưa chạy được'],
  'dung': ['phase-stop', '■ Đã dừng'],
};

function veCotPhai(L) {
  const cot = $('#cotPhai');
  if (!L) {
    setHTML(cot, `<div class="card welcome">
      <h3>Bắt đầu thử</h3>
      <div class="muted">Bảng thử chỉ là phần cứng của tủ: ${TRAM ? 'trạm thử (máy chủ)' : 'máy này'} chạy đúng phần mềm bộ điều khiển của Pi, khoá và cảm biến cửa là giả. Đơn, mã, thông báo, phiếu đi qua production như tủ thật — bạn đặt đơn trên app bằng tài khoản đang có.</div>
      <ol>
        <li>Chọn <b>tủ</b> ở thanh trên cùng (chờ chip "Tủ ảo Hoạt động").</li>
        <li>Chọn một <b>tình huống</b> ở cột trái, làm phần <b>Chuẩn bị</b> trên app / kiosk rồi bấm <b>▶ Bắt đầu</b>.</li>
        <li>Làm theo <b>Các bước</b>: bảng thử tự đóng hoặc giữ cửa ô đúng tình huống (đóng ngay / quên đóng).</li>
        <li>Xem <b>Kết quả mong đợi</b>: mục TỰ KIỂM bảng thử tự chấm theo cửa và trạng thái ô; mục TỰ XEM bạn xem trên kiosk / app / web rồi bấm Đúng / Sai.</li>
      </ol>
      <div class="hint">Không chọn tình huống vẫn dùng được như tủ thật: cửa tự đóng sau vài giây; muốn khách "quên đóng" thì bấm <b>Giữ mở lần mở tới</b> ở thẻ Cửa ô.</div>
    </div>${logHTML()}`);
    return;
  }
  const [cls, nhan] = PHASE[L.giai_doan] || ['phase-stop', L.giai_doan];
  const kb = S.kich_ban.find((x) => x.id === L.kb) || {};
  const dangChay = ['chuan-bi', 'san-sang'].includes(L.giai_doan);
  let html = `<div class="card run-head">
    <div><span class="phase ${cls}">${nhan}</span></div>
    <div><div class="run-title">${esc(kb.ten)}</div><div class="run-sub">${esc(kb.tom_tat)}</div></div>
    <div class="run-actions">
      <button class="btn btn-sm" data-act="chay" data-kb="${esc(L.kb)}">↻ Làm lại từ đầu</button>
      ${dangChay ? '<button class="btn btn-sm" data-act="dung">■ Dừng</button>' : ''}
    </div>
  </div>`;
  if (L.giai_doan === 'loi') html += `<div class="err-box" style="margin-bottom:12px">${esc(L.loi)}</div>`;
  if (TRAM && dangChay && L.chu && L.chu !== AI) {
    html += '<div class="note run-note">👥 Lượt này do <b>người khác</b> bắt đầu trên cùng tủ — bạn đang xem chung. Chạy tình huống khác sẽ dừng lượt của họ; muốn thử riêng thì chọn tủ khác.</div>';
  }
  html += (L.luu_y || []).map((c) => `<div class="note run-note">ℹ ${esc(c)}</div>`).join('');

  if (L.chuan_bi.length) {
    const xong = L.giai_doan !== 'chuan-bi';
    html += `<div class="section ${xong ? 'dimmed' : ''}"><div class="section-head"><h3>1 · Chuẩn bị</h3><span class="count">${xong ? 'đã xong' : 'cửa tự đóng như thường'}</span></div>
      <ol class="steps">${L.chuan_bi.map((b) => `<li>${md(b)}</li>`).join('')}</ol>`;
    if (L.giai_doan === 'chuan-bi') {
      html += `<div class="start-box"><button class="btn btn-primary btn-lg" data-act="bat-dau" ${L.chuan_bi_xong ? '' : 'disabled'}>▶ Bắt đầu</button>
        <div class="muted">Bấm khi đã làm xong phần chuẩn bị. Từ lúc bấm: ${esc(L.cua.mo_ta)}.${L.tu_bat_dau ? ' Quên bấm cũng được: lần mở đó tự bắt đầu tình huống.' : ''}</div></div>`;
    }
    html += '</div>';
  }
  html += `<div class="section ${L.giai_doan === 'chuan-bi' ? 'dimmed' : ''}"><div class="section-head"><h3>${L.chuan_bi.length ? '2 · ' : ''}Các bước</h3>
    ${L.giai_doan === 'chuan-bi' ? '<span class="count">sau khi bấm Bắt đầu</span>' : ''}</div>
    <ol class="steps">${L.buoc.map((b) => `<li>${md(b)}</li>`).join('')}</ol></div>`;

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
          <div><div class="kind ${k.tu_dong ? 'auto' : ''}">${k.tu_dong ? 'Tự kiểm' : 'Tự xem'}</div><div class="t">${esc(k.ten)}</div>${k.goi_y ? `<div class="h">${esc(k.goi_y)}</div>` : ''}</div>${nut}</li>`;
      }).join('')}</ul></div>`;

    if (L.dong_thoi_gian.length) {
      const goc = L.san_sang_luc || L.bat_dau;
      html += `<div class="section"><div class="section-head"><h3>Diễn biến</h3><span class="count">tính từ lúc bắt đầu</span></div>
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
  else if (act === 'bat-dau') { el.disabled = true; await lam('api/bat-dau', {}); }
  else if (act === 'dung') lam('api/dung', {}, 'Đã dừng tình huống.');
  else if (act === 'cua') { el.disabled = true; await lam('api/cua', { viec: el.dataset.viec }); }
  else if (act === 'danh-dau') {
    const i = Number(el.dataset.i);
    const daChon = el.classList.contains('on');
    await lam('api/danh-dau', { i, dung: daChon ? null : el.dataset.v === '1' });
  } else if (act === 'bao-dong') lam('api/cua', { viec: 'bao-dong', so_o: Number(el.dataset.o) });
  else if (act === 'dong-o') lam('api/cua', { viec: 'dong-o', so_o: Number(el.dataset.o) });
  else if (act === 'tim-o-ket') lam('api/tim-o-ket', {}, 'Đã kiểm tra lại cửa các ô.');
  else if (act === 'an-banner') { anBanner = true; $('#bannerOKet').hidden = true; }
  else if (act === 'bat-kiosk') lam('api/bat-kiosk', {}, 'Đang bật lại kiosk…');
});

document.addEventListener('toggle', (ev) => {
  if (ev.target.matches && ev.target.matches('details.log-wrap')) logOpen = ev.target.open;
}, true);

async function chay(id, laiTuDau = false) {
  const L = S && S.luot;
  if (TRAM && L && ['chuan-bi', 'san-sang'].includes(L.giai_doan) && L.chu && L.chu !== AI
    && !confirm('Tủ này đang có NGƯỜI KHÁC thử. Chạy tình huống mới sẽ dừng lượt của họ. Tiếp tục?')) return;
  if (L && L.giai_doan === 'san-sang') {
    const kb = S.kich_ban.find((x) => x.id === L.kb);
    const hoiLai = laiTuDau && L.kb === id
      ? `Làm lại "${kb.ten}" từ đầu? Cửa đang giữ (nếu có) sẽ được đóng.`
      : `Đang chạy "${kb ? kb.ten : L.kb}". Dừng và chuyển sang tình huống mới?`;
    if (!confirm(hoiLai)) return;
  }
  await lam('api/chay', { id });
}

$('#chonTu').addEventListener('change', async (e) => {
  const v = e.target.value;
  if (!v) return;
  const L = S && S.luot;
  if (!TRAM && L && L.giai_doan === 'san-sang' && !confirm('Đổi tủ sẽ dừng tình huống đang chạy. Tiếp tục?')) { tuDaVe = ''; e.target.blur(); hoi(); return; }
  e.target.blur();
  tuDaVe = '';
  kioskSrc = '';
  if (TRAM) {
    // Trạm thử: tủ ảo nào cũng đang chạy sẵn — chỉ đổi tủ trình duyệt này xem, không đụng lượt của người khác.
    TU = v;
    localStorage.setItem('kiosk-thu-tu', v);
    history.replaceState(null, '', '?tu=' + encodeURIComponent(v));
    hoi();
    return;
  }
  await lam('api/chon-tu', { locker_id: Number(v) });
});
$('#chonTu').addEventListener('focus', () => { if (!(S && (S.tu || []).length)) post('api/doc-tu').then(hoi).catch(() => {}); });
$('#btnTaiLai').addEventListener('click', () => { kioskSrc = ''; $('#kiosk').src = 'about:blank'; setTimeout(hoi, 50); });
$('#oskToggle').checked = osk;
$('#oskToggle').addEventListener('change', (e) => { osk = e.target.checked; localStorage.setItem('kiosk-thu-osk', osk ? '1' : '0'); kioskSrc = ''; hoi(); });

hoi();
