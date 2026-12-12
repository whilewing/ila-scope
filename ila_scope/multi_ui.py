"""Compact source/channel UI; no embedded legacy pages or invented plots."""
from .ui_compat import UI_COMPAT_JS
from .evm_ui import CONSTELLATION_CONTROLS, CONSTELLATION_VIEW_JS

MULTI_HTML = r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ILA Scope 0.6.2 多信号</title>
<style>
:root{font:14px system-ui,sans-serif;color:#dbe5f0;background:#101821}*{box-sizing:border-box}body{margin:0;padding:14px}header{display:flex;align-items:center;gap:12px;flex-wrap:wrap}h1{font-size:20px;margin:0}h2{font-size:16px;margin:8px 0}h3{font-size:15px;margin:7px 0}button,input,select{font:inherit;border:1px solid #405267;border-radius:4px;padding:5px 7px;background:#152331;color:#e2ebf5}button{cursor:pointer;background:#254765}button:disabled{opacity:.45;cursor:wait}input[type=number]{width:94px}input[type=checkbox]{width:auto}label{display:inline-flex;align-items:center;gap:5px;margin:3px 8px 3px 0;max-width:100%}label input{max-width:100%}.wide{width:280px}details,.card,.box{border:1px solid #354657;border-radius:6px;background:#182430;padding:10px;margin:9px 0}summary{cursor:pointer;font-weight:600}.note,.identity{font-size:12px;color:#a9bed0;overflow-wrap:anywhere}.note{margin:8px 0}.error{color:#ffb7a7;white-space:pre-wrap}.ok{color:#97dca7}#message{min-height:22px;white-space:pre-wrap}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.grid>.card:only-child{grid-column:1/-1}.card{min-width:0;margin:0;container-type:inline-size}.card-content{display:grid;grid-template-columns:minmax(0,1fr) 274px;gap:8px;align-items:start}.plot-slot{min-width:0}.spur-slot{min-width:0;overflow:auto}.spur-slot table{font-size:12px;white-space:nowrap}.spur-slot th,.spur-slot td{padding:4px}.analysis-info,.warnings{font-size:12px;overflow-wrap:anywhere}.warnings{color:#ffd69a;white-space:pre-wrap}.card.paused{border-color:#b49a57}@container(max-width:540px){.card-content{grid-template-columns:minmax(0,1fr)}}.card img{width:100%;display:block;background:white;border-radius:4px}.card img[hidden]{display:none}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}th,td{padding:4px 8px;border-bottom:1px solid #354657;text-align:right}th:first-child,td:first-child{text-align:left}.empty[hidden]{display:none}.empty{min-height:100px;display:grid;place-items:center;color:#aabaca;border:1px dashed #46596a;margin:8px 0;white-space:pre-wrap}.fields{display:flex;flex-wrap:wrap;align-items:center}.channel-config input[type=text]{width:180px}.toolbar{display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin:8px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:260px;overflow:auto}#evmResult{font-size:13px}.source-config{margin-top:8px;border-top:1px solid #405267;padding-top:8px}.inlineFile{max-width:260px}a{color:#90c9ff}canvas{max-width:100%}@media(max-width:900px){.grid{grid-template-columns:minmax(0,1fr)}body{padding:8px}.wide{width:220px}}

.combo{position:relative;display:inline-flex;min-width:0;max-width:100%}.combo>input{padding-right:28px;min-width:0}.combo-toggle{position:absolute;right:1px;top:1px;bottom:1px;width:26px;padding:0;border:0;border-left:1px solid #405267}.combo-list{position:absolute;left:0;right:0;top:calc(100% + 2px);z-index:60;max-height:240px;overflow:auto;background:#182c40;border:1px solid #61778d;border-radius:4px;box-shadow:0 4px 12px #0008;min-width:180px}.combo-list[hidden]{display:none}.combo-option{display:block;width:100%;text-align:left;border:0;border-radius:0;white-space:normal;overflow-wrap:anywhere;font-size:12px}.combo-option:hover,.combo-option[aria-selected=true]{background:#376b95}.combo-empty{font-size:12px;padding:7px;display:block}.scanInfo{white-space:pre-wrap}.scan-confirm{color:#bde3ff}
#constellation[hidden]+#evmConstViewInfo{display:none}
</style>
<header><h1>ILA Scope <span id="version">v0.6.2</span> 多信号</h1><span id="address" class="note"></span></header>
<div id="note" class="note">跨 ILA 来源独立采集，帧/会话不保证同步；离线 CSV 不代表板级验证。最多 16 个通道。</div>
<div class="toolbar"><label>信号数量 <input id="count" type="number" min="1" max="16" value="1"></label><button id="resize">应用数量</button><button id="refresh">刷新全部</button><label><input id="autoRefresh" type="checkbox" checked>自动刷新</label><label>刷新间隔 ms <input id="refreshMs" type="number" min="250" max="60000" step="250" value="3000"></label><label>每来源帧数 <input id="frames" type="number" min="0" value="1"></label><button id="start">恢复采集（串行）</button><button id="stop">释放 JTAG</button><span class="note">0 = 逐来源单帧循环</span></div>
<div id="owner" class="identity"></div><div id="message" role="status"></div>
<details id="projectPanel" open><summary>工程 / 来源与信号配置</summary>
<div class="toolbar"><label>工程名 <input id="projectName" class="wide"></label><button id="addSource">添加来源</button><button id="apply">应用全部配置</button><span class="note">编辑后应用；成功前服务器配置保持原值。减少数量会保留隐藏通道。</span></div>
<div id="sources"></div><div id="channelConfigs" class="grid"></div>
<div class="toolbar"><label>新工程文件名 <input id="saveName" value="multi_preview.json"></label><button id="save">保存工程</button><a id="export" href="/api/multi/export" download="multi_project.json">导出 JSON</a><label>导入工程 JSON <input id="import" type="file" accept=".json"></label></div>
<div class="toolbar"><label>打开服务器上的工程 / 旧 Profile <input id="openPath" class="wide" placeholder=".json / .yaml 绝对路径"></label><button id="open">打开</button><span id="savedPath" class="identity"></span></div>
</details>
<div id="cards" class="grid"></div>
<details id="evmPanel" open><summary>EVM（仅一个选中通道 / 一个工作线程）</summary><div class="toolbar"><label>通道 <select id="evmChannel"></select></label><label>调制 <select id="modulation"><option value="QPSK">QPSK</option><option value="OQPSK">OQPSK</option><option value="BPSK">BPSK</option><option value="8PSK">8PSK</option><option value="PI/4-DQPSK">π/4-DQPSK</option><option value="D8PSK">D8PSK</option><option value="PI/8-D8PSK">π/8-D8PSK（实验）</option><option value="16QAM">16QAM</option><option value="32QAM">32QAM（交叉）</option><option value="32QAM-RECT">32QAM（8×4 矩形）</option><option value="64QAM">64QAM</option><option value="128QAM">128QAM（交叉）</option><option value="128QAM-RECT">128QAM（16×8 矩形）</option><option value="256QAM">256QAM</option></select></label><label>速率定义 <select id="rateMode"><option value="symbol_rate">符号率</option><option value="bandwidth">带宽</option></select></label><label>速率 Hz <input id="evmRate" type="number" value="1000000"></label><label>α <input id="alpha" type="number" step="0.05" value="0.35"></label><label>均衡 taps <select id="eq"><option>0</option><option>3</option><option>5</option><option>7</option><option>9</option><option>11</option><option>15</option><option>31</option></select></label><label><input id="dc" type="checkbox" checked>移除 DC</label><label><input id="image" type="checkbox" disabled>抑制镜像（差分）</label><button id="evmStart">分析当前选中帧</button></div><div id="evmIdentity" class="identity"></div><pre id="evmResult">请选择具有有效帧的通道。</pre><canvas id="constellation" width="520" height="300" hidden></canvas>''' + CONSTELLATION_CONTROLS + r'''</details>
<details><summary>预览说明 / 操作帮助</summary><p>先配置来源，再配置每个信号的来源与 I/Q 列和位宽。一个 ILA 的多个信号应引用同一个来源，兼容通道共用一次原始 CSV。I 与 Q 必须来自同一来源。不同 ILA 串行抓取，不保证同步。</p><p>扫描是显式操作；初始不会扫描或采集。采集设置包括深度、触发及存储条件；条件采集仍要求硬件支持 Capture Basic。抽取 auto 使用实测保持长度。平均是不同帧的线性功率平均（1–400），不将主信号归一化为 0 dBFS。</p><p>选择离线模式后，可填服务器 CSV 路径或上传真实导出的 CSV；深度必须与完整 CSV 行数一致。测试使用的合成 CSV 仅是软件夹具。EVM 切换通道不触发采集，旧选择的结果会被丢弃。工程 JSON 与旧单通道 YAML 分开保存，旧文件不会自动迁移写回。</p><p>此版本为 0.6.2，最多 16 个通道。Windows 原生构建、实际 Vivado/JTAG 与板卡行为仍需独立验证。</p></details>
<script>
''' + UI_COMPAT_JS + CONSTELLATION_VIEW_JS + r'''
'use strict';
let config=null,draft=null,busy=false,polling=false,epoch=0,evmEpoch=0,evmJob=null,frames=new Map(),scanChoices=new Map(),viewDrafts=new Map(),displayStates=new Map(),refreshTimer=null;
const el=id=>document.getElementById(id), esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const active=()=>config.project.channels.slice(0,config.project.active_count);
function message(text,error=false){el('message').textContent=text;el('message').className=error?'error':'ok'}
async function req(path,data){const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),path==='scan'?310000:30000);try{const response=await fetch('/api/multi/'+path,{...(data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}),signal:controller.signal});let result;try{result=await response.json()}catch{throw Error('响应无法解析，正在核对服务器状态')}if(path==='scan'&&result.scan)return result;if(!response.ok||result.ok===false)throw Error(result.error||JSON.stringify(result));return result}finally{clearTimeout(timer)}}

function setBusy(on){busy=on;document.querySelectorAll('button,input,select').forEach(b=>b.disabled=on)}
async function action(fn){if(busy)return;setBusy(true);try{await fn()}catch(e){message(e.message,true);try{const r=await req('config');if(config&&r.generation!==config.generation){adopt(r);message(e.message+'；服务器配置已更新，已重新读回，请核对。',true)}}catch{message(e.message+'；状态读回失败，请重新加载页面核对。',true)}}finally{setBusy(false)}}
function input(label,value,key,type='text',extra=''){return `<label>${label} <input data-key="${key}" type="${type}" value="${esc(value)}" ${extra}></label>`}
function select(label,value,key,items){return `<label>${label} <select data-key="${key}">${items.map(([v,t])=>`<option value="${esc(v)}" ${v===value?'selected':''}>${esc(t)}</option>`).join('')}</select></label>`}
function setPath(o,path,v){const keys=path.split('.');keys.slice(0,-1).forEach(k=>{if(!o[k])o[k]={};o=o[k]});o[keys.at(-1)]=v}
function bindFields(node,obj){node.querySelectorAll('[data-key]').forEach(n=>n.oninput=()=>{let v=n.type==='checkbox'?n.checked:n.type==='number'?(n.value===''?NaN:Number(n.value)):n.value;if(n.dataset.key==='decimation'&&v!=='auto')v=Number(v);setPath(obj,n.dataset.key,v)})}
function sourceFields(s){return `<label><input data-key="setup_required" type="checkbox" ${s.setup_required?'checked':''}>未配置（阻止采集）</label>`+input('名称',s.name,'name')+select('模式',s.mode,'mode',[['live','实时 ILA'],['offline','离线 CSV']])+input('hw_server',s.hw_url||'localhost:3121','hw_url')+input('板卡序列号',s.jtag_serial||'','jtag_serial')+input('器件',s.device||'','device')+input('ILA 核',s.ila_name,'ila_name')+input('LTX',s.ltx,'ltx')+input('原始行速率 Hz',s.ila_sample_rate_hz,'ila_sample_rate_hz','number','min="1"')+input('深度 / CSV 行数',s.points,'points','number','min="1"')+input('JTAG Hz (0 保持)',s.jtag_freq_hz||0,'jtag_freq_hz','number','min="0"')+select('触发',s.trigger?.mode||'immediate','trigger.mode',[['immediate','立即'],['value','探针比较']])+input('触发探针',s.trigger?.probe||'','trigger.probe')+input('触发比较',s.trigger?.value||"eq1'b1",'trigger.value')+select('存储',s.capture?.mode||'continuous','capture.mode',[['continuous','连续'],['conditional','条件 Capture Basic']])+input('存储探针',s.capture?.probe||'','capture.probe')+input('存储比较',s.capture?.value||"eq1'bR",'capture.value')+select('逻辑',s.capture?.condition||'AND','capture.condition',[['AND','AND'],['OR','OR']])+input('离线 CSV 路径',s.csv_path||'','csv_path')}

// The editable dropdown pattern follows the advanced single-channel UI: one
// text input, one toggle, exact candidates, and keyboard/manual entry.
const editableCombos=new WeakMap();let comboSerial=0;
function closeCombos(){document.querySelectorAll('.combo-list').forEach(n=>n.hidden=true);document.querySelectorAll('[role=combobox]').forEach(n=>n.setAttribute('aria-expanded','false'));}
function editable(input,items,onChoose){
 let state=editableCombos.get(input);
 if(state){state.items=items;state.onChoose=onChoose;state.list.hidden=true;input.setAttribute('aria-expanded','false');return;}
 const wrap=document.createElement('span'),toggle=document.createElement('button'),list=document.createElement('div');
 wrap.className='combo';input.parentNode.insertBefore(wrap,input);wrap.append(input);
 input.id=input.id||'multi_combo_'+(++comboSerial);input.setAttribute('role','combobox');input.setAttribute('aria-autocomplete','list');input.setAttribute('aria-expanded','false');input.autocomplete='off';
 toggle.type='button';toggle.className='combo-toggle';toggle.textContent='▾';toggle.setAttribute('aria-label','展开全部候选');toggle.title='展开全部候选（可直接手动输入）';
 list.className='combo-list';list.id=input.id+'_options';list.setAttribute('role','listbox');list.hidden=true;input.setAttribute('aria-controls',list.id);wrap.append(toggle,list);
 state={items,onChoose,list,active:-1,shown:[]};editableCombos.set(input,state);
 function choose(item){
  input.value=item.value;input.dispatchEvent(new Event('input',{bubbles:true}));input.dispatchEvent(new Event('change',{bubbles:true}));
  if(state.onChoose)state.onChoose(item);closeCombos();input.focus();
 }
 function show(filter=''){
  if(input.disabled)return;closeCombos();list.replaceChildren();state.active=-1;
  state.shown=state.items.filter(x=>!filter||x.value.toLowerCase().includes(filter.toLowerCase()));
  state.shown.forEach((item,i)=>{
   const option=document.createElement('button');option.type='button';option.className='combo-option';option.setAttribute('role','option');option.textContent=item.label||item.value;option.dataset.value=item.value;option.setAttribute('aria-selected','false');
   option.onmousedown=e=>e.preventDefault();option.onclick=()=>choose(item);list.append(option);
  });
  if(!state.shown.length){const n=document.createElement('span');n.className='combo-empty';n.textContent='暂无可靠候选，可继续手动输入；请扫描并选择核。';list.append(n);}
  list.hidden=false;input.setAttribute('aria-expanded','true');
 }
 toggle.onclick=()=>list.hidden?show():closeCombos();
 input.addEventListener('input',()=>show(input.value));
 input.addEventListener('keydown',e=>{
  if(e.key==='Escape'){closeCombos();return;}
  if(e.key==='ArrowDown'||e.key==='ArrowUp'){
   e.preventDefault();if(list.hidden)show();
   if(!state.shown.length)return;
   state.active=(state.active+(e.key==='ArrowDown'?1:-1)+state.shown.length)%state.shown.length;
   [...list.children].forEach((n,i)=>n.setAttribute('aria-selected',String(i===state.active)));
   list.children[state.active]?.scrollIntoView({block:'nearest'});
  }else if(e.key==='Enter'&&!list.hidden&&state.active>=0){e.preventDefault();choose(state.shown[state.active]);}
 });
}
document.addEventListener('click',e=>{if(!e.target.closest('.combo'))closeCombos()});
function invalidateMappings(s){for(const c of draft.channels.filter(c=>c.source_id===s.id)){c.probes.i.column='';c.probes.q.column='';}s.trigger.probe='';s.capture.probe='';}
function sourceSignature(s){return JSON.stringify([s.hw_url||'localhost:3121',s.jtag_serial||'',s.device||'',s.ltx||'']);}
function validScan(s){const r=scanChoices.get(s.id);return r&&r.generation===config.generation&&r.signature===sourceSignature(s)?r:null;}
function scanCore(s){return validScan(s)?.scan.cores.find(c=>c.name===s.ila_name);}
function wireSourceCombos(node,s){
 const r=validScan(s),cores=r?.scan.cores||[],core=scanCore(s);
 const field=key=>node.querySelector('[data-key="'+key+'"]');
 editable(field('ila_name'),cores.map(c=>({value:c.name,label:c.name+' / '+(c.depth??'?')+' 点',depth:c.depth})),item=>{
  if(Number.isInteger(item.depth)&&item.depth>0){s.points=item.depth;field('points').value=item.depth;}
  wireSourceCombos(node,s);renderChannelConfigs();
 });
 for(const key of ['trigger.probe','capture.probe'])editable(field(key),(core?.probes||[]).map(p=>({value:p.name,label:p.name+' ('+p.width+' bit)'})));
 editable(field('jtag_serial'),(r?.scan.target_choices||[]).map(t=>({value:t.serial,label:t.serial+' / '+t.target})));
 editable(field('device'),(r?.scan.fpga_devices||[]).map(d=>({value:d.name,label:d.name+' / '+d.part})));
}
function scanDiagnostics(r){
 const scan=r.scan;
 return '状态 '+scan.status+' · 实际目标 '+(scan.target||'未选定')+' · 实际器件 '+(scan.selected_device?.name||'未选定')+
  '\n'+[...(scan.errors||[]),...(scan.warnings||[]),...(scan.issues||[]),...(r.column_notes||[])].join('\n')+
  '\n'+(scan.cores||[]).map(c=>c.name+' / '+c.depth+' 点 / I/Q '+c.iq_status).join('\n');
}
function renderConfig(){
 el('projectName').value=draft.name;el('count').value=draft.active_count;el('savedPath').textContent=config.project_path||'';el('sources').innerHTML='';
 draft.sources.forEach(s=>{
  const node=document.createElement('div');node.className='source-config';node.dataset.source=s.id;
  node.innerHTML='<h3>来源 '+esc(s.id)+'</h3><div class="fields">'+sourceFields(s)+'</div><div class="toolbar"><button class="scan">扫描 ILA / 探针（当前编辑值）</button><button class="confirm-scan">使用扫描目标 / 器件</button><label>上传离线 CSV <input class="csv inlineFile" type="file" accept=".csv"></label><button class="log">日志</button><button class="remove">移除未引用来源</button></div><div class="scanInfo note"></div><details><summary>扫描诊断详情</summary><pre class="scanDiagnostics"></pre></details><pre class="logtext" hidden></pre>';
  el('sources').append(node);bindFields(node,s);wireSourceCombos(node,s);
  for(const key of ['hw_url','jtag_serial','device','ltx'])node.querySelector('[data-key="'+key+'"]').addEventListener('input',()=>{
   scanChoices.delete(s.id);invalidateMappings(s);for(const key of ['trigger.probe','capture.probe'])node.querySelector('[data-key="'+key+'"]').value='';node.querySelector('.scanInfo').textContent='来源身份 / LTX 已改变，旧候选失效，请重新扫描。';
   wireSourceCombos(node,s);renderChannelConfigs();
  });
  node.querySelector('[data-key="ila_name"]').addEventListener('input',()=>{invalidateMappings(s);node.querySelector('[data-key="trigger.probe"]').value='';node.querySelector('[data-key="capture.probe"]').value='';wireSourceCombos(node,s);renderChannelConfigs()});
  node.querySelector('.scan').onclick=()=>action(async()=>{
   message('扫描中；只读取当前编辑的来源，不应用配置或推断 Fs。');
   const r=await req('scan',{source_id:s.id,generation:config.generation,source:copyConfig(s)});
   if(!node.isConnected||r.generation!==config.generation)return;
   r.signature=sourceSignature(r.request_source);scanChoices.set(s.id,r);
   node.querySelector('.scanInfo').textContent=scanDiagnostics(r);
   node.querySelector('.scanDiagnostics').textContent=JSON.stringify(r.scan,null,2);
   wireSourceCombos(node,s);renderChannelConfigs();message('扫描结束；核、I/Q 和时基请明确选择后应用。',!r.ok);
  });
  node.querySelector('.confirm-scan').onclick=()=>{
   if(busy)return;const r=validScan(s),scan=r?.scan;
   if(!scan?.target||!scan.selected_device?.name)return message('扫描尚未选定实际目标 / 器件，请选择串号和器件后重新扫描。',true);
   // Explicitly confirmed transcript identity; never infer from dropdown order.
   s.jtag_serial=scan.target.split('/').at(-1);s.device=scan.selected_device.name;
   node.querySelector('[data-key="jtag_serial"]').value=s.jtag_serial;node.querySelector('[data-key="device"]').value=s.device;
   r.signature=sourceSignature(s);wireSourceCombos(node,s);renderChannelConfigs();
   node.querySelector('.scanInfo').textContent=scanDiagnostics(r)+'\n已填入实际扫描身份（尚未应用配置）。';
  };
  node.querySelector('.csv').onchange=e=>action(async()=>{const f=e.target.files[0];if(!f)return;const r=await req('offline',{source_id:s.id,generation:config.generation,content:await f.text()});adopt(r);message('已明确载入离线 CSV');await refreshAll()});
  node.querySelector('.log').onclick=()=>action(async()=>{const r=await req('log?source_id='+s.id);node.querySelector('.logtext').hidden=false;node.querySelector('.logtext').textContent=r.text});
  node.querySelector('.remove').onclick=()=>{if(draft.channels.some(c=>c.source_id===s.id))return message('来源仍被通道引用（包括隐藏通道）。',true);draft.sources=draft.sources.filter(x=>x.id!==s.id);renderConfig()};
 });
 renderChannelConfigs();
}
function renderChannelConfigs(){
 el('channelConfigs').innerHTML='';
 draft.channels.slice(0,draft.active_count).forEach((c,index)=>{
  const node=document.createElement('div');node.className='channel-config box';node.dataset.channel=c.id;
  node.innerHTML='<h3>信号 '+(index+1)+' · '+esc(c.id)+'</h3>'+input('名称',c.name,'name')+select('来源',c.source_id,'source_id',draft.sources.map(s=>[s.id,s.name+' / '+s.id]))+
   input('I 列',c.probes.i.column,'probes.i.column')+input('Q 列',c.probes.q.column,'probes.q.column')+
   input('I 位宽',c.probes.i.bits,'probes.i.bits','number','min="1" max="32"')+input('Q 位宽',c.probes.q.bits,'probes.q.bits','number','min="1" max="32"')+input('抽取 auto / 整数',c.decimation,'decimation');
  el('channelConfigs').append(node);bindFields(node,c);
  node.querySelector('[data-key="source_id"]').addEventListener('input',renderChannelConfigs);
  const source=draft.sources.find(s=>s.id===c.source_id),r=source&&validScan(source),core=source&&scanCore(source);
  const choices=r?.column_choices[source.ila_name]||[];
  for(const key of ['i','q'])editable(node.querySelector('[data-key="probes.'+key+'.column"]'),choices.map(x=>({...x,label:x.value+' ('+x.bits+' bit)'})),item=>{
   c.probes[key].bits=item.bits;node.querySelector('[data-key="probes.'+key+'.bits"]').value=item.bits;
  });
  if(core){
   const note=document.createElement('div');note.className='note';
   note.textContent='扫描 I/Q 状态：'+core.iq_status+'；完整列名和位宽取自可靠 LTX / CSV 参考，不自动选择配对。';node.append(note);
  }
 });
}

function adopt(r){closeCombos();scanChoices.clear();config=r;draft=copyConfig(r.project);epoch++;evmEpoch++;evmJob=null;frames.clear();el('evmResult').textContent='选择或工程已改变，等待有效帧。';el('evmIdentity').textContent='';el('constellation').hidden=true;el('version').textContent='v'+r.app_version;el('note').textContent=r.note+' 最多 '+r.max_channels+' 个通道。';renderConfig();renderCards();el('evmChannel').innerHTML=active().map(c=>`<option value="${c.id}">${esc(c.name)} / ${esc(c.source_id)}</option>`).join('');el('evmChannel').value=r.selected_channel}
function renderCards(){displayStates.clear();el('cards').innerHTML='';active().forEach(c=>{const node=document.createElement('section');node.className='card';node.dataset.channel=c.id;node.innerHTML=`<h2>${esc(c.name)} <small class="note">${esc(c.source_id)} / ${esc(c.id)}</small></h2><div class="toolbar"><button class="pause-display" aria-pressed="false">暂停本卡显示</button><span class="display-state note">显示更新中（不控制硬件）</span></div><div class="identity"></div><div class="analysis-info"></div><div class="warnings"></div><div class="card-content"><div class="plot-slot"><div class="empty">等待当前通道有效帧</div><img hidden alt="${esc(c.name)} 频谱与波形"></div><div class="spur-slot"><table><thead><tr><th>Name</th><th>Freq(MHz)</th><th>dBFS</th><th>dBc</th></tr></thead><tbody></tbody></table></div></div><details><summary>本信号分析 / 显示控制</summary><div class="fields">${input('杂散数',c.num_spurs,'spurs','number','min="0" max="100"')}${select('平均',c.average.enabled?'1':'0','avg',[['0','关'],['1','线性功率平均']])}${input('窗口帧数',c.average.window,'avgWindow','number','min="1" max="400"')}${select('频谱 Y',c.display?.y_scale||'auto','yscale',[['auto','自动'],['manual','手动']])}${input('Y min',c.display?.y_min_dbfs??-160,'ymin','number')}${input('Y max',c.display?.y_max_dbfs??10,'ymax','number')}${input('时间起点 μs',viewDrafts.get(c.id)?.time_start_us??'','time_start_us','number')}${input('终点 μs',viewDrafts.get(c.id)?.time_end_us??'','time_end_us','number')}${input('波形 Y min',viewDrafts.get(c.id)?.waveform_y_min??'','waveform_y_min','number')}${input('Y max',viewDrafts.get(c.id)?.waveform_y_max??'','waveform_y_max','number')}</div><div class="toolbar"><button class="controls">应用本信号分析</button><button class="view">重绘坐标</button><button class="clear">清空平均</button><button class="health">自检</button><button class="measure">游标测量</button></div>${select('游标','normal','markerKind',[['normal','单点'],['delta','差值'],['noise','噪声带宽']])}${input('频率 / 起点 Hz',0,'markerA','number')}${input('参考 / 终点 Hz',100000,'markerB','number')}<pre class="measurement" hidden></pre><pre class="healthtext" hidden></pre></details>`;el('cards').append(node);displayStates.set(c.id,{paused:false,revision:0});
node.querySelector('.pause-display').onclick=()=>{
 const d=displayStates.get(c.id);d.paused=!d.paused;d.revision++;
 node.classList.toggle('paused',d.paused);
 node.querySelector('.pause-display').textContent=d.paused?'恢复本卡显示':'暂停本卡显示';
 node.querySelector('.pause-display').setAttribute('aria-pressed',String(d.paused));
 node.querySelector('.display-state').textContent=d.paused?'显示已暂停，保留同一帧图/表；硬件与其他卡不受影响':'显示更新中（不控制硬件）';
 if(!d.paused)refreshCard(c,node,epoch);
};
const v=k=>node.querySelector(`[data-key="${k}"]`).value;node.querySelectorAll('[data-key]').forEach(n=>n.oninput=()=>{const d=draft.channels.find(x=>x.id===c.id);d.num_spurs=Number(v('spurs'));d.average={enabled:v('avg')==='1',window:Number(v('avgWindow'))};d.display={y_scale:v('yscale'),y_min_dbfs:Number(v('ymin')),y_max_dbfs:Number(v('ymax'))};const local=viewDrafts.get(c.id)||{};local[n.dataset.key]=n.value;viewDrafts.set(c.id,local)});node.querySelector('.controls').onclick=()=>action(async()=>{const p=copyConfig(config.project),ch=p.channels.find(x=>x.id===c.id);ch.num_spurs=Number(v('spurs'));ch.average={enabled:v('avg')==='1',window:Number(v('avgWindow'))};ch.display={y_scale:v('yscale'),y_min_dbfs:Number(v('ymin')),y_max_dbfs:Number(v('ymax'))};adopt(await req('config',{project:p,generation:config.generation}));await refreshAll()});node.querySelector('.view').onclick=()=>action(()=>refreshCard(c,node,epoch,true));node.querySelector('.clear').onclick=()=>action(async()=>{await req('average/clear',{channel_id:c.id,generation:config.generation});await refreshCard(c,node,epoch)});node.querySelector('.measure').onclick=()=>action(async()=>{const s=frames.get(c.id);if(!s)throw Error('等待有效帧');const kind=v('markerKind'),data={channel_id:c.id,generation:config.generation,frame_token:s.frame_token,kind};if(kind==='noise'){data.f_start_hz=Number(v('markerA'));data.f_stop_hz=Number(v('markerB'))}else{data.frequency_hz=Number(v('markerA'));if(kind==='delta')data.reference_frequency_hz=Number(v('markerB'))}const r=await req('measurements',data);if(r.frame_token!==s.frame_token)return;node.querySelector('.measurement').hidden=false;node.querySelector('.measurement').textContent=JSON.stringify(r,null,2)});node.querySelector('.health').onclick=()=>action(async()=>{const r=await req('health?channel_id='+c.id);node.querySelector('.healthtext').hidden=false;node.querySelector('.healthtext').textContent=JSON.stringify(r.report,null,2)})})}
function identity(s){return `${s.offline?'离线':'实时'} · 来源 ${s.source_id} · 通道 ${s.channel_id} · 会话 ${s.capture_session_id} · 帧 ${s.source_frame_id} · 配置 ${s.config_id} · ${s.csv_age_s.toFixed(1)} s ${s.csv_stale?'（旧数据）':''} · ${s.jtag?.last_error||s.jtag?.release_error||''}`}

async function refreshCard(c,node,e,replot=false){
 const display=displayStates.get(c.id);
 if(!display||display.paused)return;
 const revision=++display.revision;
 const current=()=>epoch===e&&node.isConnected&&displayStates.get(c.id)===display&&!display.paused&&display.revision===revision;
 try{
  const s=replot?frames.get(c.id):await req('status?channel_id='+c.id);
  if(!current())return;
  if(!s)throw Error('等待有效帧');
  if(s.channel_id!==c.id)throw Error('通道身份不一致');
  if(s.generation!==config.generation){
   const r=await req('config');if(current()){adopt(r);message('服务器工程已变化，已读回当前配置。')}return;
  }
  const q=new URLSearchParams({channel_id:c.id,generation:s.generation,frame_token:s.frame_token});
  node.querySelectorAll('[data-key]').forEach(n=>{
   if(['yscale','ymin','ymax','time_start_us','time_end_us','waveform_y_min','waveform_y_max'].includes(n.dataset.key)&&n.value!=='')q.set(n.dataset.key,n.value);
  });
  const v=await req('view?'+q);
  if(!current())return;
  if(['channel_id','source_id','config_id','source_frame_id','frame_token','generation'].some(k=>v[k]!==s[k]))throw Error('图与表的帧身份不一致');
  const image=new Image();image.src=v.png_url;await image.decode();
  if(!current())return;
  // One synchronous DOM commit: image/table/interpretation/identity always change together.
  const plot=node.querySelector('img');plot.src=image.src;plot.hidden=false;
  node.querySelector('.empty').hidden=true;
  node.querySelector('.identity').textContent=identity(s);
  node.querySelector('.analysis-info').textContent='Fs '+(s.analysis_fs_hz/1e6).toFixed(6)+' MSPS · D='+s.decimation+' · N='+s.sample_count+' · 原始 '+s.raw_rows+' 行';
  node.querySelector('.warnings').textContent=(s.warnings||[]).join('\n');
  node.querySelector('tbody').innerHTML=s.markers.map(m=>'<tr><td>'+esc(m.name)+'</td><td>'+m.freq_mhz.toFixed(6)+'</td><td>'+m.power_dbc.toFixed(2)+'</td><td>'+m.power_db_rel.toFixed(2)+'</td></tr>').join('');
  for(const part of [node,plot,node.querySelector('table')]){
   part.dataset.frameToken=s.frame_token;part.dataset.sourceFrameId=s.source_frame_id;part.dataset.generation=String(s.generation);
  }
  frames.set(c.id,s);
 }catch(err){
  if(!current())return;
  frames.delete(c.id);node.querySelector('img').hidden=true;node.querySelector('tbody').innerHTML='';
  node.querySelector('.identity').textContent='';node.querySelector('.analysis-info').textContent='';node.querySelector('.warnings').textContent='';
  node.querySelector('.empty').hidden=false;node.querySelector('.empty').textContent=err.message;
  for(const part of [node,node.querySelector('img'),node.querySelector('table')]){
   delete part.dataset.frameToken;delete part.dataset.sourceFrameId;delete part.dataset.generation;
  }
 }
}

async function refreshAll(){if(!config||polling)return;polling=true;const e=epoch;try{for(const c of active()){if(epoch!==e)break;const n=[...el('cards').children].find(n=>n.dataset.channel===c.id);if(n)await refreshCard(c,n,e)}const r=await req('owner');el('owner').textContent=`采集 ${r.busy?'运行中':'空闲'} · ${r.current_source||''} ${r.scanning?'扫描中':''} ${r.error||''}`;}catch(err){message(err.message,true)}finally{polling=false}}
el('projectName').oninput=()=>draft.name=el('projectName').value;
el('apply').onclick=()=>action(async()=>{adopt(await req('config',{project:draft,generation:config.generation}));message('配置已应用');await refreshAll()});
el('resize').onclick=()=>action(async()=>{const count=Number(el('count').value);if(!Number.isInteger(count)||count<1||count>16)throw Error('数量范围 1–16');let p=copyConfig(draft);while(p.channels.length<count){const n=p.channels.length+1,c=copyConfig(p.channels[0]);c.id=draftId('channel');c.name='信号 '+n;c.probes.i.column='';c.probes.q.column='';p.channels.push(c)}p.active_count=count;adopt(await req('config',{project:p,generation:config.generation}));message('数量已应用，隐藏配置已保留');await refreshAll()});
el('addSource').onclick=()=>{if(busy)return;if(draft.sources.length>=16)return message('最多 16 个来源',true);const s=copyConfig(draft.sources[0]);s.id=draftId('source');s.name='新来源';s.setup_required=true;s.ila_name='请指定不同的ILA';s.mode='live';s.csv_path='';draft.sources.push(s);renderConfig()};
el('refresh').onclick=()=>action(refreshAll);el('start').onclick=()=>action(async()=>{await req('capture/start',{generation:config.generation,n:Number(el('frames').value)});evmEpoch++;evmJob=null;el('evmResult').textContent='新采集会话，等待选中通道的有效帧。';el('evmIdentity').textContent='';el('constellation').hidden=true;message('串行采集已启动');await refreshAll()});el('stop').onclick=()=>action(async()=>{const r=await req('capture/stop',{generation:config.generation});message(r.error||'已请求释放；所有权以进程树确认结果为准');await refreshAll()});
el('save').onclick=()=>action(async()=>{const r=await req('save',{generation:config.generation,filename:el('saveName').value});config.project_path=r.project_path;el('savedPath').textContent=r.project_path;message('已原子保存服务器活动配置（未应用的编辑不写入）')});
el('open').onclick=()=>action(async()=>{adopt(await req('open',{generation:config.generation,path:el('openPath').value}));await refreshAll()});el('import').onchange=e=>action(async()=>{const f=e.target.files[0];if(f){adopt(await req('config',{generation:config.generation,project:JSON.parse(await f.text())}));await refreshAll()}});
el('evmChannel').onchange=()=>action(async()=>{const id=el('evmChannel').value;evmEpoch++;evmJob=null;el('evmResult').textContent='选择已改变，旧结果已清除。';el('evmIdentity').textContent='';el('constellation').hidden=true;try{const r=await req('select',{generation:config.generation,channel_id:id});config.selected_channel=r.selected_channel;config.selection_generation=r.selection_generation}catch(e){el('evmChannel').value=config.selected_channel;throw e}});
function drawConstellation(r){const canvas=el('constellation'),points=r.constellation_i?.map((x,i)=>[x,r.constellation_q[i]])||r.constellation||r.scatter||r.points;if(!Array.isArray(points)||!points.length)return;const ctx=canvas.getContext('2d');ctx.fillStyle='#101821';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.fillStyle='#73caff';const bound=Math.max(1,...points.flat().map(x=>Math.abs(Number(x))));const scale=Math.min(canvas.width,canvas.height)*.44/bound;for(const p of points){if(Array.isArray(p)&&p.length===2){ctx.fillRect(canvas.width/2+Number(p[0])*scale,canvas.height/2-Number(p[1])*scale,2,2)}}ctx.fillStyle='#ff877f';(r.reference_i||[]).forEach((x,i)=>{const px=canvas.width/2+x*scale,py=canvas.height/2-r.reference_q[i]*scale;ctx.fillRect(px-3,py,7,1);ctx.fillRect(px,py-3,1,7)});canvas.hidden=false}
el('modulation').addEventListener('input',()=>{if(['PI/4-DQPSK','D8PSK','PI/8-D8PSK'].includes(el('modulation').value)){el('eq').value='0';el('dc').checked=false;}el('image').checked=false;el('image').disabled=!['PI/4-DQPSK','D8PSK','PI/8-D8PSK'].includes(el('modulation').value);});
el('evmStart').onclick=()=>action(async()=>{const id=config.selected_channel,s=frames.get(id),e=evmEpoch;if(!s||s.generation!==config.generation)throw Error('选中通道没有有效帧，请先刷新');el('evmResult').textContent='分析中…';el('constellation').hidden=true;const r=await req('evm/start',{channel_id:id,generation:config.generation,selection_generation:config.selection_generation,frame_token:s.frame_token,modulation:el('modulation').value,rate_mode:el('rateMode').value,rate_hz:el('evmRate').value,alpha:el('alpha').value,eq_taps:el('eq').value,remove_dc:el('dc').checked?'1':'0',remove_image:el('image').checked?'1':'0'});if(e!==evmEpoch)return;evmJob=r.job_id;el('evmIdentity').textContent=identity(s);const timer=setInterval(async()=>{if(e!==evmEpoch||evmJob!==r.job_id){clearInterval(timer);return}try{const job=await req('evm/status?job_id='+r.job_id);if(e!==evmEpoch)return;if(job.state!=='RUNNING'){clearInterval(timer);el('evmResult').textContent=job.state==='DONE'?JSON.stringify(Object.fromEntries(Object.entries(job.result).filter(([k])=>!['constellation_i','constellation_q','reference_i','reference_q','error_pct_first','symbol_constellation'].includes(k))),null,2):job.error;if(job.result)displayConstellation(job.result,drawConstellation,()=>!el('constellation').hidden)}}catch(err){clearInterval(timer);if(e===evmEpoch)el('evmResult').textContent=err.message}},350)});
el('address').textContent=location.origin;
req('config').then(r=>{adopt(r);refreshAll()}).catch(e=>message(e.message,true));scheduleRefresh();
function scheduleRefresh(){
 clearInterval(refreshTimer);refreshTimer=null;
 const ms=Number(el('refreshMs').value);
 if(!Number.isInteger(ms)||ms<250||ms>60000){message('刷新间隔须为 250–60000 ms',true);return;}
 if(el('autoRefresh').checked)refreshTimer=setInterval(()=>{if(!busy)refreshAll()},ms);
}
el('autoRefresh').onchange=scheduleRefresh;el('refreshMs').onchange=scheduleRefresh;
</script></html>'''
