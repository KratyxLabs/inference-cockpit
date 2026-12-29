const lab = (() => {
  const rows = run => [...run.results, ...run.batch_results];
  const byId = id => document.getElementById(id);
  const fmt = (n, decimals=1) => Number.isFinite(n) ? n.toFixed(decimals) : '—';
  function advice(run) {
    const first = run.results[0];
    if (!first?.wall_tps) return null;
    const trials = rows(run).filter(r=>r.prompt_length===first.prompt_length && r.wall_tps>0);
    if (trials.length < 2) return null;
    const peak = Math.max(...trials.map(r=>r.wall_tps));
    return Math.min(...trials.filter(r=>r.wall_tps>=peak*.95).map(r=>r.batch_size||1));
  }
  function compare(run, base, row) {
    if (!base || !row.wall_tps || (run.config.trials||1)!==(base.config.trials||1) || ['generation_length','context_profile','warmup_mode'].some(k=>run.config[k]!==base.config[k])) return null;
    const match = rows(base).find(r=>r.prompt_length===row.prompt_length && (r.batch_size||1)===(row.batch_size||1));
    return match?.wall_tps ? (row.wall_tps-match.wall_tps)*100/match.wall_tps : null;
  }
  function csv(run) {
    const fields=['prompt_length','generation_length','batch_size','wall_tps','per_request_tps','scaling','ttft_ms','avg_ttft_ms','e2e_latency_s','min_latency_s','max_latency_s','pp_tps','gen_tps','tg_tps','wall_stddev','p95_elapsed_s','failed'];
    return [fields.join(','),...rows(run).map(r=>fields.map(k=>r[k]??(k==='batch_size'?1:'')).join(','))].join('\r\n');
  }
  const presets={
    'Quick check':[[1024],64,[],'code_python'],
    'Multi-agent':[[1024],128,[2,4,8],'code_python'],
    'Long context':[[8192,32768,65536],128,[],'novel_en'],
    'Coding':[[1024,4096,8192],256,[],'code_python']
  };
  function mount() {
    const presetsBox=byId('lab-presets');
    for (const [label,[lengths,size,batches,context]] of Object.entries(presets)) {
      const btn=document.createElement('button');
      btn.textContent=label;
      btn.onclick=()=>{
        benchSelectedLengths=new Set(lengths);
        benchSelectedBatchSizes=new Set(batches);
        byId('bench-gen-length').value=String(size);
        byId('bench-context').value=context;
        initBenchView();
      };
      presetsBox.append(btn);
    }
    load();
  }
  let runs=[];
  async function load() {
    const panel=byId('lab-history');
    if (!panel) return;
    try {
      const response=await fetch('/api/bench/history',{cache:'no-store'});
      if(!response.ok) throw Error();
      runs=await response.json();
      panel.innerHTML='<div class="lab-line"><h2>Run history</h2><button id="lab-reload">Refresh</button></div>';
      byId('lab-reload').onclick=load;
      if (!runs.length) {
        panel.insertAdjacentHTML('beforeend','<p>Run a benchmark to save a baseline on this machine.</p>');
        return;
      }
      const options=runs.map((r,i)=>`<option value="${i}">${escapeHtml(new Date(r.created*1000).toLocaleString())} · ${escapeHtml(r.model.split('/').pop())} · ${r.status==='completed'?'':'failed · '}${escapeHtml(r.bench_id.slice(-5))}</option>`).join('');
      panel.insertAdjacentHTML('beforeend',`<div class="lab-line"><label>Run <select class="dash-select" id="lab-run">${options}</select></label><label>Compare to <select class="dash-select" id="lab-base"><option value="">None</option>${options}</select></label></div><div id="lab-data"></div><div class="lab-line"><button id="lab-json">Save JSON</button><button id="lab-csv">Save CSV</button></div>`);
      if(runs.length>1) byId('lab-base').value='1';
      byId('lab-run').onchange=draw;
      byId('lab-base').onchange=draw;
      byId('lab-json').onclick=()=>download('json');
      byId('lab-csv').onclick=()=>download('csv');
      draw();
    } catch {panel.textContent='Could not load saved runs. Reopen Benchmarks to retry.';}
  }
  function draw() {
    const run=runs[byId('lab-run').value], base=runs[byId('lab-base').value];
    const best=advice(run);
    const c=run.config;
    const table=rows(run).map(row=>{
      const delta=compare(run,base,row);
      const label=delta===null?'—':`${delta>0?'+':''}${fmt(delta)}%`;
      const warn=delta!==null && delta<=-10 && run.model===base.model;
      return `<tr><td>${row.prompt_length??'—'}</td><td>${row.batch_size||1}</td><td>${row.failed?'Failed':fmt(row.wall_tps)}</td><td>${delta===null?'—':fmt(row.wall_tps/(1+delta/100))}</td><td class="${warn?'lab-alert':''}">${label}${warn?' · check regression':''}</td><td>${fmt(row.avg_ttft_ms??row.ttft_ms)}</td><td>${fmt(row.e2e_latency_s,3)}</td><td>${fmt(row.wall_stddev)}</td><td>${fmt(row.p95_elapsed_s,3)}</td></tr>`;
    }).join('');
    byId('lab-data').innerHTML=`<p>${c.trials>1?`Median of ${c.trials} trials`:'Single trial'} · ${escapeHtml(c.context_profile)} · up to ${c.generation_length} output tokens · ${escapeHtml(c.warmup_mode)} warmup · ${escapeHtml(run.status)}</p>
      ${best?`<p><strong>Try concurrency ${best}</strong> at ${run.results[0].prompt_length} tokens. Smallest tested batch within 5% of peak wall throughput for this run.</p>`:''}
      <div style="overflow-x:auto"><table><thead><tr><th>Prompt</th><th>Batch</th><th>Wall tok/s</th><th>Baseline</th><th>Change</th><th>TTFT ms</th><th>Elapsed s</th><th>Wall σ</th><th>p95 elapsed s</th></tr></thead><tbody>${table}</tbody></table></div>
      <p>Only matching trial counts, lengths, profile, batch and warmup are compared. A drop of 10% or more on the same model is a signal to retest.</p>`;
  }
  function download(type) {
    const run=runs[byId('lab-run').value];
    const link=document.createElement('a');
    link.href=URL.createObjectURL(new Blob([type==='csv'?csv(run):JSON.stringify(run,null,2)],{type:type==='csv'?'text/csv':'application/json'}));
    link.download=run.bench_id+'.'+type;
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),5000);
  }
  return {mount,load,fmt,compare,advice,csv};
})();
if(typeof module!=='undefined' && module.exports) module.exports=lab;
