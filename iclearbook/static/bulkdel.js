// 여러 개 한꺼번에 삭제. 실수로 지우지 않게 [삭제] → 항목 체크 → [삭제하기] 를 마우스로 눌러야 지워진다.
// (체크박스는 키보드로 눌러도 되지만 삭제 버튼은 Enter·Space 로는 안 눌림)
document.querySelectorAll('[data-bulkdel]:not([data-ready])').forEach(box => {
  box.dataset.ready = '1';  // 이 파일이 두 번 읽혀도 한 번만
  const form = box.dataset.form ? document.getElementById(box.dataset.form) : box.querySelector('form');
  const scope = document.querySelector(box.dataset.scope);
  const sel = box.dataset.check || 'input.bd-check';
  const ask = box.querySelector('.bd-ask'), count = box.querySelector('.bd-count');
  if (!scope || !ask || !box.querySelector('.bd-open')) return;  // 지울 것이 없는 목록
  const mouse = e => e.detail > 0 && e.isTrusted;
  const checked = () => [...scope.querySelectorAll(sel)].filter(c => c.checked);
  const update = () => {
    const n = checked().length;
    if (count) count.textContent = n;
    if (box.dataset.auto !== undefined) {  // 체크한 게 있을 때만 보이기
      box.hidden = !n;
      if (!n) ask.hidden = true;
    }
  };
  box.querySelectorAll('button').forEach(b => b.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ' ') e.preventDefault();
  }));
  box.querySelector('.bd-open').addEventListener('click', e => {
    if (!mouse(e)) return;
    if (box.classList.contains('bd-on') && box.dataset.auto === undefined) { cancel(); return; }  // 다시 누르면 취소
    scope.classList.add('bulk-on'); box.classList.add('bd-on'); ask.hidden = false; update();
  });
  function cancel() {
    ask.hidden = true; scope.classList.remove('bulk-on'); box.classList.remove('bd-on');
    if (!box.dataset.check) scope.querySelectorAll(sel).forEach(c => c.checked = false);
    update();
  }
  box.querySelector('.bd-no').addEventListener('click', cancel);
  // 삭제 중에 [+] 같은 다른 버튼(.bd-cancel)을 누르면 삭제를 취소하고 그 버튼 원래 동작(직원 추가 창)도 한다
  box.querySelectorAll('.bd-cancel').forEach(el => el.addEventListener('click', () => {
    if (box.classList.contains('bd-on')) cancel();
  }));
  scope.addEventListener('change', update);
  update();
  box.querySelector('.bd-yes').addEventListener('click', e => {
    if (!mouse(e)) return;
    const list = checked();
    if (!list.length) { alert('지울 항목을 체크해 주세요.'); return; }
    form.querySelectorAll('input[name=ids]').forEach(i => i.remove());
    list.forEach(c => { const i = document.createElement('input'); i.type = 'hidden'; i.name = 'ids'; i.value = c.value; form.appendChild(i); });
    HTMLFormElement.prototype.submit.call(form);
  });
});

// 한 건 지우기 (입력 창 아래 [지우기]): [지우기] → [삭제하기] 를 마우스로 눌러야 지워진다
document.querySelectorAll('[data-delone]:not([data-ready])').forEach(box => {
  box.dataset.ready = '1';
  const form = box.querySelector('form'), ask = box.querySelector('.bd-ask'), open = box.querySelector('.bd-open');
  const mouse = e => e.detail > 0 && e.isTrusted;
  box.querySelectorAll('button').forEach(b => b.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ' ') e.preventDefault();
  }));
  open.addEventListener('click', e => { if (mouse(e)) { ask.hidden = false; open.hidden = true; } });
  box.querySelector('.bd-no').addEventListener('click', () => { ask.hidden = true; open.hidden = false; });
  box.querySelector('.bd-yes').addEventListener('click', e => { if (mouse(e)) HTMLFormElement.prototype.submit.call(form); });
});
