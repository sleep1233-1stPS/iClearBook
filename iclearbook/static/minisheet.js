// 작업일지 › 택배 이력·거래처 연락처: 엑셀처럼 입력하는 간단한 표 (붙여넣기·Enter/Tab·바뀐 줄만 저장)
(function () {
  const M = window.MS;
  const table = document.getElementById('ms'), thead = table.tHead, tbody = table.tBodies[0];
  const wrap = document.getElementById('ms-wrap'), status = document.getElementById('ms-status');
  const qBox = document.getElementById('ms-q');
  const COLS = M.cols, EDIT = COLS.filter(c => c.type !== 'auto').map(c => c.f);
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

  function head() {
    const tr = document.createElement('tr');
    // 화면 폭에 맞춰 늘고 준다: 긴 글 칸(주소·기타·거래처 등)이 남는 폭을 나눠 갖고, 좁으면 가로 스크롤
    const GROW = M.kind === 'ship' ? ['client_name', 'receiver', 'ledger', 'packing'] : ['name', 'address', 'note'];
    tr.innerHTML = '<th class="rh" style="width:40px">No.</th>' + COLS.map(c => `<th${GROW.includes(c.f) ? '' : ` style="width:${c.w}px"`}>${c.label}</th>`).join('') + '<th style="width:30px"></th>';
    thead.appendChild(tr);
    table.style.width = '100%';
    table.style.minWidth = (40 + 30 + COLS.reduce((a, c) => a + c.w, 0)) + 'px';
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
      inp.dataset.ci = ci;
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
    r.vals[f] = v; r.inputs[ci].value = v;
  }
  function change(r, f, v) {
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

  // ---------- 키보드 ----------
  const pos = inp => [rows.findIndex(r => r.tr === inp.closest('tr')), +inp.dataset.ci];
  function focus(ri, ci) {
    ri = Math.max(0, Math.min(rows.length - 1, ri)); ci = Math.max(0, Math.min(COLS.length - 1, ci));
    while (COLS[ci].type === 'auto' && ci < COLS.length - 1) ci++;
    const inp = rows[ri].inputs[ci]; inp.focus(); inp.select();
  }
  tbody.addEventListener('keydown', e => {
    const inp = e.target; if (inp.tagName !== 'INPUT') return;
    const [ri, ci] = pos(inp);
    if (e.key === 'Enter') { e.preventDefault(); if (ri === rows.length - 1) blankTail(); focus(ri + (e.shiftKey ? -1 : 1), ci); }
    else if (e.key === 'ArrowDown' && !inp.list) { e.preventDefault(); if (ri === rows.length - 1) blankTail(); focus(ri + 1, ci); }
    else if (e.key === 'ArrowUp' && !inp.list) { e.preventDefault(); focus(ri - 1, ci); }
    else if (e.key === 'ArrowDown' && e.ctrlKey) { e.preventDefault(); focus(ri + 1, ci); }
    else if (e.key === 'ArrowUp' && e.ctrlKey) { e.preventDefault(); focus(ri - 1, ci); }
  });
  // 엑셀에서 복사한 여러 줄·여러 칸 붙여넣기. No. 칸(줄 번호)부터 복사했으면 첫 값(숫자)은 건너뛴다
  tbody.addEventListener('paste', e => {
    const inp = e.target; if (inp.tagName !== 'INPUT') return;
    const text = (e.clipboardData || window.clipboardData).getData('text');
    if (!/[\t\n]/.test(text.trim())) return;  // 한 칸 붙여넣기는 그냥
    e.preventDefault();
    let [ri, ci] = pos(inp);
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
  }
  datalists(); head(); render(M.rows);
  // 처음: 첫 빈 줄을 화면 가운데쯤에 (위엔 최근 것, 아래엔 빈 줄)
  const first = rows.findIndex(r => !r.id);
  if (first > 0) wrap.scrollTop = Math.max(0, rows[first].tr.offsetTop - Math.round(wrap.clientHeight * 0.45));
  if (first >= 0) focus(first, 0);
})();
