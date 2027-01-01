/* 열마다 필터 (엑셀 자동 필터처럼, 사용자 요청 2026-12-22). 표로 입력·택배 이력·거래처 연락처가 같이 쓴다.
   ICBColFilter({ ths: () => 열 이름 칸들, key: ci => 열 이름(f), values: (ci, all) => [원래 값…], label: (ci, v) => 보이는 글자, onChange, after: 도구줄에서 '필터 풀기' 넣을 자리 })
   values 는 엑셀처럼 찾기·업체·다른 열 필터에 걸러지고 남은 줄의 값만 준다(자기 열 필터는 빼고). all 이면 모든 줄의 값
   → { match(get, except) : get(열 이름 f) 가 각 열 값을 돌려줄 때 (except 열은 빼고) 모든 열 필터를 통과하는지, active(), clear() }
   걸러도 화면에서 가리기만 한다(저장된 줄·다른 PC 화면은 그대로). 크롬·엣지 109 에서 되는 문법만 씀. */
(function () {
  const norm = v => String(v == null ? '' : v).trim();
  window.ICBColFilter = function (o) {
    const filters = {};  // ci → Set(허용 값)
    let pop = null, popCi = -1;
    const clearBtn = document.createElement('button');
    clearBtn.type = 'button'; clearBtn.className = 'btn small cf-clear'; clearBtn.hidden = true;
    clearBtn.title = '열 필터를 모두 풀기';
    if (o.after && o.after.parentNode) o.after.parentNode.insertBefore(clearBtn, o.after.nextSibling);
    clearBtn.addEventListener('click', () => api.clear());
    const ths = () => [...o.ths()];
    function addBtns() {
      ths().forEach((th, ci) => {
        if (th.querySelector('.cf-btn')) return;
        const b = document.createElement('span');
        b.className = 'cf-btn'; b.textContent = '▾'; b.dataset.cf = ci; b.title = '이 열 거르기 (필터)';
        th.appendChild(b);
      });
    }
    function paintBtns() {
      ths().forEach((th, ci) => { const b = th.querySelector('.cf-btn'), on = !!filters[o.key(ci)]; if (b) { b.classList.toggle('on', on); b.textContent = on ? '▼' : '▾'; } });
      const n = Object.keys(filters).length;
      clearBtn.hidden = !n; clearBtn.textContent = '필터 풀기 (' + n + '열)';
    }
    function close() {
      if (pop) { pop.remove(); pop = null; popCi = -1; }
      if (headCi >= 0) { const th = ths()[headCi]; if (th) th.focus({ preventScroll: true }); }  // 키보드로 열었으면 열 이름으로 돌아감
    }
    // ---- 키보드로 열 이름에 올라가기 (엑셀처럼: 첫 줄에서 ↑ → 열 이름, ←→ 옆 열, Alt+↓·Enter 필터 열기, ↓·Esc 표로) ----
    let headCi = -1, headExit = null;
    function paintHead() {
      const list = ths();
      list.forEach((th, i) => th.classList.toggle('cf-focus', i === headCi));
      const t = list[0] && list[0].closest('table');  // 열 이름에 있는 동안엔 표의 칸·줄·열 고름 표시를 감춘다 (엑셀처럼 한 곳만)
      if (t) t.classList.toggle('cf-head', headCi >= 0);
    }
    function enterHead(ci, onExit) {
      const list = ths(); if (!list.length) return;
      headCi = Math.max(0, Math.min(list.length - 1, ci)); headExit = onExit;
      const th = list[headCi]; th.tabIndex = -1; th.focus({ preventScroll: true });
      th.scrollIntoView({ block: 'nearest', inline: 'nearest' }); paintHead();
    }
    function leaveHead(back) {
      if (headCi < 0) return;
      const ci = headCi, cb = headExit; headCi = -1; headExit = null; paintHead();
      if (back && cb) cb(ci);
    }
    document.addEventListener('keydown', e => {
      if (headCi < 0 || pop) return;
      const k = e.key, list = ths();
      e.preventDefault(); e.stopPropagation();  // 열 이름에 있을 때 글자·Delete·붙여넣기는 아무것도 안 함
      if ((e.altKey && k === 'ArrowDown') || k === 'Enter' || k === ' ' || k === 'F4') { open(headCi, list[headCi]); return; }
      if (k === 'ArrowLeft' || k === 'ArrowRight') { enterHead(headCi + (k === 'ArrowLeft' ? -1 : 1), headExit); return; }
      if (k === 'ArrowDown' || k === 'Escape' || k === 'Tab') { leaveHead(true); return; }
    }, true);
    document.addEventListener('mousedown', e => { if (headCi >= 0 && !(pop && pop.contains(e.target)) && !(e.target.closest && e.target.closest('.cf-btn'))) leaveHead(false); }, true);
    function open(ci, th) {
      close();
      const counts = new Map();
      o.values(ci).forEach(v => { const k = norm(v); counts.set(k, (counts.get(k) || 0) + 1); });
      const keys = [...counts.keys()].sort((a, b) => a === '' ? 1 : b === '' ? -1 : a.localeCompare(b, 'ko', { numeric: true }));
      const cur = filters[o.key(ci)];
      pop = document.createElement('div'); pop.className = 'cf-pop'; popCi = ci;
      pop.innerHTML = '<input type="search" class="cf-q" placeholder="목록에서 찾기">' +
        '<label class="cf-all"><input type="checkbox"> (모두 고르기)</label><div class="cf-list"></div>' +
        '<div class="cf-btns"><button type="button" class="btn small primary cf-ok">확인</button>' +
        '<button type="button" class="btn small cf-off">이 열 필터 풀기</button></div>';
      const list = pop.querySelector('.cf-list'), q = pop.querySelector('.cf-q'), all = pop.querySelector('.cf-all input');
      keys.forEach(k => {
        const l = document.createElement('label'); l.dataset.k = k;
        const c = document.createElement('input'); c.type = 'checkbox'; c.value = k; c.checked = !cur || cur.has(k);
        l.appendChild(c); l.appendChild(document.createTextNode(' ' + (k === '' ? '(빈 칸)' : (o.label ? o.label(ci, k) : k))));
        const n = document.createElement('span'); n.className = 'cf-n'; n.textContent = counts.get(k); l.appendChild(n);
        list.appendChild(l);
      });
      const boxes = () => [...list.querySelectorAll('label')].filter(l => !l.hidden).map(l => l.firstChild);
      const syncAll = () => { const b = boxes(); all.checked = b.length && b.every(c => c.checked); };
      all.addEventListener('change', () => boxes().forEach(c => c.checked = all.checked));
      list.addEventListener('change', syncAll);
      q.addEventListener('input', () => {
        const t = q.value.trim().toLowerCase();
        list.querySelectorAll('label').forEach(l => { l.hidden = !!t && !l.textContent.toLowerCase().includes(t); });
        if (t) list.querySelectorAll('label').forEach(l => { l.firstChild.checked = !l.hidden; });  // 엑셀처럼: 찾은 것만 고름
        syncAll();
      });
      pop.querySelector('.cf-ok').addEventListener('click', () => {
        const on = [...list.querySelectorAll('input')].filter(c => c.checked).map(c => c.value);
        if (!cur) { if (on.length < keys.length) filters[o.key(ci)] = new Set(on); }
        else {  // 찾기·다른 열 필터 때문에 목록에 안 나온 값은 전에 고른 그대로 둔다
          const next = new Set([...cur].filter(k => !counts.has(k)).concat(on));
          if (o.values(ci, true).every(v => next.has(norm(v)))) delete filters[o.key(ci)]; else filters[o.key(ci)] = next;
        }
        close(); paintBtns(); o.onChange();
      });
      pop.querySelector('.cf-off').addEventListener('click', () => { delete filters[o.key(ci)]; close(); paintBtns(); o.onChange(); });
      pop.addEventListener('keydown', e => {
        if (e.key === 'Escape') { e.preventDefault(); close(); }
        else if (e.key === 'Enter' && !(e.target.tagName === 'BUTTON')) { e.preventDefault(); pop.querySelector('.cf-ok').click(); }
        else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {  // 찾기 칸 ↔ (모두 고르기) ↔ 값들 사이를 화살표로
          e.preventDefault();
          const items = [q, all, ...boxes()], i = items.indexOf(document.activeElement);
          const n = items[Math.max(0, Math.min(items.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)))];
          n.focus(); if (n.scrollIntoView) n.closest('label') ? n.closest('label').scrollIntoView({ block: 'nearest' }) : 0;
        }
        e.stopPropagation();
      });
      document.body.appendChild(pop);
      const r = th.getBoundingClientRect();
      pop.style.left = Math.max(4, Math.min(r.left, window.innerWidth - pop.offsetWidth - 8)) + 'px';
      pop.style.top = Math.min(r.bottom + 2, window.innerHeight - pop.offsetHeight - 8) + 'px';
      syncAll(); q.focus();
    }
    document.addEventListener('mousedown', e => {
      const b = e.target.closest && e.target.closest('.cf-btn');
      if (b && ths().includes(b.parentElement)) {
        e.preventDefault(); e.stopPropagation();
        const ci = +b.dataset.cf;
        if (popCi === ci) close(); else open(ci, b.parentElement);
        return;
      }
      if (pop && !pop.contains(e.target)) close();
    }, true);
    window.addEventListener('resize', close);
    const api = {
      match(get, except) {
        for (const k in filters) if (k !== except && !filters[k].has(norm(get(k)))) return false;
        return true;
      },
      active() { return Object.keys(filters).length > 0; },
      refresh() { addBtns(); paintBtns(); },  // 머리글을 새로 그린 뒤
      enterHead, inHead: () => headCi >= 0,
      clear() { Object.keys(filters).forEach(k => delete filters[k]); close(); paintBtns(); o.onChange(); },
    };
    addBtns(); paintBtns();
    return api;
  };

  // 여러 칸을 고르면 엑셀 아래 상태 줄처럼 개수·합계·평균·최소·최대 (사용자 요청 2026-12-29). 표로 입력·택배·연락처가 같이 씀
  // cells: [{ v: 칸 글자, type: 칸 종류 }] (가려진 줄은 넣지 않음). 날짜·체크 칸과 0으로 시작하는 번호(전화·우편)는 더하지 않음
  let statEl = null;
  const NUM_RE = /^[-+]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$/;
  window.ICBSelStat = function (cells) {
    if (!statEl) {
      statEl = document.createElement('div'); statEl.className = 'sel-stat'; statEl.hidden = true;
      statEl.title = '고른 칸 (가려진 줄 제외)'; document.body.appendChild(statEl);
    }
    if (!cells || cells.length < 2) { statEl.hidden = true; return; }
    let n = 0, k = 0, sum = 0, min = Infinity, max = -Infinity;
    cells.forEach(c => {
      const t = String(c.v == null ? '' : c.v).trim();
      if (!t) return;
      n++;
      if (c.type === 'date' || c.type === 'flag' || !NUM_RE.test(t) || /^0\d/.test(t.replace(/^[-+]/, ''))) return;
      const x = parseFloat(t.replace(/,/g, '')); if (!isFinite(x)) return;
      k++; sum += x; if (x < min) min = x; if (x > max) max = x;
    });
    if (!n) { statEl.hidden = true; return; }
    const fmt = x => (Math.round(x * 100) / 100).toLocaleString('ko-KR', { maximumFractionDigits: 2 });
    statEl.innerHTML = k
      ? `평균 <b>${fmt(sum / k)}</b><span>개수 <b>${n}</b></span><span>숫자 개수 <b>${k}</b></span><span>최소 <b>${fmt(min)}</b></span><span>최대 <b>${fmt(max)}</b></span><span class="sum">합계 <b>${fmt(sum)}</b></span>`
      : `개수 <b>${n}</b>`;
    statEl.hidden = false;
  };
})();
