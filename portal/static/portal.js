document.addEventListener('click', async (event) => {
  const add = event.target.closest('[data-add-row]');
  if (add) {
    const group = add.closest('[data-repeat]');
    group.querySelector('[data-rows]').append(group.querySelector('template').content.cloneNode(true));
  }
  const remove = event.target.closest('[data-remove-row]');
  if (remove) {
    remove.closest('.repeat-row').remove();
  }
  const copy = event.target.closest('[data-copy]');
  if (copy) {
    const input = copy.parentElement.querySelector('[data-copy-target]');
    input.select();
    try {
      await navigator.clipboard.writeText(input.value);
      copy.textContent = 'Copied';
    } catch {
      copy.textContent = 'Select and copy the link';
    }
  }
});

const weather = document.querySelector('form[data-weather-url]');
if (weather) {
  const value = weather.querySelector('input[name="weather"]');
  fetch(weather.dataset.weatherUrl)
    .then((response) => response.ok ? response.json() : null)
    .then((result) => {
      if (result?.observation && value && !value.value) {
        value.value = result.observation.summary;
      }
    })
    .catch(() => {});
}

const catalogSource = document.querySelector('#catalog-source');
if (catalogSource) {
  const catalog = JSON.parse(catalogSource.content.textContent);
  const dialog = document.querySelector('#catalog-dialog');
  const query = dialog.querySelector('#catalog-query');
  const results = dialog.querySelector('#catalog-results');
  let current;
  const showCosts = () => {
    results.replaceChildren();
    const terms = query.value.toLowerCase().trim().split(/\s+/);
    const matches = catalog.filter(line => {
      const text = [line.name, line.code, line.vendor, line.tags, line.cost_type].join(' ').toLowerCase();
      return terms.every(term => text.includes(term));
    });
    const count = document.createElement('p');
    count.textContent = matches.length + ' results' + (matches.length > 60 ? ' · Showing first 60, narrow your search' : '');
    results.append(count);
    for (const line of matches.slice(0,60)) {
      const choose = document.createElement('button');
      choose.className = 'list-row linked';
      const price = line.price === null ? 'Review price' : '$' + (line.price / 100).toFixed(2);
      choose.textContent = [line.name, price, line.unit, line.code, line.vendor].filter(Boolean).join(' · ');
      choose.addEventListener('click', () => {
        for (const key of ['catalog_id','unit','price','code','cost_type','name']) {
          const input = current.querySelector('[name="lines' + (key==='name' ? '' : '_'+key) + '"]');
          input.value = key==='price' ? (line.price===null ? '' : (line.price/100).toFixed(2)) : line[key];
        }
        current.querySelector('[data-choose-cost]').textContent = 'Catalog';
        dialog.close();
        current.querySelector('[name="lines_quantity"]')?.focus();
      });
      results.append(choose);
    }
  };
  query.addEventListener('input', showCosts);
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-choose-cost]');
    if (!button) return;
    current = button.closest('.repeat-row');
    query.value = current.querySelector('[name="lines"]').value.replace(/^\d+\w*\s*[-.]?\s*/, '');
    showCosts();
    dialog.showModal();
    query.focus();
    query.select();
  });
}

document.addEventListener('input', event => {
  if (!event.target.matches('input[name="lines"]')) return;
  const row = event.target.closest('.repeat-row');
  const id = row.querySelector('[name="lines_catalog_id"]');
  if (id) id.value = '';
  if (row.querySelector('[name="lines_price"]')?.readOnly) {
    for (const key of ['code','unit','price']) row.querySelector('[name="lines_'+key+'"]').value = '';
  }
});
const tasks = document.querySelector('[data-tasks]');
if (tasks) {
  const numbers = () => tasks.querySelectorAll('.task-number').forEach((el,i)=>el.textContent='Task '+(i+1));
  numbers();
  tasks.addEventListener('click', event => {
    const remove = event.target.closest('[data-remove-row]');
    if (remove) {
      const rows = Array.from(tasks.querySelectorAll('.repeat-row'));
      const n = rows.indexOf(remove.closest('.repeat-row'))+1;
      for (const row of rows.slice(n)) {
        const field = row.querySelector('[name="after"]');
        field.value = field.value.split(',').map(Number).filter(i=>i && i!==n).map(i=>i>n?i-1:i).join(', ');
      }
    }
    requestAnimationFrame(numbers);
  });
}
document.querySelector('[data-filter-scope]')?.addEventListener('input', event => {
  const search = event.target.value.trim().toLowerCase();
  for (const item of document.querySelectorAll('[data-scope-item]')) {
    item.hidden = !item.textContent.toLowerCase().includes(search);
  }
});
