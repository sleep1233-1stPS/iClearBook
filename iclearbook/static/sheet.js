// 작업일지 표 입력: 엑셀처럼 칸을 옮겨 다니며 바로 고치고, 여러 칸 복사·붙여넣기, 위 칸 내려 채우기.
(function () {
  const DATA = JSON.parse(document.getElementById('sheet-data').textContent);
  const OPTS = DATA.opts, SEP = '|';
  let PENDING = new Set(DATA.pending);
  // 디자인 파트(틀 고정) | 프린트 파트(프린트 특이사항을 앞으로) | 프레스 파트
  const OUR_COLS = [
    { f: 'source_no', label: 'No.', ro: true, w: 44 },
    { f: 'folder', label: '작업 폴더', w: 150, part: 'f' },  // 사용자 요청: 왼쪽 끝 (오른쪽 끝은 잘 안 감)
    { f: 'work_date', label: '일자', type: 'date', w: 96, part: 'd' },
    { f: 'writer', label: '작성자', list: 'emp', w: 70, part: 'd' },
    { f: 'client_name', label: '업체(원청)', list: 'client', w: 130, part: 'd' },
    { f: 'job_name', label: '작업명', w: 190, part: 'd' },
    { f: 'order_qty', label: '발주량', w: 120, part: 'd' },
    { f: 'print_note', label: '프린트 특이사항', w: 130, part: 'p' },
    { f: 'print_writer', label: '작성자', list: 'emp', w: 70, part: 'p' },
    { f: 'work_qty', label: '작업량', type: 'num', w: 70, part: 'p' },
    { f: 'unit', label: '단위', list: 'unit', w: 52, part: 'p' },
    { f: 'equipment', label: '장비', list: 'equipment', w: 100, part: 'p' },
    { f: 'machine', label: '호기', list: 'machine', w: 60, part: 'p' },
    { f: 'profile', label: '프로파일', list: 'profile', w: 130, part: 'p' },
    { f: 'material', label: '원자재', list: 'material', w: 120, part: 'p' },
    { f: 'print_done', label: '인쇄 완료', type: 'date', w: 96, part: 'p' },
    { f: 'fabric', label: '원단', list: 'fabric', w: 170, part: 's' },
    { f: 'press_machine', label: '호기', list: 'press_machine', w: 60, part: 's' },
    { f: 'temperature', label: '온도', w: 50, part: 's' },
    { f: 'speed', label: '속도', w: 50, part: 's' },
    { f: 'press_done', label: '프레스 완료', type: 'date', w: 96, part: 's' },
    { f: 'press_note', label: '프레스 특이사항', w: 120, part: 's' },
    { f: 'note', label: '특이사항', w: 140, part: 's' },
    { f: 'sample', label: '샘플', type: 'flag', w: 50, part: 's' },
  ];
  // 새로 만든 양식(작업일지 설정 › 양식 만들기)이 있으면 그 열 이름·순서대로. 품명까지는 틀 고정
  const FORM = DATA.form;
  const DEFAULT_COLS = !FORM ? OUR_COLS : (() => {
    const by = {}; OUR_COLS.forEach(c => { by[c.f] = c; });
    const last = Math.max(...['work_date', 'client_name', 'job_name'].map(f => FORM.cols.findIndex(c => c.f === f)));
    return [by.source_no].concat(FORM.cols.map((c, i) => {
      const type = { num: 'num', item: 'num', date: 'date' }[c.type];
      return Object.assign({ w: type ? 80 : 120 }, by[c.f], type ? { type } : {}, { f: c.f, label: c.label, part: i <= last && last < 6 ? 'd' : 's' });
    }));
  })();
  // 열 순서·너비·줄 높이는 PC마다 기억한다 (사용자 요청: 적응 기간엔 예전 엑셀 모양으로, 나중에 '원래대로')
  const LAYOUT_KEY = FORM ? 'sheet-layout-form' : 'sheet-layout';
  let LAYOUT = {};
  try { LAYOUT = JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}') || {}; } catch (e) { LAYOUT = {}; }
  // 열 순서·너비·줄 높이는 서버에 적어 두고 모든 PC가 같이 쓴다 (사용자 요청 2026-12-22). 서버에 아직 없으면 이 PC에 기억한 모양
  if (DATA.layout && (FORM || Object.keys(DATA.layout).length)) LAYOUT = DATA.layout;
  const saveLayout = () => {
    localStorage.setItem(LAYOUT_KEY, JSON.stringify(LAYOUT));
    if (DATA.layoutUrl) fetch(DATA.layoutUrl, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(LAYOUT), keepalive: true }).catch(() => {});
  };
  const ALIGN = DATA.align || {};  // 작업일지 설정의 표 기본 정렬 (칸마다, 없으면 표 전체 _all)
  const COLS = (() => {
    const by = {}; DEFAULT_COLS.forEach(c => { by[c.f] = Object.assign({}, c); });
    const order = (LAYOUT.order || []).filter(f => by[f] && f !== 'source_no');
    DEFAULT_COLS.forEach(c => { if (c.f !== 'source_no' && !order.includes(c.f)) order.push(c.f); });
    const out = [by.source_no].concat(order.map(f => by[f]));
    out.forEach(c => { const w = LAYOUT.w && LAYOUT.w[c.f]; if (w >= 30 && w <= 800) c.w = w; });
    return out;
  })();
  const EDIT = COLS.filter(c => !c.ro).map(c => c.f);
  // 파트 머리(디자인·프린트·프레스): 같은 파트가 이어진 칸끼리 묶는다 (열을 옮기면 나뉠 수 있음)
  const partKey = c => (c.part === 'd' || c.part === 'p' || c.part === 's') ? c.part : '';
  const PART_TITLE = FORM ? { '': '', d: '', p: '', s: '' } : { '': '', d: '디자인 파트', p: '프린트 파트', s: '프레스 파트' }, PART_CLS = { '': 'part0', d: 'part1', p: 'part2', s: 'part3' };
  const parts = [];
  COLS.forEach((c, i) => { const k = partKey(c), g = parts[parts.length - 1]; if (g && g.k === k) g.n++; else parts.push({ k, start: i, n: 1 }); });
  // 틀 고정 = 맨 앞부터 이어진 No.·작업 폴더·디자인 파트 칸
  let FROZEN = 0; while (FROZEN < COLS.length && (FROZEN === 0 || partKey(COLS[FROZEN]) === '' || partKey(COLS[FROZEN]) === 'd')) FROZEN++;
  // 예전 작업일지 엑셀의 '일자'(D열)~'특이사항'(Y열) 순서. 이 모양으로 붙여넣으면 칸을 찾아 넣는다 (장부 복사본은 버림)
  const EXCEL = ['work_date', 'writer', 'client_name', 'job_name', null, 'order_qty', 'print_writer', 'work_qty', 'unit',
    'equipment', 'machine', 'profile', 'material', 'print_done', 'print_note', 'fabric', 'press_machine', 'temperature',
    'speed', 'press_done', 'press_note', 'note'];
  const colIdx = f => COLS.findIndex(c => c.f === f);
  const NC = COLS.length;
  const table = document.getElementById('sheet'), tbody = table.tBodies[0], status = document.getElementById('sheet-status');
  const rows = [];
  const fClient = document.getElementById('f-client'), fQ = document.getElementById('f-q');
  const wrap = document.getElementById('sheet-wrap');
  function fit() {  // 표 높이를 창에 맞춘다 (창 전체 스크롤은 안 생기게)
    const root = document.documentElement;
    let h = Math.floor(window.innerHeight - wrap.getBoundingClientRect().top - 46);
    wrap.style.height = Math.max(220, h) + 'px';
    const over = Math.ceil(root.scrollHeight - window.innerHeight);
    if (over > 0) { h -= over + 1; wrap.style.height = Math.max(220, h) + 'px'; }
    // 창이 아주 작을 때만 전체 스크롤을 남긴다
    root.style.overflowY = (h >= 220 && root.scrollHeight <= window.innerHeight) ? 'hidden' : '';
  }
  fit();
  const C0 = COLS.findIndex(c => c.f === 'work_date');  // 처음·찾기 뒤에 갈 칸 (일자)
  let rowDrag = false, keySeq = 0, sel = { ar: 0, ac: C0, fr: 0, fc: C0, cr: 0, cc: C0 }, editMode = false, focusValue = '', dragging = false, painted = [];
  // 엑셀처럼: 칸을 고르기만 하면 테두리만(글자 선택·커서 안 보임), 두 번 클릭·글자 입력·F2 면 고치기 상태
  function setEdit(v) { editMode = v; table.classList.toggle('editing', !!v); }

  // ---------- 표 그리기 ----------
  const head = table.tHead;
  // 엑셀처럼: 왼쪽 위 모서리(전체 고르기) + 열 머리(A, B, C…) + 줄 머리(1, 2, 3…)
  const letter = i => (i >= 26 ? String.fromCharCode(64 + Math.floor(i / 26)) : '') + String.fromCharCode(65 + i % 26);
  const fcls = i => `fc${i}${i < FROZEN ? ' frz' : ''}${i === FROZEN - 1 ? ' frz-last' : ''}`;
  head.innerHTML = '<tr class="letters"><th class="corner" rowspan="3" title="전체 고르기 (Ctrl+A)"></th>' +
    COLS.map((c, i) => `<th class="col-l ${fcls(i)}" data-c="${i}" style="min-width:${c.w}px;width:${c.w}px">${letter(i)}</th>`).join('') + '</tr>' +
    '<tr class="parts">' + parts.map((g, i) => `<th colspan="${g.n}" class="${PART_CLS[g.k]}${g.start + g.n <= FROZEN ? ' pc' + i + ' frz' : ''}${g.start + g.n === FROZEN ? ' frz-last' : ''}">${PART_TITLE[g.k]}</th>`).join('') + '</tr>' +
    '<tr class="labels">' + COLS.map((c, i) => `<th class="${fcls(i)}" data-c="${i}">${c.label}</th>`).join('') + '</tr>';
  const LABELS = head.rows[2].cells, LETTERS = [...head.rows[0].cells].slice(1), CORNER = head.rows[0].cells[0];
  // Ctrl+휠 = 표만 확대·축소 (엑셀처럼, 도구줄과 화면 틀은 그대로). Ctrl+0 = 100%
  let zoom = Math.min(2, Math.max(0.5, +localStorage.getItem('sheet-zoom') || 1));
  const zoomLabel = document.getElementById('sheet-zoom');
  function setZoom(z, keepAt, fine) {
    z = Math.min(2, Math.max(0.5, z)); z = fine ? Math.floor(z * 100) / 100 : Math.round(z * 10) / 10;
    const old = zoom, sx = wrap.scrollLeft, sy = wrap.scrollTop;
    zoom = z; localStorage.setItem('sheet-zoom', z);
    table.style.setProperty('--z', z);
    LETTERS.forEach((th, i) => { const w = Math.round(COLS[i].w * z) + 'px'; th.style.width = th.style.minWidth = w; });
    if (zoomLabel) zoomLabel.textContent = Math.round(z * 100) + '%';
    stickTops();
    if (keepAt) { wrap.scrollLeft = sx * z / old; wrap.scrollTop = sy * z / old; }
  }
  setZoom(zoom);
  // 폭 맞춤(사용자 요청 2026-12-22): 창 폭에 맞춰 표 크기를 저절로 (Ctrl+휠·100% 로 바꾸면 꺼짐). PC마다 기억
  const fitBox = document.getElementById('sheet-fitw');
  let fitW = localStorage.getItem('sheet-fitw') === '1';
  function fitWidth() {
    if (!fitW) return;
    const natural = 40 + COLS.reduce((s, c) => s + c.w, 0);
    setZoom(Math.min(1.5, (wrap.clientWidth - 2) / natural), false, true);
    applyFreeze();
  }
  function setFitW(on) {
    fitW = on; localStorage.setItem('sheet-fitw', on ? '1' : '0');
    if (fitBox) fitBox.checked = on;
    if (on) fitWidth();
  }
  if (fitBox) { fitBox.checked = fitW; fitBox.addEventListener('change', () => { setFitW(fitBox.checked); if (!fitBox.checked) { setZoom(1); applyFreeze(); } }); }
  window.addEventListener('wheel', e => {
    if (!e.ctrlKey) return;
    e.preventDefault();
    if (fitW) setFitW(false);
    setZoom(zoom + (e.deltaY < 0 ? 0.1 : -0.1), true);
    applyFreeze(); ddClose();
  }, { passive: false });
  window.addEventListener('keydown', e => {
    if (!e.ctrlKey || e.altKey) return;
    if (e.key === '0') { e.preventDefault(); setFitW(false); setZoom(1, true); applyFreeze(); }
  });
  if (zoomLabel) zoomLabel.addEventListener('click', () => { setFitW(false); setZoom(1, true); applyFreeze(); });
  function stickTops() {  // 머리글 세 줄을 겹치지 않게 위에 붙인다
    const h0 = head.rows[0].getBoundingClientRect().height, h1 = head.rows[1].getBoundingClientRect().height;
    [...head.rows[1].cells].forEach(th => { th.style.top = h0 + 'px'; });
    [...head.rows[2].cells].forEach(th => { th.style.top = (h0 + h1) + 'px'; });
  }
  stickTops();
  function renumber() {  // 줄 머리 번호 (걸러서 숨긴 줄은 건너뜀)
    let n = 0;
    rows.forEach(r => { if (r.tr.style.display !== 'none') r.rh.textContent = ++n; });
  }

  function addRow(d, at) {
    d = d || {};
    const r = { key: ++keySeq, id: d.id || null, updated_at: d.updated_at || '', locked: !!d.locked, vals: {}, orig: {}, dirty: false };
    setMeta(r, d.meta);
    const tr = document.createElement('tr');
    r.tr = tr; r.inputs = [];
    const rh = document.createElement('th');
    rh.className = 'rh'; tr.appendChild(rh); r.rh = rh;
    COLS.forEach((c, ci) => {
      const td = document.createElement('td'), inp = document.createElement('input');
      const raw = d[c.f] == null ? '' : String(d[c.f]);
      inp.value = shown(ci, raw);
      inp.dataset.c = ci;
      inp.spellcheck = false;
      inp.autocomplete = 'off';
      if (c.ro || r.locked) { inp.readOnly = true; td.className = 'ro'; }
      if (c.type === 'num') td.classList.add('num');
      if (c.list) td.classList.add('lst');
      td.className += ' ' + fcls(ci);
      td.appendChild(inp); tr.appendChild(td); r.inputs.push(inp);
      r.vals[c.f] = r.orig[c.f] = raw;
    });
    if (r.locked) { tr.className = 'locked'; tr.title = '거래명세서에 들어간 작업이라 고칠 수 없습니다'; }
    if (at != null && rows[at]) { tbody.insertBefore(tr, rows[at].tr); rows.splice(at, 0, r); }
    else { tbody.appendChild(tr); rows.push(r); }
    rh.textContent = rows.length;
    validate(r);
    paintMeta(r);
    return r;
  }
  function blankTail() {
    let n = 0;
    for (let i = rows.length - 1; i >= 0 && !rows[i].id && isBlank(rows[i]); i--) n++;
    const screenRows = Math.ceil((wrap.clientHeight || 600) / 27);  // 첫 빈 줄이 가운데쯤 와도 아래가 빈 줄로 차게
    const want = Math.max(10, Math.ceil(screenRows * 0.6), screenRows - rows.filter(r => r.id || !isBlank(r)).length);
    for (; n < want; n++) addRow();
    renumber();
  }
  const vis = i => rows[i] && rows[i].tr.style.display !== 'none';
  function step(ri, d) {  // 숨긴(걸러낸) 줄은 건너뛰고 다음으로 보이는 줄
    let i = ri + d;
    while (i >= 0 && i < rows.length && !vis(i)) i += d;
    return i < 0 || i >= rows.length ? ri : i;
  }
  function isBlank(r) { return EDIT.every(f => !String(r.vals[f] || '').trim()); }
  const rowOf = inp => rows.find(r => r.tr === inp.closest('tr'));
  const cellInput = (ri, ci) => rows[ri] && rows[ri].inputs[ci];

  // ---------- 목록 칸 확인 ----------
  function allowed(r, f) {
    const c = COLS.find(x => x.f === f), v = r.vals;
    switch (c && c.list) {
      case 'emp': return DATA.employees;
      case 'client': return DATA.clients;
      case 'unit': return OPTS.unit;
      case 'equipment': return OPTS.equipment;
      case 'machine': return OPTS.machine[v.equipment] || [];
      case 'profile': return OPTS.profile[v.equipment + SEP + v.machine] || [];
      case 'material': return OPTS.material[v.equipment] || [];
      case 'fabric': return OPTS.fabric;
      case 'press_machine': return OPTS.press_machine;
    }
    return null;
  }
  // 저장된 값은 그 칸 목록에 바로 더한다 (고정 목록이 아니라 쓰는 대로 늘어남)
  function learn(r) {
    const v = r.vals, put = (lst, x) => { x = String(x || '').trim(); if (x && !lst.includes(x)) lst.push(x); };
    const sub = (o, k) => (o[k] = o[k] || []);
    COLS.forEach(c => {
      const x = v[c.f];
      switch (c.list) {
        case 'emp': put(DATA.employees, x); break;
        case 'client': put(DATA.clients, x); break;
        case 'unit': case 'equipment': case 'fabric': case 'press_machine': put(OPTS[c.list], x); break;
        case 'machine': if (v.equipment) put(sub(OPTS.machine, v.equipment), x); break;
        case 'profile': if (v.equipment) put(sub(OPTS.profile, v.equipment + SEP + (v.machine || '')), x); break;
        case 'material': if (v.equipment) put(sub(OPTS.material, v.equipment), x); break;
      }
    });
  }
  const numOk = t => /^=?[\d.,+\-*/() ]+$/.test(t);
  function isoDate(t) {  // 261220 → 2026-12-20, 12/3 → 그해 12-03, 20 → 이 화면 달 20일
    t = String(t || '').trim();
    if (/^\d{4}$|^\d{6}$|^\d{8}$/.test(t)) t = t.slice(0, -4) + '-' + t.slice(-4, -2) + '-' + t.slice(-2);
    const n = (t.match(/\d+/g) || []).map(Number), [Y, M] = DATA.month.split('-').map(Number);
    let y, m, d;
    if (n.length >= 3) [y, m, d] = [n[0] < 100 ? 2000 + n[0] : n[0], n[1], n[2]];
    else if (n.length === 2) [y, m, d] = [Y + (n[0] - M > 6 ? -1 : M - n[0] > 6 ? 1 : 0), n[0], n[1]];  // 12월 표에 1/5 = 다음 해
    else if (n.length === 1 && t.length) [y, m, d] = [Y, M, n[0]];
    else return null;
    const dt = new Date(y, m - 1, d);
    if (dt.getMonth() !== m - 1 || dt.getDate() !== d) return null;
    return `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
  }
  // 날짜는 월/일로만 보여 준다 (해는 위에 보임, 사용자 요청 2026-12-22). 저장·복사는 2026-12-22 그대로.
  // 표의 해와 다른 해면 2027/1/5 처럼 해까지 보여 준다
  function shown(ci, v) {
    if (!COLS[ci] || COLS[ci].type !== 'date') return v;
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(v || ''));
    if (!m) return v;
    const md = (+m[2]) + '/' + (+m[3]);
    return +m[1] === +DATA.month.slice(0, 4) ? md : m[1] + '/' + md;
  }
  tbody.addEventListener('focusout', e => {  // 날짜 칸을 떠나면 날짜로 바꿔 월/일로 보여 준다
    const inp = e.target, r = inp.tagName === 'INPUT' && rowOf(inp);
    if (!r || r.locked) return;
    const ci = +inp.dataset.c;
    if (COLS[ci].type === 'date' && inp.value.trim()) {
      const cur = r.vals[COLS[ci].f];
      if (/^\d{4}-\d{2}-\d{2}$/.test(cur) && inp.value === shown(ci, cur)) return;  // 안 고침
      const iso = isoDate(inp.value); if (iso) setVal(r, ci, iso, true); return;
    }
    const f = COLS[ci].f, text = inp.value.trim(), res = formula(text, COLS[ci].type === 'num');
    if (res !== null && res !== text) {  // 수식은 기억하고 칸에는 결과를 보여 준다 (두 번 누르거나 F2 면 수식이 보임)
      r.meta.fx[f] = text[0] === '=' ? text : '=' + text.replace(/^\+/, '');
      setVal(r, ci, res, true, true);
    } else if (r.meta.fx[f] && text === r.meta.fx[f]) {  // 수식을 보기만 하고 나감
      inp.value = r.vals[f];
    }
  });
  // ---------- 폴더 경로 열기 ----------
  // \\서버\공유\폴더 나 D:\작업\... 를 적은 칸은 📂 를 누르면 탐색기로 연다.
  // 브라우저는 웹 화면에서 폴더를 직접 못 열어서, 직원 PC에 작업일지.bat 을 한 번 실행하면 등록되는 'iclearbook-open:' 으로 연다.
  function isPath(v) { return /^(\\\\[^\\\s]+\\|[A-Za-z]:\\)/.test(String(v || '').trim()); }
  function openFolder(p) {
    p = String(p || '').trim();
    if (!isPath(p)) { say('이 칸에는 폴더 경로가 없습니다.', 'warn'); return; }
    let hex = '';
    for (let i = 0; i < p.length; i++) hex += p.charCodeAt(i).toString(16).padStart(4, '0');
    // 크롬은 링크를 누르는 방식이어야 외부 프로그램 열기 창을 띄운다 (location 바꾸기는 무시될 때가 있음)
    const a = document.createElement('a');
    a.href = 'iclearbook-open:' + hex; a.style.display = 'none';
    document.body.appendChild(a); a.click(); a.remove();
    const ta = document.createElement('textarea');  // 안 열리면 탐색기 주소창에 붙여넣을 수 있게 복사해 둔다
    ta.value = p; ta.style.position = 'fixed'; ta.style.opacity = '0'; document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); } catch (e) { /* 복사 못 해도 괜찮음 */ }
    ta.remove();
    say('폴더를 여는 중입니다. 안 열리면 표 아래 왼쪽 "🛠 문제 해결"을 보세요. 경로는 복사해 두었습니다 (탐색기 주소창에 Ctrl+V).');
  }
  // ---------- 수식·색 (칸별 또는 줄 전체) ----------
  function setMeta(r, m) {
    m = m || {};
    r.meta = { fx: Object.assign({}, m.fx), bg: Object.assign({}, m.bg), fg: Object.assign({}, m.fg), al: Object.assign({}, m.al) };
    r.origMeta = JSON.stringify(r.meta);
  }
  function recalcDirty(r) {
    r.dirty = EDIT.some(f => (r.vals[f] || '') !== (r.orig[f] || '')) || JSON.stringify(r.meta) !== r.origMeta;
  }
  function paintMeta(r) {
    const m = r.meta;
    COLS.forEach((c, ci) => {
      const inp = r.inputs[ci], td = inp.parentElement, bg = m.bg[c.f] || m.bg._row || '', fg = m.fg[c.f] || m.fg._row || '';
      td.classList.toggle('cbg', !!bg);
      if (bg) td.style.setProperty('--cbg', bg); else td.style.removeProperty('--cbg');
      inp.style.color = fg;
      inp.style.textAlign = (m.al && (m.al[c.f] || m.al._row)) || ALIGN[c.f] || ALIGN._all || '';  // 칸 정렬 > 설정의 기본 정렬 > 숫자 오른쪽·글자 왼쪽
      td.classList.toggle('fx', !!m.fx[c.f]);
      if (m.fx[c.f]) td.title = '수식 ' + m.fx[c.f] + ' (두 번 누르거나 F2 로 보기)';
    });
  }
  function showFormula(inp) {  // 편집을 시작할 때 결과 대신 수식을 보여 준다
    const r = rowOf(inp), fx = r && r.meta.fx[COLS[+inp.dataset.c].f];
    if (fx && inp.value !== fx) { inp.value = fx; }
    inp.setSelectionRange(inp.value.length, inp.value.length);
  }
  function colorRange(kind, color) {
    const g = range(), whole = g.c1 === 0 && g.c2 === NC - 1;
    let n = 0;
    for (let ri = g.r1; ri <= g.r2; ri++) {
      const r = rows[ri];
      if (!r || r.locked || r.tr.style.display === 'none' || (!r.id && isBlank(r))) continue;
      const part = r.meta[kind];
      if (whole) { Object.keys(part).forEach(k => delete part[k]); if (color) part._row = color; }
      else for (let ci = Math.max(1, g.c1); ci <= g.c2; ci++) { const f = COLS[ci].f; if (color) part[f] = color; else delete part[f]; }
      recalcDirty(r); validate(r); paintMeta(r); n++;
    }
    const what = kind === 'al' ? (color ? `정렬을 ${({ left: '왼쪽으로', center: '가운데로', right: '오른쪽으로' })[color]} 바꿨습니다` : '정렬을 기본으로 되돌렸습니다')
      : `${kind === 'bg' ? '바탕' : '글자'} 색을 ${color ? '넣었습니다' : '지웠습니다'}`;
    say(n ? `${n}줄의 ${what}. 저장(Ctrl+S)해야 남습니다.` : '빈 줄에는 꾸밈을 넣을 수 없습니다.', n ? '' : 'warn');
  }
  // 엑셀처럼 =55+12, +55+12 → 67 (작업량 칸은 55+12 처럼 앞 기호 없이도). 사칙연산·괄호만, 계산 못 하면 그대로 둠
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
  function validate(r) {
    COLS.forEach((c, ci) => {
      const td = r.inputs[ci].parentElement, v = String(r.vals[c.f] || '').trim();
      td.classList.remove('bad', 'err', 'pend');
      td.removeAttribute('title');
      td.classList.toggle('path', isPath(v));
      if (!v || c.ro) return;
      if (c.type === 'date' && !isoDate(v)) { td.classList.add('err'); td.title = '날짜로 읽을 수 없습니다'; return; }
      if (c.type === 'num' && !numOk(v)) { td.classList.add('err'); td.title = '숫자가 아닙니다'; return; }
      const list = allowed(r, c.f);
      if (c.f === 'fabric') {
        if (!list.includes(v)) { td.classList.add('pend'); td.title = '새 원단: 저장하면 이 거래처 원단으로 추가됩니다'; }
        else if (PENDING.has(v)) { td.classList.add('pend'); td.title = '새로 추가된 원단 (관리자 확인 전)'; }
      } else if (list && !list.includes(v)) { td.classList.add('bad'); td.title = '목록에 없는 값입니다'; }
    });
    r.tr.classList.toggle('dirty', r.dirty);
    r.tr.classList.toggle('sample', !!r.vals.sample);
  }

  function setVal(r, ci, value, noDefaults, keepFx) {
    if (!COLS[ci] || r.locked || COLS[ci].ro) return;  // 양식에 없는 칸이면 아무것도 안 함
    const c = COLS[ci];
    if (c.type === 'flag') value = /^(1|o|y|v|✓|√|샘플|서비스|테스트|예|true)$/i.test(String(value).trim()) ? '샘플' : '';
    const wasBlank = !r.id && isBlank(r);
    if (c.type === 'date' && noDefaults && value && !/^\d{4}-\d{2}-\d{2}$/.test(value)) { const iso = isoDate(value); if (iso) value = iso; }  // 붙여넣은 12/22 등
    const sv = shown(ci, value); if (r.inputs[ci].value !== sv) r.inputs[ci].value = sv;
    r.vals[c.f] = value;
    if (!noDefaults && wasBlank && value) {  // 빈 줄에 처음 쓰면(붙여넣기 말고) 일자·작성자를 채워 둔다
      if (c.f !== 'work_date' && !r.vals.work_date) setVal(r, colIdx('work_date'), DATA.today);
      if (c.f !== 'writer' && !r.vals.writer) setVal(r, colIdx('writer'), DATA.who);
      if (c.f !== 'client_name' && !r.vals.client_name && fClient.value) setVal(r, colIdx('client_name'), fClient.value);
    }
    if (!keepFx) delete r.meta.fx[c.f];
    recalcDirty(r);
    validate(r);
    paintMeta(r);
    blankTail();
  }

  // ---------- 선택 ----------
  function range() {
    return { r1: Math.min(sel.ar, sel.fr), r2: Math.max(sel.ar, sel.fr), c1: Math.min(sel.ac, sel.fc), c2: Math.max(sel.ac, sel.fc) };
  }
  const multi = () => sel.ar !== sel.fr || sel.ac !== sel.fc;
  let hpainted = [];
  function paint() {
    painted.forEach(td => td.classList.remove('sel', 'cur'));
    painted = [];
    const g = range();
    hpainted.forEach(th => th.classList.remove('hsel', 'hall'));
    hpainted = [];
    const allCols = g.c1 === 0 && g.c2 === NC - 1, allRows = g.r1 <= step(-1, 1) && g.r2 >= step(rows.length, -1);
    for (let i = g.r1; i <= g.r2; i++) if (vis(i)) { const th = rows[i].rh; th.classList.add('hsel'); if (allCols) th.classList.add('hall'); hpainted.push(th); }
    for (let j = g.c1; j <= g.c2; j++) { const th = LETTERS[j]; th.classList.add('hsel'); if (allRows) th.classList.add('hall'); hpainted.push(th); }
    for (let i = g.r1; i <= g.r2; i++) for (let j = g.c1; j <= g.c2; j++) {
      if (!vis(i)) continue;
      const td = rows[i].inputs[j].parentElement;
      td.classList.add('sel'); painted.push(td);
    }
    const cur = cellInput(sel.cr, sel.cc).parentElement;  // 엑셀처럼 범위를 넓혀도 '지금 칸'은 그대로
    cur.classList.add('cur'); painted.push(cur);
    selStat(g);
  }
  function selStat(g) {  // 고른 칸 합계 (엑셀 상태 줄처럼)
    if (!window.ICBSelStat) return;
    const out = [];
    if (multi()) for (let i = g.r1; i <= g.r2; i++) if (vis(i) && rows[i]) for (let j = g.c1; j <= g.c2; j++) out.push({ v: rows[i].vals[COLS[j].f], type: COLS[j].type });
    window.ICBSelStat(out);
  }
  let tabStart = null;  // Tab 으로 옮겨 다니기 시작한 칸 (Enter 때 돌아갈 열)
  const enterDir = document.getElementById('enter-dir');
  enterDir.value = localStorage.getItem('sheet-enter') || 'down';
  enterDir.addEventListener('change', () => { localStorage.setItem('sheet-enter', enterDir.value); cellInput(sel.cr, sel.cc).focus(); });
  function go(ri, ci, extend) {
    tabStart = null;
    ri = Math.max(0, Math.min(rows.length - 1, ri));
    ci = Math.max(1, Math.min(NC - 1, ci));  // No. 칸은 줄 머리라 칸 이동으로는 안 감
    ddClose();
    const prevC = extend ? sel.fc : sel.cc;
    if (!extend) { sel.ar = sel.cr = ri; sel.ac = sel.cc = ci; }
    sel.fr = ri; sel.fc = ci;
    const inp = cellInput(sel.cr, sel.cc);  // Shift 로 넓힐 때도 글자 칸은 '지금 칸'에 둔다
    setEdit(false);
    inp.focus({ preventScroll: true });
    inp.select();
    reveal(ri, ci, ci !== prevC);
    paint();
  }
  // 칸이 보이게 스크롤 (고정된 왼쪽 칸·머리글에 가려지지 않게, 엑셀처럼)
  function reveal(ri, ci, colMoved) {
    const td = cellInput(ri, ci).parentElement, wr = wrap.getBoundingClientRect(), tr = td.getBoundingClientRect();
    const frozen = table.classList.contains('freeze');
    const lastFix = frozen ? LABELS[FROZEN - 1] : LABELS[0];
    const fixW = lastFix.getBoundingClientRect().right - wr.left - wrap.clientLeft;
    if (colMoved) {
      if (ci <= C0 || (frozen && ci < FROZEN)) wrap.scrollLeft = 0;  // 왼쪽 끝(고정 칸)으로 오면 처음 위치로
      else {
        const left = tr.left - wr.left - wrap.clientLeft, right = left + tr.width;
        if (left < fixW) wrap.scrollLeft += left - fixW;
        else if (right > wrap.clientWidth) wrap.scrollLeft += right - wrap.clientWidth;
      }
    }
    const headH = head.getBoundingClientRect().height;
    const top = tr.top - wr.top - wrap.clientTop, bottom = top + tr.height;
    if (top < headH) wrap.scrollTop += top - headH;
    else if (bottom > wrap.clientHeight) wrap.scrollTop += bottom - wrap.clientHeight;
  }

  tbody.addEventListener('focusin', e => {
    const inp = e.target, r = rowOf(inp);
    if (!r) return;
    const ri = rows.indexOf(r), ci = +inp.dataset.c;
    const g = range();
    if (!(ri >= g.r1 && ri <= g.r2 && ci >= g.c1 && ci <= g.c2)) { sel.ar = sel.fr = sel.cr = ri; sel.ac = sel.fc = sel.cc = ci; setEdit(false); paint(); }
    focusValue = r.vals[COLS[ci].f];
    const c = COLS[ci];
  });
  tbody.addEventListener('mousedown', e => {
    const rhTh = e.target.closest('th.rh');
    if (rhTh) {  // 줄 머리(번호) = 줄 전체 고르기
      e.preventDefault();
      const ri = rows.indexOf(rowOf(rhTh)), g = range();
      const inRows = ri >= g.r1 && ri <= g.r2 && g.c1 === 0 && g.c2 === NC - 1;
      if (e.button === 2 && inRows) return;  // 고른 줄 위에서 오른쪽 클릭이면 그대로
      if (!e.shiftKey || e.button === 2) { sel.ar = sel.cr = ri; sel.cc = sel.cc || 1; }
      sel.fr = ri; sel.ac = 0; sel.fc = NC - 1; tabStart = null; ddClose();
      if (e.button !== 2) { rowDrag = true; dragging = true; }
      cellInput(sel.cr, sel.cc).focus({ preventScroll: true }); setEdit(false); paint(); return;
    }
    const inp = e.target.closest('td') && e.target.closest('td').querySelector('input');
    if (!inp) return;
    const ri = rows.indexOf(rowOf(inp)), ci = +inp.dataset.c;
    if (e.button === 2) {  // 오른쪽 클릭: 고른 범위 밖이면 그 칸을 고른다
      const g = range();
      if (ri < g.r1 || ri > g.r2 || ci < g.c1 || ci > g.c2) { sel.ar = sel.fr = sel.cr = ri; sel.ac = sel.fc = sel.cc = ci; paint(); }
      e.preventDefault(); return;
    }
    if (e.shiftKey) { e.preventDefault(); sel.fr = ri; sel.fc = ci; paint(); return; }
    if (document.activeElement === inp && editMode) return;  // 고치는 중에는 글자 위치 옮기기
    rowDrag = false;
    sel.ar = sel.fr = sel.cr = ri; sel.ac = sel.fc = sel.cc = ci; setEdit(false); dragging = true; tabStart = null; paint();
  });
  tbody.addEventListener('mouseover', e => {
    if (!dragging) return;
    if (rowDrag) { const tr = e.target.closest('tr'), ri = rows.findIndex(r => r.tr === tr); if (ri >= 0 && ri !== sel.fr) { sel.fr = ri; paint(); } return; }
    const inp = e.target.closest('td') && e.target.closest('td').querySelector('input');
    if (!inp) return;
    const ri = rows.indexOf(rowOf(inp)), ci = +inp.dataset.c;
    if (rowDrag) { if (ri !== sel.fr) { sel.fr = ri; paint(); } return; }
    if (ri !== sel.fr || ci !== sel.fc) { sel.fr = ri; sel.fc = ci; window.getSelection().removeAllRanges(); paint(); }
  });
  // 열 머리 누르면 그 열 전체 고르기
  head.addEventListener('mousedown', e => {
    const th = e.target.closest('th');
    if (!th || th.closest('tr.parts')) return;
    if (th !== CORNER && e.button === 0 && th.getBoundingClientRect().right - e.clientX <= 6) { startColResize(e, +th.dataset.c); return; }
    if (th.closest('tr.labels') && e.button === 0 && !e.shiftKey && +th.dataset.c > 0) startColMove(e, +th.dataset.c);
    e.preventDefault(); ddClose();
    const first = step(-1, 1), last = step(rows.length, -1);
    if (th === CORNER) {  // 모서리 = 전체 고르기
      sel.ar = first; sel.fr = last; sel.ac = 0; sel.fc = NC - 1;
      if (!vis(sel.cr)) sel.cr = first;
      cellInput(sel.cr, sel.cc || 1).focus({ preventScroll: true }); setEdit(false); paint(); return;
    }
    const ci = +th.dataset.c;
    if (e.shiftKey) sel.fc = ci; else { sel.ac = sel.fc = sel.cc = ci; sel.cr = first; }
    sel.ar = first; sel.fr = last;
    cellInput(sel.cr, sel.cc).focus({ preventScroll: true }); setEdit(false); paint();
  });
  document.addEventListener('mouseup', () => { dragging = false; });
  // 끌어서 고르다가 표 끝(또는 밖)으로 나가면 그쪽으로 저절로 스크롤하며 고르기를 늘린다 (엑셀처럼)
  let dragPt = null, dragTimer = null;
  document.addEventListener('mousemove', e => {
    if (!dragging || !(e.buttons & 1)) { dragPt = null; return; }
    dragPt = { x: e.clientX, y: e.clientY };
    if (!dragTimer) dragTimer = setInterval(autoScroll, 40);
  });
  function autoScroll() {
    if (!dragging || !dragPt) { clearInterval(dragTimer); dragTimer = null; return; }
    const wr = wrap.getBoundingClientRect(), headH = head.getBoundingClientRect().height;
    const fixR = (table.classList.contains('freeze') ? LABELS[FROZEN - 1] : LABELS[0]).getBoundingClientRect().right;
    const edge = 24, speed = d => Math.min(60, Math.ceil(d / 2) + 6);
    let dx = 0, dy = 0;
    if (dragPt.x > wr.right - edge) dx = speed(dragPt.x - (wr.right - edge));
    else if (dragPt.x < fixR + edge && wrap.scrollLeft > 0 && !rowDrag) dx = -speed(fixR + edge - dragPt.x);
    if (dragPt.y > wr.bottom - edge) dy = speed(dragPt.y - (wr.bottom - edge));
    else if (dragPt.y < wr.top + headH + edge) dy = -speed(wr.top + headH + edge - dragPt.y);
    if (rowDrag) dx = 0;
    if (!dx && !dy) return;
    wrap.scrollLeft += dx; wrap.scrollTop += dy;
    // 손가락(마우스)이 가리키는 칸까지 고르기를 늘린다 (표 밖이면 가장 가까운 칸)
    const x = Math.max(fixR + 2, Math.min(wr.right - 4, dragPt.x)), y = Math.max(wr.top + headH + 2, Math.min(wr.bottom - 4, dragPt.y));
    const el = document.elementFromPoint(x, y), td = el && el.closest && el.closest('#sheet tbody td');
    if (!td) return;
    const inp = td.querySelector('input'), ri = rows.indexOf(rowOf(inp)), ci = +inp.dataset.c;
    if (ri < 0) return;
    if (rowDrag) { if (ri !== sel.fr) { sel.fr = ri; paint(); } return; }
    if (ri !== sel.fr || ci !== sel.fc) { sel.fr = ri; sel.fc = ci; paint(); }
  }
  tbody.addEventListener('dblclick', e => { if (e.target.tagName === 'INPUT') { setEdit(true); showFormula(e.target); } });
  tbody.addEventListener('click', e => {
    const inp = e.target;
    if (inp.tagName === 'INPUT' && !editMode && !multi()) inp.select();
    const td = inp.closest && inp.closest('td.lst');
    if (td && e.clientX > td.getBoundingClientRect().right - 20) ddOpen(true);  // 칸 오른쪽 ▾ 누르면 목록
    const pt = inp.closest && inp.closest('td.path');  // 폴더 경로 칸: 오른쪽 📂 를 누르거나 Ctrl+클릭하면 폴더 열기
    if (pt && (e.ctrlKey || e.clientX > pt.getBoundingClientRect().right - 22)) openFolder(pt.querySelector('input').value);
  });
  document.addEventListener('mousedown', e => { if (dd.open && !ddBox.contains(e.target)) ddClose(); });
  document.getElementById('sheet-wrap').addEventListener('scroll', ddClose);

  function listItems(r, c) {
    let items = (allowed(r, c.f) || []).slice();
    if (c.f === 'fabric') {  // 이 거래처가 쓰던 원단(많이 쓴 순) → 회사 원단 → 나머지
      const mine = DATA.client_fabrics[r.vals.client_name] || [];
      const rank = f => (mine.includes(f) ? mine.indexOf(f) : 1000 + (!DATA.owner[f] ? 0 : 1000));
      items = [...new Set([...mine, ...items])];
      items.sort((a, b) => rank(a) - rank(b) || a.localeCompare(b, 'ko'));
      return items.map(v => ({ v, tag: mine.includes(v) ? (r.vals.client_name + ' 원단') : (!DATA.owner[v] ? '회사 원단' : DATA.owner[v] + ' 원단') }));
    }
    return items.map(v => ({ v, tag: '' }));
  }

  // ---------- 목록 펼치기 (엑셀처럼 Alt+↓, 치는 대로 걸러 보기, 초성 찾기) ----------
  const CHO = 'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ';
  const cho = t => [...t].map(ch => { const k = ch.charCodeAt(0) - 0xAC00; return k >= 0 && k < 11172 ? CHO[Math.floor(k / 588)] : ch; }).join('');
  const norm = t => t.toLowerCase().replace(/\s+/g, '');
  const ddBox = document.createElement('div');
  ddBox.className = 'sheet-dd'; ddBox.hidden = true;
  document.body.appendChild(ddBox);
  const dd = { open: false, list: [], hi: -1, ri: -1, ci: -1 };
  function ddOpen(all) {
    const r = rows[sel.cr], c = COLS[sel.cc];
    if (!r || !c.list || r.locked) return ddClose();
    const inp = r.inputs[sel.cc], q = all ? '' : norm(inp.value);
    let list = listItems(r, c);
    if (q) list = list.filter(x => norm(x.v).includes(q) || (/^[ㄱ-ㅎ]+$/.test(q) && cho(norm(x.v)).includes(q)));
    if (!list.length) return ddClose();
    Object.assign(dd, { open: true, list, ri: sel.cr, ci: sel.cc, hi: all ? Math.max(0, list.findIndex(x => x.v === inp.value)) : -1 });
    ddBox.innerHTML = '';
    list.slice(0, 300).forEach((x, i) => {
      const d = document.createElement('div');
      d.className = 'dd-item'; d.dataset.i = i;
      d.textContent = x.v;
      if (x.tag) { const t = document.createElement('small'); t.textContent = x.tag; d.appendChild(t); }
      ddBox.appendChild(d);
    });
    const rc = inp.parentElement.getBoundingClientRect();
    ddBox.style.minWidth = Math.max(rc.width, 160) + 'px';
    ddBox.hidden = false;
    ddBox.style.left = Math.max(4, Math.min(rc.left, window.innerWidth - ddBox.offsetWidth - 8)) + 'px';
    const below = window.innerHeight - rc.bottom;
    ddBox.style.top = (below > 220 ? rc.bottom : Math.max(4, rc.top - Math.min(260, ddBox.offsetHeight))) + 'px';
    ddPaint();
  }
  function ddClose() { dd.open = false; ddBox.hidden = true; }
  function ddPaint() {
    [...ddBox.children].forEach((d, i) => d.classList.toggle('hi', i === dd.hi));
    const h = ddBox.children[dd.hi];
    if (h) h.scrollIntoView({ block: 'nearest' });
  }
  function ddPick(i) {
    const x = dd.list[i];
    if (x) { setVal(rows[dd.ri], dd.ci, x.v); rows[dd.ri].inputs[dd.ci].select(); }
    ddClose();
  }
  ddBox.addEventListener('mousedown', e => {
    e.preventDefault();
    const d = e.target.closest('.dd-item');
    if (d) ddPick(+d.dataset.i);
  });

  // ---------- 입력 ----------
  tbody.addEventListener('input', e => {
    const inp = e.target, r = rowOf(inp);
    if (!r) return;
    setEdit(true);
    setVal(r, +inp.dataset.c, inp.value);
    if (COLS[+inp.dataset.c].list) { if (inp.value.trim()) ddOpen(false); else ddClose(); }
  });
  tbody.addEventListener('change', e => {  // 목록에서 고른 값
    const inp = e.target, r = rowOf(inp);
    if (r && inp.value !== shown(+inp.dataset.c, r.vals[COLS[+inp.dataset.c].f])) setVal(r, +inp.dataset.c, inp.value);
  });

  table.addEventListener('keydown', e => {
    const inp = e.target;
    if (inp.tagName !== 'INPUT') return;
    const ctrl = e.ctrlKey || e.metaKey, k = e.key;
    if (ctrl && (k === 's' || k === 'S')) { e.preventDefault(); save(false); return; }
    if (ctrl && (k === 'd' || k === 'D')) { e.preventDefault(); fillDown(); return; }
    if (ctrl && (k === 'a' || k === 'A') && !editMode) { e.preventDefault(); sel.ar = step(-1, 1); sel.ac = 0; sel.fr = step(rows.length, -1); sel.fc = NC - 1; paint(); return; }
    if (e.altKey && k === 'ArrowDown') { e.preventDefault(); ddOpen(true); return; }
    if (k === ' ' && e.shiftKey && !editMode && !ctrl) { e.preventDefault(); selectRows(); return; }   // 줄 전체
    if (k === ' ' && ctrl && !editMode) { e.preventDefault(); selectCols(); return; }                   // 열 전체
    if (ctrl && (k === '-' || e.code === 'NumpadSubtract')) { e.preventDefault(); deleteRows(); return; } // 줄 지우기
    if (ctrl && (k === 'z' || k === 'Z') && !editMode && undoStack.length) { e.preventDefault(); undoDelete(); return; } // 지운 줄 되돌리기
    if (ctrl && (k === '+' || k === '=' || e.code === 'NumpadAdd')) { e.preventDefault(); insertRows(); return; } // 줄 넣기  // 엑셀처럼 목록 펼치기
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
    // 엑셀 이동 키: Ctrl+방향키(값 있는 끝까지), Home/Ctrl+Home/Ctrl+End, PageUp/PageDown
    const shift = e.shiftKey, fromR = shift ? sel.fr : sel.cr, fromC = shift ? sel.fc : sel.cc;
    if (ctrl && k.startsWith('Arrow') && !editMode) {
      e.preventDefault();
      if (k === 'ArrowLeft' || k === 'ArrowRight') {
        const d = k === 'ArrowLeft' ? -1 : 1, has = j => j >= 1 && j < NC && !!String(cellInput(fromR, j).value).trim();
        let j = fromC;
        if (has(j) && has(j + d)) { while (has(j + d)) j += d; }
        else { j += d; while (j >= 1 && j < NC && !has(j)) j += d; }
        go(fromR, Math.max(1, Math.min(NC - 1, j)), shift);
      } else {
        const d = k === 'ArrowUp' ? -1 : 1, has = i => !!String(cellInput(i, fromC).value).trim();
        let i = fromR, n = step(i, d);
        if (has(i) && n !== i && has(n)) { while (n !== i && has(n)) { i = n; n = step(i, d); } }
        else { while (n !== i) { i = n; if (has(i)) break; n = step(i, d); } }
        go(i, fromC, shift);
      }
      return;
    }
    if (!editMode && (k === 'Home' || k === 'End' && ctrl)) {
      e.preventDefault();
      if (k === 'Home') { go(ctrl ? step(-1, 1) : fromR, 1, shift); return; }
      let last = rows.length - 1;  // Ctrl+End: 내용이 있는 마지막 줄의 마지막 칸
      while (last > 0 && (!vis(last) || isBlank(rows[last]))) last--;
      go(last, NC - 1, shift); return;
    }
    if (k === 'PageDown' || k === 'PageUp') {
      e.preventDefault();
      const n = Math.max(1, Math.floor(wrap.clientHeight / (cellInput(fromR, 1).parentElement.offsetHeight || 24)) - 3);
      let i = fromR; for (let t = 0; t < n; t++) i = step(i, k === 'PageUp' ? -1 : 1);
      go(i, fromC, shift); return;
    }
    switch (k) {
      case 'ArrowUp': case 'ArrowDown':
        e.preventDefault();
        if (e.shiftKey) go(step(sel.fr, k === 'ArrowUp' ? -1 : 1), sel.fc, true);
        else if (k === 'ArrowUp' && colF && !editMode && !e.altKey && step(sel.cr, -1) === sel.cr) {
          // 맨 위 줄에서 ↑ = 열 이름으로 (엑셀처럼, 거기서 Alt+↓ 로 필터). ↓·Esc 면 이 칸으로 돌아옴
          inp.blur(); colF.enterHead(sel.cc, ci => go(step(-1, 1), ci));  // 돌아올 땐 지금 열의 보이는 첫 줄
        }
        else go(step(sel.cr, k === 'ArrowUp' ? -1 : 1), sel.cc);
        return;
      case 'ArrowLeft': case 'ArrowRight': {
        const atEdge = k === 'ArrowLeft' ? inp.selectionStart === 0 && inp.selectionEnd === 0 : inp.selectionStart === inp.value.length;
        if (editMode && !atEdge && !e.shiftKey) return;
        e.preventDefault();
        if (e.shiftKey) go(sel.fr, sel.fc + (k === 'ArrowLeft' ? -1 : 1), true);
        else go(sel.cr, sel.cc + (k === 'ArrowLeft' ? -1 : 1));
        return;
      }
      case 'Enter': {
        e.preventDefault();
        if (enterDir.value === 'right' && !e.shiftKey) { go(sel.cr, sel.cc + 1); return; }
        // 엑셀처럼: Tab 으로 오른쪽으로 써 나가다 Enter 를 치면 Tab 을 시작한 칸의 다음 줄로
        const col = tabStart != null ? tabStart : sel.cc;
        go(step(sel.cr, e.shiftKey ? -1 : 1), col); return;
      }
      case 'Tab': {
        e.preventDefault();
        const start = tabStart != null ? tabStart : sel.cc;
        go(sel.cr, sel.cc + (e.shiftKey ? -1 : 1));
        tabStart = start; return;
      }
      case 'F2': e.preventDefault(); setEdit(true); showFormula(inp); return;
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
    for (let i = g.r1; i <= g.r2; i++) if (vis(i)) for (let j = g.c1; j <= g.c2; j++) if (rows[i].inputs[j].value) setVal(rows[i], j, '');
  }
  function fillDown() {
    const g = range();
    const src = g.r1 === g.r2 ? step(g.r1, -1) : g.r1, from = g.r1 === g.r2 ? g.r1 : g.r1 + 1;
    if (src === g.r1 && g.r1 === g.r2) return;
    for (let i = from; i <= g.r2; i++) if (vis(i)) for (let j = g.c1; j <= g.c2; j++) setVal(rows[i], j, COLS[j].type === 'date' ? rows[src].vals[COLS[j].f] : rows[src].inputs[j].value);
    cellInput(sel.cr, sel.cc).select();
  }

  // ---------- 복사·붙여넣기 ----------
  document.addEventListener('copy', e => {
    if (!table.contains(document.activeElement)) return;
    const inp = document.activeElement;
    let text;
    if (multi()) {
      const g = range(), out = [];
      for (let i = g.r1; i <= g.r2; i++) {
        if (!vis(i)) continue;
        const line = [];
        for (let j = g.c1; j <= g.c2; j++) line.push(COLS[j].type === 'date' ? rows[i].vals[COLS[j].f] : rows[i].inputs[j].value);  // 날짜는 해까지
        out.push(line.join('\t'));
      }
      text = out.join('\r\n');
    } else if (COLS[+inp.dataset.c] && COLS[+inp.dataset.c].type === 'date' && !editMode && rowOf(inp)) text = rowOf(inp).vals[COLS[+inp.dataset.c].f];  // 날짜는 해까지 복사
    else if (inp.selectionStart === inp.selectionEnd) text = inp.value;
    else return;
    e.clipboardData.setData('text/plain', text);
    e.preventDefault();
  });
  document.addEventListener('cut', e => {
    if (!table.contains(document.activeElement) || !multi()) return;
    const g = range(), out = [];
    for (let i = g.r1; i <= g.r2; i++) out.push(rows[i].inputs.slice(g.c1, g.c2 + 1).map(x => x.value).join('\t'));
    e.clipboardData.setData('text/plain', out.join('\r\n'));
    e.preventDefault();
    clearRange();
  });

  function parseTSV(text) {
    // 엑셀이 복사한 표: 탭/줄바꿈, 칸 안의 줄바꿈은 "..." 로 감싸져 온다
    const out = [[]];
    let cur = '', q = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (q) {
        if (ch === '"' && text[i + 1] === '"') { cur += '"'; i++; }
        else if (ch === '"') q = false;
        else cur += ch;
      } else if (ch === '"' && cur === '') q = true;
      else if (ch === '\t') { out[out.length - 1].push(cur); cur = ''; }
      else if (ch === '\n' || ch === '\r') {
        if (ch === '\r' && text[i + 1] === '\n') i++;
        out[out.length - 1].push(cur); cur = ''; out.push([]);
      } else cur += ch;
    }
    out[out.length - 1].push(cur);
    while (out.length > 1 && out[out.length - 1].length === 1 && out[out.length - 1][0] === '') out.pop();
    return out.map(r => r.map(v => v.replace(/\s+/g, ' ').trim()));
  }
  table.addEventListener('paste', e => {
    const text = (e.clipboardData || window.clipboardData).getData('text/plain');
    if (!text) return;
    const grid = parseTSV(text);
    if (grid.length === 1 && grid[0].length === 1 && editMode && !multi()) return;  // 고치는 중이면 글자 붙여넣기
    e.preventDefault();
    pasteText(text);
  });
  function pasteText(text) {
    const grid = parseTSV(text);
    const single = grid.length === 1 && grid[0].length === 1;
    const g = range();
    // 줄 통째로(No. 칸 포함) 복사한 것을 일자 칸에 붙이면 No. 칸부터 맞춘다
    if (!single && g.c1 === 1 && grid[0].length === NC) g.c1 = 0;
    if (single) {
      for (let i = g.r1; i <= g.r2; i++) if (vis(i)) for (let j = g.c1; j <= g.c2; j++) setVal(rows[i], j, grid[0][0]);
      cellInput(sel.cr, sel.cc).select();
      return;
    }
    // 예전 엑셀 작업일지에서 복사한 줄: 업체·작업명과 발주량 사이에 장부 복사본('12/3-…')이 끼어 있으면
    // 그 칸을 빼고 칸 이름으로 찾아 넣는다. 일자부터가 아니어도(작성자·업체·작업명에서 시작해도) 된다.
    const xs = EXCEL.indexOf(COLS[g.c1] ? COLS[g.c1].f : ''), LEDGER = EXCEL.indexOf(null);
    const oldExcel = xs >= 0 && xs < LEDGER && grid[0].length > LEDGER - xs &&
      grid.some(l => /^\s*\d{1,2}\/\d{1,2}\s*-/.test(l[LEDGER - xs] || ''));
    let ri = g.r1, skipped = 0;
    grid.forEach(line => {
      while (rows[ri] && (rows[ri].locked || !vis(ri))) { if (rows[ri].locked) skipped++; ri++; }
      if (!rows[ri]) addRow();
      if (oldExcel) line.forEach((v, j) => { const f = EXCEL[xs + j]; if (f && colIdx(f) >= 0) setVal(rows[ri], colIdx(f), v, true); });
      else line.forEach((v, j) => { if (g.c1 + j < NC) setVal(rows[ri], g.c1 + j, v, true); });
      ri++;
    });
    // 엑셀처럼: 붙여넣은 범위를 고르고, 지금 칸은 범위의 왼쪽 위
    sel.ar = sel.cr = g.r1; sel.ac = g.c1; sel.cc = Math.max(1, g.c1);
    sel.fr = Math.min(ri - 1, rows.length - 1); sel.fc = Math.min(NC - 1, g.c1 + grid[0].length - 1);
    if (oldExcel) sel.fc = NC - 2;
    tabStart = null; setEdit(false);
    const ai = cellInput(sel.cr, sel.cc); ai.focus({ preventScroll: true }); ai.select();
    reveal(sel.cr, sel.cc, true);
    paint();
    updateCount();
    say(`${grid.length}줄 붙여넣었습니다.` + (oldExcel ? ' (예전 엑셀 모양이라 장부 입력용 칸은 빼고 맞춰 넣음)' : '') + (skipped ? ` (고칠 수 없는 줄 ${skipped}개는 건너뜀)` : '') + ' 확인 후 저장하세요.');
  }

  // ---------- 저장 ----------
  function say(t, cls) { status.textContent = t; status.className = 'small ' + (cls || 'muted'); }
  function dirtyRows() { return rows.filter(r => r.dirty && !r.locked && !(!r.id && isBlank(r))); }
  function updateCount() {
    const n = dirtyRows().length;
    if (n || removed.length) say(`저장 안 된 줄 ${n}개` + (removed.length ? `, 지운 작업 ${removed.length}건` : ''), 'warn');
  }
  tbody.addEventListener('input', updateCount);
  table.addEventListener('paste', () => setTimeout(updateCount, 0));

  const confirmBar = document.getElementById('confirm');
  document.getElementById('save').addEventListener('click', () => save(false));
  document.getElementById('save-anyway').addEventListener('click', () => save(true));
  document.getElementById('save-cancel').addEventListener('click', () => {
    confirmBar.hidden = true; fit();
    const bad = rows.flatMap(r => r.dirty ? r.inputs.filter(i => i.parentElement.classList.contains('bad')) : []);
    if (bad[0]) bad[0].focus();
  });

  let saving = false;
  async function save(force, again) {
    if (saving) return;
    saving = true;
    try { await saveInner(force, again); } finally { saving = false; }
  }
  async function saveInner(force, again) {
    const list = dirtyRows();
    if (!list.length && !removed.length) { say('바뀐 내용이 없습니다.'); return; }
    let hard = 0, bad = 0;
    list.forEach(r => {
      r.tr.classList.remove('row-err');
      ['work_date', 'client_name', 'job_name'].forEach(f => {
        const td = r.inputs[COLS.findIndex(c => c.f === f)].parentElement;
        if (!String(r.vals[f] || '').trim()) { td.classList.add('err'); td.title = '꼭 넣어야 하는 칸'; }
      });
      r.inputs.forEach(i => { if (i.parentElement.classList.contains('err')) hard++; if (i.parentElement.classList.contains('bad')) bad++; });
    });
    if (hard) { say(`빨간 칸 ${hard}개를 고쳐 주세요 (${['work_date', 'client_name', 'job_name'].map(f => COLS[colIdx(f)].label).join('·')}은 꼭 넣어야 하고, 날짜·숫자 형식 확인).`, 'warn'); return; }
    if (bad && !force) { document.getElementById('bad-n').textContent = bad; confirmBar.hidden = false; fit(); return; }
    confirmBar.hidden = true; fit();
    say('저장 중…');
    let delOk = 0, delSkip = 0;
    if (removed.length) {
      try {
        const res = await (await fetch(location.pathname.replace(/\/sheet$/, '/delete-many'), {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids: removed.map(r => r.id) }) })).json();
        delOk = res.deleted.length; delSkip = res.skipped;
        removed.length = 0; undoStack.length = 0;
      } catch (err) { say('저장하지 못했습니다. 서버 PC의 iClearBook 이 켜져 있는지 확인해 주세요.', 'warn'); return; }
    }
    const delMsg = delOk || delSkip ? ` 지운 작업 ${delOk}건` + (delSkip ? ` (${delSkip}건은 지울 수 없음)` : '') : '';
    if (!list.length) { say(`저장했습니다.${delMsg}`, delSkip ? 'warn' : 'ok-text'); return; }
    const body = { month: DATA.month, rows: list.map(r => ({ key: r.key, id: r.id, updated_at: r.updated_at, values: r.vals, meta: r.meta })) };
    let res;
    try {
      res = await (await fetch(location.pathname.replace(/\/sheet$/, '/sheet/save'), {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json();
    } catch (err) { say('저장하지 못했습니다. 서버 PC의 iClearBook 이 켜져 있는지 확인해 주세요.', 'warn'); return; }
    let ok = 0;
    const errs = [], clashes = [];
    res.results.forEach(x => {
      const r = rows.find(y => y.key === x.key);
      if (!r) return;
      if (x.ok) { ok++; setRowData(r, x.row); }
      else if (x.conflict) clashes.push({ r, x });
      else {
        r.tr.classList.add('row-err'); r.tr.title = x.error;
        errs.push(`${rows.indexOf(r) + 1}번째 줄: ${x.error}`);
      }
    });
    PENDING = new Set(res.pending);
    DATA.client_fabrics = res.client_fabrics || DATA.client_fabrics;
    clientOptions();
    res.pending.forEach(f => { if (!OPTS.fabric.includes(f)) OPTS.fabric.push(f); });
    rows.forEach(validate);
    const { ask, merged } = sortConflicts(clashes);
    let msg = (ok || !merged ? `${ok}줄 저장했습니다.` : '') + delMsg + (errs.length ? ' 저장 못 한 줄: ' + errs.join(' / ') : '');
    if (merged && !again) {  // 다른 사람과 서로 다른 칸을 고쳤으면 합쳐서 바로 다시 저장
      saving = false;
      await save(true, true);
      msg += `${msg ? ' ' : ''}다른 사람이 먼저 고친 줄 ${merged}개는 서로 다른 칸이라 합쳐서 저장했어요.`;
    }
    say(msg + (ask.length ? ` 같은 칸을 다른 사람이 먼저 고친 줄 ${ask.length}개: 어떻게 할지 골라 주세요.` : ''), errs.length || ask.length ? 'warn' : 'ok-text');
    if (ask.length) showConflicts(ask);
    pull(true);
  }

  // ---------- 여러 사람이 같은 작업을 고쳤을 때 ----------
  function setRowData(r, d) {  // 서버에 저장된 내용으로 줄을 바꾼다
    r.id = d.id; r.updated_at = d.updated_at || '';
    r.locked = !!d.locked;
    COLS.forEach((c, ci) => {
      const v = d[c.f] == null ? '' : String(d[c.f]);
      r.inputs[ci].value = shown(ci, v); r.vals[c.f] = r.orig[c.f] = v;
      r.inputs[ci].readOnly = !!(c.ro || r.locked);
      r.inputs[ci].parentElement.classList.toggle('ro', !!(c.ro || r.locked));
    });
    r.tr.classList.toggle('locked', r.locked);
    setMeta(r, d.meta); paintMeta(r);
    r.dirty = false; r.tr.classList.remove('row-err', 'other-edit'); r.tr.removeAttribute('title');
    if (r.locked) r.tr.title = '거래명세서에 들어간 작업이라 고칠 수 없습니다';
    validate(r);
    learn(r);
  }
  const changedBy = (r, d) => EDIT.filter(f => (d[f] || '') !== (r.orig[f] || ''));
  function sortConflicts(list) {
    const ask = [];
    let merged = 0;
    list.forEach(({ r, x }) => {
      if (x.deleted) { ask.push({ r, x }); return; }
      const t = x.theirs, mine = changedBy(r, r.vals), theirs = changedBy(r, t);
      const clash = mine.filter(f => theirs.includes(f) && (t[f] || '') !== (r.vals[f] || ''));
      if (clash.length) { ask.push({ r, x, clash }); return; }
      const keep = {}; mine.forEach(f => { keep[f] = r.vals[f]; });
      setRowData(r, t);
      mine.forEach(f => setVal(r, colIdx(f), keep[f], true));
      merged++;
    });
    return { ask, merged };
  }
  const cdlg = document.getElementById('conflict'), clist = document.getElementById('conflict-list');
  let openClashes = [];
  const colName = f => { const c = COLS[colIdx(f)]; return c.label + (!FORM && (c.label === '작성자' || c.label === '호기') ? (c.part === 'd' ? ' (디자인)' : c.part === 'p' ? ' (프린트)' : ' (프레스)') : ''); };
  function showConflicts(ask) {
    openClashes = ask.map(c => ({ ...c, done: false }));
    clist.innerHTML = '';
    openClashes.forEach(c => {
      const { r, x } = c, box = document.createElement('div');
      box.className = 'cf-item';
      const h = document.createElement('div');
      h.className = 'cf-title';
      h.textContent = `No. ${r.vals.source_no || ''} · ${r.vals.client_name || ''} ${r.vals.job_name || ''} — ` +
        (x.deleted ? '다른 사람이 이 작업을 지웠어요' : `${x.by}님이 ${x.at}에 먼저 저장했어요`);
      box.appendChild(h);
      if (!x.deleted) {
        const tb = document.createElement('table');
        tb.className = 'grid cf-diff';
        tb.innerHTML = '<tr><th>칸</th><th>다른 사람이 저장한 값</th><th>내가 쓴 값</th></tr>';
        EDIT.filter(f => (x.theirs[f] || '') !== (r.vals[f] || '')).forEach(f => {
          const tr = document.createElement('tr');
          if (c.clash.includes(f)) tr.className = 'clash';
          [colName(f), x.theirs[f] || '(빈칸)', r.vals[f] || '(빈칸)'].forEach(v => { const td = document.createElement('td'); td.textContent = v; tr.appendChild(td); });
          tb.appendChild(tr);
        });
        box.appendChild(tb);
      }
      const acts = document.createElement('div');
      acts.className = 'cf-acts';
      const opts = x.deleted
        ? [['내 것을 새 작업으로 다시 넣기', 'again', 'primary'], ['지운 대로 두기 (내 것 버림)', 'drop', '']]
        : [['내 것은 아래 새 줄로 넣기', 'down', 'primary'], ['내 것으로 덮어쓰기', 'over', ''], ['다른 사람 것 그대로 (내 것 버림)', 'theirs', '']];
      opts.forEach(([t, a, cls]) => {
        const b = document.createElement('button');
        b.type = 'button'; b.className = 'btn small ' + cls; b.textContent = t;
        b.addEventListener('click', () => { resolveClash(c, a); acts.innerHTML = ''; acts.textContent = '✓ ' + t; box.classList.add('done'); });
        acts.appendChild(b);
      });
      box.appendChild(acts);
      clist.appendChild(box);
    });
    cdlg.showModal();
    const first = clist.querySelector('button.primary'); if (first) first.focus();
  }
  function resolveClash(c, a) {
    const { r, x } = c;
    c.done = true;
    if (a === 'over') {  // 다른 사람 판을 읽은 것으로 하고 내 값으로 저장
      const mine = { ...r.vals };
      setRowData(r, x.theirs);
      EDIT.forEach(f => { if ((mine[f] || '') !== (r.vals[f] || '')) setVal(r, colIdx(f), mine[f] || '', true); });
    } else if (a === 'down') {  // 그 줄은 다른 사람 것으로 두고, 내 것은 바로 아래 새 줄로
      const mine = { ...r.vals };
      setRowData(r, x.theirs);
      const nr = addRow(null, rows.indexOf(r) + 1);
      EDIT.forEach(f => { if (mine[f]) setVal(nr, colIdx(f), mine[f], true); });
      renumber();
    } else if (a === 'theirs') setRowData(r, x.theirs);
    else if (a === 'again') {
      r.id = null; r.updated_at = ''; r.inputs[0].value = ''; r.vals.source_no = '';
      EDIT.forEach(f => { r.orig[f] = ''; });
      r.dirty = true; r.tr.classList.remove('row-err'); validate(r);
    } else if (a === 'drop') { r.tr.remove(); rows.splice(rows.indexOf(r), 1); blankTail(); }
    paint();
    if (openClashes.every(o => o.done)) {
      cdlg.close();
      if (dirtyRows().length) save(true); else say('다른 사람 것으로 맞췄습니다.', 'ok-text');
    }
  }
  document.getElementById('conflict-close').addEventListener('click', () => cdlg.close());
  cdlg.addEventListener('close', () => {
    openClashes.filter(o => !o.done).forEach(({ r }) => { r.tr.classList.add('row-err'); r.tr.title = '다른 사람이 먼저 저장한 줄이에요. 저장하면 다시 물어봐요'; });
    cellInput(sel.cr, sel.cc).focus({ preventScroll: true });
  });

  // 다른 사람이 저장·고친·지운 작업을 내 화면에도 반영 (20초마다, 저장한 뒤, 창으로 돌아올 때)
  async function pull(quiet) {
    if (saving || document.hidden || cdlg.open) return;
    let res;
    try { res = await (await fetch(location.pathname.replace(/\/sheet$/, '/sheet/rows') + '?month=' + DATA.month)).json(); }
    catch (err) { return; }
    if (saving || cdlg.open) return;
    const keep = { a: rows[sel.ar], f: rows[sel.fr], c: rows[sel.cr] };
    const byId = new Map(res.rows.map(d => [d.id, d])), skip = new Set(removed.map(r => r.id));
    let added = 0, changed = 0, gone = 0;
    rows.slice().forEach(r => {
      if (!r.id || byId.has(r.id) || skip.has(r.id)) return;
      if (r.dirty) { r.tr.classList.add('other-edit'); r.tr.title = '다른 사람이 지운 작업이에요. 저장하면 어떻게 할지 물어봐요'; return; }
      r.tr.remove(); rows.splice(rows.indexOf(r), 1); gone++;
    });
    const have = new Map(rows.filter(r => r.id).map(r => [r.id, r]));
    const fresh = [];
    res.rows.forEach(d => {
      if (skip.has(d.id)) return;
      const r = have.get(d.id);
      if (!r) {
        let at = 0;
        rows.forEach((y, i) => { if (y.id && (y.vals.work_date < d.work_date || (y.vals.work_date === d.work_date && +y.vals.source_no <= +d.source_no))) at = i + 1; });
        const nr = addRow(d, at); fresh.push(nr); added++;
      } else if (r.updated_at !== (d.updated_at || '') || r.locked !== !!d.locked) {
        if (r.dirty) { r.tr.classList.add('other-edit'); r.tr.title = `${d.updated_by || '다른 직원'}님이 이 작업을 고쳤어요. 저장하면 어떻게 할지 물어봐요`; }
        else { setRowData(r, d); fresh.push(r); changed++; }
      }
    });
    if (!added && !changed && !gone) return;
    const idx = r => Math.max(0, rows.indexOf(r));
    sel.ar = keep.a && rows.includes(keep.a) ? idx(keep.a) : Math.min(sel.ar, rows.length - 1);
    sel.fr = keep.f && rows.includes(keep.f) ? idx(keep.f) : Math.min(sel.fr, rows.length - 1);
    sel.cr = keep.c && rows.includes(keep.c) ? idx(keep.c) : Math.min(sel.cr, rows.length - 1);
    const st = status.textContent, cls = status.className;
    applyFilter(); clientOptions(); blankTail();
    if (fClient.value || fQ.value) { status.textContent = st; status.className = cls; }
    fresh.forEach(r => { r.tr.classList.add('fresh'); setTimeout(() => r.tr.classList.remove('fresh'), 4000); });
    say('다른 사람이 저장한 내용을 가져왔어요:' + (added ? ` 새 작업 ${added}건` : '') + (changed ? ` 고친 작업 ${changed}건` : '') + (gone ? ` 지운 작업 ${gone}건` : ''));
  }
  setInterval(() => pull(true), 20000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) pull(true); });

  window.addEventListener('beforeunload', e => { if (dirtyRows().length || removed.length) { e.preventDefault(); e.returnValue = ''; } });

  // ---------- 줄 고르기·넣기·지우기 ----------
  function selectRows() { const g = range(); sel.ar = g.r1; sel.fr = g.r2; sel.ac = 0; sel.fc = NC - 1; if (!sel.cc) sel.cc = 1; paint(); }
  function selectCols() { const g = range(); sel.ar = step(-1, 1); sel.fr = step(rows.length, -1); sel.ac = g.c1; sel.fc = g.c2; paint(); }
  function selRows() { const g = range(); return rows.slice(g.r1, g.r2 + 1).filter((r, i) => vis(g.r1 + i)); }
  function insertRows() {  // 고른 줄 위에 빈 줄 (저장하면 날짜 순서로 정렬됨)
    const g = range(), n = selRows().length || 1;
    for (let i = 0; i < n; i++) addRow(null, g.r1);
    renumber();
    sel.ar = sel.cr = g.r1; sel.fr = g.r1 + n - 1; sel.ac = 0; sel.fc = NC - 1; sel.cc = 1;
    cellInput(g.r1, 1).focus({ preventScroll: true }); paint();
    say(`빈 줄 ${n}개를 넣었습니다. (저장하면 날짜 순서로 정리돼요)`);
  }
  // 줄 지우기: 바로 지우고(화면에서), 저장할 때 서버에서도 지운다. 저장 전에는 Ctrl+Z 로 되돌리기
  const removed = [];   // 지웠지만 아직 저장 안 한 저장된 작업
  const undoStack = []; // [{items: [{r, at}]}]
  function deleteRows() {
    const all = selRows().filter(r => r.id || !isBlank(r));
    const target = all.filter(r => !r.locked);
    if (!target.length) { say(all.length ? '고른 줄은 거래명세서에 들어가 지울 수 없습니다.' : '지울 줄을 먼저 고르세요 (왼쪽 줄 번호를 누르거나 Shift+Space).', 'warn'); return; }
    const first = rows.indexOf(target[0]), items = [];
    target.forEach(r => { items.push({ r, at: rows.indexOf(r) }); });
    items.slice().reverse().forEach(({ r, at }) => { r.tr.remove(); rows.splice(at, 1); });
    target.forEach(r => { if (r.id) removed.push(r); });
    undoStack.push({ items });
    blankTail(); clientOptions();
    go(Math.max(0, Math.min(first, rows.length - 1)), sel.cc || 1);
    const locked = all.length - target.length;
    say(`${target.length}줄 지웠습니다.` + (locked ? ` (명세서에 들어간 ${locked}줄은 빼고)` : '') +
      (target.some(r => r.id) ? ' 저장(Ctrl+S)하면 완전히 지워져요. 되돌리기: Ctrl+Z' : ' 되돌리기: Ctrl+Z'), 'warn');
  }
  function undoDelete() {
    const u = undoStack.pop();
    if (!u) return false;
    u.items.forEach(({ r, at }) => {
      if (rows[at]) tbody.insertBefore(r.tr, rows[at].tr); else tbody.appendChild(r.tr);
      rows.splice(at, 0, r);
      const k = removed.indexOf(r); if (k >= 0) removed.splice(k, 1);
    });
    renumber(); clientOptions();
    const a = u.items[0].at, b = u.items[u.items.length - 1].at;
    sel.ar = sel.cr = a; sel.fr = b; sel.ac = 0; sel.fc = NC - 1; if (!sel.cc) sel.cc = 1;
    cellInput(sel.cr, sel.cc).focus({ preventScroll: true }); reveal(a, sel.cc, false); paint();
    say(`지운 줄 ${u.items.length}개를 되돌렸습니다.`);
    return true;
  }
  document.getElementById('del-rows').addEventListener('click', () => deleteRows());

  // ---------- 오른쪽 클릭 메뉴 ----------
  const menu = document.createElement('div');
  menu.className = 'sheet-menu'; menu.hidden = true;
  document.body.appendChild(menu);
  function setSample(on) {
    selRows().forEach(r => { if (!r.locked && (r.id || !isBlank(r))) setVal(r, colIdx('sample'), on ? '샘플' : '', true); });
  }
  const BG_COLORS = [['', '색 없음'], ['#fff2a8', '노랑'], ['#ffd8a8', '주황'], ['#c9f0c9', '초록'], ['#cfe3ff', '파랑'],
    ['#ffd0e0', '분홍'], ['#e4d4ff', '보라'], ['#e0e0e0', '회색']];
  const ALIGNS = [['left', '왼쪽'], ['center', '가운데'], ['right', '오른쪽'], ['', '기본']];
  const FG_COLORS = [['', '기본'], ['#d00000', '빨강'], ['#1f4fd1', '파랑'], ['#138a36', '초록'], ['#d96b00', '주황'],
    ['#7b2fbf', '보라'], ['#8a8a8a', '회색']];
  const MENU = [
    ...(colIdx('sample') < 0 ? [] : [['샘플·테스트로 표시', '', () => setSample(true)],
    ['샘플 표시 지우기', '', () => setSample(false)],
    null]),
    ['복사', 'Ctrl+C', () => document.execCommand('copy')],
    ['잘라내기', 'Ctrl+X', () => document.execCommand('cut')],
    ['붙여넣기', 'Ctrl+V', async () => {
      try { const t = await navigator.clipboard.readText(); pasteText(t); }
      catch (err) { say('붙여넣기는 키보드 Ctrl+V 를 눌러 주세요 (브라우저가 메뉴 붙여넣기를 막아요).', 'warn'); }
    }],
    ['위 칸 내려 채우기', 'Ctrl+D', () => fillDown()],
    ['폴더 열기', 'Ctrl+클릭', () => openFolder(cellInput(sel.cr, sel.cc).value)],
    ['폴더 안 열릴 때: 등록 파일 받기', '', () => { const a = document.querySelector('.opener-link'); if (a) location.href = a.dataset.file; }],
    null,
    ['바탕 색', 'palette:bg'],
    ['글자 색', 'palette:fg'],
    ['정렬', 'palette:al'],
    ['내용 지우기', 'Delete', () => clearRange()],
    null,
    ['줄 전체 고르기', 'Shift+Space', () => selectRows()],
    ['위에 빈 줄 넣기', 'Ctrl++', () => insertRows()],
    ['줄 지우기', 'Ctrl+-', () => deleteRows()],
    null,
    ['열 순서·너비·줄 높이 원래대로', '', () => resetLayout()],
    ['한 건씩 입력 화면에서 열기', '', () => { const r = rows[sel.cr]; if (r && r.id) location.href = location.pathname.replace(/\/sheet$/, '/' + r.id); else say('저장된 줄만 열 수 있습니다.', 'warn'); }],
  ];
  function showMenu(x, y) {
    menu.innerHTML = '';
    MENU.forEach(m => {
      if (!m) { menu.appendChild(document.createElement('hr')); return; }
      if (String(m[1]).startsWith('palette:')) {
        const kind = m[1].slice(8), row = document.createElement('div');
        row.className = 'mi-pal';
        const lab = document.createElement('span'); lab.textContent = m[0]; row.appendChild(lab);
        (kind === 'bg' ? BG_COLORS : kind === 'al' ? ALIGNS : FG_COLORS).forEach(([col, name]) => {
          const b = document.createElement('button');
          b.type = 'button'; b.className = 'sw' + (col ? '' : ' none'); b.title = name;
          if (kind === 'al') { b.className = 'sw txt'; b.textContent = name; } else if (kind === 'bg') b.style.background = col || '#fff'; else { b.style.color = col || '#1d2433'; b.textContent = '가'; }
          b.addEventListener('mousedown', ev => { ev.preventDefault(); hideMenu(); colorRange(kind, col); });
          row.appendChild(b);
        });
        menu.appendChild(row); return;
      }
      const d = document.createElement('div');
      d.className = 'mi'; d.textContent = m[0];
      if (m[1]) { const k = document.createElement('small'); k.textContent = m[1]; d.appendChild(k); }
      d.addEventListener('mousedown', ev => { ev.preventDefault(); hideMenu(); m[2](); });
      menu.appendChild(d);
    });
    menu.hidden = false;
    menu.style.left = Math.min(x, window.innerWidth - menu.offsetWidth - 6) + 'px';
    menu.style.top = Math.min(y, window.innerHeight - menu.offsetHeight - 6) + 'px';
  }
  function hideMenu() { menu.hidden = true; }
  tbody.addEventListener('contextmenu', e => { e.preventDefault(); ddClose(); showMenu(e.clientX, e.clientY); });
  document.addEventListener('mousedown', e => { if (!menu.contains(e.target)) hideMenu(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') hideMenu(); });
  wrap.addEventListener('scroll', hideMenu);

  DATA.rows.forEach(addRow);
  blankTail(); fit(); window.addEventListener("load", fit);

  // ---------- 업체만 보기·찾기 (엑셀 필터처럼) ----------
  function clientOptions() {
    const cur = fClient.value;
    const names = [...new Set(rows.filter(r => r.id).map(r => r.vals.client_name).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'ko'));
    fClient.innerHTML = '<option value="">업체: 전체</option>';
    names.forEach(n => fClient.add(new Option(n, n)));
    if (cur && !names.includes(cur)) fClient.add(new Option(cur, cur));
    fClient.value = cur;
  }
  let colF = null;  // 열마다 필터 (colfilter.js)
  // 업체·찾기·열 필터를 모두 통과하는 줄인지 (except = 빼고 볼 열 필터)
  function passer(except) {
    const c = fClient.value, q = norm(fQ.value), cf = colF && colF.active();
    return r => (!c || r.vals.client_name === c) && (!q || EDIT.some(f => norm(String(r.vals[f] || '')).includes(q)))
      && (!cf || colF.match(f => r.vals[f], except));
  }
  function applyFilter() {
    const c = fClient.value, q = norm(fQ.value), cf = colF && colF.active(), pass = passer();
    let shown = 0;
    rows.forEach(r => {
      const isNew = !r.id;  // 새로 쓰는 줄은 늘 보인다
      const ok = isNew || pass(r);
      r.tr.style.display = ok ? '' : 'none';
      if (ok && r.id) shown++;
    });
    fClient.classList.toggle('on', !!c); fQ.classList.toggle('on', !!q);
    if (c || q || cf) say(`${shown}줄 보는 중 (걸러냄)`);
    else say('');
    renumber();
    if (!vis(sel.cr)) go(step(-1, 1), sel.cc);
    else paint();
  }
  if (window.ICBColFilter) colF = window.ICBColFilter({
    ths: () => LABELS, key: ci => COLS[ci].f, after: fQ, onChange: applyFilter,
    values: (ci, all) => { const f = COLS[ci].f, pass = passer(f); return rows.filter(r => r.id && (all || pass(r))).map(r => r.vals[f]); },
    label: (ci, v) => shown(ci, v),
  });
  fClient.addEventListener('change', applyFilter);
  fQ.addEventListener('input', applyFilter);
  fQ.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === 'ArrowDown') { e.preventDefault(); go(step(-1, 1), C0); } });

  const help = document.getElementById('help');
  const openHelp = e => { e.preventDefault(); help.showModal(); };
  document.getElementById('help-open').addEventListener('click', openHelp);
  document.getElementById('help-open2').addEventListener('click', openHelp);
  document.getElementById('help-close').addEventListener('click', () => help.close());
  window.addEventListener('keydown', e => { if (e.key === 'F1') { e.preventDefault(); help.showModal(); } });

  // ---------- 열 너비·열 옮기기·줄 높이 (엑셀처럼 머리 경계를 끌기) ----------
  head.addEventListener('mousemove', e => {  // 열 머리 오른쪽 경계에서는 ↔ 모양
    const th = e.target.closest('th');
    if (!th || th === CORNER || th.closest('tr.parts')) return;
    th.style.cursor = th.getBoundingClientRect().right - e.clientX <= 6 ? 'col-resize' : '';
  });
  function startColResize(e, ci) {
    e.preventDefault(); e.stopPropagation();
    const x0 = e.clientX, w0 = COLS[ci].w;
    const move = ev => { COLS[ci].w = Math.max(30, Math.min(800, Math.round(w0 + (ev.clientX - x0) / zoom))); setZoom(zoom, false, true); };
    const up = () => {
      document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up);
      LAYOUT.w = LAYOUT.w || {}; LAYOUT.w[COLS[ci].f] = COLS[ci].w; saveLayout(); applyFreeze();
    };
    document.addEventListener('mousemove', move); document.addEventListener('mouseup', up);
  }
  // 제목 줄(일자·작성자…)을 옆으로 끌어 놓으면 그 자리로 열을 옮긴다. 화면을 새로 그려야 해서 저장 안 한 줄이 있으면 막는다
  const moveMark = document.createElement('div'); moveMark.className = 'col-move-mark'; moveMark.hidden = true; document.body.appendChild(moveMark);
  function startColMove(e, ci) {
    const x0 = e.clientX; let moving = false, target = ci;
    const move = ev => {
      if (!moving && Math.abs(ev.clientX - x0) < 10) return;
      moving = true; dragging = false;
      let t = 1;
      for (let i = 1; i < NC; i++) { const r = LABELS[i].getBoundingClientRect(); if (ev.clientX > r.left + r.width / 2) t = i + 1; }
      target = t;
      const ref = target < NC ? LABELS[target].getBoundingClientRect().left : LABELS[NC - 1].getBoundingClientRect().right;
      const wr = wrap.getBoundingClientRect();
      Object.assign(moveMark.style, { left: (ref - 2) + 'px', top: wr.top + 'px', height: wr.height + 'px' }); moveMark.hidden = false;
      moveMark.textContent = '';
    };
    const up = () => {
      document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up); moveMark.hidden = true;
      if (!moving || target === ci || target === ci + 1) return;
      if (dirtyRows().length || removed.length) { say('열을 옮기려면 먼저 저장(Ctrl+S)해 주세요. 화면을 새로 그려야 합니다.', 'warn'); return; }
      const order = COLS.slice(1).map(c => c.f), f = COLS[ci].f;
      order.splice(ci - 1, 1);
      order.splice(target - 1 - (target > ci ? 1 : 0), 0, f);
      LAYOUT.order = order; saveLayout(); location.reload();
    };
    document.addEventListener('mousemove', move); document.addEventListener('mouseup', up);
  }
  // 줄 높이: 줄 번호 아래 경계를 끌면 모든 줄 높이가 같이 바뀐다
  let rowH = Math.max(18, Math.min(80, +LAYOUT.rh || 26));
  table.style.setProperty('--rh', rowH + 'px');
  tbody.addEventListener('mousemove', e => {
    const th = e.target.closest('th.rh'); if (!th) return;
    th.style.cursor = th.getBoundingClientRect().bottom - e.clientY <= 5 ? 'row-resize' : '';
  });
  tbody.addEventListener('mousedown', e => {
    const th = e.target.closest('th.rh');
    if (!th || e.button !== 0 || th.getBoundingClientRect().bottom - e.clientY > 5) return;
    e.preventDefault(); e.stopImmediatePropagation();
    const y0 = e.clientY, h0 = rowH;
    const move = ev => { rowH = Math.max(18, Math.min(80, Math.round(h0 + (ev.clientY - y0) / zoom))); table.style.setProperty('--rh', rowH + 'px'); };
    const up = () => { document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up); LAYOUT.rh = rowH; saveLayout(); };
    document.addEventListener('mousemove', move); document.addEventListener('mouseup', up);
  }, true);
  function resetLayout() {
    if (dirtyRows().length || removed.length) { say('먼저 저장(Ctrl+S)한 뒤 다시 눌러 주세요.', 'warn'); return; }
    LAYOUT = {}; saveLayout(); localStorage.removeItem(LAYOUT_KEY); setTimeout(() => location.reload(), 150);  // 모든 PC 원래대로
  }

  // 창이 최대화면 디자인 파트까지 틀 고정 (오른쪽으로는 프린트·프레스만 움직임), 아니면 전체가 같이 움직임
  const freezeStyle = document.createElement('style');
  document.head.appendChild(freezeStyle);
  function applyFreeze() {
    const maxed = window.outerWidth >= screen.availWidth - 16 && window.outerHeight >= screen.availHeight - 16;
    table.classList.toggle('freeze', maxed);
    freezeStyle.textContent = '';  // 붙어 있는 위치가 재는 값에 섞이지 않게 먼저 풀고 잰다
    if (!maxed) return;
    const base = CORNER.offsetLeft;
    let css = '';
    for (let i = 0; i < FROZEN; i++) css += `.sheet.freeze .fc${i} { left: ${LABELS[i].offsetLeft - base}px; }\n`;
    parts.forEach((g, i) => { if (g.start + g.n <= FROZEN) css += `.sheet.freeze .pc${i} { left: ${LABELS[g.start].offsetLeft - base}px; }\n`; });
    freezeStyle.textContent = css;
  }
  applyFreeze();
  window.addEventListener('resize', () => { applyFreeze(); fit(); fitWidth(); blankTail(); });
  fitWidth();
  clientOptions();
  // 처음: 첫 빈 줄의 일자 칸
  const firstBlank = rows.findIndex(r => !r.id && isBlank(r));
  go(firstBlank >= 0 ? firstBlank : 0, C0);
  if (firstBlank > 0) {  // 첫 빈 줄을 화면 가운데쯤에 두어 위엔 최근 작업, 아래엔 빈 줄들이 보이게
    const tr = rows[firstBlank].tr;
    wrap.scrollTop = Math.max(0, tr.offsetTop - Math.round(wrap.clientHeight * 0.45));
  }
})();
