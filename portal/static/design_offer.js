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
