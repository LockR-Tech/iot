'use strict';
// Bảng thử kiosk ảo — giao diện. Hỏi trạng thái mỗi giây (api/trang-thai), gửi thao tác bằng POST JSON.
// Đường dẫn TƯƠNG ĐỐI: trang chạy được cả ở http://127.0.0.1:3010/ lẫn sau Nginx ở /thu-kiosk/ trên VM.
// Trạm thử trên VM (S.tram.che_do === 'vm'): mỗi trình duyệt tự nhớ tủ đang thử (?tu= / localStorage) và gửi kèm
// `tu` trong mọi yêu cầu; `ai` = mã ngẫu nhiên của trình duyệt.
// Chế độ CHỈ HƯỚNG DẪN: bấm một tình huống chỉ hiện hướng dẫn của nó (nhớ ở localStorage), không chạy / chấm gì.
// Cửa ô không tự đóng — người thử bấm "Đóng cửa ô #N" ở thẻ Cửa ô.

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
let CHON = localStorage.getItem('kiosk-thu-kb') || '';   // tình huống đang xem hướng dẫn
const nay = () => Date.now() / 1000 + lech;

const MAU_NHAN = (t) => (/quên/i.test(t) ? 'tag-warn' : /đóng cửa ngay|đóng trước/i.test(t) ? 'tag-ok' : /phiếu/i.test(t) ? 'tag-violet' : /sai/i.test(t) ? 'tag-bad' : 'tag-blue');

function dongHo(giay) {
  if (giay == null || !isFinite(giay)) return '—';
  const am = giay < 0;
  giay = Math.max(0, Math.floor(Math.abs(giay)));
  const m = Math.floor(giay / 60), s = giay % 60;
  return (am ? '−' : '') + m + ':' + String(s).padStart(2, '0');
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
  veCua();
  veCotPhai();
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
  let html = '';
  let nhom = '';
  for (const kb of S.kich_ban) {
    if (kb.nhom !== nhom) { nhom = kb.nhom; html += `<div class="group-label">${esc(nhom)}</div>`; }
    const tags = [`<span class="tag tag-time">⏱ ${esc(kb.thoi_gian)}</span>`]
      .concat(kb.nhan.map((n) => `<span class="tag ${MAU_NHAN(n)}">${esc(n)}</span>`)).join('');
    const on = CHON === kb.id;
    html += `<button class="scenario ${on ? 'active' : ''}" data-kb="${esc(kb.id)}">
      <span class="s-run">${on ? '● Đang xem' : 'Xem hướng dẫn'}</span>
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

function veCua() {
  // Cửa ô KHÔNG tự đóng: mọi ô đang mở hiện ở đây kèm đồng hồ "mở được" và nút Đóng cửa (= khách / KTV đóng cửa).
  const el = $('#cuaNoiDung');
  const A = S.tu_ao || {};
  const luc = A.mo_tu_luc || {};
  const mo = A.cua_mo || [];
  $('#cuaTieuDe').textContent = mo.length ? `Cửa ô · ${mo.length} ô đang mở` : 'Cửa ô';
  let html = '<div class="door"><p class="door-mode">Cửa ô <b>không tự đóng</b>: ô mở trên kiosk / app sẽ mở tới khi bạn bấm <b>Đóng cửa ô #N</b>. Đóng ngay, để quên hay quay lại đóng là do bạn.</p>';
  if (mo.length) {
    html += `<ul class="door-list">${mo.map((o) => `<li><span class="door-pill open">${IC_MO} Ô #${o} MỞ</span>
      <span class="door-time" data-t="tu" data-v="${luc[o] || ''}"></span><span class="muted">mở được</span>
      <button class="btn btn-sm btn-danger" data-act="dong-o" data-o="${o}">${IC_DONG} Đóng cửa ô #${o}</button></li>`).join('')}</ul>`;
  } else if (A.chay) {
    html += '<p class="muted">Không ô nào đang mở.</p>';
  }
  if (A.giu) {
    // Chỉ còn khi ai đó dùng API chạy tình huống cũ (api/chay) — vẫn cho đóng.
    html += `<div class="door-actions"><button class="btn btn-danger" data-act="cua" data-viec="dong">${IC_DONG} Thôi giữ cửa ô #${A.giu.so_o}</button></div>`;
  }
  html += '</div>';
  if (S.cau_hinh.locker_id != null && !S.dang_doi_tu && A.che_do === 'tu-ao' && !A.chay) {
    html += `<div class="door-others"><span class="muted">Bộ điều khiển tủ ảo đã dừng.</span>
      <button class="btn btn-sm btn-primary" data-act="cua" data-viec="bat-tu-ao">Bật lại tủ ảo</button></div>`;
  }
  const ot = S.o_tu;
  if (ot && ot.o && ot.o.length) {
    const mau = { AVAILABLE: 'o-trong', RESERVED: 'o-giu', OCCUPIED: 'o-dung', PENDING_CHECK: 'o-kiem' };
    html += `<div class="o-head"><span>Trạng thái ô trên hệ thống</span><span class="muted">cập nhật <span data-t="tu" data-v="${ot.luc}"></span> trước</span></div>
      <div class="o-grid">${ot.o.map((x) => `<span class="o-cell ${mau[x.trang_thai] || 'o-khac'}" title="${esc(x.loai)}"><b>#${x.so_o}</b>${esc(x.ten)}</span>`).join('')}</div>`;
  }
  setHTML(el, html);
}

function veCotPhai() {
  const cot = $('#cotPhai');
  const kb = (S.kich_ban || []).find((x) => x.id === CHON);
  if (!kb) {
    setHTML(cot, `<div class="card welcome">
      <h3>Cách thử</h3>
      <div class="muted">Bảng thử chỉ là phần cứng của tủ: ${TRAM ? 'trạm thử (máy chủ)' : 'máy này'} chạy đúng phần mềm bộ điều khiển của Pi, khoá và cảm biến cửa là giả. Đơn, mã, thông báo, phiếu đi qua production như tủ thật — bạn đặt đơn trên app bằng tài khoản đang có.</div>
      <ol>
        <li>Chọn <b>tủ</b> ở thanh trên cùng (chờ chip "Tủ ảo Hoạt động").</li>
        <li>Bấm một <b>tình huống</b> ở cột trái để xem hướng dẫn: chuẩn bị, các bước, kết quả cần thấy.</li>
        <li>Tự làm từ đầu tới cuối trên app / kiosk. Cửa ô <b>không tự đóng</b> — bấm <b>Đóng cửa ô #N</b> ở thẻ Cửa ô đúng lúc tình huống cần (đóng ngay, để quên, quay lại đóng).</li>
        <li>Tự đối chiếu <b>Kết quả cần thấy</b> trên kiosk / app / web admin và thẻ <b>Trạng thái ô</b>.</li>
      </ol>
    </div>${logHTML()}`);
    return;
  }
  const tu = tuDangChon();
  const A = S.tu_ao || {};
  const tags = [`<span class="tag tag-time">⏱ ${esc(kb.thoi_gian)}</span>`]
    .concat(kb.nhan.map((n) => `<span class="tag ${MAU_NHAN(n)}">${esc(n)}</span>`)).join('');
  let html = `<div class="card run-head">
    <div><span class="phase phase-ready">Hướng dẫn</span></div>
    <div><div class="run-title">${esc(kb.ten)}</div><div class="run-sub">${esc(kb.tom_tat)}</div><div class="s-meta" style="margin-top:6px">${tags}</div></div>
    <div class="run-actions"><button class="btn btn-sm" data-act="bo-chon">✕ Đóng hướng dẫn</button></div>
  </div>`;
  if (tu && !tu.nhan_don && kb.id !== 'ma-sai') {
    html += `<div class="note run-note">ℹ Tủ ${esc(tu.code || tu.id)} ${esc(tu.ly_do || 'không nhận đơn mới')}: app không cho đặt đơn mới ở tủ này — chọn tủ khác (chỉ "Nhập mã sai" thử được ở đây).</div>`;
  }
  if (A.gan === false) {
    html += '<div class="note run-note">ℹ Tủ chưa gán bộ điều khiển ảo nên app ghi "Mất kết nối" và không cho đặt đơn — xem dải vàng phía trên.</div>';
  }
  html += '<div class="note run-note">Bảng thử không tự làm gì: không giữ cửa, không đóng cửa, không chấm. <b>N</b> = số ô kiosk báo mở.</div>';
  let so = 1;
  if (kb.chuan_bi.length) {
    html += `<div class="section"><div class="section-head"><h3>${so++} · Chuẩn bị</h3></div>
      <ol class="steps">${kb.chuan_bi.map((b) => `<li>${md(b)}</li>`).join('')}</ol></div>`;
  }
  html += `<div class="section"><div class="section-head"><h3>${so++} · Các bước</h3></div>
    <ol class="steps">${kb.buoc.map((b) => `<li>${md(b)}</li>`).join('')}</ol></div>`;
  html += `<div class="section"><div class="section-head"><h3>${so} · Kết quả cần thấy</h3><span class="count">${kb.mong_doi.length} mục</span></div><ul class="checks">
    ${kb.mong_doi.map((k) => `<li class="check wait"><span class="ico">•</span>
      <div>${k.xem_o ? '<div class="kind auto">Xem trạng thái ô</div>' : ''}<div class="t">${esc(k.ten)}</div>${k.goi_y ? `<div class="h">${esc(k.goi_y)}</div>` : ''}</div></li>`).join('')}</ul></div>`;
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
  if (kbBtn) { chonKichBan(kbBtn.dataset.kb); return; }
  const el = ev.target.closest('[data-act]');
  if (!el || el.disabled) return;
  const act = el.dataset.act;
  if (act === 'bo-chon') chonKichBan('');
  else if (act === 'cua') { el.disabled = true; await lam('api/cua', { viec: el.dataset.viec }); el.disabled = false; }
  else if (act === 'bao-dong') lam('api/cua', { viec: 'bao-dong', so_o: Number(el.dataset.o) });
  else if (act === 'dong-o') { el.disabled = true; await lam('api/cua', { viec: 'dong-o', so_o: Number(el.dataset.o) }); el.disabled = false; }
  else if (act === 'tim-o-ket') lam('api/tim-o-ket', {}, 'Đã kiểm tra lại cửa các ô.');
  else if (act === 'an-banner') { anBanner = true; $('#bannerOKet').hidden = true; }
  else if (act === 'bat-kiosk') lam('api/bat-kiosk', {}, 'Đang bật lại kiosk…');
});

function chonKichBan(id) {
  CHON = id || '';
  localStorage.setItem('kiosk-thu-kb', CHON);
  if (S) ve();
  if (CHON) $('#cotPhai').scrollTop = 0;
}

document.addEventListener('toggle', (ev) => {
  if (ev.target.matches && ev.target.matches('details.log-wrap')) logOpen = ev.target.open;
}, true);

$('#chonTu').addEventListener('change', async (e) => {
  const v = e.target.value;
  if (!v) return;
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
