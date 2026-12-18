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
        const day=weather.querySelector('input[name=day]')
        if(day && day.value!==day.defaultValue)return
        value.value = result.observation.summary
        for(const key of ['rain','wind']){
          const field=weather.querySelector('[name="'+key+'"]')
          if(field&&!field.value&&result.observation[key])field.value=result.observation[key]
        }
      }
    })
    .catch(() => {});
}

const searchWords = text => text.toLowerCase().match(/[\p{L}\p{N}_]+/gu) || [];
const catalogSource = document.querySelector('#catalog-source');
if (catalogSource) {
  const catalog = JSON.parse(catalogSource.content.textContent);
  const dialog = document.querySelector('#catalog-dialog');
  const query = dialog.querySelector('#catalog-query');
  const results = dialog.querySelector('#catalog-results');
  let current;
  const showCosts = () => {
    results.replaceChildren();
    const terms = searchWords(query.value);
    const matches = catalog.filter(line => {
      const text = [line.name, line.context, line.unit, line.code, line.vendor, line.tags, line.cost_type].join(' ').toLowerCase();
      return terms.every(term => text.includes(term));
    });
    const count = document.createElement('p');
    count.textContent = matches.length + ' results' + (matches.length > 60 ? ' · Showing first 60, narrow your search' : '');
    results.append(count);
    for (const line of matches.slice(0,60)) {
      const choose = document.createElement('button');
      choose.className = 'list-row linked';
      const price = line.price === null ? 'Review price' : '$' + (line.price / 100).toFixed(2);
      for(const text of [line.number||'—',[line.description,line.context].filter(Boolean).join(" · "),[price,line.unit,line.code,line.vendor].filter(Boolean).join(' · ')]){
        const part=document.createElement('span');
        part.textContent=text;
        choose.append(part);
      }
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
    const name=current.querySelector('[name="lines"]').value;
    query.value=catalog.find(line=>line.name===name)?.description || name.replace(/^(?:\d{3,4}|\d+(?:\.\d+)+)[a-z]*\s+(?:-\s*)?/i,'');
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
document.querySelectorAll('[data-filter-scope],[data-library-search]').forEach(field=>{
  const rows=Array.from(document.querySelectorAll('[data-scope-item],[data-library-row]'),
    row=>[row,(row.textContent+' '+(row.dataset.terms||'')).toLowerCase()]);
  const review=document.querySelector('[data-review-costs]');
  let pendingOnly=false;
  review?.addEventListener('click',()=>{
    pendingOnly=!pendingOnly;
    review.textContent=pendingOnly?'Show all items':'Show items needing a match';
    filter();
  });
  const filter=()=>{
    const words=searchWords(field.value);
    let visible=0;
    for(const [row,text] of rows){
      row.hidden=(pendingOnly&&!row.hasAttribute("data-unmatched"))||!words.every(word=>text.includes(word));
      if(!row.hidden) visible++;
    }
    document.querySelectorAll('[data-library-group]').forEach(group=>{
      group.hidden=!group.querySelector('[data-scope-item]:not([hidden]),[data-library-row]:not([hidden])');
      group.open=pendingOnly || !!words.length || !field.hasAttribute('data-filter-scope');
    });
    document.querySelectorAll('[data-type-heading]').forEach(h=>{
      let el=h.nextElementSibling;
      while(el?.hidden && el.hasAttribute('data-library-row')) el=el.nextElementSibling;
      h.hidden=!el?.hasAttribute('data-library-row');
    });
    const empty=document.querySelector('[data-library-empty]');
    if(empty) empty.hidden=visible>0;
  };
  field.addEventListener('input',filter);
});
const liveCatalog=document.querySelector('[data-live-catalog]');
if(liveCatalog){
  let timer,controller;
  liveCatalog.addEventListener('input',event=>{
    if(event.target.name==='category'){
      liveCatalog.elements.sub.value='';
      liveCatalog.requestSubmit();
      return;
    }
    clearTimeout(timer);
    controller?.abort();
    controller=new AbortController();
    timer=setTimeout(async()=>{
      const url=new URL(location.href);
      url.search=new URLSearchParams(new FormData(liveCatalog));
      try{
        const response=await fetch(url,{signal:controller.signal});
        const doc=new DOMParser().parseFromString(await response.text(),'text/html');
        const results=doc.querySelector('#catalog-page');
        if(!results) throw new Error();
        document.querySelector('#catalog-page').replaceWith(results);
        history.replaceState(null,'',url);
      }catch(error){
        if(error.name!=='AbortError') document.querySelector('#catalog-page').textContent='Search unavailable. Press Search to retry.';
      }
    },180);
  });
}

document.querySelectorAll('[data-find]').forEach(input=>input.addEventListener('input',()=>{
  const value=input.value.toLowerCase().trim();
  document.querySelectorAll(input.dataset.find).forEach(row=>{
    row.hidden=![row.textContent,...Array.from(row.querySelectorAll('input'),i=>i.value)].join(' ').toLowerCase().includes(value);
  });
}));
document.querySelectorAll('[data-export]').forEach(button=>button.addEventListener('click',()=>{
  const table=document.getElementById(button.dataset.export);
  const csv=Array.from(table.rows).filter(r=>!r.hidden).map(r=>Array.from(r.cells,c=>{
    let text=c.querySelector('input')?.value ?? c.innerText;
    if (/^\s*[=+@-]/.test(text)&&!Number.isFinite(Number(text))) text="'"+text;
    return '"'+text.replaceAll('"','""')+'"';
  }).join(',')).join('\r\n');
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob(['\ufeff'+csv],{type:'text/csv'}));
  link.download='cedar-winds-'+table.id+'.csv';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}));
const sheet=document.getElementById('sheet');
if(sheet){
  const save=sheet.querySelector('#save-sheet'), status=sheet.querySelector('#sheet-status');
  let last,timer,revision=0,dirty=false;
  const preview=async(commit=false)=>{
    const current=++revision;
    save.disabled=true;
    status.textContent=commit?'Saving…':'Calculating…';
    const data=new FormData(sheet);
    if(commit){data.set('save','yes');sheet.inert=true;}
    try{
      const res=await fetch(location.href,{method:'POST',body:data});
      const result=await res.json();
      if(current!==revision)return;
      if(!res.ok)throw new Error(result.error);
      if(commit){dirty=false;location.reload();return;}
      sheet.querySelectorAll('[data-stat]').forEach(e=>e.textContent=result.summary[e.dataset.stat]);
      sheet.querySelectorAll('[data-group]').forEach((e,i)=>e.textContent=result.groups[i]);
      sheet.querySelectorAll('[data-line]').forEach((r,i)=>{
        const [qty,total]=result.lines[i];
        r.querySelector('[data-qty]').textContent=qty||'—';
        r.querySelector('[data-total]').textContent=total;
        r.classList.toggle('incomplete',qty==='');
      });
      status.textContent=dirty?'Preview · Save to update the estimate and linked draft allowances.':'Current estimate · Published documents are preserved.';
      save.disabled=false;
    }catch(e){status.textContent=e instanceof SyntaxError?'Could not calculate. Check your session and reload.':e.message;sheet.inert=false;}
  };
  const changed=()=>{dirty=true;revision++;save.disabled=true;clearTimeout(timer);timer=setTimeout(()=>preview(),400);};
  sheet.addEventListener('input',e=>{if(e.target.name)changed();});
  sheet.addEventListener('focusin',e=>{if(e.target.matches('.expr'))last=e.target;});
  sheet.querySelector('#insert-param').addEventListener('change',e=>{
    if(last&&e.target.value){
      last.setRangeText('['+e.target.value+']',last.selectionStart,last.selectionEnd,'end');
      last.focus();changed();
    }else status.textContent='Click a quantity field first.';
    e.target.selectedIndex=0;
  });
  sheet.addEventListener('paste',e=>{
    if(!e.target.matches('.expr,.unit-cost'))return;
    const cells=e.clipboardData.getData('text').trimEnd().split(/\r?\n/);
    if(cells.length<2)return;
    e.preventDefault();
    const inputs=[...sheet.querySelectorAll('.'+e.target.className)].filter(x=>!x.closest('tr').hidden);
    const start=inputs.indexOf(e.target);
    if(start<0||start+cells.length>inputs.length||cells.some(c=>c.includes('\t')||(e.target.type==='number'&&!/^-?\d+(\.\d+)?$/.test(c)))){status.textContent='Paste one column within the visible lines.';return;}
    cells.forEach((v,i)=>inputs[start+i].value=v);
    changed();
  });
  sheet.addEventListener('submit',e=>{e.preventDefault();if(!save.disabled)preview(true);});
  sheet.addEventListener('reset',e=>{e.preventDefault();dirty=false;location.reload();});
  window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
  preview();
}
document.querySelectorAll('[data-all]').forEach(btn=>btn.addEventListener('click',()=>{
  const options=btn.form.elements[btn.dataset.all].options;
  const value=![...options].every(o=>o.selected);
  for(const option of options)option.selected=value;
}));

// The same native popover supports touch, keyboard and secondary clicks.
function positionOptions(menu, x, y) {
  menu.style.left = Math.max(8, Math.min(x, innerWidth-menu.offsetWidth-8))+'px';
  menu.style.top = Math.max(8, Math.min(y, innerHeight-menu.offsetHeight-8))+'px';
}
document.querySelectorAll('.row-more').forEach(button=>{
  const menu=button.popoverTargetElement;
  if (!menu) return;
  button.addEventListener('click',event=>{
    event.preventDefault();
    const rect=button.getBoundingClientRect();
    menu.togglePopover();
    positionOptions(menu,rect.right-menu.offsetWidth,rect.bottom);
    if (menu.matches(':popover-open')) menu.querySelector('a').focus({preventScroll:true});
  });
  button.closest('[data-options]').addEventListener('contextmenu',event=>{
    if (event.shiftKey || menu.contains(event.target) || window.getSelection().toString()) return;
    event.preventDefault();
    menu.showPopover();
    positionOptions(menu,event.clientX,event.clientY);
    menu.querySelector('a').focus({preventScroll:true});
  });
  menu.querySelector('[data-copy-link]').addEventListener('click',async event=>{
    const link=new URL(event.currentTarget.dataset.copyLink,location.href).href;
    try {
      await navigator.clipboard.writeText(link);
      menu.querySelector('[data-copy-link]').textContent='Link copied';
      setTimeout(()=>menu.querySelector('[data-copy-link]').textContent='Copy link',1500);
    } catch { window.prompt('Copy this link',link); }
  });
});

const compose=document.querySelector('#ofc-compose');
if(compose){
  const updateTotal=()=>{
    let sell=0,allowances=0;
    for(const box of compose.querySelectorAll('[name=include]:checked')){
      sell+=Number(box.dataset.sell); allowances+=Number(box.dataset.allowance);
    }
    const cad=v=>(v/100).toLocaleString('en-CA',{style:'currency',currency:'CAD'});
    compose.querySelector('[data-ofc-total]').textContent=cad(sell+Math.round(sell*Number(compose.dataset.tax)/10000))+' incl. tax · '+cad(allowances)+' allowances before tax';
  };
  compose.addEventListener('change',updateTotal);
  compose.querySelectorAll('[data-scope-toggle]').forEach(button=>button.addEventListener('click',()=>{
    const area=button.closest('details')||compose;
    const checked=button.dataset.scopeToggle==='group'?!!area.querySelector('[name=include]:not(:checked)'):button.dataset.scopeToggle==='yes';
    area.querySelectorAll('[name=include]').forEach(box=>box.checked=checked);
    updateTotal();
  }));
  updateTotal();
}

document.querySelector('[data-room-catalog]')?.addEventListener('input',event=>{
  const words=searchWords(event.target.value);
  for(const opt of event.target.form.elements.ref.options)
    opt.hidden=!!opt.value && !words.every(word=>opt.textContent.toLowerCase().includes(word));
});
function drawRoom(zone,[x,y,w,h]){
  Object.assign(zone.style,{left:x+'%',top:y+'%',width:w+'%',height:h+'%'});
}
document.querySelectorAll('[data-coords]').forEach(zone=>drawRoom(zone,zone.dataset.coords.split(',')));
for(const form of document.querySelectorAll('[data-map-room]')){
  const frame=form.querySelector('.room-plan'), zone=frame.querySelector('span');
  const fields=['x','y','w','h'].map(k=>form.elements[k]);
  let start;
  form.elements.plan.onchange=()=>{
    fields.forEach(f=>f.value='');
    frame.hidden=!form.elements.plan.value;
    if(!frame.hidden) frame.querySelector('img').src=form.elements.plan.selectedOptions[0].dataset.image;
    drawRoom(zone,[0,0,0,0]);
  };
  const point=e=>{
    const r=frame.getBoundingClientRect(), clamp=n=>Math.min(100,Math.max(0,n*100));
    return [clamp((e.clientX-r.left)/r.width),clamp((e.clientY-r.top)/r.height)];
  };
  frame.onpointerdown=e=>{e.preventDefault();frame.setPointerCapture(e.pointerId);start=point(e)};
  frame.onpointermove=e=>{
    if(!start)return;
    const [x,y]=point(e),[a,b]=start;
    const coords=[Math.min(a,x),Math.min(b,y),Math.abs(a-x),Math.abs(b-y)];
    drawRoom(zone,coords);
    fields.forEach((f,i)=>f.value=coords[i].toFixed(4));
  };
  frame.onpointerup=frame.onpointercancel=()=>{start=null};
}
const bidCount=document.querySelector('[data-bid-count]');
if(bidCount){
  const count=()=>{bidCount.textContent=document.querySelectorAll('[name=line]:checked').length+' selected, including hidden lines'};
  for(const btn of document.querySelectorAll('[data-pick-group]')){
    btn.onclick=()=>{
      const boxes=[...btn.closest('tbody').querySelectorAll('tr:not([hidden]) input:not(:disabled)')];
      const check=boxes.some(box=>!box.checked);
      boxes.forEach(box=>box.checked=check);
      btn.textContent=check?'Clear visible lines':'Select visible lines';
      count();
    }
  }
  document.querySelector('#takeoff').addEventListener('change',count);
  count();
}
document.querySelector('#room-grid')?.addEventListener('paste',event=>{
  if(!event.target.matches('input'))return;
  const block=event.clipboardData.getData('text').replace(/\r/g,'').replace(/\n$/,'').split('\n').map(l=>l.split('\t'));
  if(block.length===1 && block[0].length===1)return;
  event.preventDefault();
  const start=event.target.closest('tr').sectionRowIndex, col=event.target.closest('td').cellIndex;
  const changes=[];
  for(const [i,row] of block.entries()){
    for(const [j,value] of row.entries()){
      const cell=event.currentTarget.tBodies[0].rows[start+i]?.cells[col+j]?.querySelector('input');
      if(!cell || !/^(?:\d+(?:\.\d+)?|\.\d+)?$/.test(value.trim())){
        window.alert('Paste numbers into the available measurement cells only.');return;
      }
      changes.push([cell,value.trim()]);
    }
  }
  for(const [cell,value] of changes) cell.value=value;
});
