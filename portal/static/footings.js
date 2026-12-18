document.getElementById('add-run').addEventListener('click',()=>{
  const runs=document.getElementById('runs')
  const next=runs.children.length+1
  if(next>100)return
  runs.insertAdjacentHTML('beforeend',document.getElementById('new-run').innerHTML.replaceAll('INDEX',String(next)))
  runs.lastElementChild.querySelector('input[name^=name]').focus()
})
document.querySelectorAll('[data-quote-rate]').forEach(select=>select.addEventListener('change',()=>{
  if(select.value) select.previousElementSibling.value=select.value
  select.value=''
}))
