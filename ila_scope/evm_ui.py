"""Local EVM subpage assets. No remote dependencies or automatic acquisition."""
EVM_CSS = r"""
.page-tabs{display:flex;gap:6px;margin:0 0 12px;border-bottom:1px solid #d7c8aa;padding-bottom:8px}
.page-tabs button[aria-selected=true]{background:#e1edf5;border-color:#809fb6;color:#174e80;font-weight:600}
.evm-grid{display:grid;grid-template-columns:minmax(0,760px) minmax(250px,320px);gap:18px;align-items:start}
.evm-chart{width:100%;height:auto;display:block;border:1px solid #e3d7c2;border-radius:5px;margin:8px 0 14px}
.evm-grid th{text-align:left}.evm-grid td{font-variant-numeric:tabular-nums}.evm-grid table{width:100%}
#evmResultInfo,#evmInputInfo,#evmNotes{line-height:1.65;overflow-wrap:anywhere;white-space:pre-wrap}
#evmMsg{margin:10px 0;min-height:18px}#evmLiveStatus,#evmTiming{line-height:1.65;overflow-wrap:anywhere;white-space:pre-wrap;margin:6px 0}#evmAdvanced{margin-top:12px}#evmRate{width:125px}
@media(max-width:850px){.evm-grid{grid-template-columns:1fr}.evm-grid table{max-width:450px}}
"""

CONSTELLATION_CONTROLS = """<div id="evmConstViewInfo" class="meta">
<span id="evmConstTitle">星座图</span>
<label id="evmConstChoice" style="display:none">视图 <select id="evmConstView">
<option value="symbol">符号星座（8 点）</option><option value="differential">差分星座（4 点）</option>
</select></label></div>"""

CONSTELLATION_VIEW_JS = r"""
function displayConstellation(result, draw, visible){
  var view=el('evmConstView'), choice=el('evmConstChoice'), title=el('evmConstTitle');
  var symbol=result.symbol_constellation;
  var differential=result.constellation_domain==='differential';
  function render(){
    var useSymbol=symbol&&view&&view.value==='symbol';
    draw(useSymbol?Object.assign({},result,symbol):result);
    if(title)title.textContent=useSymbol?'符号星座（差分前）':differential?'差分星座（相邻符号）':'符号星座';
  }
  if(view){
    if(!symbol||choice.style.display==='none')view.value='symbol';
    if(symbol){
      view.options[0].textContent='符号星座（'+symbol.reference_i.length+' 点）';
      view.options[1].textContent='差分星座（'+result.reference_i.length+' 点）';
    }
    choice.style.display=symbol?'':'none';
    view.onchange=symbol?function(){if(!visible||visible())render();}:null;
  }
  render();
}
"""

EVM_HTML = r"""
<section id="evmPage" role="tabpanel" aria-labelledby="evmTab" hidden>
<section class="panel">
<h2>调制分析 / EVM</h2>
<div class="controls" role="group" aria-label="客户调制参数">
<label>调制 <select id="evmMod"><option value="QPSK">QPSK</option><option value="OQPSK">OQPSK</option><option value="BPSK">BPSK</option><option value="8PSK">8PSK</option><option value="PI/4-DQPSK">π/4-DQPSK</option><option value="D8PSK">D8PSK</option><option value="PI/8-D8PSK">π/8-D8PSK（实验）</option><option value="16QAM">16QAM</option><option value="32QAM">32QAM（交叉）</option><option value="32QAM-RECT">32QAM（8×4 矩形）</option><option value="64QAM">64QAM</option><option value="128QAM">128QAM（交叉）</option><option value="128QAM-RECT">128QAM（16×8 矩形）</option><option value="256QAM">256QAM</option></select></label>
<label>输入方式 <select id="evmRateMode"><option value="symbol_rate">符号率 Rs</option><option value="bandwidth">占用带宽 B（双边）</option></select></label>
<label><span id="evmRateLabel">符号率 Rs</span> <input id="evmRate" type="number" step="any" min="0" placeholder="请填写"><span id="evmRateUnit">Msym/s</span></label>
<label>RRC 滚降 α <input id="evmAlpha" class="number" type="number" step="any" min="0" max="1" placeholder="0–1"></label>
<label>当前帧有效 Fs <input id="evmFs" class="number" readonly aria-label="EVM 当前帧有效采样率"> MSPS</label>
</div>
<p class="help">32/128QAM 请明确选择交叉或矩形参考，不能靠点数推断几何。OQPSK 的 Rs 为每路 I/Q 符号率，Q 错开半个符号，不是串行比特率。</p>
<p id="evmPreview" class="help">请填写符号率或双边占用带宽及滚降系数；B = Rs × (1 + α)。</p>
<div class="controls" role="group" aria-label="EVM 更新方式"><label>更新方式 <select id="evmUpdateMode"><option value="auto" selected>自动（跟随新帧）</option><option value="manual">手动</option></select></label>
<button id="evmRun" type="button" disabled>分析当前帧</button><button id="evmPreset" type="button">载入历史示例参数</button><span class="meta">离线 DSP 分析，只读取已显示的帧，不启动或停止采集 / 扫描。</span></div>
<div id="evmLiveStatus" class="meta" role="status" aria-live="polite"></div>
<div id="evmTiming" class="meta" role="status">计算耗时：—；显示间隔：不可用（样本不足）；设置的刷新间隔：—</div>
<p class="help">自动：EVM 页显示、全局自动刷新开启、显示未冻结 / 未锁定、参数有效且配置已确认时，对<b>最新已显示的新帧</b>做整帧分析；同一时间只算一帧，计算期间到来的新帧不排队，完成后直接取最新一帧（所以结果可能滞后若干帧，页面会标出）。手动 / 冻结 / 锁定时仍可点“分析当前帧”。离开 EVM 页、冻结、锁定、关闭全局自动刷新或切到手动，会作废当时正在计算的<b>自动</b>任务（哪怕在它结束前又恢复了）；改参数、改抽取 D 或换 Profile 会作废所有在途任务（含手动）。手动“分析当前帧”不受冻结 / 锁定 / 页签影响；新帧本身、频谱平均和杂散数不会作废任务，同配置的滞后结果仍会发布并标出滞后。被作废的后台任务不会被取消，页面等它结束后才对最新帧重新分析。</p>
<details id="evmAdvanced"><summary>高级设置：均衡 / DC / 镜像</summary><div class="controls">
<label>LS 均衡抽头 <input id="evmEq" class="number" type="number" min="0" max="31" step="1" value="7">（0 关闭；其余为 3–31 奇数）</label>
<label><input id="evmDc" type="checkbox" checked> 解调前去 DC</label><label><input id="evmImage" type="checkbox" disabled> 抑制 I/Q 镜像（仅差分调制）</label></div>
<p class="help">均衡前 / 后 EVM 同时报告；去 DC 仅影响本次解调，不修改原始 CSV 或频谱。差分模式启用任一补偿后，前半帧估参、后半帧评分。正式校准前后比较须固定处理设置。</p></details>
<div id="evmInputInfo" class="meta">尚无可分析的帧。先完成现有 I/Q 配置并载入数据。</div>
<div id="evmMsg" class="meta" role="status" aria-live="polite">尚未进行 EVM 分析。</div>
<p class="help">首版输入 Fs/Rs 支持 2–64，双边占用带宽须小于有效 Fs；需要至少约 700 个符号的数据；不筛选最佳窗口。</p>
</section>
<section id="evmResults" class="panel" hidden>
<h2>测量结果 · 当前帧快照</h2>
<div class="evm-grid"><div>
""" + CONSTELLATION_CONTROLS + r"""
<div class="meta">蓝色实测，红色理想参考点</div>
<canvas id="evmConst" class="evm-chart" width="640" height="560" role="img" aria-label="实测符号与理想参考点星座图"></canvas>
<div class="meta">逐符号误差（前 4096 个有效符号，参考理想星座平均功率）</div>
<canvas id="evmError" class="evm-chart" width="640" height="220" role="img" aria-label="逐符号归一化误差百分比"></canvas>
</div><div><table><thead><tr><th>指标</th><th>结果</th></tr></thead><tbody id="evmRows"></tbody></table>
<p id="evmResultInfo" class="meta"></p><div id="evmNotes" class="help"></div>
</div></div>
</section>
</section>
"""

EVM_JS = CONSTELLATION_VIEW_JS + r"""
var evmBusy=false,evmEpoch=0,evmOwner=0,evmCommitted=null,evmRequests=new Set(),evmRateModeLast='symbol_rate';
var EVM_POLL_MS=200,EVM_DEADLINE_MS=900000,EVM_BACKOFF_MS=[1500,3000,6000];
// evmRun: the job this page is driving. evmDrain: a backend job this page started but stopped
// waiting for; the backend keeps computing it (AbortController cannot cancel it), so nothing new
// is started until it is terminal. evmLastKey: input+settings last published or failed, so an
// unchanged frame is never recomputed and a failure is never retried in a loop.
var evmRun=null,evmDrain=null,evmDrainRequests=new Set(),evmLastKey=null,evmBackoffTimer=null,evmBackoffStep=0,evmKickTimer=null,evmEditTimer=null;
// evmGateGen counts every transition that closes the automatic gate; an automatic job that was
// running across one is stale for good, even if the state is restored before it finishes.
var evmGateGen=0,evmDecimSeen=null;
var evmStat={starts:0,published:0,discarded:0,errors:0,busy:0},evmAccepted=[],evmNote='',evmLast=null;
function evmAuto(){return el('evmUpdateMode').value==='auto';}
function evmSleep(ms){return new Promise(function(resolve){setTimeout(resolve,ms);});}
function evmEvent(type,extra){telemetryPush('evmEvents',Object.assign({type:type},extra||{}));}
function evmTransition(why){
  evmGateGen++;
  if(evmRun&&evmRun.trigger==='auto')evmEvent('transition',{reason:why,job_id:evmRun.jobId});
}
function selectPage(name){
  var evm=name==='evm';
  if(!evm&&!el('evmPage').hidden)evmTransition('离开 EVM 页');el('scopePage').hidden=evm;el('evmPage').hidden=!evm;
  el('scopeTab').setAttribute('aria-selected',String(!evm));el('evmTab').setAttribute('aria-selected',String(evm));
  el('scopeTab').tabIndex=evm?-1:0;el('evmTab').tabIndex=evm?0:-1;
  updateEvmFrame();
}
['scopeTab','evmTab'].forEach(function(id){
  el(id).addEventListener('click',function(){selectPage(id==='evmTab'?'evm':'scope');});
  el(id).addEventListener('keydown',function(e){
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
    e.preventDefault();var evm=e.key==='End'||(e.key!=='Home'&&id==='scopeTab');
    selectPage(evm?'evm':'scope');el(evm?'evmTab':'scopeTab').focus();
  });
});
function evmNumber(id,label){
  var node=el(id),raw=node.value.trim();
  if(node.validity.badInput||raw===''||!DECIMAL.test(raw)||!Number.isFinite(Number(raw)))throw new Error('请填写有效的'+label);
  return Number(raw);
}
function evmValues(){
  var rate=evmNumber('evmRate','符号率 / 带宽'),alpha=evmNumber('evmAlpha','滚降系数 α'),eq=evmNumber('evmEq','均衡抽头数');
  if(!(rate>0))throw new Error('符号率 / 带宽必须大于 0');
  if(alpha<0||alpha>1)throw new Error('滚降系数 α 必须在 0 到 1 之间');
  if(!Number.isInteger(eq)||!(eq===0||(eq>=3&&eq<=31&&eq%2===1)))throw new Error('均衡抽头为 0 或 3–31 的奇数');
  var mode=el('evmRateMode').value,rs=mode==='bandwidth'?rate/(1+alpha):rate,bw=rs*(1+alpha);
  if(!Number.isFinite(rs)||!Number.isFinite(bw)||!Number.isFinite(rate*1e6))throw new Error('速率换算超出范围');
  return {modulation:el('evmMod').value,rate_mode:mode,rate_hz:String(rate*1e6),alpha:String(alpha),eq_taps:String(eq),remove_dc:el('evmDc').checked?'1':'0',remove_image:['PI/4-DQPSK','D8PSK','PI/8-D8PSK'].includes(el('evmMod').value)&&el('evmImage').checked?'1':'0',rs_m:rs,bw_m:bw};
}
function updateEvmPreview(){
  try{var p=evmValues();message('evmPreview','Rs = '+Number(p.rs_m.toPrecision(10))+' Msym/s · B = '+Number(p.bw_m.toPrecision(10))+' MHz（双边）· α = '+p.alpha+' · EQ '+(p.eq_taps==='0'?'关闭':p.eq_taps+' taps')+' · '+(p.remove_dc==='1'?'去 DC':'保留 DC'));}
  catch(e){message('evmPreview',e.message+'；B = Rs × (1 + α)。');}
}
// Everything one analysis needs, validated against the frame that is on screen right now.
function evmPrepare(){
  var data=evmValues();
  var normalDecim=evmDecimNormal();if(normalDecim!==null)evmDecimSeen=normalDecim;
  if(!committed||configStale||profileBusy||profileUnknown)throw new Error('请先载入当前配置的有效帧');
  var f=committed.metadata.frame,fs=f.analysis_fs_hz;
  if(data.bw_m*1e6>=fs)throw new Error('双边占用带宽必须小于当前帧有效 Fs');
  var sps=fs/(data.rs_m*1e6),ns=f.sample_count/sps;
  if(sps<2||sps>64)throw new Error('V0.4 输入 Fs/Rs 支持 2–64');
  if(ns<700||ns>262144)throw new Error('数据长度需覆盖约 700–262144 个符号，请调整采集深度');
  return {token:committed.frameToken,sourceId:committed.sourceId||committed.frameToken,seq:committed.frameSeq||0,fs:fs,n:f.sample_count,data:data,dec:el('decim').value.trim()};
}
function evmKeyOf(ctx){var d=ctx.data;return [ctx.sourceId,ctx.fs,ctx.n,d.modulation,d.rate_mode,d.rate_hz,d.alpha,d.eq_taps,d.remove_dc,d.remove_image].join('|');}
// '' when the page may schedule / publish automatic results, else the reason it may not.
function evmAutoGate(){
  if(!evmAuto())return '手动模式';
  if(el('evmPage').hidden)return 'EVM 页未显示';
  if(!el('autoRefresh').checked)return '全局自动刷新已关闭（到“瞬态 / 频谱”页勾选自动刷新或点“恢复自动刷新”）';
  if(frozen)return '显示已冻结（到“瞬态 / 频谱”页点“恢复自动刷新”）';
  if(viewLocked)return '显示已锁定';
  if(!committed)return '尚无有效帧';
  if(configStale)return '分析设置已变化，等待新帧';
  if(profileBusy||profileUnknown||captureUnknown)return 'Profile / 采集状态未确认';
  return '';
}
function evmIntervals(){
  var out=[];for(var i=1;i<evmAccepted.length;i++)out.push(evmAccepted[i].t-evmAccepted[i-1].t);return out.slice(-8);
}
function evmRenderLive(){
  if(!el('evmLiveStatus'))return;
  var mode=evmAuto()?'自动（跟随新帧）':'手动',state;
  if(evmRun)state='计算中：帧 '+evmRun.ctx.sourceId.slice(0,10)+(evmRun.trigger==='manual'?'（手动）':'');
  else if(evmDrain)state='等待后台任务 '+evmDrain.jobId.slice(0,8)+' 结束后才会发起新的分析（旧任务未取消）';
  else if(evmBackoffTimer!==null)state='后台已有 EVM 任务（可能来自其他页面或尚在收尾），稍后重试';
  else{var why=evmAutoGate();state=why?(evmAuto()?'暂停：'+why:'手动：点“分析当前帧”'):'空闲，等待下一个新帧';}
  var lines=['更新方式：'+mode+' · '+state];
  if(evmLast)lines.push('最近发布：分析帧 #'+evmLast.seq+'（'+evmLast.sourceId.slice(0,10)+'）· 发布时最新已显示帧领先 '+evmLast.lag+' 帧'+(evmLast.lag>0?'（这是滞后结果，不是最新帧）':'（即最新帧）'));
  if(evmNote)lines.push(evmNote);
  lines.push('计数：启动 '+evmStat.starts+' · 发布 '+evmStat.published+' · 丢弃 '+evmStat.discarded+' · 失败 '+evmStat.errors+' · 后台忙 '+evmStat.busy);
  el('evmLiveStatus').textContent=lines.join('\n');
  var iv=evmIntervals(),ms=Math.max(250,Number(el('refreshMs').value)||1000),compute=evmLast?evmLast.computeMs:null;
  var interval=iv.length>=2?(function(){var mean=iv.reduce(function(a,b){return a+b;},0)/iv.length;return Math.round(mean)+' ms ≈ '+(1000/mean).toFixed(2)+' 次/秒（最近 '+iv.length+' 个相邻不同帧结果的平均）';})():'不可用（样本不足，需要至少 3 个已接受的不同帧结果）';
  el('evmTiming').textContent='计算耗时（服务器 DSP，最近一次）：'+(compute===null?'—':compute.toFixed(0)+' ms')+'\n显示间隔（实测，已接受的相邻不同帧结果）：'+interval+'\n设置的刷新间隔：'+ms+' ms（只控制频谱自动刷新）。EVM 状态轮询每 '+EVM_POLL_MS+' ms 读取一次任务状态，仅用于获知完成，二者都不是 EVM 更新频率。';
}
function updateEvmFrame(){
  if(!el('evmFs'))return;
  var f=committed&&committed.metadata.frame;
  el('evmFs').value=f?String(f.analysis_fs_hz/1e6):'';
  el('evmRun').disabled=evmBusy||!!evmDrain||!f||configStale||profileBusy||profileUnknown;
  ['evmMod','evmRateMode','evmRate','evmAlpha','evmEq','evmDc','evmPreset'].forEach(function(id){el(id).disabled=false;});
  if(f)message('evmInputInfo','待分析帧 '+committed.frameToken.slice(0,12)+'（来源 '+(committed.sourceId||'').slice(0,10)+'）· '+f.sample_count+' 个有效 I/Q 样本（最新单帧，未平均）· Fs = '+(f.analysis_fs_hz/1e6)+' MSPS。'+(evmAuto()?'自动模式：新帧提交后自动分析，下方结果保持上一次成功的快照，直到新结果完整发布。':'手动模式：下方结果保持其测量快照，不随新帧自动更新。'));
  updateEvmPreview();evmRenderLive();evmKick();
}
function invalidateEvm(note){
  evmEpoch++;abortGroup(evmRequests);evmLastKey=null;
  if(evmCommitted||evmBusy)message('evmMsg',note||'配置已改变，下方是旧配置的测量快照，请重新分析。','meta frozen');
  updateEvmFrame();
}
function evmEdited(){
  if(evmBusy)invalidateEvm('参数已改变，本次结果不再发布；后台计算可能继续，结束后才会开始新的分析。');
  else if(evmCommitted)message('evmMsg','参数已修改，下方仍为上次测量结果。'+(evmAuto()?'':'请重新分析。'),'meta frozen');
  updateEvmPreview();
  // Typing is not a request: schedule once the edit settles.
  if(evmEditTimer!==null)clearTimeout(evmEditTimer);
  evmEditTimer=setTimeout(function(){evmEditTimer=null;evmCancelBackoff();evmPump();},500);
}
el('evmMod').addEventListener('input',function(){if(['PI/4-DQPSK','D8PSK','PI/8-D8PSK'].includes(el('evmMod').value)){el('evmEq').value='0';el('evmDc').checked=false;}el('evmImage').checked=false;el('evmImage').disabled=!['PI/4-DQPSK','D8PSK','PI/8-D8PSK'].includes(el('evmMod').value);});
['evmMod','evmRate','evmAlpha','evmEq','evmDc','evmImage'].forEach(function(id){el(id).addEventListener('input',evmEdited);el(id).addEventListener('change',evmEdited);});
el('evmRateMode').addEventListener('change',function(){
  var mode=el('evmRateMode').value;
  if(el('evmRate').value.trim()!==''&&el('evmAlpha').value.trim()!==''){
    try{
      var rate=evmNumber('evmRate','符号率 / 带宽'),a=evmNumber('evmAlpha','滚降系数 α');
      if(a<0||a>1)throw new Error('滚降系数无效，输入方式未改变');
      if(mode!==evmRateModeLast)el('evmRate').value=String(Number((mode==='bandwidth'?rate*(1+a):rate/(1+a)).toPrecision(12)));
    }catch(e){el('evmRateMode').value=evmRateModeLast;message('evmMsg',e.message,'meta fail');return;}
  }
  evmRateModeLast=mode;el('evmRateLabel').textContent=mode==='bandwidth'?'占用带宽 B':'符号率 Rs';el('evmRateUnit').textContent=mode==='bandwidth'?'MHz':'Msym/s';evmEdited();
});
el('evmUpdateMode').addEventListener('change',function(){if(!evmAuto())evmTransition('更新方式改为手动');evmCancelBackoff();updateEvmFrame();});
// A real change of the analysis D (not an invalid entry, not spur / average presentation) changes what
// the input IS: every job in flight, manual ones included, is stale even if D is put back before it ends.
function evmDecimNormal(){
  var raw=el('decim').value.trim();
  if(raw.toLowerCase()==='auto')return 'auto';
  return /^[0-9]+$/.test(raw)&&Number(raw)>=1?String(Number(raw)):null;
}
evmDecimSeen=evmDecimNormal();
el('decim').addEventListener('change',function(){
  var now=evmDecimNormal();
  if(now===null)return;
  if(evmDecimSeen!==null&&now!==evmDecimSeen)invalidateEvm('抽取 D 已改变：正在计算的旧输入结果不再发布；后台任务结束后才会分析新输入。');
  evmDecimSeen=now;
});
el('refreshMs').addEventListener('change',evmRenderLive);
el('evmPreset').addEventListener('click',function(){
  el('evmRateMode').value='symbol_rate';evmRateModeLast='symbol_rate';el('evmRateLabel').textContent='符号率 Rs';el('evmRateUnit').textContent='Msym/s';
  el('evmRate').value='15.36';el('evmAlpha').value='0.35';el('evmEq').value='7';el('evmDc').checked=true;evmEdited();
  message('evmMsg','已载入历史示例：Rs=15.36 Msym/s、α=0.35、EQ7、去 DC。请按实际波形核对；未改变采样率或硬件。');
});
function evmFormat(value){return String(Number(value.toPrecision(10)));}
function evmScale(r){
  var ref=0,observed=0;
  function extent(xs,ys){
    if(!Array.isArray(xs)||!Array.isArray(ys)||!xs.length||xs.length!==ys.length)throw new Error('星座坐标无效');
    var m=0;for(var k=0;k<xs.length;k++){if(typeof xs[k]!=='number'||typeof ys[k]!=='number'||!Number.isFinite(xs[k])||!Number.isFinite(ys[k]))throw new Error('星座坐标非有限值');m=Math.max(m,Math.abs(xs[k]),Math.abs(ys[k]));}return m;
  }
  ref=extent(r.reference_i,r.reference_q);observed=extent(r.constellation_i,r.constellation_q);
  var limit=Math.max(1.6,ref*1.15,observed*1.05);
  if(!Number.isFinite(limit))throw new Error('星座显示范围超出支持范围');
  return limit;
}
function evmAxes(canvas,ymax,error){
  var c=canvas.getContext('2d'),w=canvas.width,h=canvas.height;
  c.clearRect(0,0,w,h);c.fillStyle='#fffdf8';c.fillRect(0,0,w,h);c.font='12px system-ui';c.lineWidth=1;
  var box=error?{x:54,y:18,w:w-76,h:h-58}:{x:72,y:18,w:Math.min(w-110,h-72),h:Math.min(w-110,h-72)};
  for(var k=0;k<=4;k++){
    var u=k/4;c.strokeStyle='#e3d7c2';c.beginPath();c.moveTo(box.x+u*box.w,box.y);c.lineTo(box.x+u*box.w,box.y+box.h);c.moveTo(box.x,box.y+u*box.h);c.lineTo(box.x+box.w,box.y+u*box.h);c.stroke();
    c.fillStyle='#686052';c.textAlign='right';c.fillText(error?(ymax*(1-u)).toFixed(1):evmFormat(ymax*(1-2*u)),box.x-8,box.y+u*box.h+4);
    if(!error){c.textAlign='center';c.fillText(evmFormat(ymax*(2*u-1)),box.x+u*box.w,box.y+box.h+20);}
  }
  c.fillStyle='#29271f';c.textAlign='left';c.fillText(error?'Error (%)':'Q',12,12);c.textAlign='right';c.fillText(error?'Symbol index':'I',box.x+box.w,box.y+box.h+39);
  return {c:c,b:box};
}
function drawEvm(r){
  var lim=evmScale(r),axes=evmAxes(el('evmConst'),lim,false),c=axes.c,b=axes.b;
  var px=function(x){return b.x+(x/lim+1)*b.w/2;},py=function(y){return b.y+(1-y/lim)*b.h/2;};
  c.save();c.beginPath();c.rect(b.x,b.y,b.w,b.h);c.clip();c.fillStyle='#1f5f8b';c.globalAlpha=.45;
  for(var k=0;k<r.constellation_i.length;k++)c.fillRect(px(r.constellation_i[k])-1,py(r.constellation_q[k])-1,2,2);
  c.globalAlpha=1;c.strokeStyle='#a83a33';c.lineWidth=1.1;
  for(var j=0;j<r.reference_i.length;j++){var x=px(r.reference_i[j]),y=py(r.reference_q[j]);c.beginPath();c.moveTo(x-3,y);c.lineTo(x+3,y);c.moveTo(x,y-3);c.lineTo(x,y+3);c.stroke();}
  c.restore();
  var errors=r.error_pct_first,max=Math.max(1,Math.ceil(Math.max.apply(null,errors)*1.1));axes=evmAxes(el('evmError'),max,true);c=axes.c;b=axes.b;
  c.strokeStyle='#1f5f8b';c.lineWidth=.8;c.beginPath();
  for(var i=0;i<errors.length;i++){var xx=b.x+i*b.w/Math.max(1,errors.length-1),yy=b.y+(1-errors[i]/max)*b.h;if(i)c.lineTo(xx,yy);else c.moveTo(xx,yy);}c.stroke();
  c.fillStyle='#686052';c.textAlign='left';c.fillText('0',b.x,b.y+b.h+18);c.textAlign='right';c.fillText(String(errors.length-1),b.x+b.w,b.y+b.h+18);
}
// Validates the whole result against the request, then draws and swaps the readouts in one go;
// any throw leaves the previous constellation / curve / numbers exactly as they were.
function publishEvm(job,ctx,lag){
  var r=job.result;
  if(job.job_id!==ctx.job||job.metadata.frame_token!==ctx.token||r.input_fs_hz!==ctx.fs||r.input_samples!==ctx.n)throw new Error('EVM 结果与请求的帧 / 采样率不一致，已丢弃');
  if(job.metadata.source_frame_id!==ctx.sourceId)throw new Error('EVM 结果的来源帧标识与请求不一致，已丢弃');
  if(JSON.stringify(job.settings)!==JSON.stringify(ctx.settings)||JSON.stringify(r.settings)!==JSON.stringify(ctx.settings))throw new Error('EVM 结果参数不一致，已丢弃');
  ['evm_pct','evm_pre_eq_pct','mer_db','cfo_hz'].forEach(function(k){if(typeof r[k]!=='number'||!Number.isFinite(r[k]))throw new Error('EVM 指标无效，保留上次结果');});
  if(!(r.nsym>0)||!Array.isArray(r.constellation_i)||r.constellation_i.length!==r.constellation_q.length||!r.constellation_i.length||!Array.isArray(r.error_pct_first)||!r.error_pct_first.length)throw new Error('EVM 图形数据无效');
  if(r.mag_error_rms_pct!==undefined||r.phase_error_rms_deg!==undefined){
    if(typeof r.mag_error_rms_pct!=='number'||!Number.isFinite(r.mag_error_rms_pct)||r.mag_error_rms_pct<0||!Number.isInteger(r.phase_error_valid_symbols)||r.phase_error_valid_symbols<0||r.phase_error_valid_symbols>r.nsym||r.error_measurement_stage!=='POST_CARRIER_RECOVERY_AND_SELECTED_EQ')throw new Error('幅相误差指标无效');
    if(r.phase_error_rms_deg===null){if(r.phase_error_valid_symbols===r.nsym)throw new Error('相位误差有效数矛盾');}
    else if(typeof r.phase_error_rms_deg!=='number'||!Number.isFinite(r.phase_error_rms_deg)||r.phase_error_rms_deg<0||r.phase_error_rms_deg>180||r.phase_error_valid_symbols!==r.nsym)throw new Error('相位误差指标无效');
  }
  var p=r.settings,rows=[[r.constellation_domain==='differential'?'差分域 RMS EVM':'RMS EVM',r.evm_pct.toFixed(3)+' %'],['RMS 幅度误差',typeof r.mag_error_rms_pct==='number'?r.mag_error_rms_pct.toFixed(3)+' %':'—（旧结果未提供）'],['RMS 相位误差',typeof r.phase_error_rms_deg==='number'?r.phase_error_rms_deg.toFixed(3)+' °':r.phase_error_rms_deg===null?'不可报告（含零幅度符号）':'—（旧结果未提供）'],['均衡前 EVM',r.evm_pre_eq_pct.toFixed(3)+' %'],['MER',r.mer_db.toFixed(2)+' dB'],['频偏估计',r.cfo_hz.toFixed(1)+' Hz'],[r.constellation_domain==='differential'?'有效符号对数':'有效符号数',r.nsym],[r.constellation_domain==='differential'?'差分星座占用':'星座占用',r.occupancy+' / '+r.reference_points],['输入有效 Fs',(r.input_fs_hz/1e6)+' MSPS'],['解调工作 Fs',(r.demod_fs_hz/1e6)+' MSPS'],['RRC 滤波跨度',r.rrc_span_symbols+' symbols']];
  var nodes=rows.map(function(row){var tr=document.createElement('tr');row.forEach(function(v){var td=document.createElement('td');td.textContent=String(v);tr.appendChild(td);});return tr;});
  displayConstellation(r,drawEvm);el('evmRows').replaceChildren.apply(el('evmRows'),nodes);el('evmResults').hidden=false;
  message('evmResultInfo',p.modulation+' · 帧 '+ctx.token.slice(0,12)+'（来源 '+ctx.sourceId.slice(0,10)+'，分析时为第 '+ctx.seq+' 个已显示新帧）\n测量于 '+new Date(job.finished_at*1000).toLocaleString()+(typeof job.compute_ms==='number'?' · 计算耗时 '+job.compute_ms.toFixed(0)+' ms':'')+(lag>0?'\n注意：发布时屏幕上已有 '+lag+' 个更新的帧；本结果属于较早的帧。':'')+'\nRs='+evmFormat(p.rs_hz/1e6)+' Msym/s · B='+evmFormat(p.bandwidth_hz/1e6)+' MHz（双边） · α='+p.alpha+'\nEQ='+p.eq_taps+' · '+(p.remove_dc?'去 DC':'保留 DC')+(r.constellation_domain==='differential'?' · '+(p.remove_image?'抑制镜像':'保留镜像'):'')+'\n使用当前帧 '+r.input_samples+' 个 I/Q 样本（最新单帧，未经频谱平均）；星座显示 '+r.constellation_plot_count+' 个'+(r.constellation_domain==='differential'?'差分符号对':'实测符号')+'，指标使用全部 '+r.nsym+' 个有效'+(r.constellation_domain==='differential'?'符号对':'符号')+'。\n固定符号边缘：头 '+r.trim_head_symbols+' / 尾 '+r.trim_tail_symbols+'（另已扣除 FIR 群延迟）。');
  message('evmNotes',r.warnings.join('\n')+'\n同步 / 载波恢复：'+r.timing_note);evmCommitted=job;
}
function evmCancelBackoff(){if(evmBackoffTimer!==null){clearTimeout(evmBackoffTimer);evmBackoffTimer=null;}}
function evmKick(){
  if(evmKickTimer!==null)return;
  evmKickTimer=setTimeout(function(){evmKickTimer=null;evmPump();},0);
}
function evmPump(){
  if(!el('evmUpdateMode'))return;
  evmRenderLive();
  if(evmAutoGate()!==''||evmBusy||evmDrain||evmBackoffTimer!==null)return;
  var ctx;
  try{ctx=evmPrepare();}catch(e){evmNote='暂不分析：'+e.message;evmRenderLive();return;}
  if(evmNote.indexOf('暂不分析')===0)evmNote='';
  var key=evmKeyOf(ctx);
  if(key===evmLastKey){return;}   // this exact frame + settings is already on screen (or failed): no recompute
  evmNote='';evmExecute(ctx,'auto',key);
}
function evmFail(ctx,key,text,error){
  evmStat.errors++;if(key)evmLastKey=key;
  evmNote='失败：'+text+(error&&error.message?'（'+error.message+'）':'')+'。上次成功结果保持不变；同一帧同一参数不会自动重试，下一个新帧、参数改动或“分析当前帧”会再试。';
  evmEvent('error',{source_frame_id:ctx.sourceId,message:text+(error&&error.message?' '+error.message:'')});
  message('evmMsg','EVM 分析失败或请求结果未确认：'+text+(error&&error.message?'：'+error.message:'')+'。上次结果保持不变。','meta fail');
}
function evmBeginDrain(jobId,why){
  if(!jobId||evmDrain)return;
  var drain={jobId:jobId};evmDrain=drain;evmEvent('drain_begin',{job_id:jobId,reason:why||''});
  evmDrainLoop(drain);
}
async function evmDrainLoop(drain){
  var failures=0,deadline=Date.now()+EVM_DEADLINE_MS;
  while(evmDrain===drain){
    try{
      var s=await request('/api/evm/status?job_id='+encodeURIComponent(drain.jobId),null,evmDrainRequests);
      if(s.state!=='RUNNING')break;
      failures=0;
    }catch(e){
      if(e.status===200||e.status===400||e.status===404)break;   // terminal ERROR job, expired, or a replaced Profile's job: not trackable any more
      failures++;
    }
    if(Date.now()>deadline)break;
    await evmSleep(failures?Math.min(5000,500*(1<<Math.min(failures,4))):400);
  }
  if(evmDrain===drain){evmDrain=null;evmEvent('drain_end',{job_id:drain.jobId});updateEvmFrame();}
}
// Why a finished result may NOT be shown ('' = it may). Automatic results are only for an
// automatic, visible, live, unlocked display of the very configuration they were computed for.
function evmPublishGate(trigger,ctx){
  if(el('decim').value.trim()!==ctx.dec)return '抽取 D 已改变';
  if(trigger==='auto'){
    if(ctx.gateGen!==evmGateGen)return '计算期间发生过离开 EVM 页 / 冻结 / 锁定 / 关闭自动刷新 / 改为手动（即使已恢复，旧任务也不发布）';
    var why=evmAutoGate();if(why)return why;
    var f=committed.metadata.frame;
    if(f.analysis_fs_hz!==ctx.fs||f.sample_count!==ctx.n)return '当前帧的 Fs / 点数已变化（配置不同）';
  }
  return '';
}
function evmComplete(done,ctx,key,trigger){
  var why=evmPublishGate(trigger,ctx);
  if(why){
    evmStat.discarded++;evmNote='已丢弃一个迟到的结果（'+why+'）；条件恢复后会按最新帧重新分析。';
    evmEvent('discard',{reason:why,source_frame_id:ctx.sourceId,job_id:ctx.job});return;
  }
  var lag=Math.max(0,(committed&&committed.frameSeq||ctx.seq)-ctx.seq);
  publishEvm(done,ctx,lag);
  evmLastKey=key;evmStat.published++;evmBackoffStep=0;
  evmLast={seq:ctx.seq,sourceId:ctx.sourceId,lag:lag,computeMs:typeof done.compute_ms==='number'?done.compute_ms:null};
  evmAccepted.push({t:performance.now(),sourceId:ctx.sourceId});if(evmAccepted.length>64)evmAccepted.shift();
  evmNote='';
  telemetryPush('evm',{source_frame_id:ctx.sourceId,frame_token:ctx.token,job_id:ctx.job,trigger:trigger,seq:ctx.seq,lag_frames:lag,
    compute_ms:evmLast.computeMs,evm_pct:done.result.evm_pct,input_samples:done.result.input_samples,input_fs_hz:done.result.input_fs_hz,settings:done.result.settings});
  evmEvent('publish',{source_frame_id:ctx.sourceId,lag:lag,trigger:trigger});
  message('evmMsg','分析完成；这是'+(lag>0?'较早':'最新')+'一帧的离线测量结果，不是自动合格判定。');
}
async function evmExecute(ctx,trigger,key){
  var epoch=evmEpoch,owner=++evmOwner;
  ctx.gateGen=evmGateGen;
  evmBusy=true;evmRun={owner:owner,trigger:trigger,ctx:ctx,jobId:null};evmStat.starts++;
  evmEvent('start',{trigger:trigger,source_frame_id:ctx.sourceId,seq:ctx.seq});
  updateEvmFrame();
  message('evmMsg','正在分析帧 '+ctx.token.slice(0,12)+'…首次解调可能需要数秒到数十秒；采集状态和页签仍可操作。');
  try{
    var data=ctx.data,job;
    var body=new URLSearchParams({frame_token:ctx.token,modulation:data.modulation,rate_mode:data.rate_mode,rate_hz:data.rate_hz,alpha:data.alpha,eq_taps:data.eq_taps,remove_dc:data.remove_dc,remove_image:data.remove_image});
    try{job=await request('/api/evm/start',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:body.toString()},evmRequests);}
    catch(e){
      if(epoch!==evmEpoch)return;   // outcome unknown after an invalidation: a later start meets 409 if it did start
      if(e.status===409){
        evmStat.busy++;evmEvent('busy',{source_frame_id:ctx.sourceId});
        if(trigger==='auto'){
          var wait=EVM_BACKOFF_MS[Math.min(evmBackoffStep,EVM_BACKOFF_MS.length-1)];evmBackoffStep++;
          evmNote='后台已有 EVM 任务（HTTP 409），'+(wait/1000)+' s 后重试；不会排队。';
          evmBackoffTimer=setTimeout(function(){evmBackoffTimer=null;evmKick();},wait);
        }else message('evmMsg','后台已有 EVM 任务在运行（HTTP 409），请稍后再点“分析当前帧”。','meta fail');
        return;
      }
      evmFail(ctx,key,'启动失败',e);return;
    }
    evmBackoffStep=0;ctx.job=job.job_id;ctx.settings=job.settings;evmRun.jobId=job.job_id;
    if(epoch!==evmEpoch){evmBeginDrain(job.job_id,'启动期间参数 / 配置已改变');return;}
    var deadline=Date.now()+EVM_DEADLINE_MS,failures=0;
    while(true){
      var done;
      try{done=await request('/api/evm/status?job_id='+encodeURIComponent(ctx.job),null,evmRequests);failures=0;}
      catch(e){
        // request() rejects any payload carrying "error", which is how a terminal ERROR job arrives (HTTP 200).
        var terminalError=e.status===200;
        if(epoch!==evmEpoch){
          if(terminalError){evmStat.discarded++;evmEvent('discard',{reason:'参数 / 配置已改变',source_frame_id:ctx.sourceId,job_id:ctx.job});}
          else evmBeginDrain(ctx.job,'参数 / 配置已改变');
          return;
        }
        if(terminalError){evmFail(ctx,key,'解调失败',e);return;}
        if(e.status===400||e.status===404){evmFail(ctx,key,'任务已过期或属于旧配置',e);return;}
        if(++failures>=3){evmBeginDrain(ctx.job,'状态读取反复失败');evmFail(ctx,key,'状态读取反复失败，后台任务仍在跟踪',e);return;}
        await evmSleep(600);if(epoch!==evmEpoch){evmBeginDrain(ctx.job,'参数 / 配置已改变');return;}continue;
      }
      if(done.state==='DONE'){
        if(epoch!==evmEpoch){evmStat.discarded++;evmNote='已丢弃一个旧参数 / 旧配置的结果。';evmEvent('discard',{reason:'参数 / 配置已改变',source_frame_id:ctx.sourceId,job_id:ctx.job});return;}
        evmComplete(done,ctx,key,trigger);return;
      }
      if(done.state==='ERROR'){
        if(epoch!==evmEpoch){evmStat.discarded++;evmEvent('discard',{reason:'参数 / 配置已改变',source_frame_id:ctx.sourceId,job_id:ctx.job});return;}
        evmFail(ctx,key,'解调失败',new Error(done.error||'未知错误'));return;
      }
      if(epoch!==evmEpoch){evmBeginDrain(ctx.job,'参数 / 配置已改变');return;}
      if(Date.now()>deadline){evmBeginDrain(ctx.job,'超时');evmFail(ctx,key,'分析仍未完成，未替换上次结果；后台任务可能仍在运行',null);return;}
      await evmSleep(EVM_POLL_MS);
    }
  }catch(e){evmFail(ctx,key,'结果未能发布',e);}
  finally{if(owner===evmOwner){evmBusy=false;evmRun=null;updateEvmFrame();}}
}
// Manual: one analysis of the frame on screen, usable in manual / frozen / locked / tab states.
function analyzeEvm(){
  if(evmBusy||evmDrain){message('evmMsg',evmBusy?'已有 EVM 分析正在运行，完成后再试。':'上一个后台任务仍在收尾，结束后才能再次分析。','meta fail');return Promise.resolve();}
  var ctx;
  try{ctx=evmPrepare();}catch(e){message('evmMsg',e.message+'。上次结果保持不变。','meta fail');return Promise.resolve();}
  evmCancelBackoff();
  return evmExecute(ctx,'manual',evmKeyOf(ctx));
}
function evmState(){
  return {mode:el('evmUpdateMode').value,busy:evmBusy,draining:!!evmDrain,drainJobId:evmDrain?evmDrain.jobId:null,
    runningJobId:evmRun?evmRun.jobId:null,lastKey:evmLastKey,gate:evmAutoGate(),backoff:evmBackoffTimer!==null,
    counters:Object.assign({},evmStat),epoch:evmEpoch};
}
el('evmRun').addEventListener('click',analyzeEvm);
updateEvmFrame();
"""
