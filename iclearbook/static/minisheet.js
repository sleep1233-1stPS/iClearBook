// 작업일지 › 택배 이력·거래처 연락처: 엑셀처럼 입력하는 간단한 표 (붙여넣기·Enter/Tab·바뀐 줄만 저장)
(function () {
  const M = window.MS;
  const table = document.getElementById('ms'), thead = table.tHead, tbody = table.tBodies[0];
  const wrap = document.getElementById('ms-wrap'), status = document.getElementById('ms-status');
  const qBox = document.getElementById('ms-q');
  // 열 순서·너비·줄 높이는 PC마다 기억 (표로 입력과 같게, 메뉴 없이 '원래대로' 버튼)
  const LAYOUT_KEY = 'ms-layout-' + M.kind;
  let LAYOUT = {};
  try { LAYOUT = JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}') || {}; } catch (e) { LAYOUT = {}; }
  const saveLayout = () => localStorage.setItem(LAYOUT_KEY, JSON.stringify(LAYOUT));
  let COLS = (() => {
    const by = {}; M.cols.forEach(c => { by[c.f] = c; });
    const order = (LAYOUT.order || []).filter(f => by[f]);
    M.cols.forEach(c => { if (!order.includes(c.f)) order.push(c.f); });
    const out = order.map(f => by[f]);
    out.forEach(c => { const w = LAYOUT.w && LAYOUT.w[c.f]; if (w >= 30 && w <= 800) c.w = w; });
    return out;
  })();
  const EDIT = COLS.filter(c => c.type !== 'auto').map(c => c.f);
  let rows = [], deleted = new Set();

  // 목록 칸(택배사·배송·입력·거래처)은 datalist 로: 골라도 되고 직접 적어도 된다
  const LIST_OF = { courier: 'courier', pay: 'pay', charge: 'charge', client: 'client' };
  function datalists() {
    Object.keys(M.lists).forEach(k => {
      let dl = document.getElementById('ms-dl-' + k);
      if (!dl) { dl = document.createElement('datalist'); dl.id = 'ms-dl-' + k; document.body.appendChild(dl); }
      dl.innerHTML = '';
      M.lists[k].filter(Boolean).forEach(v => { const o = document.createElement('option'); o.value = v; dl.appendChild(o); });
    });
  }

  // 표로 입력과 같은 틀: 열 머리(A, B, C…) + 제목 줄, 줄 머리(1, 2, 3…), Ctrl+휠 확대·축소, Enter 방향
  // 화면 폭에 맞춰 늘고 준다: 긴 글 칸(주소·기타·거래처 등)이 남는 폭을 나눠 갖고, 좁으면 가로 스크롤
  const GROW = M.kind === 'ship' ? ['client_name', 'receiver', 'ledger', 'packing'] : ['name', 'address', 'note'];
  const letter = i => (i >= 26 ? String.fromCharCode(64 + Math.floor(i / 26)) : '') + String.fromCharCode(65 + i % 26);
  let zoom = Math.min(2, Math.max(0.5, +localStorage.getItem('sheet-zoom') || 1));
  function head() {
    thead.innerHTML = '<tr class="letters"><th class="corner" rowspan="2"></th>' +
      COLS.map((c, i) => `<th class="col-l" data-c="${i}">${letter(i)}</th>`).join('') + '<th class="col-x" rowspan="2"></th></tr>' +
      '<tr class="labels">' + COLS.map((c, i) => `<th data-c="${i}">${c.label}</th>`).join('') + '</tr>';
    setZoom(zoom);
  }
  function setZoom(z) {
    zoom = Math.round(Math.min(2, Math.max(0.5, z)) * 10) / 10;
    localStorage.setItem('sheet-zoom', zoom);
    table.style.setProperty('--z', zoom);
    const L = thead.rows[0].cells;
    L[0].style.width = Math.round(40 * zoom) + 'px';
    COLS.forEach((c, i) => { L[i + 1].style.width = GROW.includes(c.f) && !(LAYOUT.w && LAYOUT.w[c.f]) ? '' : Math.round(c.w * zoom) + 'px'; });
    L[L.length - 1].style.width = Math.round(30 * zoom) + 'px';
    table.style.width = '100%';
    table.style.minWidth = Math.round((70 + COLS.reduce((a, c) => a + c.w, 0)) * zoom) + 'px';
    const zl = document.getElementById('ms-zoom'); if (zl) zl.textContent = Math.round(zoom * 100) + '%';
    const top = thead.rows[0].getBoundingClientRect().height;
    [...thead.rows[1].cells].forEach(th => { th.style.top = top + 'px'; });
  }
  // 열 머리 오른쪽 경계 끌기 = 너비, 제목 줄 옆으로 끌기 = 열 옮기기, 줄 번호 아래 경계 끌기 = 줄 높이
  const moveMark = document.createElement('div'); moveMark.className = 'col-move-mark'; moveMark.hidden = true; document.body.appendChild(moveMark);
  const nearRight = (th, e) => th.getBoundingClientRect().right - e.clientX <= 6;
  thead.addEventListener('mousemove', e => {
    const th = e.target.closest('th[data-c]'); if (th) th.style.cursor = nearRight(th, e) ? 'col-resize' : '';
  });
  thead.addEventListener('mousedown', e => {
    const th = e.target.closest('th[data-c]'); if (!th || e.button !== 0) return;
    const ci = +th.dataset.c; e.preventDefault();
    if (nearRight(th, e)) {
      const x0 = e.clientX, w0 = th.getBoundingClientRect().width / zoom;
      const move = ev => { COLS[ci].w = Math.max(30, Math.min(800, Math.round(w0 + (ev.clientX - x0) / zoom))); LAYOUT.w = LAYOUT.w || {}; LAYOUT.w[COLS[ci].f] = COLS[ci].w; setZoom(zoom); };
      const up = () => { document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up); saveLayout(); };
      document.addEventListener('mousemove', move); document.addEventListener('mouseup', up); return;
    }
    if (!th.closest('tr.labels')) return;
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
      if (!moving || target === ci || target === ci + 1) return;
      if (rows.some(r => r.dirty) || deleted.size) { say('열을 옮기려면 먼저 저장(Ctrl+S)해 주세요.', 'warn'); return; }
      const c = COLS.splice(ci, 1)[0]; COLS.splice(target > ci ? target - 1 : target, 0, c);
      LAYOUT.order = COLS.map(x => x.f); saveLayout(); rebuild();
    };
    document.addEventListener('mousemove', move); document.addEventListener('mouseup', up);
  });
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
  function rebuild() {
    const data = rows.filter(r => r.id).map(r => Object.assign({ id: r.id }, r.vals));
    head(); render(data); paint();
  }
  const resetBtn = document.getElementById('ms-reset');
  if (resetBtn) resetBtn.addEventListener('click', () => {
    if (rows.some(r => r.dirty) || deleted.size) { say('먼저 저장(Ctrl+S)한 뒤 다시 눌러 주세요.', 'warn'); return; }
    localStorage.removeItem(LAYOUT_KEY); location.reload();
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

  function addRow(data, before) {
    const r = { id: data && data.id || null, vals: {}, dirty: false, inputs: [] };
    const tr = document.createElement('tr');
    const rh = document.createElement('th'); rh.className = 'rh'; tr.appendChild(rh);
    COLS.forEach((c, ci) => {
      const td = document.createElement('td'), inp = document.createElement('input');
      r.vals[c.f] = data ? (data[c.f] || '') : '';
      inp.value = r.vals[c.f];
      if (c.type === 'auto') { inp.readOnly = true; inp.tabIndex = -1; td.className = 'auto'; }
      if (c.type === 'num') td.className = 'num';
      if (LIST_OF[c.type]) inp.setAttribute('list', 'ms-dl-' + LIST_OF[c.type]);
      inp.dataset.ci = ci; td.dataset.f = c.f; td.dataset.v = r.vals[c.f];
      inp.addEventListener('input', () => change(r, c.f, inp.value));
      inp.addEventListener('change', () => after(r, c.f));
      td.appendChild(inp); tr.appendChild(td); r.inputs.push(inp);
    });
    const x = document.createElement('td'); x.className = 'ms-x';
    const b = document.createElement('button'); b.type = 'button'; b.textContent = '✕'; b.title = '이 줄 지우기 (저장 때 지워짐, 다시 누르면 취소)';
    b.tabIndex = -1;
    b.addEventListener('click', e => { if (e.detail === 0) return; toggleDelete(r); });  // 마우스로만 (Enter·Space 로는 안 지워짐)
    x.appendChild(b); tr.appendChild(x);
    r.tr = tr;
    if (before) tbody.insertBefore(tr, before.tr); else tbody.appendChild(tr);
    rows.push(r);
    return r;
  }
  const isBlank = r => EDIT.every(f => !String(r.vals[f] || '').trim());
  function renumber() { let n = 0; rows.forEach(r => { r.tr.firstChild.textContent = ++n; }); }
  function blankTail() {
    let n = 0;
    for (let i = rows.length - 1; i >= 0 && !rows[i].id && isBlank(rows[i]); i--) n++;
    for (; n < 8; n++) addRow(null);
    renumber();
  }
  function set(r, f, v) {
    const ci = COLS.findIndex(c => c.f === f);
    r.vals[f] = v; r.inputs[ci].value = v; r.inputs[ci].parentElement.dataset.v = v;
  }
  function change(r, f, v) {
    const ci = COLS.findIndex(c => c.f === f); if (ci >= 0) r.inputs[ci].parentElement.dataset.v = v;
    r.vals[f] = v; r.dirty = true; r.tr.classList.add('dirty');
    if (M.kind === 'ship') set(r, 'ledger', ledger(r.vals));
    say(`저장 안 한 줄 ${rows.filter(x => x.dirty).length}개`);
  }
  function after(r, f) {  // 거래처를 고르면 그 거래처의 택배사·기본배송·받는 업체를 빈 칸에 채운다
    if (M.kind !== 'ship' || f !== 'client_name') return;
    const c = M.contacts[r.vals.client_name];
    if (!r.vals.receiver) set(r, 'receiver', r.vals.client_name);
    if (c) {
      if (!r.vals.courier && c.courier) set(r, 'courier', c.courier);
      if (!r.vals.pay && c.pay) set(r, 'pay', c.pay);
    }
    if (!r.vals.ship_date) set(r, 'ship_date', M.today);
    change(r, 'client_name', r.vals.client_name);
  }
  function toggleDelete(r) {
    if (!r.id) { EDIT.forEach(f => set(r, f, '')); r.dirty = false; r.tr.classList.remove('dirty'); return; }
    if (deleted.has(r.id)) { deleted.delete(r.id); r.tr.classList.remove('del'); }
    else { deleted.add(r.id); r.tr.classList.add('del'); }
    say(deleted.size ? `지울 줄 ${deleted.size}개 (저장하면 지워짐)` : '');
  }
  function say(t, cls) { status.textContent = t; status.className = 'muted small ' + (cls || ''); }

  // ---------- 고르기·키보드 (표로 입력과 같게: Shift+방향키·끌기로 범위, Ctrl+C 복사, Delete 지우기, Ctrl+D 내려 채우기) ----------
  const pos = inp => [rows.findIndex(r => r.tr === inp.closest('tr')), +inp.dataset.ci];
  const sel = { ar: 0, ac: 0, fr: 0, fc: 0 };  // ar,ac = 시작(지금 칸), fr,fc = 끝
  let painted = [];
  const visRow = i => rows[i] && rows[i].tr.style.display !== 'none';
  function paint() {
    painted.forEach(td => td.classList.remove('sel', 'cur')); painted = [];
    thead.querySelectorAll('.hsel').forEach(th => th.classList.remove('hsel'));
    tbody.querySelectorAll('th.hsel').forEach(th => th.classList.remove('hsel'));
    const [r1, r2] = [Math.min(sel.ar, sel.fr), Math.max(sel.ar, sel.fr)], [c1, c2] = [Math.min(sel.ac, sel.fc), Math.max(sel.ac, sel.fc)];
    const many = r1 !== r2 || c1 !== c2;
    for (let i = r1; i <= r2; i++) {
      if (!visRow(i)) continue;
      rows[i].tr.firstChild.classList.add('hsel');
      for (let j = c1; j <= c2; j++) { const td = rows[i].inputs[j].parentElement; if (many) { td.classList.add('sel'); painted.push(td); } }
    }
    for (let j = c1; j <= c2; j++) thead.rows[0].cells[j + 1].classList.add('hsel');
    const cur = rows[sel.ar].inputs[sel.ac].parentElement; cur.classList.add('cur'); painted.push(cur);
  }
  function stepRow(ri, d) { let i = ri + d; while (i >= 0 && i < rows.length && !visRow(i)) i += d; return i < 0 || i >= rows.length ? ri : i; }
  function focus(ri, ci, extend) {
    ri = Math.max(0, Math.min(rows.length - 1, ri)); ci = Math.max(0, Math.min(COLS.length - 1, ci));
    if (!extend) while (COLS[ci].type === 'auto' && ci < COLS.length - 1) ci++;
    if (extend) { sel.fr = ri; sel.fc = ci; }
    else { sel.ar = sel.fr = ri; sel.ac = sel.fc = ci; const inp = rows[ri].inputs[ci]; inp.focus({ preventScroll: false }); inp.select(); }
    if (extend) rows[ri].inputs[ci].scrollIntoView({ block: 'nearest', inline: 'nearest' });
    paint();
  }
  function range() {
    const [r1, r2] = [Math.min(sel.ar, sel.fr), Math.max(sel.ar, sel.fr)], [c1, c2] = [Math.min(sel.ac, sel.fc), Math.max(sel.ac, sel.fc)];
    const out = []; for (let i = r1; i <= r2; i++) if (visRow(i)) out.push(i);
    return { rs: out, c1, c2 };
  }
  tbody.addEventListener('focusin', e => {
    if (e.target.tagName !== 'INPUT' || dragging) return;
    const [ri, ci] = pos(e.target);
    if (ri !== sel.ar || ci !== sel.ac || sel.fr !== ri || sel.fc !== ci) { sel.ar = sel.fr = ri; sel.ac = sel.fc = ci; paint(); }
  });
  let dragging = false;
  tbody.addEventListener('mousedown', e => {
    const th = e.target.closest('th.rh');
    if (th) {  // 줄 번호 = 줄 전체 고르기
      e.preventDefault(); const ri = rows.findIndex(r => r.tr === th.parentElement);
      if (e.shiftKey) { sel.fr = ri; } else { sel.ar = sel.fr = ri; rows[ri].inputs[0].focus(); }
      sel.ac = 0; sel.fc = COLS.length - 1; paint(); return;
    }
    const inp = e.target.closest('td') && e.target.closest('td').querySelector('input');
    if (!inp || e.button !== 0) return;
    const [ri, ci] = pos(inp);
    if (e.shiftKey) { e.preventDefault(); sel.fr = ri; sel.fc = ci; paint(); return; }
    sel.ar = sel.fr = ri; sel.ac = sel.fc = ci; dragging = true; paint();
  });
  tbody.addEventListener('mouseover', e => {
    if (!dragging || !(e.buttons & 1)) { dragging = false; return; }
    const td = e.target.closest('td'); const inp = td && td.querySelector('input'); if (!inp) return;
    const [ri, ci] = pos(inp); if (ri === sel.fr && ci === sel.fc) return;
    sel.fr = ri; sel.fc = ci; paint();
    if (ri !== sel.ar || ci !== sel.ac) document.getSelection().removeAllRanges();
  });
  document.addEventListener('mouseup', () => { dragging = false; });
  tbody.addEventListener('keydown', e => {
    const inp = e.target; if (inp.tagName !== 'INPUT') return;
    const ri = sel.ar, ci = sel.ac, many = sel.ar !== sel.fr || sel.ac !== sel.fc;
    const atEnd = inp.selectionStart === inp.value.length && inp.selectionEnd === inp.value.length;
    const all = inp.selectionStart === 0 && inp.selectionEnd === inp.value.length;
    if (e.key === 'Enter') {
      e.preventDefault();
      if (enterDir && enterDir.value === 'right' && !e.shiftKey) { focus(ri, ci + 1); return; }
      if (ri === rows.length - 1) blankTail();
      focus(stepRow(ri, e.shiftKey ? -1 : 1), ci); return;
    }
    if (e.key === 'Tab') { e.preventDefault(); focus(ri, ci + (e.shiftKey ? -1 : 1)); return; }
    const arrows = { ArrowDown: [1, 0], ArrowUp: [-1, 0], ArrowRight: [0, 1], ArrowLeft: [0, -1] };
    if (arrows[e.key] && !e.altKey) {
      const [dr, dc] = arrows[e.key];
      if (dc && !e.shiftKey && !e.ctrlKey && !all && !(dc > 0 ? atEnd : inp.selectionStart === 0 && inp.selectionEnd === 0)) return;  // 글자 안에서 움직임
      e.preventDefault();
      if (e.shiftKey) { focus(dr ? stepRow(sel.fr, dr) : sel.fr, sel.fc + dc, true); return; }
      if (dr > 0 && ri === rows.length - 1) blankTail();
      focus(dr ? stepRow(ri, dr) : ri, ci + dc); return;
    }
    if ((e.key === 'Delete' || e.key === 'Backspace') && (many || all)) {  // 고른 칸 내용 지우기
      e.preventDefault(); const { rs, c1, c2 } = range();
      rs.forEach(i => { for (let j = c1; j <= c2; j++) if (COLS[j].type !== 'auto') { set(rows[i], COLS[j].f, ''); change(rows[i], COLS[j].f, ''); } });
      return;
    }
    if (e.ctrlKey && (e.key === 'd' || e.key === 'D')) {  // 위 칸(또는 범위 첫 줄)으로 내려 채우기
      e.preventDefault(); const { rs, c1, c2 } = range();
      const src = rs.length > 1 ? rs[0] : stepRow(ri, -1); const tgt = rs.length > 1 ? rs.slice(1) : [ri];
      if (src === ri && rs.length === 1) return;
      tgt.forEach(i => { for (let j = c1; j <= c2; j++) if (COLS[j].type !== 'auto') { const v = rows[src].vals[COLS[j].f]; set(rows[i], COLS[j].f, v); change(rows[i], COLS[j].f, v); } });
      return;
    }
  });
  // 여러 칸 고른 채 Ctrl+C = 엑셀에 붙여넣을 수 있게 탭·줄바꿈 글자로
  document.addEventListener('copy', e => {
    if (sel.ar === sel.fr && sel.ac === sel.fc) return;
    const { rs, c1, c2 } = range();
    e.clipboardData.setData('text/plain', rs.map(i => COLS.slice(c1, c2 + 1).map(c => rows[i].vals[c.f] || '').join('\t')).join('\r\n'));
    e.preventDefault(); say(`${rs.length}줄 복사했습니다.`);
  });
  // 엑셀에서 복사한 여러 줄·여러 칸 붙여넣기. No. 칸(줄 번호)부터 복사했으면 첫 값(숫자)은 건너뛴다
  tbody.addEventListener('paste', e => {
    const inp = e.target; if (inp.tagName !== 'INPUT') return;
    const text = (e.clipboardData || window.clipboardData).getData('text');
    if (!/[\t\n]/.test(text.trim())) return;  // 한 칸 붙여넣기는 그냥
    e.preventDefault();
    let ri = sel.ar, ci = sel.ac;
    const lines = text.replace(/\r/g, '').replace(/\n$/, '').split('\n').map(l => l.split('\t'));
    const withNo = ci === 0 && lines.every(l => l.length >= COLS.length + 1 && /^\d*$/.test(l[0].trim()));
    lines.forEach((cells, k) => {
      while (ri + k >= rows.length) addRow(null);
      const r = rows[ri + k];
      (withNo ? cells.slice(1) : cells).forEach((v, j) => {
        const c = COLS[ci + j]; if (!c || c.type === 'auto') return;
        set(r, c.f, v.trim());
      });
      change(r, COLS[ci].f, r.vals[COLS[ci].f]);
    });
    blankTail();
    say(`${lines.length}줄 붙여넣음. 저장을 누르세요.`);
  });

  // ---------- 찾기 ----------
  qBox.addEventListener('input', () => {
    const q = qBox.value.trim().toLowerCase();
    rows.forEach(r => { r.tr.style.display = !q || isBlank(r) || EDIT.some(f => String(r.vals[f]).toLowerCase().includes(q)) ? '' : 'none'; });
  });

  // ---------- 저장 ----------
  async function save() {
    const changed = rows.filter(r => r.dirty && !(r.id && deleted.has(r.id))).filter(r => r.id || !isBlank(r));
    if (!changed.length && !deleted.size) { say('바뀐 것이 없습니다.'); return; }
    say('저장 중…');
    const body = { month: M.month, deleted: [...deleted],
      rows: changed.map(r => { const o = { id: r.id }; EDIT.forEach(f => { o[f] = r.vals[f]; }); return o; }) };
    try {
      const res = await fetch(M.saveUrl, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      if (!res.ok) throw new Error(res.status);
      const j = await res.json();
      M.contacts = j.contacts; M.lists.client = j.clients; datalists();
      const y = wrap.scrollTop;
      render(j.rows);
      wrap.scrollTop = y;
      say(`저장했습니다 (${j.saved}줄${j.deleted ? `, 지움 ${j.deleted}줄` : ''}).`, 'ok-text');
    } catch (err) {
      say('저장하지 못했습니다. 서버 PC가 켜져 있는지 확인하고 다시 눌러 주세요.', 'warn');
    }
  }
  document.getElementById('ms-save').addEventListener('click', save);
  document.addEventListener('keydown', e => { if (e.ctrlKey && (e.key === 's' || e.key === 'S')) { e.preventDefault(); save(); } });
  window.addEventListener('beforeunload', e => {
    if (rows.some(r => r.dirty) || deleted.size) { e.preventDefault(); e.returnValue = ''; }
  });

  function render(data) {
    tbody.innerHTML = ''; rows = []; deleted = new Set();
    data.forEach(d => addRow(d));
    blankTail();
    sel.ar = sel.fr = Math.min(sel.ar, rows.length - 1); sel.fr = sel.ar; sel.fc = sel.ac; painted = [];
  }
  datalists(); head(); render(M.rows);
  // 처음: 첫 빈 줄을 화면 가운데쯤에 (위엔 최근 것, 아래엔 빈 줄)
  const first = rows.findIndex(r => !r.id);
  if (first > 0) wrap.scrollTop = Math.max(0, rows[first].tr.offsetTop - Math.round(wrap.clientHeight * 0.45));
  if (first >= 0) focus(first, 0);
})();
