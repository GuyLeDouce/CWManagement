document.querySelector('#filter-supply').addEventListener('input',e=>{
  const query=e.target.value.trim().toLowerCase()
  document.querySelectorAll('.supply article').forEach(card=>{card.hidden=!card.textContent.toLowerCase().includes(query)})
})
const materials = new Map(Array.from(document.querySelectorAll('#ap-items option'),o=>[o.value,o.dataset.code]))
const cad = cents => (cents/100).toLocaleString('en-CA',{style:'currency',currency:'CAD'})
for (const form of document.querySelectorAll('.ap-lines')) {
  const rows = form.querySelector('[data-rows]')
  const out = form.querySelector('output')
  for(const row of rows.children){
    const field=row.querySelector("[name=row_code]")
    if(field.value===materials.get(row.querySelector("[name=row_material]").value)) field.dataset.suggested=field.value
  }
  const confirm = form.querySelector('[value="confirm"]')
  function update(){
    let sum=0, ready=true
    Array.from(rows.children).forEach((row,i)=>{
      const input = key=>row.querySelector('[name="row_'+key+'"]')
      row.setAttribute('aria-label','Line '+(i+1))
      row.querySelector('[data-delete]').disabled=rows.children.length===1
      const amount=Math.round(Number(input('amount').value)*100)
      const item=input('material')
      item.setCustomValidity(item.value&&!materials.has(item.value)?'Select a listed item or clear this field.':'')
      if (!amount || !input('code').value.trim()) ready=false
      sum+=amount
    })
    const tax=Math.round(Number(form.elements.qb_tax.value)*100)
    const net=Number(form.dataset.total)-tax
    if(tax<0 || net<=0) ready=false
    const diff=net-sum
    out.textContent='Pre-tax '+cad(sum)+' · Total '+cad(form.dataset.total)+(diff?' · '+cad(Math.abs(diff))+(diff>0?' remaining':' over'):(ready?' · Balanced':' · Assign missing codes'))
    out.classList.toggle('warn',!!diff||!ready)
    confirm.disabled=!!diff||!ready
  }
  form.addEventListener('input',e=>{
    if(e.target.name==='row_material'){
      const code=materials.get(e.target.value)
      const field=e.target.closest('.ap-row').querySelector('[name=row_code]')
      if(code && (!field.value || field.value===field.dataset.suggested)){
        field.value=code
        field.dataset.suggested=code
      }
    }
    update()
  })
  form.addEventListener('click',e=>{
    if(e.target.matches('[data-more]')){
      const extra=e.target.nextElementSibling
      extra.hidden=!extra.hidden
      e.target.setAttribute('aria-expanded',String(!extra.hidden))
    } else if(e.target.matches('[data-add]')){
      const row=rows.lastElementChild.cloneNode(true)
      row.querySelector('[data-more]').setAttribute('aria-expanded','false')
      row.querySelector('.ap-extra').hidden=true
      row.querySelectorAll('input').forEach(input=>{input.value='';delete input.dataset.suggested})
      rows.append(row)
      row.querySelector('input').focus()
    } else if(e.target.matches('[data-delete]')&&rows.children.length>1) e.target.closest('.ap-row').remove()
    update()
  })
  update()
}
