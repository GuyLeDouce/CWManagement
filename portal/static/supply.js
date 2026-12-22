document.querySelector('#filter-supply').addEventListener('input',e=>{
  const query=e.target.value.trim().toLowerCase()
  document.querySelectorAll('.supply article').forEach(card=>{card.hidden=!card.textContent.toLowerCase().includes(query)})
})
