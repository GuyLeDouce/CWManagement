(() => {
  const finder = document.querySelector('#finder');
  const matches = document.querySelector('#matches');
  const search = finder?.querySelector('input');
  let generation = 0;
  async function update() {
    const query = search.value.trim(), id = ++generation;
    const links = [...document.querySelectorAll('#tools a,.cw-flow a,.cw-links a')];
    const seen = new Set();
    matches.replaceChildren();
    function link(label, hint, url) {
      const path = new URL(url,location.href);
      if (seen.has(path.href) || path.origin !== location.origin) return;
      seen.add(path.href);
      const a = document.createElement('a'), small = document.createElement('small');
      a.href = url;
      small.textContent = hint;
      a.append(label,small);
      matches.append(a);
    }
    if (query) for (const a of links) {
      if (a.textContent.toLowerCase().includes(query.toLowerCase())) link(a.textContent.trim(),'Tool',a.href);
    }
    await new Promise(resolve=>setTimeout(resolve,130));
    if (id !== generation) return;
    try {
      const response = await fetch(finder.dataset.source+'?q='+encodeURIComponent(query));
      const items = await response.json();
      if (id !== generation) return;
      for (const item of items) link(item.label,item.hint,item.url);
      if (!seen.size) matches.textContent='No matches. Try another search.';
    } catch {
      if (id===generation) matches.append('Project search unavailable. Use All tools.');
    }
  }
  search?.addEventListener('input',update);
  document.addEventListener('click', e=>{
    const trigger=e.target.closest('[data-show]');
    if (trigger) {
      const panel=document.getElementById(trigger.dataset.show);
      panel.showModal();
      if(panel===finder){search.value='';search.focus();update();}
    }
    e.target.closest('[data-close]')?.closest('dialog')?.close();
    if (e.target instanceof HTMLDialogElement) {
      const box=e.target.getBoundingClientRect();
      if(e.clientX<box.left || e.clientX>box.right || e.clientY<box.top || e.clientY>box.bottom) e.target.close();
    }
  });
  document.addEventListener('keydown', e=>{
    if (finder && (e.ctrlKey||e.metaKey) && e.key.toLowerCase()==='k'){
      e.preventDefault();
      document.querySelector('[data-show=finder]').click();
    }
    if(e.target===search && e.key==='Enter') matches.querySelector('a')?.click();
  });
  document.querySelector('.cw-flow a.current')?.scrollIntoView({block:'nearest',inline:'nearest'});
  if (location.hash==='#new-project') document.querySelector('#create')?.showModal();
  const filter=document.querySelector('[data-find="#queue tbody tr"]');
  if(filter) {
    const query=document.querySelector('.cw-save [name=query]');
    filter.addEventListener('input',()=>{query.value=filter.value});
    filter.dispatchEvent(new Event('input'));
  }
  const task=document.getElementById(location.hash.slice(1));
  if(task?.matches('.cw-task')) task.open=true;
})();
