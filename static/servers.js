// Inventory only: never infer support for benchmark/chat/control from a model name.
const serverView = (() => {
  const panel = document.getElementById('g-servers');
  let timer, generation=0;
  const size = n => Number.isFinite(n) ? `${(n/2**30).toFixed(2)} GiB` : '—';
  async function load() {
    const current=++generation;
    try {
      const response=await fetch('/api/servers',{cache:'no-store'});
      if(!response.ok) throw Error();
      const {primary:splash,ollama}=await response.json();
      if(current!==generation) return;
      const features = provider => escapeHtml((provider.capabilities || []).join(' · '));
      const models=ollama.models||[];
      panel.innerHTML=`<article class="g-panel"><div class="g-flex"><h2>${escapeHtml(splash.provider||'Primary server')}</h2><strong class="${splash.ready?'g-ok':'g-warn'}">${splash.inventory_only?'Inventory only':splash.ready?'Ready':'Unavailable'}</strong></div>
        <p>Primary · ${escapeHtml(UPSTREAM_URL)}</p><h3>${escapeHtml(splash.model||splash.inventory?.join(' · ')||'No model reported')}</h3>
        <p>${escapeHtml(splash.requests_active??'—')} active · schema ${escapeHtml(splash.schema_version??'—')}</p>
        <p>Adapter: ${features(splash)}</p>
        <button class="g-ok" data-page="details">Server details ›</button></article>
        <article class="g-panel"><div class="g-flex"><h2>Ollama</h2><strong class="${ollama.ready?'g-ok':'g-warn'}">${ollama.ready?'Online':'Unavailable'}</strong></div>
        <p>Local inventory · ${escapeHtml(ollama.upstream)} ${ollama.ready?'· v'+escapeHtml(ollama.engine_version):''}</p>
        <p>Adapter: ${features(ollama)}</p>
        ${models.map(m=>`<h3>${escapeHtml(m.name)}</h3><p>${escapeHtml(m.parameters||'')} ${escapeHtml(m.quant||'')} · ${size(m.size_bytes)} on disk</p><p>${m.loaded?'Loaded · '+size(m.vram_bytes)+' VRAM':'Not loaded'}</p>`).join('')}
        ${!models.length?`<p>${ollama.ready?'No installed models':'No response from the local service.'}</p>`:''}</article>`;
    } catch {if (current===generation) panel.textContent='Inventory unavailable. Retrying in 15 seconds.';}
  }
  function toggle(show) {
    clearInterval(timer);generation++;
    panel.hidden=!show;
    if (show) {
      panel.textContent='Reading local inventory…';
      load();timer=setInterval(load,15000);
    }
  }
  return {toggle};
})();
