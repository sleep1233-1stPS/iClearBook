// 작업일지 › 택배 이력·거래처 연락처: 표로 입력(sheet.js)과 같은 기능의 표
// (붙여넣기·범위·복사/잘라내기·내려 채우기·수식·색·목록 펼치기·줄 넣기/지우기/되돌리기·열 너비/옮기기·줄 높이·확대)
(function () {
  const M = window.MS;
  const table = document.getElementById('ms'), thead = table.tHead, tbody = table.tBodies[0];
  const wrap = document.getElementById('ms-wrap'), status = document.getElementById('ms-status');
  const qBox = document.getElementById('ms-q');
  // 열 순서·너비·줄 높이는 PC마다 기억 (표로 입력과 같게)
  const LAYOUT_KEY = 'ms-layout-' + M.kind;
  let LAYOUT = {};
  try { LAYOUT = JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}') || {}; } catch (e) { LAYOUT = {}; }
  // 열 순서·너비·줄 높이는 서버에 적어 두고 모든 PC가 같이 쓴다 (사용자 요청 2026-12-22). 서버에 아직 없으면 이 PC에 기억한 모양
  if (M.layout && Object.keys(M.layout).length) LAYOUT = M.layout;
  const saveLayout = () => {
    localStorage.setItem(LAYOUT_KEY, JSON.stringify(LAYOUT));
    if (M.layoutUrl) fetch(M.layoutUrl, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(LAYOUT), keepalive: true }).catch(() => {});
  };
  const ALIGN = M.align || {};  // 작업일지 설정의 표 기본 정렬 (칸마다, 없으면 표 전체 _all)
  const LIST_OF = { courier: 'courier', pay: 'pay', charge: 'charge', client: 'client' };
  let COLS = (() => {
    const by = {}; M.cols.forEach(c => { by[c.f] = c; });
    const order = (LAYOUT.order || []).filter(f => by[f]);
    M.cols.forEach(c => { if (!order.includes(c.f)) order.push(c.f); });
    const out = order.map(f => by[f]);
    out.forEach(c => {
      const w = LAYOUT.w && LAYOUT.w[c.f]; if (w >= 30 && w <= 800) c.w = w;
      c.list = M.readonly ? null : (LIST_OF[c.type] || null); c.ro = M.readonly || c.type === 'auto';
    });
    return out;
  })();
  const NC = () => COLS.length;
  const EDIT = COLS.filter(c => c.type !== 'auto').map(c => c.f);
  let rows = [];
  const removed = [];   // 지웠지만 아직 저장 안 한 (저장된) 줄
  const undoStack = []; // 지운 줄 되돌리기 [{items: [{r, at}]}]

  // ---------- 머리글: 열 머리(A, B, C…) + 제목 줄, 줄 머리(1, 2, 3…), Ctrl+휠 확대·축소 ----------
  // 창 크기에 맞춰 모든 칸이 같은 비율로 늘고 준다 (칸 너비 = 비율). 너무 좁아지면(원래의 절반) 그때부터 가로 스크롤
  const letter = i => (i >= 26 ? String.fromCharCode(64 + Math.floor(i / 26)) : '') + String.fromCharCode(65 + i % 26);
  let zoom = Math.min(2, Math.max(0.5, +localStorage.getItem('sheet-zoom') || 1));
  function head() {
    thead.innerHTML = '<tr class="letters"><th class="corner" rowspan="2" title="모두 고르기 (Ctrl+A)"></th>' +
      COLS.map((c, i) => `<th class="col-l" data-c="${i}" title="열 고르기">${letter(i)}</th>`).join('') + '<th class="col-x" rowspan="2"></th></tr>' +
      '<tr class="labels">' + COLS.map((c, i) => `<th data-c="${i}">${c.label}</th>`).join('') + '</tr>';
    setZoom(zoom);
  }
  function setZoom(z) {
    zoom = Math.round(Math.min(2, Math.max(0.5, z)) * 10) / 10;
    localStorage.setItem('sheet-zoom', zoom);
    table.style.setProperty('--z', zoom);
    const L = thead.rows[0].cells;
    L[0].style.width = Math.round(40 * zoom) + 'px';
    const total = COLS.reduce((a, c) => a + c.w, 0);
    COLS.forEach((c, i) => { L[i + 1].style.width = (c.w / total * 100).toFixed(3) + '%'; });
    L[L.length - 1].style.width = Math.round(30 * zoom) + 'px';
    table.style.width = '100%';
    table.style.minWidth = Math.round((70 + total * 0.5) * zoom) + 'px';
    const zl = document.getElementById('ms-zoom'); if (zl) zl.textContent = Math.round(zoom * 100) + '%';
    const top = thead.rows[0].getBoundingClientRect().height;
    [...thead.rows[1].cells].forEach(th => { th.style.top = top + 'px'; });
  }
  // 열 머리 오른쪽 경계 끌기 = 너비, 제목 줄 옆으로 끌기 = 열 옮기기, 열 머리(A, B…) 누르기 = 열 고르기
  const moveMark = document.createElement('div'); moveMark.className = 'col-move-mark'; moveMark.hidden = true; document.body.appendChild(moveMark);
  const nearRight = (th, e) => th.getBoundingClientRect().right - e.clientX <= 6;
  thead.addEventListener('mousemove', e => {
    const th = e.target.closest('th[data-c]'); if (th) th.style.cursor = nearRight(th, e) ? 'col-resize' : '';
  });
  thead.addEventListener('mousedown', e => {
    if (e.button !== 0) return;
    if (e.target.closest('th.corner')) { e.preventDefault(); selectAll(); return; }
    const th = e.target.closest('th[data-c]'); if (!th) return;
    const ci = +th.dataset.c; e.preventDefault();
    if (nearRight(th, e)) {
      const x0 = e.clientX, w0 = COLS[ci].w, pxPer = th.getBoundingClientRect().width / w0;  // 비율 너비라 화면 px → 비율로 바꿔 계산
      const move = ev => { COLS[ci].w = Math.max(30, Math.min(800, Math.round(w0 + (ev.clientX - x0) / pxPer))); LAYOUT.w = LAYOUT.w || {}; LAYOUT.w[COLS[ci].f] = COLS[ci].w; setZoom(zoom); };
      const up = () => { document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up); saveLayout(); };
      document.addEventListener('mousemove', move); document.addEventListener('mouseup', up); return;
    }
    if (th.closest('tr.letters')) {  // 열 고르기 (Shift 면 늘리기)
      const top = step(-1, 1), bot = step(rows.length, -1);
      if (e.shiftKey) { sel.fc = ci; } else { sel.ac = sel.cc = sel.fc = ci; sel.cr = top; cellInput(top, ci).focus({ preventScroll: true }); }
      sel.ar = top; sel.fr = bot; paint(); return;
    }
    const x0 = e.clientX; let moving = false, target = ci;
    const LBL = () => [...thead.rows[1].cells];
    const move = ev => {
      if (!moving && Math.abs(ev.clientX - x0) < 10) return;
      moving = true; const L = LBL(); target = 0;
      L.forEach((h, i) => { const r = h.getBoundingClientRect(); if (ev.clientX > r.left + r.width / 2) target = i + 1; });
      const ref = target < L.length ? L[target].getBoundingClientRect().left : L[L.length - 1].getBoundingClientRect().right;
      const wr = wrap.getBoundingClientRect();
      Object.assign(moveMark.style, { left: (ref - 2) + 'px', top: wr.top + 'px', height: wr.height + 'px' }); moveMark.hidden = false;
    };
    const up = () => {
      document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up); moveMark.hidden = true;
      if (!moving) {  // 제목을 그냥 누름 = 열 고르기
        const top = step(-1, 1); sel.ac = sel.cc = sel.fc = ci; sel.ar = top; sel.cr = top; sel.fr = step(rows.length, -1);
        cellInput(top, ci).focus({ preventScroll: true }); paint(); return;
      }
      if (target === ci || target === ci + 1) return;
      const c = COLS.splice(ci, 1)[0]; COLS.splice(target > ci ? target - 1 : target, 0, c);
      LAYOUT.order = COLS.map(x => x.f); saveLayout(); rebuild();
    };
    document.addEventListener('mousemove', move); document.addEventListener('mouseup', up);
  });
  // 줄 번호 아래 경계 끌기 = 줄 높이 (모든 줄 같은 높이)
  let rowH = Math.max(18, Math.min(80, +LAYOUT.rh || 26));
  table.style.setProperty('--rh', rowH + 'px');
  tbody.addEventListener('mousemove', e => { const th = e.target.closest('th.rh'); if (th) th.style.cursor = th.getBoundingClientRect().bottom - e.clientY <= 5 ? 'row-resize' : ''; });
  tbody.addEventListener('mousedown', e => {
    const th = e.target.closest('th.rh');
    if (!th || e.button !== 0 || th.getBoundingClientRect().bottom - e.clientY > 5) return;
    e.preventDefault(); e.stopImmediatePropagation();
    const y0 = e.clientY, h0 = rowH;
    const move = ev => { rowH = Math.max(18, Math.min(80, Math.round(h0 + (ev.clientY - y0) / zoom))); table.style.setProperty('--rh', rowH + 'px'); };
    const up = () => { document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up); LAYOUT.rh = rowH; saveLayout(); };
    document.addEventListener('mousemove', move); document.addEventListener('mouseup', up);
  }, true);
  // 열을 옮기면 표를 새로 그린다 (고친 내용·지운 줄은 그대로 남김)
  function rebuild() {
    const keep = rows.map(r => ({ id: r.id, vals: r.vals, meta: r.meta, dirty: r.dirty, origMeta: r.origMeta, orig: r.orig }));
    head(); tbody.innerHTML = ''; rows = [];
    keep.forEach(k => {
      const r = addRow(null);
      Object.assign(r, { id: k.id, vals: k.vals, meta: k.meta, dirty: k.dirty, origMeta: k.origMeta, orig: k.orig });
      COLS.forEach((c, ci) => { r.inputs[ci].value = shown(ci, r.vals[c.f] || ''); });
      decorate(r);
    });
    if (colF) { colF.refresh(); applyFilter(); }
    blankTail(); sel.ar = sel.fr = sel.cr = Math.min(sel.cr, rows.length - 1); sel.ac = sel.fc = sel.cc = Math.min(sel.cc, NC() - 1);
    paint();
  }
  function resetLayout() { LAYOUT = {}; saveLayout(); localStorage.removeItem(LAYOUT_KEY); COLS.sort((a, b) => M.cols.indexOf(a) - M.cols.indexOf(b)); setTimeout(() => location.reload(), 150); }
  const resetBtn = document.getElementById('ms-reset');
  if (resetBtn) resetBtn.addEventListener('click', () => {
    if (dirtyRows().length || removed.length) { say('먼저 저장(Ctrl+S)한 뒤 다시 눌러 주세요.', 'warn'); return; }
    resetLayout();
  });
  window.addEventListener('wheel', e => { if (!e.ctrlKey) return; e.preventDefault(); setZoom(zoom + (e.deltaY < 0 ? 0.1 : -0.1)); }, { passive: false });
  document.addEventListener('keydown', e => { if (e.ctrlKey && e.key === '0') { e.preventDefault(); setZoom(1); } });
  const zl = document.getElementById('ms-zoom'); if (zl) zl.addEventListener('click', () => setZoom(1));
  const enterDir = document.getElementById('enter-dir');
  if (enterDir) {
    enterDir.value = localStorage.getItem('sheet-enter') || 'down';
    enterDir.addEventListener('change', () => localStorage.setItem('sheet-enter', enterDir.value));
  }

  function ledger(v) {  // 예전 '장부입력' 글자 (자동)
    let d = v.ship_date || '';
    const m = d.match(/^\d{4}-(\d{2})-(\d{2})$/);
    if (m) d = (+m[1]) + '/' + (+m[2]);
    const who = v.receiver || v.client_name || '';
    return d || who ? `${d} - 택배${v.pay || ''} - ${who}` : '';
  }

  // ---------- 줄 ----------
  function setMeta(r, m) {
    m = m || {};
    r.meta = { fx: Object.assign({}, m.fx), bg: Object.assign({}, m.bg), fg: Object.assign({}, m.fg), al: Object.assign({}, m.al) };
    r.origMeta = JSON.stringify(r.meta);
  }
  function addRow(data, at) {
    const r = { id: data && data.id || null, vals: {}, orig: {}, dirty: false, inputs: [] };
    setMeta(r, data && data.meta);
    const tr = document.createElement('tr'); rowByTr.set(tr, r);
    const rh = document.createElement('th'); rh.className = 'rh'; tr.appendChild(rh);
    COLS.forEach((c, ci) => {
      const td = document.createElement('td'), inp = document.createElement('input');
      r.vals[c.f] = r.orig[c.f] = data ? (data[c.f] || '') : '';
      inp.value = shown(ci, r.vals[c.f]); inp.dataset.c = ci; inp.autocomplete = 'off';
      if (c.ro) { inp.readOnly = true; inp.tabIndex = -1; td.className = 'auto'; }
      if (c.type === 'num') td.className = 'num';
      if (c.list) td.classList.add('lst');
      td.dataset.f = c.f;
      td.appendChild(inp); tr.appendChild(td); r.inputs.push(inp);
    });
    const x = document.createElement('td'); x.className = 'ms-x';
    const b = document.createElement('button'); b.type = 'button'; b.textContent = '✕'; b.title = '이 줄 지우기 (저장하면 완전히 지워짐, 저장 전 Ctrl+Z 로 되돌리기)';
    b.tabIndex = -1;
    b.addEventListener('click', e => {  // 마우스로만 (Enter·Space 로는 안 지워짐)
      if (e.detail === 0) return;
      const ri = rows.indexOf(r); sel.ar = sel.fr = sel.cr = ri; deleteRows();
    });
    x.appendChild(b); tr.appendChild(x);
    r.tr = tr;
    if (at != null && rows[at]) { tbody.insertBefore(tr, rows[at].tr); rows.splice(at, 0, r); }
    else { tbody.appendChild(tr); rows.push(r); }
    decorate(r);
    return r;
  }
  const isBlank = r => EDIT.every(f => !String(r.vals[f] || '').trim());
  const vis = i => rows[i] && rows[i].tr.style.display !== 'none';
  const cellInput = (ri, ci) => rows[ri].inputs[ci];
  const rowByTr = new WeakMap();  // 줄 찾기를 빠르게 (줄이 많은 연락처에서 글자마다 전체를 뒤지지 않게)
  const rowOf = inp => { const tr = inp.closest('tr'), r = tr && rowByTr.get(tr); return r && rows.includes(r) ? r : undefined; };
  // 줄 번호: 바뀐 줄만 고친다 (연락처처럼 줄이 많으면 글자 칠 때마다 전부 다시 쓰는 게 느렸음)
  function renumber() { let n = 0; rows.forEach((r, i) => { if (vis(i)) { const s = String(++n), th = r.tr.firstChild; if (th.textContent !== s) th.textContent = s; } }); }
  function blankTail() {
    let n = 0;
    for (let i = rows.length - 1; i >= 0 && !rows[i].id && isBlank(rows[i]); i--) n++;
    for (; n < 8; n++) addRow(null);
    renumber();
  }
  function step(ri, d) { let i = ri + d; while (i >= 0 && i < rows.length && !vis(i)) i += d; return i < 0 || i >= rows.length ? Math.max(0, Math.min(rows.length - 1, ri)) : i; }
  function recalcDirty(r) {
    r.dirty = EDIT.some(f => (r.vals[f] || '') !== (r.orig[f] || '')) || JSON.stringify(r.meta) !== r.origMeta;
  }
  // 칸 모양: 택배사·배송 색(data-v), 수식 표시, 칸·줄 색
  function decorate(r) {
    const m = r.meta;
    COLS.forEach((c, ci) => {
      const inp = r.inputs[ci], td = inp.parentElement, v = String(r.vals[c.f] || '');
      td.dataset.v = v;
      const bg = m.bg[c.f] || m.bg._row || '', fg = m.fg[c.f] || m.fg._row || '';
      td.classList.toggle('cbg', !!bg);
      if (bg) td.style.setProperty('--cbg', bg); else td.style.removeProperty('--cbg');
      inp.style.color = fg;
      inp.style.textAlign = (m.al && (m.al[c.f] || m.al._row)) || ALIGN[c.f] || ALIGN._all || '';  // 칸 정렬 > 설정의 기본 정렬 > 숫자 오른쪽·글자 왼쪽
      td.classList.toggle('fx', !!m.fx[c.f]);
      td.classList.remove('err'); td.removeAttribute('title');
      if (m.fx[c.f]) td.title = '수식 ' + m.fx[c.f] + ' (두 번 누르거나 F2 로 보기)';
      else if (v.trim() && c.type === 'date' && !isoDate(v)) { td.classList.add('err'); td.title = '날짜로 읽을 수 없습니다'; }
      else if (v.trim() && c.type === 'num' && !/^-?[\d.,]+$/.test(v.trim())) { td.classList.add('err'); td.title = '숫자가 아닙니다'; }
    });
    r.tr.classList.toggle('dirty', r.dirty);
  }
  function setVal(r, ci, value, noDefaults, keepFx) {
    const c = COLS[ci]; if (!c || c.ro) return;
    const wasBlank = !r.id && isBlank(r);
    if (c.type === 'date' && noDefaults && value && !/^\d{4}-\d{2}-\d{2}$/.test(value)) { const iso = isoDate(value); if (iso) value = iso; }  // 붙여넣은 12/22 등
    const sv = shown(ci, value); if (r.inputs[ci].value !== sv) r.inputs[ci].value = sv;
    r.vals[c.f] = value;
    if (!keepFx) delete r.meta.fx[c.f];
    if (M.kind === 'ship') {
      if (!noDefaults && wasBlank && value && c.f !== 'ship_date' && !r.vals.ship_date) put(r, 'ship_date', M.today);
      if (c.f === 'client_name' && !noDefaults) fromContact(r);
      put(r, 'ledger', ledger(r.vals), true);
    }
    recalcDirty(r); decorate(r); if (rows.indexOf(r) >= rows.length - 9) blankTail(); updateCount();  // 끝 쪽 줄일 때만 빈 줄 채우기
  }
  function put(r, f, v, ro) {  // 다른 칸 값 채우기 (자동)
    const ci = COLS.findIndex(c => c.f === f); if (ci < 0) return;
    r.vals[f] = v; r.inputs[ci].value = shown(ci, v);
    if (!ro) delete r.meta.fx[f];
  }
  function fromContact(r) {  // 거래처를 넣으면 그 거래처의 택배사·기본배송·받는 업체를 빈 칸에 채운다
    const name = String(r.vals.client_name || '').trim(); if (!name) return;
    const c = M.contacts[name];
    if (!r.vals.receiver) put(r, 'receiver', name);
    if (c) {
      if (!r.vals.courier && c.courier) put(r, 'courier', c.courier);
      if (!r.vals.pay && c.pay) put(r, 'pay', c.pay);
    }
  }
  function say(t, cls) { const k = 'muted small ' + (cls || ''); if (status.textContent !== t) status.textContent = t; if (status.className !== k) status.className = k; }
  const dirtyRows = () => rows.filter(r => r.dirty && !(!r.id && isBlank(r)));
  function updateCount() {
    const n = dirtyRows().length;
    say(n || removed.length ? `저장 안 한 줄 ${n}개${removed.length ? `, 지울 줄 ${removed.length}개` : ''} (Ctrl+S)` : '');
  }

  // ---------- 날짜·수식 ----------
  function isoDate(t) {  // 261220 → 2026-12-20, 12/3 → 올해 12-03, 20 → 이 달 20일
    t = String(t || '').trim();
    if (/^\d{4}$|^\d{6}$|^\d{8}$/.test(t)) t = t.slice(0, -4) + '-' + t.slice(-4, -2) + '-' + t.slice(-2);
    const base = (/^\d{4}-\d{2}$/.test(M.month) ? M.month : M.today.slice(0, 7)).split('-').map(Number);
    const n = (t.match(/\d+/g) || []).map(Number);
    let y, m, d;
    if (n.length >= 3) [y, m, d] = [n[0] < 100 ? 2000 + n[0] : n[0], n[1], n[2]];
    else if (n.length === 2) [y, m, d] = [base[0] + (n[0] - base[1] > 6 ? -1 : base[1] - n[0] > 6 ? 1 : 0), n[0], n[1]];  // 12월에 1/5 = 다음 해
    else if (n.length === 1 && t.length) [y, m, d] = [base[0], base[1], n[0]];
    else return null;
    const dt = new Date(y, m - 1, d);
    if (dt.getMonth() !== m - 1 || dt.getDate() !== d) return null;
    return `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
  }
  // 엑셀처럼 =4000+500, +4000+500 → 4500 (숫자 칸은 4000+500 처럼 앞 기호 없이도). 사칙연산·괄호만
  function formula(text, numCol) {
    let t = String(text || '').trim();
    const lead = /^[=+]/.test(t);
    if (!lead && !(numCol && /[+\-*/]/.test(t.replace(/^-/, '')))) return null;
    if (t[0] === '=') t = t.slice(1);
    t = t.replace(/,/g, '').replace(/[×xX]/g, '*').replace(/÷/g, '/');
    if (!/^[\d.+\-*/() ]+$/.test(t) || !/\d/.test(t)) return null;
    const tok = t.match(/\d+\.?\d*|\.\d+|[+\-*/()]/g) || [];
    let i = 0;
    const peek = () => tok[i], next = () => tok[i++];
    function prim() {
      const k = next();
      if (k === '(') { const v = expr(); if (next() !== ')') throw 0; return v; }
      if (k === '-') return -prim();
      if (k === '+') return prim();
      if (k === undefined || isNaN(+k)) throw 0;
      return +k;
    }
    function term() { let v = prim(); while (peek() === '*' || peek() === '/') { const o = next(), w = prim(); if (o === '/' && w === 0) throw 0; v = o === '*' ? v * w : v / w; } return v; }
    function expr() { let v = term(); while (peek() === '+' || peek() === '-') { v = next() === '+' ? v + term() : v - term(); } return v; }
    try {
      const v = expr();
      if (i !== tok.length || !isFinite(v)) return null;
      return String(Math.round(v * 10000) / 10000);
    } catch (e) { return null; }
  }
  // 날짜는 월/일로만 보여 준다 (표로 입력과 같음). 저장·복사는 2026-12-22 그대로, 이 달과 다른 해면 2027/1/5
  function shown(ci, v) {
    if (!COLS[ci] || COLS[ci].type !== 'date') return v;
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(v || ''));
    if (!m) return v;
    const y = +((/^\d{4}-\d{2}$/.test(M.month) ? M.month : M.today).slice(0, 4)), md = (+m[2]) + '/' + (+m[3]);
    return +m[1] === y ? md : m[1] + '/' + md;
  }
  // 칸을 떠날 때: 날짜는 월/일로, 수식은 기억하고 결과를 보여 준다 (두 번 누르거나 F2 면 수식이 보임)
  tbody.addEventListener('focusout', e => {
    const inp = e.target, r = inp.tagName === 'INPUT' && rowOf(inp);
    if (!r) return;
    const ci = +inp.dataset.c, c = COLS[ci]; if (c.ro) return;
    if (c.type === 'date' && inp.value.trim()) {
      const cur = r.vals[c.f];
      if (/^\d{4}-\d{2}-\d{2}$/.test(cur) && inp.value === shown(ci, cur)) return;  // 안 고침
      const iso = isoDate(inp.value); if (iso) setVal(r, ci, iso, true); return;
    }
    const text = inp.value.trim(), res = formula(text, c.type === 'num');
    if (res !== null && res !== text) {
      r.meta.fx[c.f] = text[0] === '=' ? text : '=' + text.replace(/^\+/, '');
      setVal(r, ci, res, true, true);
    } else if (r.meta.fx[c.f] && text === r.meta.fx[c.f]) inp.value = r.vals[c.f];  // 수식을 보기만 하고 나감
  });
  function showFormula(inp) {
    const r = rowOf(inp), fx = r && r.meta.fx[COLS[+inp.dataset.c].f];
    if (fx && inp.value !== fx) inp.value = fx;
    inp.setSelectionRange(inp.value.length, inp.value.length);
  }
  // 바탕·글자 색: 칸별, 줄 번호로 줄 전체를 골랐으면 줄 전체(_row)
  function colorRange(kind, color) {
    if (M.readonly) { say('관리자 PC에서는 볼 수만 있습니다.', 'warn'); return; }
    const g = range(), whole = g.c1 === 0 && g.c2 === NC() - 1;
    let n = 0;
    for (let ri = g.r1; ri <= g.r2; ri++) {
      const r = rows[ri];
      if (!vis(ri) || (!r.id && isBlank(r))) continue;
      const part = r.meta[kind];
      if (whole) { Object.keys(part).forEach(k => delete part[k]); if (color) part._row = color; }
      else for (let ci = g.c1; ci <= g.c2; ci++) { const f = COLS[ci].f; if (color) part[f] = color; else delete part[f]; }
      recalcDirty(r); decorate(r); n++;
    }
    updateCount();
    const what = kind === 'al' ? (color ? `정렬을 ${({ left: '왼쪽으로', center: '가운데로', right: '오른쪽으로' })[color]} 바꿨습니다` : '정렬을 기본으로 되돌렸습니다')
      : `${kind === 'bg' ? '바탕' : '글자'} 색을 ${color ? '넣었습니다' : '지웠습니다'}`;
    say(n ? `${n}줄의 ${what}. 저장(Ctrl+S)해야 남습니다.` : '빈 줄에는 꾸밈을 넣을 수 없습니다.', n ? '' : 'warn');
  }

  // ---------- 고르기 (sel: ar,ac = 범위 시작, fr,fc = 범위 끝, cr,cc = 지금 칸) ----------
  const sel = { ar: 0, ac: 0, fr: 0, fc: 0, cr: 0, cc: 0 };
  let editMode = false, focusValue = '', tabStart = null;
  // 엑셀처럼: 칸을 고르기만 하면 테두리만(글자 선택·커서 안 보임), 두 번 클릭·글자 입력·F2 면 고치기 상태
  function setEdit(v) { editMode = v; table.classList.toggle('editing', !!v); }
  function range() {
    return { r1: Math.min(sel.ar, sel.fr), r2: Math.max(sel.ar, sel.fr), c1: Math.min(sel.ac, sel.fc), c2: Math.max(sel.ac, sel.fc) };
  }
  const multi = () => sel.ar !== sel.fr || sel.ac !== sel.fc;
  let painted = [];
  function paint() {
    painted.forEach(el => el.classList.remove('sel', 'cur', 'hsel', 'hall')); painted = [];
    const g = range(), many = multi();
    const allRows = g.r1 <= step(-1, 1) && g.r2 >= step(rows.length, -1), allCols = g.c1 === 0 && g.c2 === NC() - 1;
    for (let i = g.r1; i <= g.r2; i++) {
      if (!vis(i)) continue;
      const th = rows[i].tr.firstChild; th.classList.add(allCols ? 'hall' : 'hsel'); painted.push(th);
      if (many) for (let j = g.c1; j <= g.c2; j++) { const td = rows[i].inputs[j].parentElement; td.classList.add('sel'); painted.push(td); }
    }
    for (let j = g.c1; j <= g.c2; j++) { const th = thead.rows[0].cells[j + 1]; th.classList.add(allRows ? 'hall' : 'hsel'); painted.push(th); }
    if (rows[sel.cr]) { const cur = rows[sel.cr].inputs[sel.cc].parentElement; cur.classList.add('cur'); painted.push(cur); }
    if (window.ICBSelStat) {  // 고른 칸 합계 (엑셀 상태 줄처럼, 표로 입력과 같음)
      const out = [];
      if (many) for (let i = g.r1; i <= g.r2; i++) if (vis(i) && rows[i]) for (let j = g.c1; j <= g.c2; j++) out.push({ v: rows[i].vals[COLS[j].f], type: COLS[j].type });
      window.ICBSelStat(out);
    }
  }
  function reveal(ri, ci) {  // 머리글에 가리지 않게 스크롤
    const td = rows[ri].inputs[ci].parentElement, wr = wrap.getBoundingClientRect(), r = td.getBoundingClientRect();
    const headH = thead.getBoundingClientRect().height, rhW = rows[ri].tr.firstChild.getBoundingClientRect().width;
    if (r.top < wr.top + headH) wrap.scrollTop -= wr.top + headH - r.top;
    else if (r.bottom > wr.bottom - 14) wrap.scrollTop += r.bottom - wr.bottom + 14;
    if (r.left < wr.left + rhW) wrap.scrollLeft -= wr.left + rhW - r.left;
    else if (r.right > wr.right - 14) wrap.scrollLeft += r.right - wr.right + 14;
  }
  function go(ri, ci, extend) {
    ri = Math.max(0, Math.min(rows.length - 1, ri)); ci = Math.max(0, Math.min(NC() - 1, ci));
    if (extend) { sel.fr = ri; sel.fc = ci; reveal(ri, ci); paint(); return; }
    if (ri === rows.length - 1 || ri >= rows.length - 2) { blankTail(); }
    sel.ar = sel.fr = sel.cr = ri; sel.ac = sel.fc = sel.cc = ci; tabStart = null;
    const inp = cellInput(ri, ci);
    inp.focus({ preventScroll: true }); reveal(ri, ci); inp.select(); setEdit(false); focusValue = rows[ri].vals[COLS[ci].f];
    paint();
  }
  function selectAll() { sel.ar = step(-1, 1); sel.ac = 0; sel.fr = step(rows.length, -1); sel.fc = NC() - 1; paint(); }
  function selectRows() { const g = range(); sel.ar = g.r1; sel.fr = g.r2; sel.ac = 0; sel.fc = NC() - 1; paint(); }
  function selectCols() { const g = range(); sel.ar = step(-1, 1); sel.fr = step(rows.length, -1); sel.ac = g.c1; sel.fc = g.c2; paint(); }
  function selRows() { const g = range(); return rows.slice(g.r1, g.r2 + 1).filter((r, i) => vis(g.r1 + i)); }

  tbody.addEventListener('focusin', e => {
    const inp = e.target; if (inp.tagName !== 'INPUT') return;
    const r = rowOf(inp), ri = rows.indexOf(r), ci = +inp.dataset.c;
    const g = range();  // 고른 범위 안이면(오른쪽 클릭 등) 범위는 그대로
    if (!(ri >= g.r1 && ri <= g.r2 && ci >= g.c1 && ci <= g.c2)) { sel.ar = sel.fr = sel.cr = ri; sel.ac = sel.fc = sel.cc = ci; setEdit(false); paint(); }
    focusValue = r ? r.vals[COLS[ci].f] : inp.value;
  });
  // 마우스로 고르기: 끌면 범위, Shift+누르기 늘리기, 줄 번호 = 줄 전체. 표 끝으로 끌면 저절로 스크롤
  let dragging = false, rowDrag = false, dragPt = null, dragTimer = null;
  tbody.addEventListener('mousedown', e => {
    if (e.button !== 0) return;
    hideMenu();
    const th = e.target.closest('th.rh');
    if (th) {
      e.preventDefault(); const ri = rows.findIndex(r => r.tr === th.parentElement);
      if (e.shiftKey) sel.fr = ri; else { sel.ar = sel.fr = sel.cr = ri; cellInput(ri, sel.cc).focus({ preventScroll: true }); }
      sel.ac = 0; sel.fc = NC() - 1; dragging = rowDrag = true; paint(); return;
    }
    const td = e.target.closest('td'), inp = td && td.querySelector('input');
    if (!inp) return;
    const ri = rows.indexOf(rowOf(inp)), ci = +inp.dataset.c;
    if (e.shiftKey) { e.preventDefault(); sel.fr = ri; sel.fc = ci; paint(); return; }
    if (document.activeElement === inp && editMode) return;  // 글자 고치는 중엔 그 안에서 커서 옮기기
    sel.ar = sel.fr = sel.cr = ri; sel.ac = sel.fc = sel.cc = ci; dragging = true; rowDrag = false; paint();
  });
  tbody.addEventListener('mouseover', e => {
    if (!dragging || !(e.buttons & 1)) { dragging = false; return; }
    const td = e.target.closest('td'), th = e.target.closest('th.rh');
    const cell = td && td.querySelector('input'), r = (cell && rowOf(cell)) || (th && rows.find(x => x.tr === th.parentElement));
    if (!r) return;
    const ri = rows.indexOf(r);
    if (rowDrag) { if (ri !== sel.fr) { sel.fr = ri; paint(); } return; }
    if (!cell) return;
    const ci = +cell.dataset.c; if (ri === sel.fr && ci === sel.fc) return;
    sel.fr = ri; sel.fc = ci; paint();
    if (multi()) document.getSelection().removeAllRanges();
  });
  document.addEventListener('mousemove', e => {
    if (!dragging || !(e.buttons & 1)) return;
    dragPt = { x: e.clientX, y: e.clientY };
    if (!dragTimer) dragTimer = setInterval(autoScroll, 40);
  });
  function autoScroll() {
    if (!dragging || !dragPt) { clearInterval(dragTimer); dragTimer = null; return; }
    const wr = wrap.getBoundingClientRect(), headH = thead.getBoundingClientRect().height;
    const edge = 24, speed = d => Math.min(60, Math.ceil(d / 2) + 6);
    let dx = 0, dy = 0;
    if (!rowDrag) {
      if (dragPt.x > wr.right - edge) dx = speed(dragPt.x - (wr.right - edge));
      else if (dragPt.x < wr.left + 40 + edge && wrap.scrollLeft > 0) dx = -speed(wr.left + 40 + edge - dragPt.x);
    }
    if (dragPt.y > wr.bottom - edge) dy = speed(dragPt.y - (wr.bottom - edge));
    else if (dragPt.y < wr.top + headH + edge) dy = -speed(wr.top + headH + edge - dragPt.y);
    if (!dx && !dy) return;
    wrap.scrollLeft += dx; wrap.scrollTop += dy;
    const x = Math.max(wr.left + 44, Math.min(wr.right - 4, dragPt.x)), y = Math.max(wr.top + headH + 2, Math.min(wr.bottom - 4, dragPt.y));
    const el = document.elementFromPoint(x, y), td = el && el.closest && el.closest('#ms tbody td');
    const inp = td && td.querySelector('input'); if (!inp) return;
    const ri = rows.indexOf(rowOf(inp)), ci = +inp.dataset.c; if (ri < 0) return;
    if (rowDrag) { if (ri !== sel.fr) { sel.fr = ri; paint(); } return; }
    if (ri !== sel.fr || ci !== sel.fc) { sel.fr = ri; sel.fc = ci; paint(); }
  }
  document.addEventListener('mouseup', () => { dragging = false; dragPt = null; });
  tbody.addEventListener('dblclick', e => { if (e.target.tagName === 'INPUT' && !e.target.readOnly) { setEdit(true); showFormula(e.target); } });
  tbody.addEventListener('click', e => {
    const inp = e.target;
    if (inp.tagName === 'INPUT' && !editMode && !multi()) inp.select();
    const td = inp.closest && inp.closest('td.lst');
    if (td && e.clientX > td.getBoundingClientRect().right - 20) ddOpen(true);  // 칸 오른쪽 ▾ 누르면 목록
  });

  // ---------- 목록 펼치기 (엑셀처럼 Alt+↓, 치는 대로 걸러 보기, 초성 찾기) ----------
  const CHO = 'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ';
  const cho = t => [...t].map(ch => { const k = ch.charCodeAt(0) - 0xAC00; return k >= 0 && k < 11172 ? CHO[Math.floor(k / 588)] : ch; }).join('');
  const norm = t => t.toLowerCase().replace(/\s+/g, '');
  const ddBox = document.createElement('div'); ddBox.className = 'sheet-dd'; ddBox.hidden = true; document.body.appendChild(ddBox);
  const dd = { open: false, list: [], hi: -1, ri: -1, ci: -1 };
  function ddOpen(all) {
    const r = rows[sel.cr], c = COLS[sel.cc];
    if (!r || !c.list) return ddClose();
    const inp = r.inputs[sel.cc], q = all ? '' : norm(inp.value);
    let list = ddItems(c.list);
    if (c.list === 'charge') list = [{ v: '', tag: '(비우기)', n: '', c: '' }].concat(list);
    if (q) { const jamo = /^[ㄱ-ㅎ]+$/.test(q); list = list.filter(x => x.v && (x.n.includes(q) || (jamo && x.c.includes(q)))); }
    if (!list.length) return ddClose();
    Object.assign(dd, { open: true, list, ri: sel.cr, ci: sel.cc, hi: all ? Math.max(0, list.findIndex(x => x.v === inp.value)) : -1 });
    ddBox.innerHTML = '';
    list.slice(0, 150).forEach((x, i) => {
      const d = document.createElement('div'); d.className = 'dd-item'; d.dataset.i = i;
      d.textContent = x.v || ' ';
      if (x.tag) { const t = document.createElement('small'); t.textContent = x.tag; d.appendChild(t); }
      ddBox.appendChild(d);
    });
    const rc = inp.parentElement.getBoundingClientRect();
    ddBox.style.minWidth = Math.max(rc.width, 140) + 'px';
    ddBox.hidden = false;
    ddBox.style.left = Math.max(4, Math.min(rc.left, window.innerWidth - ddBox.offsetWidth - 8)) + 'px';
    const below = window.innerHeight - rc.bottom;
    ddBox.style.top = (below > 220 ? rc.bottom : Math.max(4, rc.top - Math.min(260, ddBox.offsetHeight))) + 'px';
    ddPaint();
  }
  // 목록 후보는 목록이 바뀔 때만 다시 만든다 (이름 정리·초성은 미리 계산)
  const ddCache = {};
  function ddItems(key) {
    const src = M.lists[key] || [], hit = ddCache[key];
    if (hit && hit.src === src && hit.contacts === M.contacts) return hit.items;
    const items = src.filter(Boolean).map(v => { const n = norm(String(v)); return { v, tag: key === 'client' && M.contacts[v] ? '연락처' : '', n, c: cho(n) }; });
    ddCache[key] = { src, contacts: M.contacts, items };
    return items;
  }
  function ddClose() { dd.open = false; ddBox.hidden = true; }
  function ddPaint() {
    [...ddBox.children].forEach((d, i) => d.classList.toggle('hi', i === dd.hi));
    const h = ddBox.children[dd.hi]; if (h) h.scrollIntoView({ block: 'nearest' });
  }
  function ddPick(i) {
    const x = dd.list[i];
    if (x) { setVal(rows[dd.ri], dd.ci, x.v); rows[dd.ri].inputs[dd.ci].select(); setEdit(false); }
    ddClose();
  }
  ddBox.addEventListener('mousedown', e => { e.preventDefault(); const d = e.target.closest('.dd-item'); if (d) ddPick(+d.dataset.i); });
  document.addEventListener('mousedown', e => { if (dd.open && !ddBox.contains(e.target)) ddClose(); });
  wrap.addEventListener('scroll', ddClose);

  // ---------- 입력 ----------
  tbody.addEventListener('input', e => {
    const inp = e.target, r = rowOf(inp); if (!r) return;
    setEdit(true);
    setVal(r, +inp.dataset.c, inp.value);
    if (COLS[+inp.dataset.c].list) { if (inp.value.trim()) ddOpen(false); else ddClose(); }
  });

  // ---------- 키보드 (표로 입력과 같음) ----------
  table.addEventListener('keydown', e => {
    const inp = e.target; if (inp.tagName !== 'INPUT') return;
    const ctrl = e.ctrlKey || e.metaKey, k = e.key;
    if (ctrl && (k === 's' || k === 'S')) { e.preventDefault(); save(); return; }
    if (ctrl && (k === 'd' || k === 'D')) { e.preventDefault(); fillDown(); return; }
    if (ctrl && (k === 'a' || k === 'A') && !editMode) { e.preventDefault(); selectAll(); return; }
    if (e.altKey && k === 'ArrowDown') { e.preventDefault(); ddOpen(true); return; }
    if (k === ' ' && e.shiftKey && !editMode && !ctrl) { e.preventDefault(); selectRows(); return; }   // 줄 전체
    if (k === ' ' && ctrl && !editMode) { e.preventDefault(); selectCols(); return; }                   // 열 전체
    if (ctrl && (k === '-' || e.code === 'NumpadSubtract')) { e.preventDefault(); deleteRows(); return; } // 줄 지우기
    if (ctrl && (k === 'z' || k === 'Z') && !editMode && undoStack.length) { e.preventDefault(); undoDelete(); return; }
    if (ctrl && (k === '+' || k === '=' || e.code === 'NumpadAdd')) { e.preventDefault(); insertRows(); return; } // 줄 넣기
    if (dd.open) {
      if (k === 'ArrowDown' || k === 'ArrowUp') {
        e.preventDefault();
        dd.hi = Math.max(0, Math.min(dd.list.length - 1, dd.hi + (k === 'ArrowDown' ? 1 : -1)));
        ddPaint(); return;
      }
      if (k === 'Enter' && dd.hi >= 0) { e.preventDefault(); ddPick(dd.hi); return; }  // 엑셀처럼 고르면 그 칸에 머문다
      if (k === 'Tab' && dd.hi >= 0) ddPick(dd.hi);
      else if (k === 'Escape') { e.preventDefault(); ddClose(); return; }
      else ddClose();
    }
    // 엑셀 이동 키: Ctrl+방향키(값 있는 끝까지), Home/Ctrl+Home/Ctrl+End, PageUp/PageDown (Shift 면 범위)
    const shift = e.shiftKey, fromR = shift ? sel.fr : sel.cr, fromC = shift ? sel.fc : sel.cc;
    if (ctrl && k.startsWith('Arrow') && !editMode) {
      e.preventDefault();
      if (k === 'ArrowLeft' || k === 'ArrowRight') {
        const d = k === 'ArrowLeft' ? -1 : 1, has = j => j >= 0 && j < NC() && !!String(cellInput(fromR, j).value).trim();
        let j = fromC;
        if (has(j) && has(j + d)) { while (has(j + d)) j += d; }
        else { j += d; while (j >= 0 && j < NC() && !has(j)) j += d; }
        go(fromR, Math.max(0, Math.min(NC() - 1, j)), shift);
      } else {
        const d = k === 'ArrowUp' ? -1 : 1, has = i => !!String(cellInput(i, fromC).value).trim();
        let i = fromR, n = step(i, d);
        if (has(i) && n !== i && has(n)) { while (n !== i && has(n)) { i = n; n = step(i, d); } }
        else { while (n !== i) { i = n; if (has(i)) break; n = step(i, d); } }
        go(i, fromC, shift);
      }
      return;
    }
    if (!editMode && (k === 'Home' || (k === 'End' && ctrl))) {
      e.preventDefault();
      if (k === 'Home') { go(ctrl ? step(-1, 1) : fromR, 0, shift); return; }
      let last = rows.length - 1;  // Ctrl+End: 내용이 있는 마지막 줄의 마지막 칸
      while (last > 0 && (!vis(last) || isBlank(rows[last]))) last--;
      go(last, NC() - 1, shift); return;
    }
    if (!editMode && k === 'End') { e.preventDefault(); go(fromR, NC() - 1, shift); return; }
    if (k === 'PageDown' || k === 'PageUp') {
      e.preventDefault();
      const n = Math.max(1, Math.floor(wrap.clientHeight / (cellInput(fromR, 0).parentElement.offsetHeight || 24)) - 3);
      let i = fromR; for (let t = 0; t < n; t++) i = step(i, k === 'PageUp' ? -1 : 1);
      go(i, fromC, shift); return;
    }
    switch (k) {
      case 'ArrowUp': case 'ArrowDown':
        e.preventDefault();
        if (shift) go(step(sel.fr, k === 'ArrowUp' ? -1 : 1), sel.fc, true);
        else if (k === 'ArrowUp' && colF && !editMode && !e.altKey && step(sel.cr, -1) === sel.cr) {
          // 맨 위 줄에서 ↑ = 열 이름으로 (엑셀처럼, 거기서 Alt+↓ 로 필터). ↓·Esc 면 이 칸으로 돌아옴
          inp.blur(); colF.enterHead(sel.cc, ci => go(step(-1, 1), ci));  // 돌아올 땐 지금 열의 보이는 첫 줄
        }
        else go(step(sel.cr, k === 'ArrowUp' ? -1 : 1), sel.cc);
        return;
      case 'ArrowLeft': case 'ArrowRight': {
        const atEdge = k === 'ArrowLeft' ? inp.selectionStart === 0 && inp.selectionEnd === 0 : inp.selectionStart === inp.value.length;
        if (editMode && !atEdge && !shift) return;
        e.preventDefault();
        if (shift) go(sel.fr, sel.fc + (k === 'ArrowLeft' ? -1 : 1), true);
        else go(sel.cr, sel.cc + (k === 'ArrowLeft' ? -1 : 1));
        return;
      }
      case 'Enter': {
        e.preventDefault();
        if (enterDir && enterDir.value === 'right' && !shift) { go(sel.cr, sel.cc + 1); return; }
        // 엑셀처럼: Tab 으로 오른쪽으로 써 나가다 Enter 를 치면 Tab 을 시작한 칸의 다음 줄로
        const col = tabStart != null ? tabStart : sel.cc;
        go(step(sel.cr, shift ? -1 : 1), col); return;
      }
      case 'Tab': {
        e.preventDefault();
        const start = tabStart != null ? tabStart : sel.cc;
        go(sel.cr, sel.cc + (shift ? -1 : 1));
        tabStart = start; return;
      }
      case 'F2': e.preventDefault(); if (!inp.readOnly) { setEdit(true); showFormula(inp); } return;
      case 'Escape': {
        e.preventDefault();
        const r = rowOf(inp);
        const fci = +inp.dataset.c;
        if (r.vals[COLS[fci].f] !== focusValue || inp.value !== shown(fci, focusValue)) setVal(r, fci, focusValue, true, true);
        setEdit(false); inp.select(); return;
      }
      case 'Delete': case 'Backspace':
        if (multi() || (!editMode && k === 'Delete')) { e.preventDefault(); clearRange(); }
        return;
    }
  });
  function clearRange() {
    const g = range();
    for (let i = g.r1; i <= g.r2; i++) if (vis(i)) for (let j = g.c1; j <= g.c2; j++) if (!COLS[j].ro && rows[i].inputs[j].value) setVal(rows[i], j, '');
  }
  function fillDown() {  // 위 칸(또는 범위 첫 줄)으로 내려 채우기
    const g = range();
    const src = g.r1 === g.r2 ? step(g.r1, -1) : g.r1, from = g.r1 === g.r2 ? g.r1 : g.r1 + 1;
    if (src === g.r1 && g.r1 === g.r2) return;
    for (let i = from; i <= g.r2; i++) if (vis(i)) for (let j = g.c1; j <= g.c2; j++) {
      if (COLS[j].ro) continue;
      const f = COLS[j].f, fx = rows[src].meta.fx[f];
      setVal(rows[i], j, rows[src].vals[f] || '', true, !!fx);
      if (fx) { rows[i].meta.fx[f] = fx; recalcDirty(rows[i]); decorate(rows[i]); }
    }
    cellInput(sel.cr, sel.cc).select(); updateCount();
  }

  // ---------- 복사·잘라내기·붙여넣기 ----------
  function rangeText() {
    const g = range(), out = [];
    for (let i = g.r1; i <= g.r2; i++) if (vis(i)) out.push(rows[i].inputs.slice(g.c1, g.c2 + 1).map((x, k) => COLS[g.c1 + k].type === 'date' ? rows[i].vals[COLS[g.c1 + k].f] : x.value).join('\t'));  // 날짜는 해까지
    return out.join('\r\n');
  }
  document.addEventListener('copy', e => {
    if (!table.contains(document.activeElement)) return;
    const inp = document.activeElement;
    let text;
    if (multi()) text = rangeText();
    else if (COLS[+inp.dataset.c] && COLS[+inp.dataset.c].type === 'date' && !editMode && rowOf(inp)) text = rowOf(inp).vals[COLS[+inp.dataset.c].f];  // 날짜는 해까지
    else if (inp.selectionStart === inp.selectionEnd) text = inp.value;
    else return;
    e.clipboardData.setData('text/plain', text); e.preventDefault();
    if (multi()) say(`${range().r2 - range().r1 + 1}줄 복사했습니다.`);
  });
  document.addEventListener('cut', e => {
    if (!table.contains(document.activeElement) || !multi()) return;
    e.clipboardData.setData('text/plain', rangeText()); e.preventDefault(); clearRange();
  });
  function parseTSV(text) {  // 엑셀 복사 글자: 칸 안 줄바꿈은 "…" 로 감싸져 온다
    text = text.replace(/\r\n?/g, '\n').replace(/\n$/, '');
    const out = []; let row = [], cell = '', q = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (q) { if (ch === '"') { if (text[i + 1] === '"') { cell += '"'; i++; } else q = false; } else cell += ch; }
      else if (ch === '"' && cell === '') q = true;
      else if (ch === '\t') { row.push(cell); cell = ''; }
      else if (ch === '\n') { row.push(cell); out.push(row); row = []; cell = ''; }
      else cell += ch;
    }
    row.push(cell); out.push(row);
    return out;
  }
  function pasteText(text) {
    if (M.readonly) return;
    let lines = parseTSV(text);
    const ri = sel.cr; let ci = sel.cc;
    // No. 칸부터 복사했으면(첫 값이 번호, 칸 수가 하나 더 많음) 첫 값은 건너뛴다
    if (ci === 0 && lines.every(l => l.length >= NC() + 1 && /^\d*$/.test(l[0].trim()))) lines = lines.map(l => l.slice(1));
    const one = lines.length === 1 && lines[0].length === 1, g = range();
    if (one && multi()) {  // 한 값을 고른 범위 전체에
      for (let i = g.r1; i <= g.r2; i++) if (vis(i)) for (let j = g.c1; j <= g.c2; j++) setVal(rows[i], j, lines[0][0].trim(), true);
      return;
    }
    let i = ri;
    lines.forEach(cells => {
      while (i >= rows.length) addRow(null);
      const r = rows[i];
      cells.forEach((v, j) => { const c = COLS[ci + j]; if (c && !c.ro) setVal(r, ci + j, v.trim(), true); });
      if (M.kind === 'ship') { fromContact(r); put(r, 'ledger', ledger(r.vals), true); decorate(r); }
      i = step(i, 1) === i ? i + 1 : step(i, 1);
    });
    blankTail();
    sel.ar = sel.cr = ri; sel.fr = Math.min(rows.length - 1, ri + lines.length - 1); sel.ac = ci; sel.fc = Math.min(NC() - 1, ci + Math.max(...lines.map(l => l.length)) - 1);
    paint(); updateCount();
    if (lines.length > 1) say(`${lines.length}줄 붙여넣었습니다. 저장(Ctrl+S)을 누르세요.`);
  }
  tbody.addEventListener('paste', e => {
    const inp = e.target; if (inp.tagName !== 'INPUT') return;
    const text = (e.clipboardData || window.clipboardData).getData('text');
    if (!/[\t\n]/.test(text.replace(/\n$/, '').replace(/\r$/, '')) && !multi()) return;  // 한 칸 붙여넣기는 그냥
    e.preventDefault(); pasteText(text);
  });

  // ---------- 줄 넣기·지우기·되돌리기 ----------
  function insertRows() {
    if (M.readonly) { say('관리자 PC에서는 볼 수만 있습니다.', 'warn'); return; }  // 고른 줄 위에 빈 줄 (저장하면 출고일 순서로 정리됨)
    const g = range(), n = selRows().length || 1;
    for (let i = 0; i < n; i++) addRow(null, g.r1);
    renumber();
    sel.ar = sel.cr = g.r1; sel.fr = g.r1 + n - 1; sel.ac = 0; sel.fc = NC() - 1; sel.cc = 0;
    cellInput(g.r1, 0).focus({ preventScroll: true }); paint();
    say(`빈 줄 ${n}개를 넣었습니다.` + (M.kind === 'ship' ? ' (저장하면 출고일 순서로 정리돼요)' : ''));
  }
  // 줄 지우기: 바로 지우고(화면에서), 저장할 때 서버에서도 지운다. 저장 전에는 Ctrl+Z 로 되돌리기
  function deleteRows() {
    if (M.readonly) { say('관리자 PC에서는 볼 수만 있습니다.', 'warn'); return; }
    const target = selRows().filter(r => r.id || !isBlank(r));
    if (!target.length) { say('지울 줄을 먼저 고르세요 (왼쪽 줄 번호를 누르거나 Shift+Space).', 'warn'); return; }
    const first = rows.indexOf(target[0]), items = target.map(r => ({ r, at: rows.indexOf(r) }));
    items.slice().reverse().forEach(({ r, at }) => { r.tr.remove(); rows.splice(at, 1); });
    target.forEach(r => { if (r.id) removed.push(r); });
    undoStack.push({ items });
    blankTail();
    go(Math.max(0, Math.min(first, rows.length - 1)), sel.cc);
    updateCount();
    say(`${target.length}줄 지웠습니다.` + (target.some(r => r.id) ? ' 저장(Ctrl+S)하면 완전히 지워져요.' : '') + ' 되돌리기: Ctrl+Z', 'warn');
  }
  function undoDelete() {
    const u = undoStack.pop(); if (!u) return;
    u.items.forEach(({ r, at }) => {
      if (rows[at]) tbody.insertBefore(r.tr, rows[at].tr); else tbody.appendChild(r.tr);
      rows.splice(at, 0, r);
      const k = removed.indexOf(r); if (k >= 0) removed.splice(k, 1);
    });
    renumber();
    const a = u.items[0].at, b = u.items[u.items.length - 1].at;
    sel.ar = sel.cr = a; sel.fr = b; sel.ac = 0; sel.fc = NC() - 1;
    cellInput(sel.cr, sel.cc).focus({ preventScroll: true }); reveal(a, sel.cc); paint();
    updateCount(); say(`지운 줄 ${u.items.length}개를 되돌렸습니다.`);
  }

  // ---------- 오른쪽 클릭 메뉴 (표로 입력과 같음) ----------
  const menu = document.createElement('div'); menu.className = 'sheet-menu'; menu.hidden = true; document.body.appendChild(menu);
  const BG_COLORS = [['', '색 없음'], ['#fff2a8', '노랑'], ['#ffd8a8', '주황'], ['#c9f0c9', '초록'], ['#cfe3ff', '파랑'],
    ['#ffd0e0', '분홍'], ['#e4d4ff', '보라'], ['#e0e0e0', '회색']];
  const ALIGNS = [['left', '왼쪽'], ['center', '가운데'], ['right', '오른쪽'], ['', '기본']];
  const FG_COLORS = [['', '기본'], ['#d00000', '빨강'], ['#1f4fd1', '파랑'], ['#138a36', '초록'], ['#d96b00', '주황'],
    ['#7b2fbf', '보라'], ['#8a8a8a', '회색']];
  const MENU = [
    ['복사', 'Ctrl+C', () => document.execCommand('copy')],
    ['잘라내기', 'Ctrl+X', () => document.execCommand('cut')],
    ['붙여넣기', 'Ctrl+V', async () => {
      try { pasteText(await navigator.clipboard.readText()); }
      catch (err) { say('붙여넣기는 키보드 Ctrl+V 를 눌러 주세요 (브라우저가 메뉴 붙여넣기를 막아요).', 'warn'); }
    }],
    ['위 칸 내려 채우기', 'Ctrl+D', () => fillDown()],
    ['목록 펼치기', 'Alt+↓', () => ddOpen(true)],
    null,
    ['바탕 색', 'palette:bg'],
    ['글자 색', 'palette:fg'],
    ['정렬', 'palette:al'],
    ['내용 지우기', 'Delete', () => clearRange()],
    null,
    ['줄 전체 고르기', 'Shift+Space', () => selectRows()],
    ['위에 빈 줄 넣기', 'Ctrl++', () => insertRows()],
    ['줄 지우기', 'Ctrl+-', () => deleteRows()],
    ['지운 줄 되돌리기', 'Ctrl+Z', () => { if (undoStack.length) undoDelete(); else say('되돌릴 지운 줄이 없습니다.'); }],
    null,
    ['열 순서·너비·줄 높이 원래대로', '', () => { if (dirtyRows().length || removed.length) say('먼저 저장(Ctrl+S)한 뒤 다시 눌러 주세요.', 'warn'); else resetLayout(); }],
  ];
  function showMenu(x, y) {
    menu.innerHTML = '';
    MENU.forEach(m => {
      if (!m) { menu.appendChild(document.createElement('hr')); return; }
      if (String(m[1]).startsWith('palette:')) {
        const kind = m[1].slice(8), row = document.createElement('div'); row.className = 'mi-pal';
        const lab = document.createElement('span'); lab.textContent = m[0]; row.appendChild(lab);
        (kind === 'bg' ? BG_COLORS : kind === 'al' ? ALIGNS : FG_COLORS).forEach(([col, name]) => {
          const b = document.createElement('button'); b.type = 'button'; b.className = 'sw' + (col ? '' : ' none'); b.title = name;
          if (kind === 'al') { b.className = 'sw txt'; b.textContent = name; } else if (kind === 'bg') b.style.background = col || '#fff'; else { b.style.color = col || '#1d2433'; b.textContent = '가'; }
          b.addEventListener('mousedown', ev => { ev.preventDefault(); hideMenu(); colorRange(kind, col); });
          row.appendChild(b);
        });
        menu.appendChild(row); return;
      }
      const d = document.createElement('div'); d.className = 'mi'; d.textContent = m[0];
      if (m[1]) { const k = document.createElement('small'); k.textContent = m[1]; d.appendChild(k); }
      d.addEventListener('mousedown', ev => { ev.preventDefault(); hideMenu(); m[2](); });
      menu.appendChild(d);
    });
    menu.hidden = false;
    menu.style.left = Math.min(x, window.innerWidth - menu.offsetWidth - 6) + 'px';
    menu.style.top = Math.max(4, Math.min(y, window.innerHeight - menu.offsetHeight - 6)) + 'px';
  }
  function hideMenu() { menu.hidden = true; }
  tbody.addEventListener('contextmenu', e => {
    e.preventDefault(); ddClose();
    const td = e.target.closest('td'), inp = td && td.querySelector('input');
    if (inp) {  // 고른 범위 밖을 오른쪽 클릭하면 그 칸으로
      const ri = rows.indexOf(rowOf(inp)), ci = +inp.dataset.c, g = range();
      if (ri < g.r1 || ri > g.r2 || ci < g.c1 || ci > g.c2) go(ri, ci);
    }
    showMenu(e.clientX, e.clientY);
  });
  document.addEventListener('mousedown', e => { if (!menu.contains(e.target)) hideMenu(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') hideMenu(); });
  wrap.addEventListener('scroll', hideMenu);

  // ---------- 찾기 ----------
  let colF = null;  // 열마다 필터 (colfilter.js, 표로 입력과 같음)
  // 찾기·열 필터를 모두 통과하는 줄인지 (except = 빼고 볼 열 필터)
  function passer(except) {
    const q = qBox.value.trim().toLowerCase(), cf = colF && colF.active();
    return r => (!q || EDIT.some(f => String(r.vals[f]).toLowerCase().includes(q))) && (!cf || colF.match(f => r.vals[f], except));
  }
  function applyFilter() {
    const pass = passer();
    rows.forEach(r => {
      const keep = !r.id || isBlank(r);  // 새로 쓰는 줄은 늘 보인다
      r.tr.style.display = keep || pass(r) ? '' : 'none';
    });
    renumber(); paint();
  }
  qBox.addEventListener('input', applyFilter);


  // ---------- 저장 ----------
  async function save() {
    if (M.readonly) { say('관리자 PC에서는 볼 수만 있습니다. 서버 PC 작업일지에서 고쳐 주세요.', 'warn'); return; }
    const changed = dirtyRows();
    if (!changed.length && !removed.length) { say('바뀐 것이 없습니다.'); return; }
    say('저장 중…');
    const body = { month: M.month, deleted: removed.map(r => r.id),
      rows: changed.map(r => { const o = { id: r.id, meta: r.meta }; EDIT.forEach(f => { o[f] = r.vals[f]; }); return o; }) };
    try {
      const res = await fetch(M.saveUrl, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      if (!res.ok) throw new Error(res.status);
      const j = await res.json();
      M.contacts = j.contacts; M.lists.client = j.clients;
      const y = wrap.scrollTop, c = sel.cc;
      render(j.rows);
      wrap.scrollTop = y;
      const first = rows.findIndex(r => !r.id);
      if (first >= 0) go(first, c);
      say(`저장했습니다 (${j.saved}줄${j.deleted ? `, 지움 ${j.deleted}줄` : ''}).`, 'ok-text');
    } catch (err) {
      say('저장하지 못했습니다. 서버 PC가 켜져 있는지 확인하고 다시 눌러 주세요.', 'warn');
    }
  }
  const saveBtn = document.getElementById('ms-save'); if (saveBtn) saveBtn.addEventListener('click', save);
  document.addEventListener('keydown', e => { if (e.ctrlKey && (e.key === 's' || e.key === 'S') && !table.contains(e.target)) { e.preventDefault(); save(); } });
  window.addEventListener('beforeunload', e => { if (dirtyRows().length || removed.length) { e.preventDefault(); e.returnValue = ''; } });

  function render(data) {
    tbody.innerHTML = ''; rows = []; removed.length = 0; undoStack.length = 0; painted = [];
    data.forEach(d => addRow(d));
    blankTail();
    sel.ar = sel.fr = sel.cr = Math.min(sel.cr, rows.length - 1); sel.ac = sel.fc = sel.cc;
    if (qBox.value) qBox.dispatchEvent(new Event('input'));
  }
  head(); render(M.rows);
  if (window.ICBColFilter) colF = window.ICBColFilter({
    ths: () => thead.querySelector('tr.labels').cells, key: ci => COLS[ci].f, after: qBox, onChange: applyFilter,
    values: (ci, all) => { const f = COLS[ci].f, pass = passer(f); return rows.filter(r => r.id && (all || pass(r))).map(r => r.vals[f]); },
    label: (ci, v) => shown(ci, v),
  });
  // 처음: 첫 빈 줄을 화면 가운데쯤에 (위엔 최근 것, 아래엔 빈 줄)
  const first = rows.findIndex(r => !r.id);
  if (first >= 0) {
    go(first, 0);
    wrap.scrollTop = Math.max(0, rows[first].tr.offsetTop - Math.round(wrap.clientHeight * 0.45));
  }
})();
