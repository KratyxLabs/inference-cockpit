// Engine accounting and physical memory are separate measurements.
const memoryPanel = (() => {
  const value = n => Number.isFinite(n) && n >= 0 ? n : null;
  const size = n => value(n) === null ? '—' : `${n.toFixed(1)} GiB`;
  function parts(host, engine, local) {
    const used = value(host.used_gb), current = value(engine?.mem_current_gb);
    const unified = local && host.platform === 'darwin' && /^Apple M/.test(host.cpu || '');
    const split = unified && current !== null && used !== null && current <= used;
    return {
      system: [split ? current : null, split ? used-current : used, value(host.available_gb)],
      budget: [value(engine?.gov_charged_gb),value(engine?.gov_headroom_gb)]
    };
  }
  function gauge(title, total, values, labels, note) {
    const valid = total > 0 && values.slice(-2).every(v => v !== null);
    const bars = values.map((v,i) => v === null ? '' : `<i class="mem-${i}" style="width:${Math.min(100,v/total*100)}%"></i>`).join('');
    const key = values.map((v,i) => i===0 && v===null && values.length===3 ? '' :
      `<span><i class="mem-${i}"></i>${labels[i]} <b>${size(v)}</b></span>`).join('');
    return `<div><div class="mem-title"><strong>${title}</strong><b>${size(total)}</b></div>
      <div class="mem-bar" aria-hidden="true">${valid?bars:''}</div><div class="mem-key">${key}</div><small>${note}</small></div>`;
  }
  let host={}, fetching=false, next=0, latest=null;
  function draw() {
    const local = ['localhost','127.0.0.1','[::1]'].includes(new URL(UPSTREAM_URL).hostname);
    const {system,budget} = parts(host, latest, local);
    const estimate = host.platform==='darwin' ? 'Est. available' : 'Available';
    const systemHTML = gauge('Dashboard host RAM',host.total_gb,system,
      ['Engine est.',system[0]===null?'In use':'Other use est.',estimate],
      `Free ${size(host.free_gb)} · ${host.platform==='darwin'?'Available includes inactive pages':'Available includes reclaimable memory'}`);
    const budgetHTML = gauge('Inference budget',latest?.gov_limit_gb,budget,['Charged','Headroom'],
      `Actual ${size(latest?.mem_current_gb)} · Peak ${size(latest?.mem_peak_gb)} · KV ${size(latest?.kv_capacity_gb)}`);
    for (const [id,html] of [['g-memory',budgetHTML+systemHTML],['memory-pressure-gauge',budgetHTML],['system-memory-info',systemHTML]]) {
      const node=document.getElementById(id);
      if (node && node.dataset.rendered !== html) {node.innerHTML=html; node.dataset.rendered=html;}
    }
  }
  async function update(engine) {
    latest=engine;
    draw();
    if(fetching || Date.now()<next) return;
    fetching=true;
    try {host=await (await fetch('/api/system-memory')).json();}
    catch {host={};}
    finally {fetching=false;next=Date.now()+5000;draw();}
  }
  return {parts,update,size};
})();
if (typeof module !== 'undefined') module.exports=memoryPanel;
