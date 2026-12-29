// Graphite shares the original views, polling cycle, controls and preferences.
const graphite = (() => {
  const el = name => document.getElementById('g-' + name);
  const shell = document.getElementById('graphite');
  const active = () => document.body.classList.contains('ui-graphite');
  const pages = {
    overview: ['Overview','M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z'],
    trends: ['Performance','M2 18l6-8 5 4 9-11M2 21h20'],
    requests: ['Requests','M2 5h20M2 12h20M2 19h14'],
    agents: ['Agents','M10 6l-6 10h16L14 6 M9 4a3 3 0 1 0 6 0a3 3 0 1 0-6 0 M1 18a3 3 0 1 0 6 0a3 3 0 1 0-6 0 M17 18a3 3 0 1 0 6 0a3 3 0 1 0-6 0'],
    servers: ['Servers','M2 3h20v7H2zM2 14h20v7H2zM6 6h1M6 17h1'],
    models: ['Models','M1 7l11-5 11 5-11 5zM1 12l11 5 11-5M1 17l11 5 11-5'],
    bench: ['Benchmarks','M4 21V10M11 21V3M18 21V7'],
    history: ['History','M2 12a10 10 0 1 0 20 0a10 10 0 1 0-20 0 M12 6v6l5 3'],
    logs: ['Logs','M2 4h20M2 10h14M2 16h20M2 22h10'],
    chat: ['Chat','M6 3h12q4 0 4 4v7q0 4-4 4h-8l-5 4v-4q-3 0-3-4V7q0-4 4-4z'],
    monitor: ['Compact monitor','M2 4h20v13H2zM8 21h8M12 17v4M5 11h3l2-4 4 7 2-3h3'],
    details: ['Server details','M2 3h20v7H2zM2 14h20v7H2zM6 6h1M6 17h1'],
    settings: ['Settings','M2 12a10 10 0 1 0 20 0a10 10 0 1 0-20 0 M8 12a4 4 0 1 0 8 0a4 4 0 1 0-8 0']
  };
  el('nav').innerHTML = Object.entries(pages).map(([key,[name,path]]) =>
    `${['models','logs'].includes(key)?'<hr>':''}<button data-page="${key}"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="${path}"/></svg>${name}</button>`).join('');
  const controls = ['ui-theme-select','theme-toggle'].map(id => document.getElementById(id));
  let page = 'overview', data = null, rows = [], chartKey = '', listKey = '';
  const number = (value, digits=0) => Number.isFinite(value) ? value.toLocaleString('en-US',{maximumFractionDigits:digits}) : '—';
  const put = (key,value) => { el(key).textContent = value; };
  function menu(open) {
    shell.classList.toggle('open',open);
    el('menu').setAttribute('aria-expanded',String(open));
    if (open) el('nav').querySelector('[aria-current]').focus();
  }
  function navigate(next, remember=true) {
    if (!Object.hasOwn(pages,next) || (next==='chat' && !capabilities.has('chat'))) next='overview';
    serverView.toggle(next==='servers');
    if (remember && location.hash!=='#'+next) history.pushState(null,'','#'+next);
    document.body.classList.toggle('compact-monitor',next==='monitor');
    page = next;
    el('trends').hidden = page!=='trends';
    if (page==='trends') trends.mount(el('trends')); else trends.hide();
    document.body.dataset.page = page;
    const fromDrawer=shell.classList.contains('open');
    menu(false);
    put('title',pages[page][0]);
    if (fromDrawer) el('title').focus({preventScroll:true});
    el('nav').querySelectorAll('button').forEach(b => {
      if (b.dataset.page===page) b.setAttribute('aria-current','page');
      else b.removeAttribute('aria-current');
    });
    el('overview').hidden = !['overview','monitor'].includes(page);
    el('agents').hidden = page!=='agents';
    if (page==='agents') loadAgents();
    el('list').hidden = !['overview','requests'].includes(page);
    el('all').hidden = page!=='overview';
    el('filter').hidden = page!=='requests';
    put('list-title',page==='requests'?'Recent activity':'Recent requests');
    switchView(['models','bench','logs','chat','settings'].includes(page)?page:'dashboard');
    render(data);
    window.scrollTo(0,0);
  }
  function layout() {
    if (active()) {
      el('tools').append(...controls);
      navigate(location.hash.slice(1)||page,false);
    } else {
      trends.hide();
      serverView.toggle(false);
      document.querySelector('.top-nav').append(controls[1],controls[0]);
      document.body.classList.remove('compact-monitor');
      delete document.body.dataset.page;
      switchView('dashboard');
    }
  }
  let profileSeq=0;
  async function loadAgents() {
    const seq=++profileSeq;
    const mode=el('mode').value;
    put('method',mode==='observed' ? 'Counter changes observed every 30 seconds while this view is open. Coverage resets on restart or server change.' : 'Entire records active in this window, including earlier activity.');
    put('profiles','Reading local counters…');
    try {
      const response=await fetch('/api/agents?mode='+mode+'&hours='+el('hours').value,{cache:'no-store'});
      if (!response.ok) throw Error();
      const {profiles,unavailable}=await response.json();
      if(seq!==profileSeq) return;
      const peak=Math.max(1,...profiles.map(r=>r.output));
      const fields={calls:'API calls',input:'Fresh input',cached:'Cache reads',output:'Output',reasoning:'Reasoning'};
      el('profiles').innerHTML=profiles.map(r=>{
        const waiting=mode==='observed' && !r.intervals;
        const coverage=mode==='records' ? '' : `<small>${waiting?'Sampling…':number(r.seconds)+'s observed'}</small>`;
        const counts=Object.entries(fields).map(([k,label])=>`<div><small>${label}</small>${waiting?'—':number(r[k])}</div>`).join('');
        return `<article><div><strong>${escapeHtml(r.name)}</strong>${coverage}<div class="g-share" style="width:${100*r.output/peak}%"></div></div>${counts}</article>`;
      }).join('')||'No local Hermes usage records found.';
      if (unavailable) el('profiles').append(`${unavailable} profile databases unavailable.`);
    } catch {if(seq===profileSeq) put('profiles','Cannot read usage counters.');}
  }
  el('hours').onchange=el('mode').onchange=loadAgents;
  setInterval(()=>{
    if(active() && page==='agents' && el('mode').value==='observed') loadAgents();
  },30000);
  function inspect(r) {
    if (!r) return;
    const detail = [['Status',r.status],['Input tokens',number(r.input_tokens)],['Cached tokens',number(r.cached_tokens)],
      ['Output tokens',number(r.output_tokens)],['First token',number(r.ttft_ms,1)+' ms'],['Generation',number(r.tok_s,1)+' tok/s']];
    if (Number.isFinite(r.duration_s)) detail.push(['Observed duration',number(r.duration_s,2)+' s']);
    el('info').innerHTML = `<h2>Request #${escapeHtml(r.id)}</h2>` + detail.map(([k,v])=>`<div class="g-flex">${k}<b>${escapeHtml(v)}</b></div>`).join('');
    el('dialog').showModal();
  }
  function plot() {
    if (!active() || page!=='overview') return;
    const box = el('plot'), w = box.clientWidth, h = box.clientHeight;
    const points = rows.filter(r=>r.status==='completed' && Number.isFinite(r.tok_s)).slice(-Number(el('window').value));
    const key = JSON.stringify([w,h,points]);
    if (chartKey===key) return;
    chartKey = key;
    if (!points.length) {box.textContent = data?'Waiting for completed requests':'No request data';return;}
    const top = Math.max(50,Math.ceil(Math.max(...points.map(r=>r.tok_s))/50)*50);
    const base = h-31, left=49, right=w-24;
    const coords = points.map((r,i)=>[left+(right-left)*(points.length === 1 ? 0.5 : i/(points.length-1)),base-(base-22)*r.tok_s/top]);
    const step = Math.max(1,Math.ceil(points.length*59/(right-left)));
    let svg = '';
    for (let i=0;i<=4;i++) {
      const y=base-(base-22)*i/4;
      svg+=`<path d="M${left} ${y}H${right}" stroke="var(--edge)"/><text x="38" y="${y+4}" text-anchor="end">${number(top*i/4,1)}</text>`;
    }
    svg+=`<polygon points="${coords[0][0]},${base} ${coords.join(' ')} ${coords.at(-1)[0]},${base}" fill="var(--wash)"/><polyline points="${coords.join(' ')}" fill="none" stroke="var(--mint)" stroke-width="2.5"/>`;
    coords.forEach(([x,y],i)=>{
      if (i%step===0) svg+=`<text x="${x}" y="${h-5}" text-anchor="middle">#${escapeHtml(points[i].id)}</text>`;
    });
    box.innerHTML=`<svg aria-hidden="true" width="${w}" height="${h}">${svg}</svg>`;
    coords.forEach(([x,y],i)=>{
      const button=document.createElement('button');
      button.style.cssText=`left:${x}px;top:${y}px;width:${Math.max(4,Math.min(24,(right-left)/points.length))}px`;
      button.className=x<90?'left':x>w-90?'right':'';
      button.setAttribute('aria-label',`#${points[i].id} · ${number(points[i].tok_s,1)} tok/s`);
      button.onclick=()=>inspect(points[i]);
      box.append(button);
    });
  }
  function list() {
    const filter = page==='requests'?el('filter').value:'';
    const shown = rows.filter(r=>!filter||r.status===filter).slice(page==='overview'?-3:-50).reverse();
    const key=JSON.stringify([page,shown]);
    if (listKey===key) return;
    listKey=key;
    if (!shown.length) {put('table','No matching requests yet.');return;}
    el('table').innerHTML=`<table><thead><tr><th>Request</th><th>Cached tokens</th><th>Input tokens</th><th>Output tokens</th><th>First token</th><th>Speed</th><th>Status</th></tr></thead><tbody>`+
      shown.map(r=>`<tr><td><button>#${escapeHtml(r.id)}</button></td><td>${number(r.cached_tokens)}</td><td>${number(r.input_tokens)}</td><td>${number(r.output_tokens)}</td><td>${number(r.ttft_ms)} ms</td><td>${number(r.tok_s,1)} tok/s</td><td class="g-state ${r.status==='completed'?'g-ok':'g-warn'}">${r.status==='completed'?'Completed':'Cancelled'}</td></tr>`).join('')+'</tbody></table>';
    el('table').querySelectorAll('tbody tr').forEach((tr,i)=>tr.onclick=()=>inspect(shown[i]));
  }
  function lanes(d) {
    const max=d?.max_concurrent_requests;
    if (!Number.isInteger(max)||max<1) {put('count','—');put('max','—');put('summary','Capacity unavailable');el('lanes').replaceChildren();return;}
    const live=(d?.active_lanes||[]).filter(l=>l.status!=='completed' && l.slot);
    const decoding=live.filter(l=>l.status==='decoding').length;
    put('count',d?live.length:'—');put('max',d?max:'—');
    put('summary',d?[`${decoding} decoding`,live.length>decoding?`${live.length-decoding} prefill`:'',`${max-live.length} idle`].filter(Boolean).join(' · '):'Unavailable');
    el('lanes').innerHTML=Array.from({length:Math.min(256,max)},(_,i)=>{
      const lane=live.find(l=>l.slot===i+1);
      const label=lane?`Request #${lane.id} · ${lane.status}`:d?'Idle':'Unavailable';
      const bars=[6,13,9,18,23,16,12,20,14,8,12,5].map((h,j)=>`M${2+j*4} ${13-(lane?h:3)/2}v${lane?h:3}`).join('');
      return `<div title="${escapeHtml(label)}" class="${lane?'busy':''} ${lane?.status==='prefilling'?'prefill':''}">${String(i+1).padStart(2,'0')}<svg viewBox="0 0 48 26" aria-hidden="true"><path d="${bars}"/></svg></div>`;
    }).join('');
  }
  function render(d) {
    data=d;
    if (!active()) return;
    monitorView.update(d);
    rows=d?.recent_completed||[];
    put('status',`${d?.provider||'Server'} ${d?.inventory_only?'inventory only':d?.ready?'online':d?'not ready':'offline'}`);
    el('status').className=d?.ready?'':'g-warn';
    const [model,quant]=(d?.model||'Server details').split('/').pop().split(':');
    const short=model.replace(/-A\d+B-GGUF$/i,'').replace(/-(\d+B)/i,' $1');
    el('model').innerHTML=`${escapeHtml(short)}<span>${escapeHtml(quant||'')}</span>⌄`;
    el('model').title=(d?.model||'')+' · Server controls';

    if (!el('list').hidden) list();
    if (el('overview').hidden) return;
    put('speed',number(d?.batch_total_tps));
    put('ttft',number(rows.filter(r=>r.status==='completed').at(-1)?.ttft_ms));
    put('free',number(d?.gov_headroom_gb,2));
    put('pressure',d?.memory_pressure || '—');
    put('cache',Number.isFinite(d?.cache_hit_rate)?d.cache_hit_rate.toFixed(1)+'%':'—');
    const thermal=d?.thermal_state||'—';
    put('thermal',thermal[0].toUpperCase()+thermal.slice(1));
    el('thermal').className=thermal==='nominal'?'g-ok':'g-warn';
    put('queue',number(d?.sched_queued));
    lanes(d);plot();
  }
  shell.addEventListener('click',event=>{
    const target=event.target.closest('button[data-page]');
    if (target) navigate(target.dataset.page);
  });
  window.addEventListener('hashchange',()=>{if(active()) navigate(location.hash.slice(1),false);});
  el('menu').onclick=()=>menu(true);
  el('scrim').onclick=()=>{menu(false);el('menu').focus();};
  el('side').addEventListener('keydown',event=>{
    if(event.key!=='Tab'||!shell.classList.contains('open')) return;
    const items=[...el('side').querySelectorAll('button:enabled,select:enabled')].filter(e=>e.getClientRects().length);
    if(event.target===(event.shiftKey?items[0]:items.at(-1))) {
      event.preventDefault(); (event.shiftKey?items.at(-1):items[0]).focus();
    }
  });
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&shell.classList.contains('open')){menu(false);el('menu').focus();}});
  el('filter').onchange=list;
  el('window').onchange=plot;
  new ResizeObserver(plot).observe(el('plot'));
  return {layout, render, inspect};
})();
