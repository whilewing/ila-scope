"""Local, dependency-free ILA Scope interface. No remote assets or telemetry."""
from .version import APP_VERSION
from .evm_ui import EVM_CSS, EVM_HTML, EVM_JS

INDEX_HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>通用 ILA 频谱仪 v__ILA_APP_VERSION__</title>
<style>
*{box-sizing:border-box}body{font-family:system-ui,"Microsoft YaHei",sans-serif;margin:0;padding:14px;background:#faf7f1;color:#29271f;font-size:14px}
header{display:flex;gap:16px;align-items:baseline;flex-wrap:wrap;margin-bottom:12px}h1{font-size:21px;margin:0}h2{font-size:15px;margin:0 0 10px}
.panel{background:#fffdf8;border:1px solid #d7c8aa;border-radius:8px;padding:12px;margin-bottom:12px}.controls{display:flex;gap:9px 14px;align-items:center;flex-wrap:wrap}
.main-area{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:12px;align-items:start}.plot-container{min-width:0}.plot-container img{width:100%;height:auto;display:block}.table-container{overflow:auto}
table{border-collapse:collapse;font-variant-numeric:tabular-nums}th,td{border-bottom:1px solid #e3d7c2;padding:5px 8px;text-align:right;white-space:nowrap}.health-table{width:100%}.health-table th,.health-table td{text-align:left;white-space:normal;overflow-wrap:anywhere}.changed{outline:2px solid #c08a2e;outline-offset:1px}
.meta,.help{font-size:12px;color:#686052}.help{line-height:1.65;margin:8px 0}.warn{color:#7a4b00;background:#fff2d7;border:1px solid #d7b980;border-radius:5px;padding:8px;margin:8px 0;white-space:pre-wrap;overflow-wrap:anywhere}
.badge-ok,.ok{color:#286436}.badge-fail,.fail{color:#a12b25}.badge-warn{color:#8a5a00}.skip{color:#797368}.frozen{color:#805b16;font-weight:600}
#ht tr.ok td{color:#286436}#ht tr.fail td{color:#a12b25}#ht tr.skip td{color:#8f887a}#ht tr.warnrow td{color:#8a5a00}.manual-path{margin:6px 0 2px}.manual-path summary{font-weight:400;font-size:12px;color:#686052}
button,input,select{font:inherit;border:1px solid #b9aa8c;border-radius:5px;padding:5px 7px}button{background:#eadfc9;cursor:pointer}button:hover:not(:disabled){background:#dfcfad}button:disabled,input:disabled,select:disabled{opacity:.55;cursor:not-allowed}button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid #8a6b31;outline-offset:2px}input[readonly]{background:#f0ede6;font-variant-numeric:tabular-nums}input[type=checkbox]{accent-color:#8a6b31}label{display:inline-flex;gap:5px;align-items:center}details summary{cursor:pointer;font-weight:600;margin-bottom:8px}
.form-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:9px 16px}.form-grid label{display:flex;flex-direction:column;align-items:stretch;gap:4px}.form-grid input,.form-grid select{width:100%;min-width:0}.wide{grid-column:1/-1}.pathline{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:9px 0}.pathline input{flex:1;min-width:230px}.number{width:86px}#fsMhz{width:115px}#plotState{margin:8px 0;min-height:18px}#profmsg{white-space:pre-wrap;overflow-wrap:anywhere}#plot[hidden]{display:none}
.plot-wrap{position:relative;line-height:0}#plot{touch-action:none;user-select:none;-webkit-user-drag:none}#dragBox{position:absolute;left:0;top:0;border:1px solid #b3392f;background:rgba(179,57,47,.14);pointer-events:none}#dragBox[hidden]{display:none}#viewMsg:empty{display:none}#lockState{line-height:1.4;min-height:1.4em}
.ltx-notice{font-size:14px;line-height:1.65;color:#174e80;background:#edf6ff;border:1px solid #a8ccee;border-left:5px solid #2878b8;border-radius:5px;padding:10px 12px;margin:8px 0 12px}.iq-fields{display:grid;grid-template-columns:minmax(0,1fr) 90px minmax(0,1fr) 90px;gap:9px 16px}.combo{position:relative;display:flex;min-width:0}.combo>input{padding-right:34px}.combo-toggle{position:absolute;right:1px;top:1px;bottom:1px;width:30px;padding:0;border:0;border-left:1px solid #c7baa3;border-radius:0 4px 4px 0;color:#174e80;background:#edf3f8}.combo-list{position:absolute;left:0;right:0;top:calc(100% + 3px);z-index:50;max-height:230px;overflow:auto;background:#fffdf8;border:1px solid #839eb4;border-radius:5px;box-shadow:0 4px 12px #0002;font-weight:400}.combo-list[hidden]{display:none}.combo-option{padding:7px 9px;cursor:pointer;overflow-wrap:anywhere;line-height:1.4}.combo-option:hover,.combo-option[aria-selected=true]{background:#e0effb;color:#174e80}.combo-empty{display:block;padding:8px;color:#686052;font-size:12px}
@media(max-width:850px){.iq-fields{grid-template-columns:minmax(0,1fr) 80px}#lockState{min-height:2.8em}.main-area{grid-template-columns:1fr}.table-container{max-width:100%}body{padding:8px}}
__EVM_CSS__
</style></head><body>
<header><h1>通用 ILA 频谱仪</h1><span id="appVersion" class="meta">v__ILA_APP_VERSION__</span><span id="serverAddress" class="meta"></span><span id="healthBadge" class="meta">自检: —</span><span id="jtagBadge" class="meta">JTAG 归属: —</span></header>
<nav class="page-tabs" role="tablist" aria-label="分析页面"><button id="scopeTab" type="button" role="tab" aria-selected="true" aria-controls="scopePage">瞬态 / 频谱</button><button id="evmTab" type="button" role="tab" aria-selected="false" aria-controls="evmPage" tabindex="-1">调制分析 / EVM</button></nav>
<div id="warns" role="status" aria-live="polite"></div>
<section class="panel">
<div class="controls">
<label>分析 Fs <input id="fsMhz" readonly aria-label="自动推导的分析采样率"> MSPS</label>
<label>抽取 D <input id="decim" size="5" value="auto" title="auto = 按 CSV 实测保持长度自动定 D 与 Fs；也可填正整数"></label>
<label>杂散数 <input id="spursN" class="number" type="number" min="0" max="32" value="3"></label>
<span id="rateInfo" class="meta">原始速率尚未配置</span>
</div>
<div class="controls" style="margin-top:10px">
<label><input type="checkbox" id="autoRefresh" checked> 自动刷新</label>
<label>间隔 <input id="refreshMs" class="number" type="number" min="250" value="1000"> ms</label>
<button id="refreshBtn" type="button" onclick="go()" title="立即读取最新帧；会解除显示锁定并清除当前缩放范围">刷新一次</button>
<button id="startBtn" type="button" onclick="capStart()" title="恢复采集；同时返回最新帧（解除显示锁定、清除缩放范围）">恢复采集与刷新</button>
<label>成功帧数 <input id="nframes" class="number" type="number" min="1" value="10"></label>
<button id="captureNBtn" type="button" onclick="capN()">采 N 帧后释放</button>
<button id="stopBtn" type="button" onclick="capStop()">释放 JTAG 并冻结</button>
</div>
<div class="controls" id="avgControls" role="group" aria-label="频谱平均（线性功率滑动平均，独立于采 N 帧）" style="margin-top:10px"><strong>频谱平均</strong>
<label><input type="checkbox" id="avgEnable"> 启用</label>
<label>平均窗 M <input id="avgWindow" class="number" type="number" min="1" max="100" step="1" value="5" aria-label="频谱平均窗口 M（帧）"> 帧</label>
<button id="avgClearBtn" type="button" onclick="avgClear()" disabled>清除平均</button>
<span id="avgStatus" class="meta" role="status">平均：关闭（单帧频谱）</span></div>
<p id="avgHelp" class="help">频谱平均与“成功帧数 N”无关：对最近至多 M 个<b>不同的新帧</b>，逐 bin 取<b>线性功率</b>的算术平均，再换算为 dBFS（不是 dB 平均、不是复数 IQ 平均，也不平滑频率）。显示滞后于信号变化最多 M 帧，瞬态或间歇杂散会被稀释；平均让噪声底的估计更稳，并不降低真实噪声功率。同一个 CSV 反复轮询不重复计数；改 Profile / I/Q / 位宽 / Fs / 抽取 / FFT 点数、改 M、开关或点“清除平均”都会重新累计。上方瞬态波形和 EVM 始终使用最新一帧未平均的原始 I/Q。</p>
<p class="help">分析 Fs = Profile 中 ILA 原始采样率 ÷ 抽取 D。抽取只是选行，必须确认取样相位和 I/Q 有效性；触发不会改变采样率。采 N 帧不是平均，完成后保留最后一帧。</p>
<div id="capstat" class="meta" role="status"></div><div id="info" class="meta">等待 CSV；打开软件不会自动启动采集。</div>
</section>
<div id="scopePage" role="tabpanel" aria-labelledby="scopeTab">
<section class="panel">
<div class="controls" id="waveControls" role="group" aria-label="上方 I/Q 波形视窗（仅显示）"><strong>I/Q 波形视窗</strong>
<label>起 <input id="viewT0" class="number" inputmode="decimal" placeholder="全帧" aria-label="波形时间起点 us" disabled> us</label>
<label>止 <input id="viewT1" class="number" inputmode="decimal" placeholder="全帧" aria-label="波形时间终点 us" disabled> us</label>
<label>波形纵轴 <select id="waveYScale" disabled><option value="auto">自动</option><option value="manual">手动</option></select></label>
<label>下限 <input id="waveYMin" class="number" inputmode="decimal" aria-label="波形纵轴下限 code" disabled> code</label><label>上限 <input id="waveYMax" class="number" inputmode="decimal" aria-label="波形纵轴上限 code" disabled> code</label>
<button id="applyViewBtn" type="button" onclick="applyView()" disabled>应用视窗</button>
<button id="zoomInBtn" type="button" onclick="zoomView('in')" disabled>X 放大</button><button id="zoomOutBtn" type="button" onclick="zoomView('out')" disabled>X 缩小</button>
<button id="panLeftBtn" type="button" onclick="zoomView('left')" disabled>◀ 左移</button><button id="panRightBtn" type="button" onclick="zoomView('right')" disabled>右移 ▶</button>
<button id="restoreViewBtn" type="button" onclick="restoreView()" disabled>恢复全景</button>
<button id="lockBtn" type="button" onclick="lockDisplay()" disabled>锁定显示</button>
<button id="latestBtn" type="button" onclick="returnLatest()" title="解除显示锁定，清除当前缩放范围，重新读取最新帧">返回最新帧</button></div>
<div id="lockState" class="meta" role="status">显示跟随最新帧；缩放、拖框、改波形纵轴会锁定当前帧。锁定显示不停止采集、不释放 JTAG。</div>
<div id="viewState" class="meta" role="status"></div><div id="viewMsg" class="meta" role="status"></div>
<div class="controls" style="margin-top:8px"><label>频谱纵轴 <select id="yScale"><option value="auto">自动范围</option><option value="manual">手动范围</option></select></label>
<label>下限 <input id="yMin" class="number" type="number" value="-180" disabled> dBFS</label><label>上限 <input id="yMax" class="number" type="number" value="10" disabled> dBFS</label>
<button id="autoYBtn" type="button" onclick="resetY()">恢复自动纵轴</button></div>
<div id="plotState" class="meta" role="status">尚未载入频谱。</div>
<button id="resumeAutoBtn" type="button" onclick="resumeAuto()" hidden>恢复自动刷新</button>
<div class="main-area"><div class="plot-container"><div class="plot-wrap"><img id="plot" hidden draggable="false" alt="同一帧 I/Q 瞬态和真实 dBFS 频谱"><div id="dragBox" hidden></div></div></div>
<div class="table-container"><table><thead><tr><th>Name</th><th>Freq (MHz)</th><th>dBFS</th><th>dBc</th></tr></thead><tbody id="mt"></tbody></table></div></div>
</section>
<details class="panel" id="measurementPanel" open><summary>手动 Marker · Noise（全分辨率 FFT）</summary>
<div class="controls" role="group" aria-label="手动频谱测量">
<label>测量 <select id="measurementKind" onchange="measurementKindChanged()" disabled><option value="normal">普通 Marker</option><option value="delta">差值 Marker（M2−M1）</option><option value="noise">Noise 频带密度</option></select></label>
<span id="measurementF1Field"><label>Marker 1 <input id="measurementF1" class="number" inputmode="decimal" value="0" disabled> MHz</label></span>
<span id="measurementF2Field" hidden><label>Marker 2 <input id="measurementF2" class="number" inputmode="decimal" value="0" disabled> MHz</label></span>
<span id="measurementNoiseFields" hidden><label>频带起 <input id="noiseStart" class="number" inputmode="decimal" disabled> MHz</label> <label>止 <input id="noiseStop" class="number" inputmode="decimal" disabled> MHz（不含）</label></span>
<button id="measureBtn" type="button" onclick="measureFrame()" disabled>测量当前帧并锁定显示</button>
</div>
<p class="help">手输频率，读取最近的真实 FFT bin（不插值）；计算使用整帧全分辨率数据，不使用显示降点。dBc 参考本帧 Main 主峰 bin 的 dBFS，并非频带积分功率。测量只锁定显示，不停止采集、不释放 JTAG。读数对应下方已提交请求，不随输入框文字改变。</p>
<div id="measurementMsg" class="meta" role="status">载入有效帧后可测量。</div><div id="measurementInfo" class="meta"></div>
<div id="measurementResults" class="table-container" hidden><table id="markerMeasureTable"><thead><tr><th>Marker</th><th>实际频率 (MHz)</th><th>dBFS</th><th>dBc</th></tr></thead><tbody id="measurementRows"></tbody></table><div id="measurementDelta" class="meta" hidden></div>
<table id="noiseMeasureTable" hidden><thead><tr><th>PSD (dBFS/Hz)</th><th>PSD (dBc/Hz)</th><th>带内功率 (dBFS)</th><th>积分带宽 (Hz)</th></tr></thead><tbody id="noiseMeasureRows"></tbody></table>
<details id="noiseFormula" hidden><summary>Noise 公式与口径（仅展示，不执行）</summary><code id="noiseFormulaText" style="white-space:pre-wrap;overflow-wrap:anywhere"></code><p class="help">在线性功率域平均，使用实际 Hann 窗 ENBW；复数双边 PSD 不加单边倍增、不加对数检波修正。所选半开频带包含其中全部 bin，不自动排除载波或杂散；无校准不输出 dBm/Hz。</p></details></div>
</details>
</div>
__EVM_HTML__
<details class="panel" open><summary>自检（<span id="overall">—</span>）</summary>
<div class="controls"><button type="button" onclick="health()">重新检查</button><label><input type="checkbox" id="showSkipped"> 显示未接入项</label><span id="healthSummary" class="meta"></span></div>
<table class="health-table"><thead><tr><th>层</th><th>结果</th><th>信息</th><th>处理</th></tr></thead><tbody id="ht"></tbody></table></details>
<details class="panel" id="profilePanel"><summary>Profile 配置与文件</summary>
<div class="pathline"><label for="profilePath">当前文件</label><input id="profilePath" readonly aria-label="当前 Profile 完整路径"></div>
<div class="controls"><button id="openProfileBtn" type="button" onclick="openProfDialog()">打开 Profile…</button><button id="saveAsBtn" type="button" onclick="saveProfAsDialog()">另存为…</button><button id="saveProfileBtn" type="button" onclick="saveProf()">保存当前 Profile</button><button id="reloadProfileBtn" type="button" onclick="loadProf(false)">重新读取配置</button></div>
<details class="manual-path"><summary>手动输入路径（无法弹窗时使用）</summary>
<div class="pathline"><label for="profileTarget">路径</label><input id="profileTarget" placeholder="输入本机 YAML 完整路径，回车即打开"><button id="openPathBtn" type="button" onclick="openProf()">打开该路径</button></div>
</details>
<p class="help">“打开 Profile…”会在本机弹出文件选择框，选中后直接作为当前配置打开（不再复制到 profiles 目录）。“另存为…”弹出保存框并写入你选择的位置。改配置前请先释放 JTAG。</p>
<div class="controls" style="margin:4px 0 8px">
<button id="scanBtn" type="button">扫描硬件（只读）</button>
<span id="scanMsg" class="meta"></span>
</div>
<p id="ltxNotice" class="ltx-notice"><strong>先填写与当前 bit 配套的 LTX，再扫描 ILA 核和探针。</strong><br>请选择与板上 bit 同一次实现的 LTX 完整路径；无 LTX 时仅检查目标与器件。</p>
<pre id="scanOut" hidden style="max-height:200px;overflow:auto;border:1px solid #d7c8aa;border-radius:6px;padding:8px;font-size:12px;white-space:pre-wrap"></pre>
<div id="prof" class="form-grid">
<label>配置名<input id="f_name"></label><label>ILA 原始采样率（MSPS）<input id="f_ila_sample_rate_mhz" type="number" min="0" step="any"></label>
<label>ILA 核名（下拉 / 手填）<input id="f_ila_name"></label><label>器件（下拉 / 手填）<input id="f_device"></label>
<label class="wide">LTX 完整路径<input id="f_ltx"></label><label class="wide">Bitstream 路径（仅记录）<input id="f_bitstream"></label>
<label>JTAG 序列号（下拉 / 手填）<input id="f_jtag_serial"></label><label>每帧原始点数<input id="f_points" type="number" min="1"></label>
<label>期望 ILA 数（可空）<input id="f_expect_ila" type="number" min="0"></label><label>期望 VIO 数（可空）<input id="f_expect_vio" type="number" min="0"></label>
<div class="wide iq-fields"><label>I 列完整名称（下拉 / 手填）<input id="f_i_col"></label><label>I 位宽<input id="f_i_bits" type="number" min="1" max="32"></label>
<label>Q 列完整名称（下拉 / 手填）<input id="f_q_col"></label><label>Q 位宽<input id="f_q_bits" type="number" min="1" max="32"></label></div>
<p class="wide help">点击框内 ▾ 展开全部候选，也可直接输入。首次配置无需 CSV：I/Q 总线列名由已匹配 LTX 的真实位索引提供；采集后仍按实际 CSV 完整列名严格校验。多路 I/Q 请明确选择。</p>
<label>触发模式<select id="f_trigger_mode"><option value="immediate">立即触发</option><option value="value">条件触发</option></select></label>
<label>触发探针名称<input id="f_trigger_probe"></label>
<label>触发值<select id="f_trigger_value"><option value="eq1'bR">上升沿</option><option value="eq1'bF">下降沿</option><option value="eq1'b1">高电平</option><option value="eq1'b0">低电平</option><option value="custom">自定义（总线比较等）</option></select></label>
<label id="customTriggerLabel" hidden>自定义触发表达式<input id="f_trigger_custom" placeholder="例如 eq16'h0001"></label>
<label>采集方式<select id="f_capture_mode"><option value="continuous">一直采集（连续）</option><option value="conditional">条件采集（按条件存点）</option></select></label>
<label>采集条件探针<input id="f_capture_probe" placeholder="例如 rx1_decode_clk"></label>
<label>采集条件<select id="f_capture_value"><option value="eq1'bR">上升沿</option><option value="eq1'bF">下降沿</option><option value="eq1'b1">高电平</option><option value="eq1'b0">低电平</option><option value="eq1'bX">不限定（X）</option><option value="custom">自定义（总线比较等）</option></select></label>
<label id="customCaptureLabel" hidden>自定义采集条件表达式<input id="f_capture_custom" placeholder="例如 eq1'bR"></label>
</div><p id="triggerHelp" class="help"></p><p id="captureHelp" class="help"></p><p id="profmsg" class="meta" role="status"></p>
</details>
<script>
'use strict';
var currentProfile = null, uiEpoch = 0, timer = null, inFlight = false, controlBusy = false, profileBusy = false, captureLive = false;
var profileUnknown = false, profileReadSeq = 0, sourceGeneration = null;
var captureSeq = 0, captureStateSeq = 0, captureUnknown = false, captureReadRequests = new Set();
var requests = new Set(), mutationRequests = new Set(), viewRequests = new Set(), healthRequests = new Set(), healthSeq = 0, healthGen = 0, healthPending = 0, plotURL = null, knownAcquiring = false, frozen = false;
var committed = null, viewLocked = false, pendingView = null, configStale = false, viewDirty = false, drag = null;
var measurementSeq = 0, measurementRequests = new Set(), measurementResult = null;
var scanBusy = false, scanSeq = 0, scanController = null, scanBound = null;
// Read-only diagnostics of what the page actually committed (performance.now() based); never drives logic.
var telemetry = {spectrum: [], evm: [], evmEvents: []}, frameSeq = 0, lastSourceId = null;
function telemetryPush(kind, entry){
  var t = performance.now();
  entry.t = t; entry.wall = performance.timeOrigin + t;
  var list = telemetry[kind]; list.push(entry);
  if (list.length > 2000) list.splice(0, list.length - 2000);
  return entry;
}
function el(id){return document.getElementById(id);}
function message(id,text,kind){el(id).textContent=text;el(id).className=kind||'meta';}
function warnings(items){el('warns').replaceChildren();(items||[]).forEach(function(s){var d=document.createElement('div');d.className='warn';d.textContent=s;el('warns').appendChild(d);});}
// timeoutMs defaults to 15000; 0 means no timer (human file dialogs may stay open indefinitely).
async function request(path,options,bucket,timeoutMs){
  var group=bucket||requests,controller=new AbortController();group.add(controller);
  var timeout=timeoutMs===0?null:setTimeout(function(){controller.abort();},timeoutMs||15000);
  try{
    var response=await fetch(path,Object.assign({cache:'no-store',signal:controller.signal},options||{}));
    var d=await response.json();
    if(!response.ok||d.ok===false||d.error){var e=new Error((d.errors||[d.error||('HTTP '+response.status)]).join('\n'));e.status=response.status;e.data=d;throw e;}
    return d;
  } finally{if(timeout!==null)clearTimeout(timeout);group.delete(controller);}
}
/* POST mutations use a bucket no display/profile/health invalidation aborts. */
function post(path,data,timeoutMs){return request(path,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(data||{}).toString()},mutationRequests,timeoutMs);}
function decimIsAuto(){return String(el('decim').value).trim().toLowerCase()==='auto';}
function rateChanged(){
  // The readout describes the visible frame, not a pending form configuration.
  if(committed){
    var frame=committed.metadata.frame,shown=frame.analysis_fs_hz/1e6;
    el('fsMhz').value=String(shown);
    message('rateInfo','已显示帧 '+shown+' MSPS · '+frame.sample_count+' 样本；设置改动在新图成功后生效');
    return;
  }
  var raw=currentProfile?Number(currentProfile.ila_sample_rate_hz):0,dec=Number(el('decim').value);
  if(decimIsAuto()){el('fsMhz').value='auto';message('rateInfo',raw>0?'原始 '+(raw/1e6)+' MSPS · D=auto（按实测保持）':'原始速率尚未配置');return;}
  el('fsMhz').value=raw>0&&Number.isInteger(dec)&&dec>0?String(raw/dec/1e6):'未设置';
  message('rateInfo',raw>0?'原始 '+(raw/1e6)+' MSPS ÷ D':'原始速率尚未配置');
}
// Native number editors report '' for both empty and badInput; reject either
// before any request/epoch/lock mutation, and carry this snapshot through awaits.
// Averaging controls: an invalid window only matters while averaging is on, so a stale
// number in a disabled box can never block the live view.
function averageSettings(){
  var box=el('avgEnable'),w=el('avgWindow'),raw=w.value.trim(),m=Number(raw);
  if(!box.checked)return {enabled:false,window:null};
  if(w.validity.badInput||!/^[0-9]{1,3}$/.test(raw)||!Number.isInteger(m)||m<1||m>100)throw new Error('平均窗 M 必须是 1～100 的整数');
  return {enabled:true,window:m};
}
function analysisSettings(){
  var a=el('decim'),b=el('spursN'),ra=a.value.trim(),rb=b.value.trim();
  var dec=ra.toLowerCase()==='auto'?'auto':Number(ra),spurs=Number(rb);
  if(a.validity.badInput||ra===''||(dec!=='auto'&&(!Number.isInteger(dec)||dec<1)))throw new Error('抽取 D 必须是正整数或 auto');
  if(b.validity.badInput||rb===''||!Number.isInteger(spurs)||spurs<0||spurs>32)throw new Error('杂散数必须为 0～32 的整数');
  return {decimation:dec,spurs:spurs,avg:averageSettings()};
}
function analysisPreflight(){
  try{return analysisSettings();}
  catch(e){message('viewMsg',e.message+'。图、范围和正在进行的操作保持不变。','meta fail');return null;}
}
function analysisQuery(settings){
  var p=new URLSearchParams({decimation:String(settings.decimation),spurs:String(settings.spurs),avg:settings.avg.enabled?'1':'0',_:String(Date.now())});
  if(settings.avg.enabled)p.set('avg_window',String(settings.avg.window));
  return p;
}
// Accumulation indicator: only ever states what the committed server snapshot reports.
function avgReason(r){
  var known={'averaging started':'开始平均','window changed':'平均窗改变','cleared by user':'用户清除','Profile changed':'Profile 改变','averaging turned off':'平均曾关闭'};
  if(known[r])return known[r];
  return /^configuration changed/.test(r)?'分析配置改变（'+r.replace(/^configuration changed: /,'')+'）':r;
}
function updateAvgUI(){
  var on=el('avgEnable').checked,a=committed&&committed.averaging;
  el('avgClearBtn').disabled=!on;
  if(!on){message('avgStatus','平均：关闭（单帧频谱）');return;}
  if(!a||!a.enabled){message('avgStatus','平均：正在累计…（等待服务器返回平均快照）');return;}
  var text='平均：线性功率 '+a.count+'/'+a.window+' 帧'+(a.count<a.window?'（窗未满，按已有帧平均）':'（窗已满）');
  if(a.reset_reason&&a.count===1)text+=' · 重新累计原因：'+avgReason(a.reset_reason);
  message('avgStatus',text);
}
async function avgClear(){
  if(!el('avgEnable').checked)return;
  try{await post('/api/average/clear');}
  catch(e){message('viewMsg','清除平均失败，累计保持不变：'+e.message,'meta fail');return;}
  var follow=el('autoRefresh').checked&&!viewLocked&&!frozen;
  message('avgStatus','平均：已清除，下一次刷新从 1/'+(Number(el('avgWindow').value)||'M')+' 重新累计'+(follow?'。':'（当前显示的快照不变，直到刷新）。'));
  if(follow)return go();
}
// Number('') is 0 and a native number input in badInput state also reports '',
// so manual spectrum Y is read from the raw strings and validated, never coerced.
function spectrumSettings(){
  var s={yscale:el('yScale').value,ymin:null,ymax:null};
  if(s.yscale==='manual'){
    var a=el('yMin'),b=el('yMax'),ra=a.value.trim(),rb=b.value.trim();
    if(a.validity.badInput||b.validity.badInput||ra===''||rb==='')throw new Error('频谱纵轴下限和上限都必须填写有效的有限数值');
    if(!DECIMAL.test(ra)||!DECIMAL.test(rb))throw new Error('频谱纵轴下限和上限必须是有限的十进制数');
    var lo=Number(ra),hi=Number(rb);
    if(!Number.isFinite(lo)||!Number.isFinite(hi)||!Number.isFinite(hi-lo))throw new Error('频谱纵轴下限和上限超出可表示范围');
    if(!(lo<hi))throw new Error('频谱纵轴下限必须小于上限');
    s.ymin=lo;s.ymax=hi;
  }
  return s;
}
// Preflight for every entry point: returns a settings snapshot, or null after
// showing the error without touching epoch, lock, pending work or the committed frame.
function spectrumPreflight(){
  try{return spectrumSettings();}
  catch(e){message('viewMsg',e.message+'。图、范围和正在进行的操作保持不变。','meta fail');return null;}
}
function spectrumQuery(s){
  s=s||spectrumSettings();
  var p=new URLSearchParams({yscale:s.yscale});
  if(s.yscale==='manual'){p.set('ymin',String(s.ymin));p.set('ymax',String(s.ymax));}
  return p;
}
function setControlBusy(busy){controlBusy=busy;syncProfileButtons();}
// Start is also blocked while a Profile mutation is in flight or its outcome is unconfirmed; stop stays available.
function syncCaptureButtons(){
  ['startBtn','captureNBtn'].forEach(function(id){el(id).disabled=controlBusy||profileBusy||profileUnknown||scanBusy;});
  el('stopBtn').disabled=controlBusy;
}
// Profile mutation controls stay disabled while a mutation/dialog is in flight, its outcome is unconfirmed, or capture owns JTAG.
function syncProfileButtons(){
  ['saveProfileBtn','saveAsBtn','openProfileBtn','openPathBtn'].forEach(function(id){el(id).disabled=captureLive||controlBusy||captureUnknown||profileBusy||profileUnknown||scanBusy;});
  el('reloadProfileBtn').disabled=profileBusy;
  if(el('scanBtn'))el('scanBtn').disabled=!scanAllowed();
  syncCaptureButtons();updateMeasurementUI();
  if(typeof evmKick==='function')evmKick();
}
function renderCapture(j){
  if(!j)return;
  // Any verified state supersedes an unconfirmed one and invalidates in-flight readbacks.
  captureStateSeq++;captureUnknown=false;
  if(['STARTING','OURS','COMPLETING','STOPPING'].includes(j.state))knownAcquiring=true;
  message('jtagBadge','JTAG 归属: '+j.state,j.state==='OURS'?'badge-ok':(j.state==='IDLE'?'meta':'badge-warn'));
  captureLive=j.state!=='IDLE';syncProfileButtons();
  message('capstat','成功帧 '+(j.frames_seen||0)+(j.target_frames?' / '+j.target_frames:'')+(j.stop_reason?' · '+j.stop_reason:'')+(j.last_error?' · '+j.last_error:''));
}
function abortGroup(group){group.forEach(function(c){c.abort();});group.clear();}
function invalidateView(){uiEpoch++;cancelDrag();abortGroup(viewRequests);inFlight=false;pendingView=null;}
function invalidateAll(){invalidateView();abortGroup(requests);}
// Health has its own identity, independent of the per-frame uiEpoch: only a
// configuration change (Profile, analysis D/spurs) or freeze makes a result stale.
function invalidateHealth(){healthGen++;healthPending=0;abortGroup(healthRequests);}
function clearProjectFrame(note){
  invalidateAll();invalidateHealth();invalidateEvm(note);invalidateMeasurements(note);
  el('ht').replaceChildren();el('overall').textContent='待检查';
  message('healthBadge','自检: 待检查','badge-warn');message('healthSummary',note,'warn');
  committed=null;configStale=true;lastSourceId=null;viewLocked=false;pendingView=null;
  evmCommitted=null;evmLast=null;evmAccepted=[];el('evmResults').hidden=true;
  el('plot').hidden=true;el('plot').removeAttribute('src');
  if(plotURL)URL.revokeObjectURL(plotURL);plotURL=null;
  el('mt').replaceChildren();message('info',note,'warn');message('plotState',note,'warn');
  message('evmInputInfo',note,'warn');
  updateViewUI();updateAvgUI();
}
function freeze(reason){
  if(typeof evmTransition==='function')evmTransition('冻结');
  el('autoRefresh').checked=false;frozen=true;knownAcquiring=false;
  if(timer!==null){clearTimeout(timer);timer=null;}
  invalidateAll();invalidateHealth();
  el('resumeAutoBtn').hidden=false;
  message('plotState',reason||'已冻结：保留最后一帧，自动刷新已停止。','frozen');
}
function resumeAuto(){
  el('resumeAutoBtn').hidden=true;frozen=false;el('autoRefresh').checked=true;
  message('plotState','已恢复自动刷新。','meta');go();
}
function schedule(started){
  if(timer!==null)clearTimeout(timer);
  timer=null;
  if(el('autoRefresh').checked){
    var ms=Math.max(250,Number(el('refreshMs').value)||1000);
    // Fixed cadence like the early build: the wait counts from the tick start,
    // so a slow render does not add a full interval on top.
    var left=(typeof started==='number')?Math.max(0,ms-(Date.now()-started)):ms;
    timer=setTimeout(loop,left);
  }
}
function loop(){if(el('autoRefresh').checked&&!viewLocked&&!inFlight)refreshLive();}
function fmt(v){return String(Number(Number(v).toPrecision(7)));}
function measurementReady(){return !!committed&&!configStale&&!profileBusy&&!profileUnknown;}
function updateMeasurementUI(){
  var ready=measurementReady();
  var kind=el('measurementKind').value;
  ['measurementKind','measureBtn'].forEach(function(id){el(id).disabled=!ready;});
  el('measurementF1').disabled=!ready||kind==='noise';
  el('measurementF2').disabled=!ready||kind!=='delta';
  ['noiseStart','noiseStop'].forEach(function(id){el(id).disabled=!ready||kind!=='noise';});
}
function measurementKindChanged(){
  var kind=el('measurementKind').value;
  el('measurementF1Field').hidden=kind==='noise';el('measurementF2Field').hidden=kind!=='delta';
  el('measurementNoiseFields').hidden=kind!=='noise';updateMeasurementUI();
}
function invalidateMeasurements(note){
  measurementSeq++;abortGroup(measurementRequests);measurementResult=null;
  el('measurementResults').hidden=true;delete el('measurementResults').dataset.frameToken;
  message('measurementInfo','');message('measurementMsg',note||'当前帧尚未测量。');
}
function measurementFrequency(id,label){
  if(el(id).validity.badInput)throw new Error(label+'必须是有限数值');
  var value=parseNumber(id,label);
  if(value===null||!Number.isFinite(value*1e6))throw new Error(label+'必须填写有限的 MHz 数值');
  return value*1e6;
}
function markerMeasurementRow(marker,name){
  if(!marker||typeof marker!=='object')throw new Error('Marker 响应无效');
  var frequency=liveNumber(marker,'actual_frequency_hz','实际频率');
  var absolute=liveNumber(marker,'level_dbfs','dBFS'),relative=liveNumber(marker,'level_dbc','dBc');
  var row=document.createElement('tr');
  [name,(frequency/1e6).toFixed(9),absolute.toFixed(2),relative.toFixed(2)].forEach(function(value){
    var cell=document.createElement('td');cell.textContent=String(value);row.appendChild(cell);
  });
  return row;
}
function measurementGridPreflight(settings){
  var frame=committed.metadata.frame,n=frame.sample_count;
  // Match np.fft.fftfreq(n, d=1/Fs), including odd FFT lengths and rounding.
  var step=1/(n*(1/frame.analysis_fs_hz)),center=Math.floor(n/2);
  if(!Number.isSafeInteger(n)||n<2||!Number.isFinite(step)||!(step>0))throw new Error('当前帧的频率格点无效');
  var first=-center*step,last=(n-center-1)*step;
  if(settings.kind!=='noise'){
    var points=[[settings.frequency_hz,settings.kind==='delta'?'Marker 2':'Marker 1']];
    if(settings.kind==='delta')points.push([settings.reference_frequency_hz,'Marker 1']);
    points.forEach(function(point){
      if(point[0]<first||point[0]>last)throw new Error(point[1]+'频率超出当前帧 FFT bin 范围 ['+fmt(first/1e6)+', '+fmt(last/1e6)+'] MHz');
    });
    return;
  }
  // Use the backend's half-open selection and _EDGE_TOL, not +/-Fs/2 alone.
  var tol=1e-6*((last-first)/(n-1)),start=settings.f_start_hz,stop=settings.f_stop_hz;
  if(start<first-tol||stop>last+((last-first)/(n-1))+tol)throw new Error('Noise 频带超出当前帧频谱范围');
  var lo=0,hi=n;
  while(lo<hi){
    var mid=Math.floor((lo+hi)/2);
    if((mid-center)*step<start-tol)lo=mid+1;else hi=mid;
  }
  if(lo===n||(lo-center)*step>=stop-tol)throw new Error('Noise 频带内没有 FFT bin 中心；请扩大频带');
}
async function measureFrame(){
  if(!measurementReady()){message('measurementMsg','没有可测量的有效帧，或 Profile 尚未确认；请先载入有效帧。','meta fail');return;}
  var settings;
  try{
    var kind=el('measurementKind').value;
    if(!['normal','delta','noise'].includes(kind))throw new Error('不支持的测量类型');
    if(kind==='noise'){
      settings={kind:kind,f_start_hz:measurementFrequency('noiseStart','频带起点'),f_stop_hz:measurementFrequency('noiseStop','频带终点')};
      if(!(settings.f_start_hz<settings.f_stop_hz))throw new Error('频带起点必须小于终点');
    }else{
      settings={kind:kind,frequency_hz:measurementFrequency('measurementF1','Marker 1 频率')};
      if(kind==='delta'){settings.reference_frequency_hz=settings.frequency_hz;settings.frequency_hz=measurementFrequency('measurementF2','Marker 2 频率');}
    }
    measurementGridPreflight(settings);
  }catch(e){message('measurementMsg',e.message+'。当前读数、图和正在进行的操作保持不变。','meta fail');return;}
  // Validate first, then pin the visible frame; never stop/restart capture or fetch a new frame.
  lockDisplay();
  var token=committed.frameToken,id=++measurementSeq;
  abortGroup(measurementRequests);
  var current=function(){return id===measurementSeq&&committed&&committed.frameToken===token&&!configStale&&!profileUnknown;};
  var query=new URLSearchParams(settings);query.set('frame_token',token);
  message('measurementMsg','正在测量已锁定帧；原有读数在成功后才更新。');
  try{
    var data=await request('/api/measurements?'+query.toString(),null,measurementRequests);
    if(!current())return;
    if(data.frame_token!==token||data.kind!==settings.kind)throw new Error('测量响应不属于请求的帧或类型，已丢弃');
    var rows=[],deltaText='',noiseRow=null,details='',formula='';
    if(settings.kind==='noise'){
      var noise=data.measurement;
      if(!noise||!Number.isInteger(noise.bin_count)||noise.bin_count<1||data.window!=='hann')throw new Error('Noise 频带或窗响应无效');
      var enbw=liveNumber(noise,'enbw_hz','ENBW'),width=liveNumber(noise,'integrated_bandwidth_hz','积分带宽');
      var df=liveNumber(noise,'resolution_hz','bin 间距');
      if(!(enbw>0&&width>0&&df>0))throw new Error('Noise 带宽必须为正');
      noiseRow=document.createElement('tr');
      [liveNumber(noise,'density_dbfs_hz','dBFS/Hz').toFixed(2),liveNumber(noise,'density_dbc_hz','dBc/Hz').toFixed(2),liveNumber(noise,'band_power_dbfs','带内功率').toFixed(2),fmt(width)].forEach(function(value){
        var cell=document.createElement('td');cell.textContent=value;noiseRow.appendChild(cell);
      });
      if(!data.formulas||['density_dbfs_hz','density_dbc_hz','band_power_dbfs'].some(function(key){return typeof data.formulas[key]!=='string'||!data.formulas[key];}))throw new Error('Noise 公式说明缺失');
      formula=[data.formulas.density_dbfs_hz,data.formulas.density_dbc_hz,data.formulas.band_power_dbfs].join('\n');
      details='复数双边 PSD · 请求 ['+fmt(settings.f_start_hz/1e6)+', '+fmt(settings.f_stop_hz/1e6)+') MHz · '+noise.bin_count+' bin · Δf(bin) '+fmt(df)+' Hz · ENBW '+fmt(enbw)+' Hz · 积分带宽 '+fmt(width)+' Hz';
    }else{
      var marker=settings.kind==='delta'?data.current_marker:data.measurement;
      rows=[markerMeasurementRow(marker,settings.kind==='delta'?'M2':'M1')];
      if(settings.kind==='delta'){
        rows.unshift(markerMeasurementRow(data.reference_marker,'M1'));
        deltaText='M2−M1：Δf '+fmt(liveNumber(data.measurement,'delta_frequency_hz','差值频率'))+' Hz · ΔL '+fmt(liveNumber(data.measurement,'delta_level_db','差值电平'))+' dB';
      }
      var df=liveNumber(marker,'resolution_hz','bin 间距'),error=liveNumber(marker,'frequency_error_hz','命中误差');
      if(!(df>0)||!Number.isInteger(marker.bin_index))throw new Error('测量响应的 FFT bin 无效');
      var requested=settings.kind==='delta'?'M1 '+fmt(settings.reference_frequency_hz/1e6)+' MHz / M2 '+fmt(settings.frequency_hz/1e6)+' MHz':'请求 '+fmt(settings.frequency_hz/1e6)+' MHz';
      details=requested+' · 实际 bin '+marker.bin_index+' · Δf(bin) '+fmt(df)+' Hz · 命中误差 '+fmt(error)+' Hz';
    }
    if(!data.reference||data.reference.kind!=='main_peak_bin')throw new Error('测量参考定义无效');
    var reference=liveNumber(data.reference,'level_dbfs','主峰 bin 参考');
    var table=el('measurementRows');table.replaceChildren.apply(table,rows);
    message('measurementDelta',deltaText);el('measurementDelta').hidden=settings.kind!=='delta';
    el('markerMeasureTable').hidden=settings.kind==='noise';el('noiseMeasureTable').hidden=settings.kind!=='noise';
    el('noiseMeasureRows').replaceChildren.apply(el('noiseMeasureRows'),noiseRow?[noiseRow]:[]);
    el('noiseFormulaText').textContent=formula;el('noiseFormula').hidden=settings.kind!=='noise';
    message('measurementInfo','帧 '+token.slice(0,12)+' · '+details+' · dBc 参考 Main 主峰 bin '+reference.toFixed(2)+' dBFS');
    measurementResult=data;el('measurementResults').dataset.frameToken=token;el('measurementResults').hidden=false;
    message('measurementMsg','测量完成，当前帧已锁定；不停止采集、不释放 JTAG。','meta ok');
  }catch(e){if(current())message('measurementMsg','测量未更新，保留原有读数：'+e.message+(/expired/i.test(e.message)?'；请点“返回最新帧”后重新测量。':''),'meta fail');}
}
function validMetadata(m,token){
  var finite=function(a,n){return Array.isArray(a)&&a.length===n&&a.every(Number.isFinite);};
  var ax=m&&m.waveform_axes,f=m&&m.frame;
  return !!(m&&Number.isInteger(m.image_width)&&m.image_width>0&&Number.isInteger(m.image_height)&&m.image_height>0&&m.pixel_origin==='top-left'
    &&ax&&finite(ax.bbox_px,4)&&ax.bbox_px[2]>ax.bbox_px[0]&&ax.bbox_px[3]>ax.bbox_px[1]&&finite(ax.xlim_us,2)&&ax.xlim_us[1]>ax.xlim_us[0]&&finite(ax.ylim_code,2)&&ax.ylim_code[1]>ax.ylim_code[0]
    &&f&&Number.isInteger(f.sample_count)&&f.sample_count>0&&Number.isFinite(f.analysis_fs_hz)&&f.analysis_fs_hz>0&&finite(f.time_range_us,2)
    &&m.selection&&Number.isInteger(m.selection.selected_count)&&Number.isInteger(m.selection.displayed_count));
}
// Every read-only pipeline (live refresh or a view action) owns one epoch; any
// await may find itself superseded, so each continuation re-checks uiEpoch.
// A newer operation supersedes whatever is running: the latest action wins and
// the older pipeline's continuations all fail the epoch check.
function begin(kind){
  abortGroup(viewRequests);
  uiEpoch++;cancelDrag();inFlight=true;pendingView=null;
  return uiEpoch;
}
async function fetchView(token,range,epoch,spec){
  var p=spectrumQuery(spec);p.set('frame_token',token);
  if(range&&range.t0!=null){p.set('time_start_us',String(range.t0));p.set('time_end_us',String(range.t1));}
  if(range&&range.y0!=null){p.set('waveform_y_min',String(range.y0));p.set('waveform_y_max',String(range.y1));}
  var v=await request('/api/view?'+p.toString(),null,viewRequests);
  if(epoch!==uiEpoch)return null;
  if(v.frame_token!==token)throw new Error('视图响应不是请求的那一帧，已丢弃');
  if(typeof v.png_url!=='string'||v.png_url.indexOf('/spectrum.png?render_token=')!==0||!v.render_token)throw new Error('视图响应缺少精确的 PNG 地址');
  if(!validMetadata(v.metadata))throw new Error('视图元数据无效，无法安全映射像素');
  var controller=new AbortController();viewRequests.add(controller);
  var imageTimer=setTimeout(function(){controller.abort();},20000),next=null;
  try{
    var image=await fetch(v.png_url+'&_='+Date.now(),{cache:'no-store',signal:controller.signal});
    if(epoch!==uiEpoch)return null;
    if(!image.ok)throw new Error('频谱图加载失败：HTTP '+image.status+'（'+(image.status===400?'该帧或渲染已过期，请点“返回最新帧”':'服务器错误')+'）');
    var blob=await image.blob();
    if(epoch!==uiEpoch)return null;
    next=URL.createObjectURL(blob);
    var probe=new Image();probe.src=next;
    try{await probe.decode();}catch(e){throw new Error('频谱图解码失败');}
    if(epoch!==uiEpoch)return null;
    if(probe.naturalWidth!==v.metadata.image_width||probe.naturalHeight!==v.metadata.image_height)throw new Error('PNG 尺寸与元数据不一致，已丢弃');
    var shot={view:v,url:next,metadata:v.metadata};next=null;return shot;
  }finally{clearTimeout(imageTimer);viewRequests.delete(controller);if(next)URL.revokeObjectURL(next);}
}
function discard(shot){if(shot&&shot.url)URL.revokeObjectURL(shot.url);}
function publishPlot(shot){
  var img=el('plot'),previous=plotURL;plotURL=shot.url;
  img.src=shot.url;img.hidden=false;img.style.maxWidth=shot.metadata.image_width+'px';
  if(previous)URL.revokeObjectURL(previous);
}
function describeView(){
  if(!committed){message('viewState','');return;}
  var m=committed.metadata,a=m.waveform_axes,f=m.frame,s=m.selection;
  message('viewState','I/Q 时间 '+fmt(a.xlim_us[0])+'–'+fmt(a.xlim_us[1])+' us（整帧 0–'+fmt(f.time_range_us[1])+' us，'+f.sample_count+' 样本）· 范围内 '+s.selected_count+' 个，绘制 '+s.displayed_count+(s.minmax_reduced?'（min/max 抽稀，保留各桶极值）':'（全部真实样本）')+' · 码值 '+fmt(a.ylim_code[0])+'–'+fmt(a.ylim_code[1]));
}
function updateViewUI(){
  var ok=!!committed&&!configStale,multi=ok&&committed.metadata.frame.sample_count>1;
  ['viewT0','viewT1','zoomInBtn','zoomOutBtn','panLeftBtn','panRightBtn'].forEach(function(id){el(id).disabled=!multi;});
  ['applyViewBtn','restoreViewBtn','waveYScale'].forEach(function(id){el(id).disabled=!ok;});
  var manual=ok&&el('waveYScale').value==='manual';el('waveYMin').disabled=!manual;el('waveYMax').disabled=!manual;
  el('lockBtn').disabled=!ok||viewLocked;
  // Same font and about the same length in every state: locking in the middle of a
  // drag must not move the image under the pointer.
  var note='锁定显示不停止采集、不释放 JTAG。';
  if(viewLocked)message('lockState','显示：已锁定当前帧。点“返回最新帧”解除并清除缩放；'+note,'meta frozen');
  else if(configStale)message('lockState','显示：分析设置已变化，等新帧载入后才能缩放；'+note,'meta');
  else message('lockState','显示：跟随最新帧。缩放、拖框、改纵轴会锁定当前帧；'+note,'meta');
  if(committed&&ok&&!multi)message('viewMsg','单样本帧没有时间跨度：时间缩放、平移和拖框已禁用，可用波形纵轴和“恢复全景”。','meta');
  describeView();updateMeasurementUI();updateEvmFrame();
}
function syncInputs(force){
  if(!committed||(viewDirty&&!force))return;
  var r=committed.range,a=committed.metadata.waveform_axes;
  el('viewT0').value=r.t0==null?'':String(r.t0);el('viewT1').value=r.t1==null?'':String(r.t1);
  el('waveYScale').value=r.y0==null?'auto':'manual';
  el('waveYMin').value=r.y0==null?fmt(a.ylim_code[0]):String(r.y0);el('waveYMax').value=r.y1==null?fmt(a.ylim_code[1]):String(r.y1);
  viewDirty=false;
}
// Validates the status against the decoded shot and formats everything publishLive shows
// into detached data and nodes. It touches no live state, so any throw here leaves the
// previous picture, table, info, Fs, metadata and profile rate exactly as they were.
function liveNumber(o,key,what){
  var v=o[key];
  if(typeof v!=='number'||!Number.isFinite(v))throw new Error('状态响应的'+what+'无效（'+key+'），已丢弃该帧');
  return v;
}
// The status and the rendered view must describe the very same averaged snapshot, and it must be
// the one that was asked for; anything else is discarded whole.
function checkAveraging(d,shot,want){
  var a=d.averaging,m=shot.metadata.averaging;
  if(!a||typeof a!=='object'||!m||typeof m!=='object')throw new Error('状态或视图缺少平均信息，已丢弃该帧');
  if(want){
    if(a.enabled!==want.enabled)throw new Error('平均开关与请求不一致，已丢弃该帧');
    if(want.enabled&&a.window!==want.window)throw new Error('平均窗与请求不一致，已丢弃该帧');
  }
  if(a.enabled&&(!Number.isInteger(a.count)||a.count<1||a.count>a.window||a.method!=='linear_power_mean'))throw new Error('平均计数无效，已丢弃该帧');
  if(a.enabled!==m.enabled||a.count!==m.count||a.window!==m.window||JSON.stringify(a.source_frame_ids||[])!==JSON.stringify(m.source_frame_ids||[]))throw new Error('状态与视图不是同一个平均快照，已丢弃该帧');
}
function prepareLive(d,shot,want){
  if(!d||typeof d!=='object')throw new Error('状态响应无效，已丢弃该帧');
  checkAveraging(d,shot,want);
  var main=liveNumber(d,'main_freq_mhz','主峰频率'),fs=liveNumber(d,'fs_hz','分析 Fs');
  if(!(fs>0))throw new Error('状态响应的分析 Fs 必须为正数，已丢弃该帧');
  if(!Number.isInteger(d.sample_count)||d.sample_count<=0)throw new Error('状态响应的分析点数无效（sample_count），已丢弃该帧');
  if(!Number.isInteger(d.raw_rows)||d.raw_rows<0)throw new Error('状态响应的原始行数无效（raw_rows），已丢弃该帧');
  var fr=shot.metadata.frame;
  if(fs!==fr.analysis_fs_hz||d.sample_count!==fr.sample_count)throw new Error('状态与视图元数据的 Fs 或样本数不一致，已丢弃该帧');
  if(d.warnings!=null&&!Array.isArray(d.warnings))throw new Error('状态响应的警告列表无效（warnings），已丢弃该帧');
  var rate=null;
  if(d.ila_sample_rate_hz){
    rate=d.ila_sample_rate_hz;
    if(typeof rate!=='number'||!Number.isFinite(rate)||rate<=0)throw new Error('状态响应的原始采样率无效（ila_sample_rate_hz），已丢弃该帧');
  }
  if(d.markers!=null&&!Array.isArray(d.markers))throw new Error('状态响应的标记列表无效（markers），已丢弃该帧');
  var rows=(d.markers||[]).map(function(m,i){
    if(!m||typeof m!=='object')throw new Error('状态响应的标记 '+(i+1)+' 无效，已丢弃该帧');
    var cells=[m.name,liveNumber(m,'freq_mhz','标记 '+(i+1)+' 频率').toFixed(6),liveNumber(m,'power_dbc','标记 '+(i+1)+' dBc').toFixed(2),liveNumber(m,'power_db_rel','标记 '+(i+1)+' 相对功率').toFixed(2)];
    var tr=document.createElement('tr');
    cells.forEach(function(v){var td=document.createElement('td');td.textContent=String(v);tr.appendChild(td);});
    return tr;
  });
  var items=(d.warnings||[]).slice();
  if(d.jtag&&d.jtag.last_error)items.push('采集诊断: '+d.jtag.last_error);
  if(d.jtag&&d.jtag.state!=='OURS'&&d.jtag.stop_reason&&d.jtag.stop_reason!=='stopped_by_user'&&d.jtag.stop_reason!=='n_frames_done')items.push('采集停止('+d.jtag.stop_reason+')，请检查原始错误；不能单凭通用错误认定外部占用。');
  var t=d.stage_ms,per='';
  if(t&&t.total_ms!=null){per=' · 上帧 '+(t.total_ms/1000).toFixed(1)+' s（等触发 '+Math.round(t.wait_ms/1000)+' / 上传 '+(t.upload_ms/1000).toFixed(1)+' / 写盘 '+(t.write_ms/1000).toFixed(1)+'）';}
  if(d.jtag_freq_hz){per+=' · TCK '+(d.jtag_freq_hz/1e6).toFixed(1)+' MHz';}
  var info='main='+main.toFixed(6)+' MHz · 原始行 '+d.raw_rows+' · 分析点 '+d.sample_count+' · 分析 Fs='+(fs/1e6)+' MSPS'+(d.hold_rows>1?(' · 实测保持 '+Math.round(d.hold_rows)+' 行'):'')+' · CSV年龄 '+Number(d.csv_age_s||0).toFixed(1)+' / '+Number(d.csv_limit_s||0).toFixed(0)+' s · 刷新 '+new Date().toLocaleTimeString()+per;
  return {items:items,rate:rate,rows:rows,info:info};
}
function publishLive(d,shot,want){
  var prep=prepareLive(d,shot,want);
  if(!committed||committed.frameToken!==d.frame_token)invalidateMeasurements('新的帧已显示，请重新测量。');
  cancelDrag();
  warnings(prep.items);
  if(prep.rate&&currentProfile)currentProfile.ila_sample_rate_hz=prep.rate;
  var tb=el('mt');tb.replaceChildren.apply(tb,prep.rows);
  message('info',prep.info);
  publishPlot(shot);
  var sourceId=d.source_frame_id||d.frame_token,newSource=sourceId!==lastSourceId;
  if(newSource){lastSourceId=sourceId;frameSeq++;}
  committed={frameToken:d.frame_token,renderToken:shot.view.render_token,metadata:shot.metadata,range:{t0:null,t1:null,y0:null,y1:null},
    sourceId:sourceId,frameSeq:frameSeq,averaging:d.averaging};
  rateChanged();
  configStale=false;
  frozen=false;el('resumeAutoBtn').hidden=true;
  message('plotState',d.csv_stale?'注意：超过 '+Number(d.csv_limit_s||0).toFixed(0)+' s 没有新的成功帧，显示的是旧数据（不代表采集一定停止）。点“恢复自动刷新”可继续等待。':'已显示同一帧数据；频谱纵轴 '+(el('yScale').value==='auto'?'自动':'手动')+'，真实 dBFS 未归一化。',d.csv_stale?'frozen':'meta');
  message('viewMsg','');syncInputs(false);updateViewUI();updateAvgUI();
  telemetryPush('spectrum',{frame_token:d.frame_token,source_frame_id:sourceId,seq:frameSeq,new_source:newSource,
    avg:d.averaging&&d.averaging.enabled?{count:d.averaging.count,window:d.averaging.window}:null});
}
async function refreshLive(analysis,spec){
  // Snapshot before any mutation or await; invalid timer ticks keep the schedule.
  analysis=analysis||analysisPreflight();
  if(!analysis){schedule();return;}
  spec=spec||spectrumPreflight();
  if(!spec){schedule();return;}
  var epoch=begin('live'),started=Date.now();
  if(!epoch)return;
  // A decoded shot is owned here until publishLive returns; the visible image owns it after.
  var shot=null;
  try{
    var p=analysisQuery(analysis),gen=healthGen,d=await request('/api/status?'+p.toString(),null,viewRequests);
    if(epoch!==uiEpoch)return;
    if(d.main_freq_mhz===undefined)throw new Error('状态响应缺少主峰信息');
    if(!d.frame_token)throw new Error('状态响应缺少 frame_token，无法取得同一帧的视图');
    renderCapture(d.jtag);
    shot=await fetchView(d.frame_token,null,epoch,spec);
    if(!shot)return;
    if(epoch!==uiEpoch){discard(shot);shot=null;return;}
    publishLive(d,shot,analysis.avg);shot=null;
    if(knownAcquiring&&d.jtag&&!['STARTING','OURS','COMPLETING','STOPPING'].includes(d.jtag.state)){
      var normal=d.jtag.stop_reason==='n_frames_done';
      freeze(normal?'已完成 N 个成功帧并释放，最后一帧已冻结；不是平均。':'采集已停止，保留最后一帧；请查看采集诊断。');
    }
    // Fire-and-forget: the health panel must never delay the next frame. Start it only if the
    // health generation of this tick's query snapshot is still current (Profile reload bumps it).
    if(epoch===uiEpoch&&!frozen&&gen===healthGen)health(p,true).catch(function(){});
  }catch(e){
    // Never revoke the visible URL: a shot that already became the image is not ours to free.
    if(shot&&shot.url!==plotURL)discard(shot);
    shot=null;
    if(epoch!==uiEpoch)return;
    if(e.data&&e.data.frame_state){
      clearProjectFrame(e.message);renderCapture(e.data.jtag);warnings([e.message]);
      schedule(started);return;
    }
    if(committed){
      message('plotState','读取失败：图、表格、信息和范围都还是上一次成功载入的旧帧。','frozen');warnings([e.message]);
    }else{
      message('info','读取失败: '+e.message,'fail');warnings([e.message]);message('plotState','没有可显示的有效帧。','frozen');
    }
  }finally{if(epoch===uiEpoch){inFlight=false;schedule(started);}}
}
// go() is every explicit "show me the newest frame": it ends the display lock and
// drops typed-but-unapplied view text. Only the timer calls refreshLive() directly.
function go(analysis,spec){
  analysis=analysis||analysisPreflight();if(!analysis)return Promise.resolve();
  spec=spec||spectrumPreflight();if(!spec)return Promise.resolve();
  viewDirty=false;setLock(false);return refreshLive(analysis,spec);
}
function setLock(on){if(on&&!viewLocked&&typeof evmTransition==='function')evmTransition('显示锁定');viewLocked=on;updateViewUI();}
function lockDisplay(){if(!committed||configStale)return;if(!viewLocked)invalidateView();setLock(true);}
function returnLatest(){message('viewMsg','');return go();}
// View actions never ask for a new frame: they re-render the committed one.
async function viewAction(range){
  if(!committed||configStale){message('viewMsg','还没有可缩放的已载入帧；请等新帧载入。','meta fail');return;}
  var spec=spectrumPreflight();
  if(!spec)return;
  var token=committed.frameToken,epoch=begin('view');
  if(!epoch)return;
  setLock(true);pendingView=range;
  try{
    var shot=await fetchView(token,range,epoch,spec);
    if(!shot)return;
    if(epoch!==uiEpoch){discard(shot);return;}
    cancelDrag();publishPlot(shot);
    committed=Object.assign({},committed,{frameToken:token,renderToken:shot.view.render_token,metadata:shot.metadata,range:range});
    message('plotState','已显示同一帧的缩放视图；锁定显示不停止采集、不释放 JTAG。','meta');
    message('viewMsg','');syncInputs(true);updateViewUI();
  }catch(e){
    if(epoch!==uiEpoch)return;
    message('viewMsg','视图没有更新，仍显示上一次成功的图和范围：'+e.message+(/expired/i.test(e.message)?'（该帧已过期，请点“返回最新帧”重新载入）':''),'meta fail');
  }finally{if(epoch===uiEpoch){inFlight=false;pendingView=null;}}
}
var DECIMAL=/^[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/;
function parseNumber(id,label){
  var s=el(id).value.trim();
  if(s==='')return null;
  if(!DECIMAL.test(s))throw new Error(label+'“'+s+'”不是有限的十进制数（不接受 NaN、inf 或其他文字）');
  var v=Number(s);
  if(!Number.isFinite(v))throw new Error(label+'“'+s+'”超出可表示范围');
  return v;
}
function readViewForm(){
  var f=committed.metadata.frame,fr=f.time_range_us;
  var t0=parseNumber('viewT0','时间起点'),t1=parseNumber('viewT1','时间终点'),y0=null,y1=null;
  if((t0===null)!==(t1===null))throw new Error('时间起点和终点必须成对填写（都留空表示整帧）');
  if(t0!==null){
    if(f.sample_count<2)throw new Error('单样本帧没有时间跨度，不能设置时间范围；请清空时间框或用“恢复全景”');
    if(!(t0<t1))throw new Error('时间起点必须小于终点');
    if(t0<fr[0]||t1>fr[1])throw new Error('时间范围必须在帧内 '+fmt(fr[0])+'–'+fmt(fr[1])+' us');
  }
  if(el('waveYScale').value==='manual'){
    y0=parseNumber('waveYMin','波形纵轴下限');y1=parseNumber('waveYMax','波形纵轴上限');
    if(y0===null||y1===null)throw new Error('手动波形纵轴需要同时填写有限的下限和上限（code）');
    if(!(y0<y1))throw new Error('波形纵轴下限必须小于上限');
    if(!Number.isFinite(y1-y0))throw new Error('波形纵轴跨度过大，超出可表示范围');
  }
  return {t0:t0,t1:t1,y0:y0,y1:y1};
}
function viewReady(){
  if(!committed||configStale){message('viewMsg','还没有可缩放的已载入帧；请等新帧载入。','meta fail');return false;}
  return true;
}
function applyView(){
  if(!viewReady())return Promise.resolve();
  var range;
  try{range=readViewForm();}catch(e){message('viewMsg',e.message+'。图和范围保持不变。','meta fail');return Promise.resolve();}
  return viewAction(range);
}
function curRange(){return pendingView||committed.range;}
// X actions start from the axis actually drawn (or the one a newer action is
// already fetching), never from the typed text or the requested numbers.
function baseAxis(){
  var fr=committed.metadata.frame.time_range_us;
  if(pendingView)return pendingView.t0==null?fr.slice():[pendingView.t0,pendingView.t1];
  return committed.metadata.waveform_axes.xlim_us.slice();
}
function zoomView(kind){
  if(!viewReady())return Promise.resolve();
  var f=committed.metadata.frame,fr=f.time_range_us,period=1e6/f.analysis_fs_hz,full=fr[1]-fr[0];
  if(f.sample_count<2)return Promise.resolve();
  var axis=baseAxis(),lo=Math.max(axis[0],fr[0]),hi=Math.min(axis[1],fr[1]);
  if(!(hi>lo)){lo=fr[0];hi=fr[1];}
  var w=hi-lo,c=(lo+hi)/2,nw=w,start,tol=1e-9*Math.max(1,Math.abs(fr[1]));
  if(kind==='in'){
    if(w<=period*(1+1e-9)){message('viewMsg','已放大到最小窗口（一个采样周期 '+fmt(period)+' us）。','meta');return Promise.resolve();}
    nw=Math.max(w/2,period);start=c-nw/2;
  }else if(kind==='out'){nw=w*2;start=c-nw/2;}
  else start=lo+(kind==='right'?w/2:-w/2);
  var cur=curRange(),range;
  if(nw>=full){
    if(Math.abs(lo-fr[0])<=tol&&Math.abs(hi-fr[1])<=tol){message('viewMsg','已经是整帧范围。','meta');return Promise.resolve();}
    range={t0:null,t1:null,y0:cur.y0,y1:cur.y1};
  }else{
    start=Math.max(Math.min(start,fr[1]-nw),fr[0]);
    var end=Math.min(start+nw,fr[1]);
    if(Math.abs(start-lo)<=tol&&Math.abs(end-hi)<=tol){message('viewMsg','已到数据边界，不能再向这个方向移动。','meta');return Promise.resolve();}
    range={t0:start,t1:end,y0:cur.y0,y1:cur.y1};
  }
  return viewAction(range);
}
function restoreView(){
  if(!viewReady())return Promise.resolve();
  var cur=curRange();
  if(!viewLocked&&!pendingView&&cur.t0==null&&cur.y0==null){message('viewMsg','当前已经是整帧全景。','meta');return Promise.resolve();}
  return viewAction({t0:null,t1:null,y0:null,y1:null});
}
function spectrumYChanged(){if(!spectrumPreflight())return Promise.resolve();return (viewLocked&&committed&&!configStale)?viewAction(curRange()):go();}
function analysisChanged(){
  var analysis=analysisPreflight();if(!analysis)return Promise.resolve();
  var spec=spectrumPreflight();if(!spec)return Promise.resolve();
  invalidateMeasurements('分析设置已变化，请在新帧显示后重新测量。');
  rateChanged();invalidateView();invalidateHealth();if(committed)configStale=true;updateMeasurementUI();return go(analysis,spec);
}
// Drag-to-zoom on the upper (I/Q) axes only. Pointer positions map through the
// img's real CSS rect to the PNG's own pixels, then through the metadata axes.
function cancelDrag(){
  var d=drag;drag=null;el('dragBox').hidden=true;
  if(d){try{el('plot').releasePointerCapture(d.id);}catch(e){}}
}
function plotPoint(ev){
  var m=committed&&committed.metadata,img=el('plot'),r=img.getBoundingClientRect();
  if(!m||img.hidden||r.width<=0||r.height<=0)return null;
  return {x:(ev.clientX-r.left)*m.image_width/r.width,y:(ev.clientY-r.top)*m.image_height/r.height};
}
function inAxes(p,b){return p.x>=b[0]&&p.x<=b[2]&&p.y>=b[1]&&p.y<=b[3];}
function clampAxes(p,b){return {x:Math.min(Math.max(p.x,b[0]),b[2]),y:Math.min(Math.max(p.y,b[1]),b[3])};}
function dragUsable(){return !!committed&&!configStale&&committed.metadata.frame.sample_count>1;}
function drawDrag(){
  var d=drag,m=d.frame.metadata,r=el('plot').getBoundingClientRect(),kx=r.width/m.image_width,ky=r.height/m.image_height,b=el('dragBox');
  b.style.left=(Math.min(d.x0,d.x1)*kx)+'px';b.style.top=(Math.min(d.y0,d.y1)*ky)+'px';
  b.style.width=(Math.abs(d.x1-d.x0)*kx)+'px';b.style.height=(Math.abs(d.y1-d.y0)*ky)+'px';b.hidden=false;
}
// Locking for a drag must not cancel the drag itself, so it bumps the epoch directly.
function lockForDrag(){
  if(!viewLocked){uiEpoch++;abortGroup(viewRequests);inFlight=false;pendingView=null;}
  setLock(true);
}
function dragRange(d,q,m){
  var ax=m.waveform_axes,b=ax.bbox_px,xl=ax.xlim_us,yl=ax.ylim_code,fr=m.frame.time_range_us,r=el('plot').getBoundingClientRect();
  var cssW=Math.abs(q.x-d.x0)*r.width/m.image_width,cssH=Math.abs(q.y-d.y0)*r.height/m.image_height;
  if(cssW<4||cssH<4){message('viewMsg','拖框太小（宽和高都至少约 4 像素），视图没有改变。','meta');return null;}
  var tx=function(x){return xl[0]+(x-b[0])/(b[2]-b[0])*(xl[1]-xl[0]);};
  var cy=function(y){return yl[1]-(y-b[1])/(b[3]-b[1])*(yl[1]-yl[0]);};
  var t0=Math.max(tx(Math.min(d.x0,q.x)),fr[0]),t1=Math.min(tx(Math.max(d.x0,q.x)),fr[1]);
  var y0=cy(Math.max(d.y0,q.y)),y1=cy(Math.min(d.y0,q.y)),period=1e6/m.frame.analysis_fs_hz;
  if(!(t1-t0>=period*(1-1e-9))){message('viewMsg','选区窄于一个采样周期（'+fmt(period)+' us），里面没有真实样本；请框大一些。','meta');return null;}
  if(!(y1>y0)||!Number.isFinite(y1-y0)){message('viewMsg','选区的纵向范围无效，视图没有改变。','meta');return null;}
  return {t0:t0,t1:t1,y0:y0,y1:y1};
}
el('plot').addEventListener('pointerdown',function(ev){
  if(ev.button!==0||!ev.isPrimary||drag||!dragUsable())return;
  var p=plotPoint(ev);
  if(!p||!inAxes(p,committed.metadata.waveform_axes.bbox_px))return;
  ev.preventDefault();
  drag={id:ev.pointerId,frame:committed,epoch:uiEpoch,x0:p.x,y0:p.y,x1:p.x,y1:p.y,cx:ev.clientX,cy:ev.clientY,active:false};
  try{el('plot').setPointerCapture(ev.pointerId);}catch(e){}
});
el('plot').addEventListener('pointermove',function(ev){
  var d=drag;
  if(!d){
    var q=dragUsable()?plotPoint(ev):null;
    el('plot').style.cursor=(q&&inAxes(q,committed.metadata.waveform_axes.bbox_px))?'crosshair':'default';
    return;
  }
  if(ev.pointerId!==d.id)return;
  if(d.frame!==committed||d.epoch!==uiEpoch){cancelDrag();return;}
  var p=plotPoint(ev);
  if(!p){cancelDrag();return;}
  var c=clampAxes(p,d.frame.metadata.waveform_axes.bbox_px);d.x1=c.x;d.y1=c.y;
  if(!d.active&&Math.hypot(ev.clientX-d.cx,ev.clientY-d.cy)>=3){d.active=true;lockForDrag();d.epoch=uiEpoch;}
  if(d.active)drawDrag();
});
el('plot').addEventListener('pointerup',function(ev){
  var d=drag;
  if(!d||ev.pointerId!==d.id)return;
  var valid=d.active&&d.frame===committed&&d.epoch===uiEpoch,p=plotPoint(ev),m=committed&&committed.metadata;
  cancelDrag();
  if(!valid||!p)return;
  var range=dragRange(d,clampAxes(p,m.waveform_axes.bbox_px),m);
  if(range)viewAction(range);
});
el('plot').addEventListener('pointercancel',cancelDrag);
el('plot').addEventListener('lostpointercapture',function(ev){if(drag&&ev.pointerId===drag.id)cancelDrag();});
el('plot').addEventListener('dragstart',function(ev){ev.preventDefault();});
document.addEventListener('keydown',function(ev){if(ev.key==='Escape')cancelDrag();});
window.addEventListener('resize',cancelDrag);
// Automatic calls coalesce while one is outstanding; a manual call supersedes it.
// Only the newest request of the current configuration generation may publish.
async function health(p,auto){
  if(auto===true&&healthPending)return;
  abortGroup(healthRequests);
  var id=++healthSeq,gen=healthGen,current=function(){return id===healthSeq&&gen===healthGen;};
  healthPending=id;
  try{
    var d=await request('/api/health?'+(p instanceof URLSearchParams?p:new URLSearchParams()).toString(),null,healthRequests);
    if(!current())return;
    if(!d||!d.overall)throw new Error(d&&d.error?d.error:'自检响应无效');
    var s=d.summary||{};var skipped=Number(s.skipped||0),failed=Number(s.failed||0),warned=Number(s.warned||0);
    var label=d.overall+(skipped?' · '+skipped+'项未检查':'');
    message('healthBadge','自检: '+label,failed?'badge-fail':(d.overall==='warn'||skipped?'badge-warn':'badge-ok'));
    el('overall').textContent=label;
    message('healthSummary',(d.frame_error?d.frame_error+' · ':'')+'通过 '+(s.passed||0)+' · 失败 '+failed+' · 警告 '+warned+' · 未检查 '+skipped+'（共 '+(s.total||0)+' 项）',failed?'fail':(warned||skipped?'warn':'meta'));
    var showSkipped=el('showSkipped').checked;
    el('ht').replaceChildren();
    (d.layers||[]).forEach(function(l){
      var skippedRow=l.ok===null||l.ok===undefined;
      if(skippedRow&&!showSkipped)return;
      var tr=document.createElement('tr');
      var hasWarn=Array.isArray(l.warnings)&&l.warnings.length>0;
      tr.className=skippedRow?'skip':(l.ok===false?'fail':(hasWarn?'warnrow':'ok'));
      [l.name,l.ok===true?'通过':(l.ok===false?'失败':'未检查'),typeof l.message==='object'?JSON.stringify(l.message):l.message,l.fix||''].forEach(function(v){var td=document.createElement('td');td.textContent=String(v===undefined||v===null?'':v);tr.appendChild(td);});
      el('ht').appendChild(tr);
    });
    renderCapture(d.jtag);
  }catch(e){if(current())message('healthBadge','自检: 异常('+e.message+')','badge-fail');}
  finally{if(healthPending===id)healthPending=0;}
}
// Missing HTTP status (timeout/abort/network/bad body) or 5xx: the server may have applied the command.
function captureUncertain(e){return e.status===undefined||e.status>=500;}
// A transport error is not a server rollback. Keep the frame, never retry the mutation,
// and do one bounded read-only status GET to learn the actual capture state.
async function reconcileCapture(action,e){
  var seq=++captureSeq,label=action==='start'?'启动':'停止';
  var base='采集'+label+'命令结果未确认（原响应丢失: '+e.message+'）';
  freeze('采集状态未确认：自动刷新已停止，保留最后一帧。');
  captureUnknown=true;captureLive=true;syncProfileButtons();
  message('jtagBadge','JTAG 归属: 未确认','badge-fail');
  warnings([base]);message('capstat',base+'；正在只读核对当前状态。','fail');
  var stateSeq=captureStateSeq;
  try{
    var d=await request('/api/capture/status',null,captureReadRequests);
    if(seq!==captureSeq||stateSeq!==captureStateSeq)return;
    if(!d||typeof d.state!=='string')throw new Error('状态响应无效');
    renderCapture(d);
    message('capstat',base+'；只读读回当前状态: '+d.state+'（'+el('capstat').textContent+'）','fail');
  }catch(re){
    if(seq!==captureSeq||stateSeq!==captureStateSeq)return;
    message('capstat',base+'；状态读回也失败，仍未确认: '+re.message+'。请点“重新检查”核对，或使用停止。','fail');
  }
}
async function startCapture(n){
  if(controlBusy||profileBusy||scanBusy){if(scanBusy)message('capstat','硬件扫描进行中，不能启动采集。','fail');return;}
  if(profileUnknown){message('capstat','Profile 状态未确认，已禁止启动采集；请先点“重新载入”只读核对。','fail');return;}
  setControlBusy(true);
  try{
    var d;
    try{d=await post('/api/capture/start',n?{n:String(n)}:{});}
    catch(e){
      if(captureUncertain(e)){await reconcileCapture('start',e);return;}
      warnings([e.message]);message('capstat','启动失败: '+e.message,'fail');return;
    }
    renderCapture(d);knownAcquiring=true;frozen=false;el('autoRefresh').checked=true;
    message('plotState','采集已启动，等待新的有效 CSV。');
    try{await go();}
    catch(e){warnings(['采集已启动，但刷新显示失败: '+e.message]);message('plotState','采集已启动；显示刷新失败。','fail');}
  }finally{setControlBusy(false);}
}
function capStart(){return startCapture(0);}
function capN(){var n=Number(el('nframes').value);if(!Number.isInteger(n)||n<1){warnings(['成功帧数 N 必须是正整数']);return Promise.resolve();}return startCapture(n);}
async function capStop(){
  if(controlBusy)return;
  freeze('正在释放 JTAG；自动刷新已停止，最后一帧已冻结。');setControlBusy(true);
  try{var d=await post('/api/capture/stop');renderCapture(d);message('plotState','JTAG 采集进程已确认退出，最后一帧已冻结。','frozen');}
  catch(e){
    if(captureUncertain(e))await reconcileCapture('stop',e);
    else{warnings(['释放未确认: '+e.message]);message('capstat','停止失败，不能认为 JTAG 已释放: '+e.message,'fail');}
  }
  finally{setControlBusy(false);}
}
function triggerChanged(){
  var conditional=el('f_trigger_mode').value==='value',custom=el('f_trigger_value').value==='custom';
  el('f_trigger_probe').disabled=!conditional;el('f_trigger_value').disabled=!conditional;el('f_trigger_custom').disabled=!conditional||!custom;el('customTriggerLabel').hidden=!custom;
  message('triggerHelp',conditional?'触发（红色 T）只决定这一帧从哪一拍开始；四个预置用于单比特探针，总线请用自定义表达式。':'立即触发不使用探针与比较值；软件不会等待某个指定信号事件。');
}
function captureChanged(){
  var cond=el('f_capture_mode').value==='conditional',custom=el('f_capture_value').value==='custom';
  el('f_capture_probe').disabled=!cond;el('f_capture_value').disabled=!cond;el('f_capture_custom').disabled=!cond||!custom;el('customCaptureLabel').hidden=!custom;
  var facts=decimIsAuto()
    ?'　当前 D=auto：Fs 与抽取按 CSV 实测保持长度决定（例如 384 MHz 每 120 行更新 = 3.2 MSPS），分析后在看板显示实测值。'
    :'';
  message('captureHelp',(cond
    ?'条件采集（Capture Setup）：只在条件成立时存点，例如 rx1_decode_clk 上升沿——同样按实测保持定 Fs，但记录时间更长。'
    :'一直采集：ILA 按核时钟每拍存点，384 MHz 采 19.2 MSPS 数据会有约 20 个重复点；原始采样率填核时钟，抽取填 20。')+facts);
}
var lastScan = null;
var comboState={};
function closeCombos(){Object.keys(comboState).forEach(function(id){var c=comboState[id];c.list.hidden=true;c.input.setAttribute('aria-expanded','false');c.input.removeAttribute('aria-activedescendant');});}
function setCombo(id,values){
  var c=comboState[id];if(!c)return;
  c.items=(values||[]).map(function(v){return typeof v==='string'?{value:v}:v;});
  c.list.replaceChildren();c.list.hidden=true;c.input.setAttribute('aria-expanded','false');
}
function chooseCombo(c,item){
  c.input.value=item.value;closeCombos();
  if(item.bits&&/^f_[iq]_col$/.test(c.input.id))el(c.input.id.replace('_col','_bits')).value=item.bits;
  c.input.dispatchEvent(new Event('input',{bubbles:true}));
  c.input.dispatchEvent(new Event('change',{bubbles:true}));closeCombos();c.input.focus();
}
function showCombo(id,filter){
  var c=comboState[id];if(!c||c.input.disabled)return;
  closeCombos();c.list.replaceChildren();c.active=-1;
  c.visible=c.items.filter(function(v){return !filter||v.value.toLowerCase().includes(filter.toLowerCase());});
  c.visible.forEach(function(item,i){var o=document.createElement('div');o.className='combo-option';o.id=id+'_option_'+i;o.setAttribute('role','option');o.setAttribute('aria-selected','false');o.textContent=item.value;
    o.addEventListener('mousedown',function(e){e.preventDefault();});o.addEventListener('click',function(e){e.preventDefault();chooseCombo(c,item);});c.list.appendChild(o);});
  if(!c.visible.length){var msg=document.createElement('span');msg.className='combo-empty';msg.textContent=c.items.length?'无匹配候选，可继续手动输入':'暂无候选，请先扫描 / 选择核，或手动填写';c.list.appendChild(msg);}
  c.list.hidden=false;c.input.setAttribute('aria-expanded','true');
}
function initCombo(id){
  var input=el(id),wrap=document.createElement('span'),button=document.createElement('button'),list=document.createElement('div');
  wrap.className='combo';input.parentNode.insertBefore(wrap,input);wrap.appendChild(input);
  input.setAttribute('role','combobox');input.setAttribute('aria-autocomplete','list');input.setAttribute('aria-expanded','false');input.setAttribute('aria-controls',id+'_options');input.autocomplete='off';
  button.type='button';button.id=id+'_toggle';button.className='combo-toggle';button.textContent='▾';button.setAttribute('aria-label','展开全部候选');button.title='展开全部候选（可直接手动输入）';
  list.id=id+'_options';list.className='combo-list';list.setAttribute('role','listbox');list.hidden=true;wrap.appendChild(button);wrap.appendChild(list);
  var c={input:input,list:list,items:[],visible:[],active:-1};comboState[id]=c;
  button.addEventListener('click',function(e){e.preventDefault();var open=list.hidden;closeCombos();if(open){showCombo(id,'');input.focus();}});
  input.addEventListener('input',function(){showCombo(id,input.value);});
  input.addEventListener('keydown',function(e){
    if(e.key==='Escape'){closeCombos();return;}
    if(e.key==='ArrowDown'||e.key==='ArrowUp'){
      e.preventDefault();if(list.hidden)showCombo(id,'');
      if(c.visible.length){c.active=c.active<0?(e.key==='ArrowDown'?0:c.visible.length-1):(c.active+(e.key==='ArrowDown'?1:-1)+c.visible.length)%c.visible.length;
        Array.from(list.children).forEach(function(o,i){o.setAttribute('aria-selected',i===c.active?'true':'false');});
        input.setAttribute('aria-activedescendant',id+'_option_'+c.active);list.children[c.active].scrollIntoView({block:'nearest'});}
    }else if(e.key==='Enter'&&!list.hidden&&c.active>=0){e.preventDefault();chooseCombo(c,c.visible[c.active]);}
    else if(e.key==='Tab'){closeCombos();}
  });
}
['f_ila_name','f_device','f_jtag_serial','f_i_col','f_q_col','f_trigger_probe','f_capture_probe'].forEach(initCombo);
document.addEventListener('click',function(e){if(!e.target.closest('.combo'))closeCombos();});
function columnForProbe(probe,columns){
  if(!probe||!Number.isInteger(probe.width))return null;
  var found=(columns||[]).filter(function(c){
    if(c===probe.name)return true;
    if(!c.startsWith(probe.name))return false;
    var m=c.slice(probe.name.length).match(/^\[(\d+):(\d+)\]$/);
    return !!m&&Math.abs(Number(m[1])-Number(m[2]))+1===probe.width;
  });
  return found.length===1?found[0]:null;
}
// I/Q pairing lives only on the server (scan.iq_pairs); the page displays its result.
// A scan is a snapshot: it is bound to the Profile file and the LTX/serial/device the form
// held when it was applied. There is no reliable bit-design identity, so any change of that
// binding makes the snapshot stale for good and forces a new scan.
function scanContext(){
  return {profile_path:el('profilePath').value,ltx:el('f_ltx').value.trim(),
    jtag_serial:el('f_jtag_serial').value.trim(),device:el('f_device').value.trim()};
}
function sameScanContext(a,b){
  return !!a&&!!b&&['profile_path','ltx','jtag_serial','device'].every(function(k){return a[k]===b[k];});
}
function markScanStale(reason){
  if(!lastScan||lastScan.stale)return;
  lastScan.stale=true;
  Object.keys(comboState).forEach(function(id){setCombo(id,[]);});closeCombos();
  el('scanMsg').textContent='上次扫描只是旧快照（'+reason+'），不再当作当前硬件事实；请重新扫描。';
  el('scanOut').textContent='（旧快照，已失效）\n'+el('scanOut').textContent;
}
function checkScanStale(){
  if(lastScan&&!lastScan.stale&&!sameScanContext(scanBound,scanContext()))
    markScanStale('Profile / LTX / JTAG 序列号 / 器件 已变化');
  return !!(lastScan&&lastScan.stale);
}
function invalidateScan(){
  scanSeq++;
  if(scanController){scanController.abort();scanController=null;}
  scanBusy=false;
}
function scanAllowed(){return !(captureLive||controlBusy||captureUnknown||profileBusy||profileUnknown||scanBusy);}
function coreByName(name){
  if(checkScanStale())return null;
  return ((lastScan||{}).cores||[]).filter(function(c){return c.name===name;})[0]||null;
}
function applyScan(s){
  // A failed, incomplete or malformed scan never reaches the form.
  if(!s||typeof s!=='object'||s.ok===false||!Array.isArray(s.cores)){
    el('scanMsg').textContent='扫描结果无效或未成功，未改动任何配置。';
    return {chosen:null,cores:0,refused:true};
  }
  lastScan=s;s.stale=false;scanBound=scanContext();
  var cores=s.cores;
  setCombo('f_ila_name',cores.map(function(c){return c.name;}));
  setCombo('f_i_col',[]);setCombo('f_q_col',[]);
  var wanted=String(el('f_ila_name').value||'').trim();
  var chosen=cores.filter(function(c){return c.name===wanted;})[0];
  if(!chosen&&cores.length===1)chosen=cores[0];
  if(chosen){
    el('f_ila_name').value=chosen.name;
    applyCore(chosen.name);
    return {chosen:chosen.name,cores:cores.length};
  }
  if(cores.length>1){
    el('scanMsg').textContent='发现 '+cores.length+' 个 ILA 核（'+cores.map(function(c){return c.name;}).join(' / ')+'）：请从“ILA 核名”下拉选择，选好会自动填深度、I/Q 与条件探针。';
  }else{
    el('scanMsg').textContent='未发现 ILA 核：请确认 LTX 与器件中已烧的 bit 来自同一次实现。';
  }
  return {chosen:null,cores:cores.length};
}
function applyCore(name){
  var core=coreByName(name); if(!core) return false;
  var probes=core.probes||[],names=probes.map(function(p){return p.name;});
  var pairs=core.iq_pairs||[],notes=[],columns=(lastScan||{}).csv_columns||[];
  var byName={};probes.forEach(function(p){byName[p.name]=p;});
  var full=((lastScan||{}).column_choices||{})[name]||[];
  function column(p){var hits=full.filter(function(v){return v.probe===p&&v.bits===(byName[p]||{}).width;});return hits.length===1?hits[0].value:columnForProbe(byName[p],columns);}
  var mapped=pairs.map(function(pair){return {i:column(pair.i),q:column(pair.q),bits:pair.bits};}).filter(function(pair){return pair.i&&pair.q&&pair.i!==pair.q;});
  setCombo('f_i_col',mapped.map(function(p){return {value:p.i,bits:p.bits};}));
  setCombo('f_q_col',mapped.map(function(p){return {value:p.q,bits:p.bits};}));
  setCombo('f_trigger_probe',names);
  // 1-bit probes are choices only, never automatically applied as conditions.
  setCombo('f_capture_probe',probes.filter(function(p){return p.width===1;}).map(function(p){return p.name;}));
  if(core.depth) el('f_points').value=core.depth;
  var curI=el('f_i_col').value.trim(),curQ=el('f_q_col').value.trim();
  if(mapped.some(function(p){return p.i===curI&&p.q===curQ;})){
    notes.push('保留现有 I/Q 选择 '+curI+' / '+curQ);
  }else if(curI&&curQ&&curI!==curQ&&names.indexOf(curI)>=0&&names.indexOf(curQ)>=0){
    notes.push('保留现有 I/Q 选择 '+curI+' / '+curQ+'；请核对是否为 CSV 完整列名');
  }else if(mapped.length===1&&pairs.length===1){
    var iq=mapped[0];
    el('f_i_col').value=iq.i; el('f_q_col').value=iq.q;
    el('f_i_bits').value=iq.bits; el('f_q_bits').value=iq.bits;
    notes.push('I/Q 已选 '+iq.i+' / '+iq.q+'（'+iq.bits+' 位；采集后按实际 CSV 核验）');
  }else if(pairs.length>1){
    notes.push('发现 '+pairs.length+' 组 I/Q 对：请点击 I/Q 框内 ▾ 选择，不自动选首路');
  }else{
    notes.push('无可靠的完整列名候选，请核对配套 LTX 或手动填写');
  }
  notes=notes.concat((lastScan||{}).column_notes||[]);
  notes.push('采样时钟（原始采样率）、触发与采集条件探针需人工确认');
  el('scanMsg').textContent='已选择 '+name+'：深度 '+(core.depth||'未知')+'，探针 '+probes.length+' 个；'+notes.join('；');
  return true;
}
function setProfile(d){
  if((sourceGeneration!==null&&sourceGeneration!==d.source_generation)||d.frame_state==='waiting_new_project_frame'||d.frame_state==='capture_failed'){
    clearProjectFrame('等待当前工程的新帧；旧工程的显示已失效。');
  }
  sourceGeneration=d.source_generation;
  invalidateEvm('Profile 已重新载入，下方旧配置的 EVM 结果不再适用，请重新分析。');
  invalidateScan();
  invalidateMeasurements('Profile 已读取，请在有效帧显示后重新测量。');
  invalidateHealth();currentProfile=d.profile;var p=d.profile;
  ['name','bitstream','ltx','jtag_serial','device','ila_name','expect_vio','expect_ila','points'].forEach(function(k){el('f_'+k).value=p[k]===undefined?'':p[k];});
  el('f_ila_sample_rate_mhz').value=p.ila_sample_rate_hz?p.ila_sample_rate_hz/1e6:'';
  ['i','q'].forEach(function(ch){el('f_'+ch+'_col').value=((p.probes||{})[ch]||{}).column||'';el('f_'+ch+'_bits').value=((p.probes||{})[ch]||{}).bits||16;});
  el('decim').value=(p.decimation===undefined||p.decimation===null)?'auto':p.decimation;
  el('spursN').value=p.num_spurs===undefined?3:p.num_spurs;
  el('f_trigger_mode').value=(p.trigger||{}).mode||'immediate';el('f_trigger_probe').value=(p.trigger||{}).probe||'';
  var value=(p.trigger||{}).value||"eq1'bR",presets=["eq1'bR","eq1'bF","eq1'b1","eq1'b0"];
  el('f_trigger_value').value=presets.includes(value)?value:'custom';el('f_trigger_custom').value=value;
  var cap=p.capture||{},capValue=cap.value||"eq1'bR",capPresets=["eq1'bR","eq1'bF","eq1'b1","eq1'b0","eq1'bX"];
  el('f_capture_mode').value=cap.mode||'continuous';el('f_capture_probe').value=cap.probe||'';
  el('f_capture_value').value=capPresets.includes(capValue)?capValue:'custom';el('f_capture_custom').value=capValue;
  el('profilePath').value=d.profile_path||'';el('profileTarget').value=d.profile_path||'';
  var display=p.display||{};el('yScale').value=display.y_scale||'auto';el('yMin').value=display.y_min_dbfs===undefined?-180:display.y_min_dbfs;el('yMax').value=display.y_max_dbfs===undefined?10:display.y_max_dbfs;
  if(d.app_version)message('appVersion','v'+d.app_version);
  triggerChanged();captureChanged();scaleChanged(false);rateChanged();checkScanStale();syncProfileButtons();
  var migration=d.migration_warnings||[];if(p._rate_migration_warning&&!migration.includes(p._rate_migration_warning))migration.push(p._rate_migration_warning);
  message('profmsg',migration.length?migration.join('\n'):'配置已载入。编辑后请保存，未保存值不会用于采集。',migration.length?'warn':'meta');
}
// Manual reload rewrites analysis/display fields, so it invalidates view work and stales the old frame
// like changeProfile(); the startup call omits the flag, while the reload button passes false.
async function loadProf(initial){
  // Readonly: also the only recovery from profileUnknown. A newer read or any Profile mutation supersedes it.
  if(profileBusy)return;
  var seq=++profileReadSeq;
  try{
    var d=await request('/api/profile');
    if(seq!==profileReadSeq||profileBusy)return;
    setProfile(d);profileUnknown=false;syncProfileButtons();
    if(initial!==false)return;
    invalidateView();if(committed)configStale=true;updateViewUI();
    if(el('autoRefresh').checked)await go();
  }catch(e){if(seq===profileReadSeq)message('profmsg',e.message+(profileUnknown?'；Profile 状态仍未确认，写入与采集保持禁用，请再次点击重新载入。':''),'fail');}
}
function collectProfile(){
  var data={};['name','bitstream','ltx','jtag_serial','device','ila_name','expect_vio','expect_ila','points','i_col','i_bits','q_col','q_bits','trigger_mode','trigger_probe','capture_mode','capture_probe'].forEach(function(k){data[k]=el('f_'+k).value;});
  var rate=Number(el('f_ila_sample_rate_mhz').value);if(!Number.isFinite(rate)||rate<=0)throw new Error('请填写正数的 ILA 原始采样率');
  data.ila_sample_rate_hz=String(rate*1e6);data.decimation=el('decim').value;data.num_spurs=el('spursN').value;
  data.trigger_value=el('f_trigger_value').value==='custom'?el('f_trigger_custom').value:el('f_trigger_value').value;
  data.capture_value=el('f_capture_value').value==='custom'?el('f_capture_custom').value:el('f_capture_value').value;
  data.y_scale=el('yScale').value;data.y_min_dbfs=el('yMin').value;data.y_max_dbfs=el('yMax').value;
  return data;
}
async function changeProfile(path,data){
  if(captureLive||controlBusy||captureUnknown||profileBusy||profileUnknown||scanBusy)return;
  // open/save-as without an explicit path wait on a human file dialog: no request deadline.
  var timeoutMs=(path==='/api/profile/open'||path==='/api/profile/save-as')&&!(data&&data.path)?0:undefined;
  var owner=++profileReadSeq;
  profileBusy=true;syncProfileButtons();
  try{
    var d;
    try{
      try{d=await post(path,data,timeoutMs);}catch(e){if(e.status===409&&e.message.includes('exists')&&window.confirm('目标文件已存在。是否备份原文件后覆盖？'))d=await post(path,Object.assign({},data,{overwrite:'1'}),timeoutMs);else throw e;}
    }catch(e){
      if(!captureUncertain(e)){message('profmsg',e.message,'fail');return;}
      // Outcome unknown: block writes/start, read back exactly once (queues behind the server Profile lock), never retry or refresh.
      var base='Profile 操作结果未确认（'+e.message+'）';
      profileUnknown=true;freeze(base);syncProfileButtons();
      message('profmsg',base+'；正在读取服务器当前 Profile…','warn');
      try{
        var cur=await request('/api/profile');
        if(owner!==profileReadSeq){message('profmsg',base+'；读取结果已过期，请点击重新载入确认。','fail');return;}
        setProfile(cur);invalidateView();if(committed)configStale=true;updateViewUI();
        profileUnknown=false;
        message('profmsg',base+'；服务器当前 Profile: '+cur.profile_path+'。表单已同步，请确认后再操作。','warn');
      }catch(re){
        message('profmsg',base+'；读取当前 Profile 失败（'+re.message+'）。写入与采集保持禁用，请点击重新载入（只读）恢复。','fail');
      }
      return;
    }
    setProfile(d);message('profmsg','已保存／载入: '+d.profile_path,'ok');
    invalidateAll();configStale=true;updateViewUI();
  }finally{profileBusy=false;syncProfileButtons();}
  try{await go();}catch(e){message('profmsg',e.message,'fail');}
}
function saveProf(){try{return changeProfile('/api/profile',collectProfile());}catch(e){message('profmsg',e.message,'fail');return Promise.resolve();}}
function saveProfAsDialog(){try{return changeProfile('/api/profile/save-as',collectProfile());}catch(e){message('profmsg',e.message,'fail');return Promise.resolve();}}
function openProfDialog(){return changeProfile('/api/profile/open',{path:''});}
function openProf(){var path=el('profileTarget').value.trim();if(!path){message('profmsg','请填写要打开的 YAML 路径','fail');return Promise.resolve();}return changeProfile('/api/profile/open',{path:path});}
function scaleChanged(refresh){var manual=el('yScale').value==='manual';el('yMin').disabled=!manual;el('yMax').disabled=!manual;if(refresh!==false)spectrumYChanged();}
function resetY(){el('yScale').value='auto';scaleChanged(true);}
el('autoRefresh').addEventListener('change',function(){if(!el('autoRefresh').checked&&typeof evmTransition==='function')evmTransition('全局自动刷新关闭');if(el('autoRefresh').checked){frozen=false;if(!viewLocked)go();}else{if(timer!==null)clearTimeout(timer);timer=null;}evmKick();});
['viewT0','viewT1','waveYMin','waveYMax'].forEach(function(id){el(id).addEventListener('input',function(){viewDirty=true;});});
el('waveYScale').addEventListener('change',function(){viewDirty=true;updateViewUI();});
el('refreshMs').addEventListener('change',schedule);
el('decim').addEventListener('change',analysisChanged);el('spursN').addEventListener('change',analysisChanged);
el('avgEnable').addEventListener('change',function(){updateAvgUI();return analysisChanged();});
el('avgWindow').addEventListener('change',function(){if(el('avgEnable').checked)return analysisChanged();});
el('yScale').addEventListener('change',scaleChanged);el('yMin').addEventListener('change',spectrumYChanged);el('yMax').addEventListener('change',spectrumYChanged);
el('f_trigger_mode').addEventListener('change',triggerChanged);el('f_trigger_value').addEventListener('change',triggerChanged);
el('f_capture_mode').addEventListener('change',captureChanged);el('f_capture_value').addEventListener('change',captureChanged);
el('f_ila_name').addEventListener('change',function(){if(!applyCore(el('f_ila_name').value)){['f_i_col','f_q_col','f_trigger_probe','f_capture_probe'].forEach(function(id){setCombo(id,[]);});message('profmsg',(lastScan&&lastScan.stale)?'扫描结果已过期，请重新扫描后再选核':'扫描结果里没有该核名：'+el('f_ila_name').value,'warn');}else{message('profmsg','已选择 '+el('f_ila_name').value+'；请核对 I/Q 与时钟后保存','warn');}});
['f_ltx','f_jtag_serial','f_device'].forEach(function(id){el(id).addEventListener('input',checkScanStale);});
el('f_ila_sample_rate_mhz').addEventListener('input',function(){message('profmsg','采样率尚未保存；顶部及当前分析仍使用已载入的参数。','warn');});
el('profileTarget').addEventListener('keydown',function(ev){if(ev.key==='Enter'){ev.preventDefault();openProf();}});
['measurementF1','measurementF2','noiseStart','noiseStop'].forEach(function(id){el(id).addEventListener('keydown',function(ev){if(ev.key==='Enter'){ev.preventDefault();measureFrame();}});});
el('showSkipped').addEventListener('change',function(){health();});
el('plot').onerror=function(){if(!el('plot').hidden)message('plotState','频谱图加载失败，保留状态信息供排查。','fail');};
window.ilaScope={telemetry:telemetry,evmState:function(){return evmState();},freeze:freeze,go:go,capStop:capStop,capStart:capStart,capN:capN,loadProf:loadProf,rateChanged:rateChanged,triggerChanged:triggerChanged,captureChanged:captureChanged,applyScan:applyScan,applyCore:applyCore,scan:function(){return scanHardware();},scanState:function(){return {busy:scanBusy,seq:scanSeq,hasScan:!!lastScan,stale:checkScanStale(),allowed:scanAllowed()};}};
message('serverAddress','地址 '+window.location.origin);
loadProf().then(function(){go();});

// Everything the scan reported, including a failed scan's partial diagnostics. Candidate
// serials/devices only fill the completion lists; they never change a form value.
function describeScan(s){
  var lines=['状态: '+(s.status||'—')+(s.returncode!=null?'  退出码='+s.returncode:'')+(s.timed_out?'  超时':'')];
  lines.push('目标: '+(s.target||'—'));
  (s.target_choices||[]).forEach(function(c){lines.push('候选目标: '+c.target+'  序列号='+c.serial);});
  (s.devices||[]).forEach(function(x){lines.push('器件: '+x.name+'  PART='+(x.part||'（无，非 FPGA）'));});
  if(s.selected_device&&s.selected_device.name)lines.push('已扫描器件: '+s.selected_device.name+'（'+(s.selected_device.how||'')+'）');
  (s.cores||[]).forEach(function(c){lines.push('ILA: '+c.name+'  深度='+(c.depth||'未知')+'  探针='+((c.probes||[]).length));});
  if((s.errors||[]).length)lines.push('错误: '+s.errors.join(' | '));
  (s.issues||[]).forEach(function(w){lines.push('不可信: '+w);});
  (s.warnings||[]).forEach(function(w){lines.push('注意: '+w);});
  if(s.process_error)lines.push('进程错误: '+s.process_error);
  if(s.stderr_tail)lines.push('stderr:\n'+s.stderr_tail);
  return lines.join('\n');
}
function offerScanChoices(s){
  setCombo('f_jtag_serial',(s.target_choices||[]).map(function(c){return c.serial;}));
  setCombo('f_device',(s.fpga_devices||[]).map(function(x){return x.name;}));
}
async function scanHardware(){
  // Same gate as the button: the entry point itself refuses while capture or Profile work is pending or unknown.
  if(!scanAllowed()){
    el('scanMsg').textContent='现在不能扫描：'+(scanBusy?'上一次扫描仍在进行。':'采集占用 / 状态未确认 / Profile 操作进行中或未确认。');
    return null;
  }
  var id=++scanSeq,ctx=scanContext(),requestId='ui-'+id+'-'+Date.now();
  var controller=new AbortController();scanController=controller;scanBusy=true;syncProfileButtons();
  el('scanOut').hidden=true;
  el('scanMsg').textContent='扫描中…（约 20–60 s；只读：不烧 bit、不写寄存器）';
  var timer=setTimeout(function(){controller.abort();},315000);
  var current=function(){return id===scanSeq&&sameScanContext(ctx,scanContext());};
  try{
    var body=new URLSearchParams({request_id:requestId,profile_path:ctx.profile_path,ltx:ctx.ltx,jtag_serial:ctx.jtag_serial,
      device:ctx.device,ila_name:el('f_ila_name').value.trim(),i_col:el('f_i_col').value.trim(),q_col:el('f_q_col').value.trim()});
    var resp=await fetch('/api/scan',{method:'POST',cache:'no-store',signal:controller.signal,
      headers:{'Content-Type':'application/x-www-form-urlencoded'},body:body.toString()});
    var d=null;try{d=await resp.json();}catch(e){}
    if(!current()){return null;}   // configuration changed, newer request, or reload: this answer is not for the form
    var s=d&&typeof d==='object'?d.scan:null;
    if(s&&typeof s==='object'){el('scanOut').textContent=describeScan(s);el('scanOut').hidden=false;offerScanChoices(s);}
    if(!resp.ok||!d||d.ok!==true||!s||s.ok!==true){
      el('scanMsg').textContent='扫描未成功，未改动任何配置：'+((d&&(d.error||(d.status&&('状态 '+d.status))))||('HTTP '+resp.status));
      return null;
    }
    var rq=d.request||{};
    if(rq.request_id!==requestId||rq.profile_path!==ctx.profile_path||(rq.ltx||'')!==ctx.ltx||(rq.jtag_serial||'')!==ctx.jtag_serial||(rq.device||'')!==ctx.device){
      el('scanMsg').textContent='扫描结果与本次请求不符，已丢弃。';return null;
    }
    var sg=d.suggestions||{};
    if(sg.device&&!el('f_device').value.trim())el('f_device').value=sg.device;
    s.request=rq;s.csv_columns=Array.isArray(d.csv_columns)?d.csv_columns:[];s.column_choices=d.column_choices||{};s.column_notes=d.column_notes||[];s.scanned_at=new Date().toLocaleTimeString();
    var r=applyScan(s);
    if(!r.refused)el('scanMsg').textContent+='（扫描于 '+s.scanned_at+'；无法确认 bit 是否已重新烧录，更换设计后请重新扫描）';
    return r;
  }catch(e){
    if(current())el('scanMsg').textContent='扫描失败: '+e.message;
    return null;
  }
  finally{clearTimeout(timer);if(id===scanSeq){scanBusy=false;scanController=null;syncProfileButtons();}}
}
if(el('scanBtn'))el('scanBtn').addEventListener('click',scanHardware);
__EVM_JS__
</script></body></html>
""".replace("__ILA_APP_VERSION__", APP_VERSION).replace("__EVM_CSS__", EVM_CSS).replace("__EVM_HTML__", EVM_HTML).replace("__EVM_JS__", EVM_JS)
