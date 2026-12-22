/* 열마다 필터 (엑셀 자동 필터처럼, 사용자 요청 2026-12-22). 표로 입력·택배 이력·거래처 연락처가 같이 쓴다.
   ICBColFilter({ ths: () => 열 이름 칸들, key: ci => 열 이름(f), values: ci => [원래 값…], label: (ci, v) => 보이는 글자, onChange, after: 도구줄에서 '필터 풀기' 넣을 자리 })
   → { match(get) : get(열 이름 f) 가 각 열 값을 돌려줄 때 모든 열 필터를 통과하는지, active(), clear() }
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
    function close() { if (pop) { pop.remove(); pop = null; popCi = -1; } }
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
        if (on.length === keys.length) delete filters[o.key(ci)]; else filters[o.key(ci)] = new Set(on);
        close(); paintBtns(); o.onChange();
      });
      pop.querySelector('.cf-off').addEventListener('click', () => { delete filters[o.key(ci)]; close(); paintBtns(); o.onChange(); });
      pop.addEventListener('keydown', e => {
        if (e.key === 'Escape') { e.preventDefault(); close(); }
        if (e.key === 'Enter') { e.preventDefault(); pop.querySelector('.cf-ok').click(); }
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
      match(get) {
        for (const k in filters) if (!filters[k].has(norm(get(k)))) return false;
        return true;
      },
      active() { return Object.keys(filters).length > 0; },
      refresh() { addBtns(); paintBtns(); },  // 머리글을 새로 그린 뒤
      clear() { Object.keys(filters).forEach(k => delete filters[k]); close(); paintBtns(); o.onChange(); },
    };
    addBtns(); paintBtns();
    return api;
  };
})();
