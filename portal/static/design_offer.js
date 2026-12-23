(()=>{
 const form=document.getElementById('offer-form')
 form.addEventListener('invalid',e=>{
   const group=e.target.closest('details')
   if(group)group.open=true
 },true)
 const {signatures,tax}=form.elements
 const summary=signatures.closest('details').querySelector('small')
 form.addEventListener('input',()=>{
   summary.textContent=signatures.value+' signature'+(signatures.value==='1'?'':'s')+' · '+Number(tax.value)+'% HST'
 })
})()

document.querySelector('#offer-form').addEventListener('input',e=>{
 if(['hourly','included'].includes(e.target.name)){
  const f=e.target.form, n=Number(f.elements.included.value),rate=Number(f.elements.hourly.value)
  f.querySelector('[data-revision-copy]').textContent=n+' included. Additional revisions require prior approval'+(rate?' at $'+rate.toFixed(2)+' per hour before tax.':'.')
 }
})
