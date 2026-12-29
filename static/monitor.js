const monitorView = (() => {
  function diagnose(data, memory, backlog) {
    if (!data) return ['Connection lost. Waiting for telemetry.'];
    if(data.inventory_only) return ['Inventory only. See Models for available models.'];
    const alerts=[];
    if(data.storage_error) alerts.push('Telemetry storage failed. Live data only.');
    if(data.ready===false) alerts.push('Server not ready');
    if(memory>0 && Number.isFinite(data.gov_headroom_gb) && data.gov_headroom_gb<memory)
      alerts.push(`Inference budget remaining: ${data.gov_headroom_gb>0 && data.gov_headroom_gb<0.01?'<0.01':data.gov_headroom_gb.toFixed(2)} GB · below ${memory} GB`);
    if(backlog>0 && data.sched_queued>=backlog) alerts.push(`${data.sched_queued} requests queued`);
    if(['serious','critical'].includes(data.thermal_state)) alerts.push(`Thermal state: ${data.thermal_state}`);
    return alerts;
  }
  const settings = [['memory','Memory headroom below (GB)',1,0.1],['queue','Queued requests at or above',2,1]];
  const value = ([name,label,fallback]) => Number(localStorage.getItem('alert-'+name)??fallback);
  let latest;
  function update(data) {
    latest=data;
    const alert=document.getElementById('g-alert');
    const text=diagnose(data,...settings.map(value)).join('   /   ');
    if(alert.textContent!==text) alert.textContent=text;
    alert.hidden=!text || (document.body.dataset.page==='trends' && data?.ready && !data.storage_error && !['serious','critical'].includes(data.thermal_state));
  }
  function configure() {
    const root=document.getElementById('settings-content');
    if (!root || document.getElementById('alert-settings')) return;
    const box=document.createElement('section');
    box.id='alert-settings';box.className='card';
    box.innerHTML='<div class="card-header">Graphite alerts</div><div class="card-body"><p>In-dashboard warnings for this browser. Set a threshold to zero to disable it.</p></div>';
    settings.forEach(setting=>{
      const [name,label,,step]=setting;
      const row=document.createElement('label');row.className='g-flex';row.style.marginTop='14px';row.textContent=label;
      const input=document.createElement('input');
      Object.assign(input,{type:'number',min:0,max:100000,step,value:value(setting),required:true});
      input.style.cssText='width:100px;padding:9px;border-radius:7px;background:rgb(var(--neutral-50));border:1px solid rgb(var(--neutral-200));color:inherit';
      input.onchange=()=>{
        if (!input.reportValidity()) return;
        localStorage.setItem('alert-'+name,input.value);update(latest);
      };
      row.append(input);box.lastChild.append(row);
    });
    root.append(box);
  }
  return {diagnose,update,configure};
})();
if(typeof module!=='undefined' && module.exports) module.exports=monitorView;
