(()=>{
 const root=document.querySelector('.pc')
 const rows=[...root.querySelectorAll('[data-match]')]
 const groups=[...root.querySelectorAll('.pc-group')]
 const count=()=>{const label=root.querySelector('[data-count]');if(label)label.textContent=root.querySelectorAll('[data-match] input:checked').length+' selected'}
 root.addEventListener('change',count)
 count()
 root.querySelector('[data-search]')?.addEventListener('input',e=>{
   const words=e.target.value.toLowerCase().trim().split(/\s+/)
   rows.forEach(row=>row.hidden=!words.every(word=>row.dataset.match.toLowerCase().includes(word)))
   groups.forEach(group=>{group.hidden=!group.querySelector('[data-match]:not([hidden])');if(!group.hidden)group.open=true})
 })
 root.querySelectorAll('[data-all],[data-clear],[data-group]').forEach(btn=>btn.onclick=()=>{
   const controls=[...(btn.closest('.pc-group')||root).querySelectorAll((btn.hasAttribute('data-clear')?'[data-match]':'[data-match]:not([hidden])')+' input[type=checkbox]')]
   const check=!btn.hasAttribute('data-clear')&&(!btn.hasAttribute('data-group')||controls.some(c=>!c.checked))
   controls.forEach(c=>c.checked=check)
   count()
 })
 root.querySelector('[data-vendor]')?.addEventListener('change',e=>e.target.form.submit())
 root.querySelector('[data-back]')?.addEventListener('click',()=>history.back())
 root.querySelector('[data-copy]')?.addEventListener('click',async e=>{
   try {await navigator.clipboard.writeText(root.querySelector('pre').textContent);e.target.textContent='Copied'}
   catch {e.target.textContent='Select and copy the text above'}
 })
})()
