import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight, ArrowCounterClockwise, ArrowClockwise, ArrowsOut, Bell, BookOpen, Briefcase, ChalkboardTeacher, Check, CaretDown, CaretLeft, CaretRight, ChatCircle, Clock,
  Cpu, DownloadSimple, Eye, Feather, FilmSlate, Gear, HardDrives, House, ImageSquare, Images, Lightning, ListChecks, MusicNotes,
  Palette, PencilSimple, Play, Plus, Robot, Scissors, ShieldCheck, SignIn, SignOut, Sliders,
  Sparkle, Subtitles, Sun, Television, Trash, UploadSimple, UserCircle, Users, VideoCamera, Warning, Waveform, X,
} from "@phosphor-icons/react";
import { AdminPage, AssetsPage, SettingsPage, WorksPage, classifyAvatar } from "./Pages.jsx";
import { api, getToken, setToken } from "./api.js";

const nav = [
  { id: "home", label: "创作总览", icon: House },
  { id: "create", label: "创建视频", icon: Sparkle },
  { id: "avatars", label: "数字人资产", icon: Robot },
  { id: "works", label: "我的作品", icon: FilmSlate },
  { id: "settings", label: "系统设置", icon: Gear },
  { id: "admin", label: "管理后台", icon: UserCircle },
];

const steps = ["文案", "画面", "配音", "字幕与音乐", "预览生成", "一键发布"];

const FONT_OPTIONS = [
  { value: "MicrosoftYaHeiBold.ttc", label: "微软雅黑 Bold" },
  { value: "MicrosoftYaHeiNormal.ttc", label: "微软雅黑 Normal" },
  { value: "STHeitiMedium.ttc", label: "黑体-中" },
  { value: "STHeitiLight.ttc", label: "黑体-细" },
  { value: "BeVietnamPro-Bold.ttf", label: "Be Vietnam Bold" },
  { value: "BeVietnamPro-Medium.ttf", label: "Be Vietnam Medium" },
  { value: "Charm-Bold.ttf", label: "Charm Bold" },
  { value: "Charm-Regular.ttf", label: "Charm Regular" },
];

// Hifly 内置字幕字体（官方文档列出的示例，其余可在飞影后台查看更多）
const HIFLY_FONT_OPTIONS = [
  "抖音美好体",
  "荆南波波黑",
  "Alimama FangYuanTi VF",
  "云峰飞云体",
  "三极泼墨体",
  "快看世界体",
];

// 抖音文案改写模式（对齐后端 llm.REWRITE_MODES）
const REWRITE_OPTIONS = [
  { value: "dedup", label: "去重改写", desc: "换说法不换意思", icon: PencilSimple },
  { value: "shorten", label: "缩写", desc: "浓缩到目标时长", icon: Clock },
  { value: "expand", label: "扩写", desc: "补充细节场景", icon: ArrowsOut },
  { value: "style", label: "换风格", desc: "换成指定风格", icon: Palette },
  { value: "quotes", label: "提取金句", desc: "抓最精彩几句", icon: Sparkle },
  { value: "split", label: "拆条", desc: "一段拆成多条", icon: Scissors },
];

// 抖音提取步骤（对齐后端 STAGE_* 常量）
const EXTRACT_STEPS = [
  { key: "resolve", label: "解析链接" },
  { key: "fetch", label: "查询视频数据" },
  { key: "download", label: "下载音频" },
  { key: "transcribe", label: "语音识别" },
  { key: "done", label: "完成" },
];
// 第一步创作草稿：sessionStorage 持久化（切页面/刷新保留，关闭浏览器自动清理）。
// 覆盖表单（mode/文案/关键词/语言/高级设置）与抖音提取状态（链接/任务/改写结果）。
const STEP1_DRAFT_KEY = "zeus_step1_draft";
function getDraft(){try{return JSON.parse(sessionStorage.getItem(STEP1_DRAFT_KEY)||"null");}catch{return null;}}
function saveDraft(d){try{sessionStorage.setItem(STEP1_DRAFT_KEY,JSON.stringify(d));}catch{/* 存储满等异常不影响创作 */}}

// 步骤5「预览生成」：提交生成后保存 task_id，切页面/刷新回来自动恢复进度与预览。
const STEP5_TASK_KEY = "zeus_step5_task";
function getStep5Task(){try{return JSON.parse(sessionStorage.getItem(STEP5_TASK_KEY)||"null");}catch{return null;}}
function saveStep5Task(v){try{sessionStorage.setItem(STEP5_TASK_KEY,JSON.stringify(v));}catch{/* 忽略 */}}

// 正在创建页步骤5 跟踪的任务：App 全局完成 toast 跳过它（进度已在步骤5 就地展示，
// 避免完成瞬间被 toast 拽去作品页）。
let trackingTaskId = null;
export function setTrackingTaskId(id) { trackingTaskId = id; }
export function getTrackingTaskId() { return trackingTaskId; }

// 生成阶段映射（对齐后端 _run_pipeline 进度：5/10/20/30/40/50/80/85/100）
const GEN_STAGES = [
  { min: 0, label: "准备任务" },
  { min: 5, label: "生成文案" },
  { min: 10, label: "生成关键词" },
  { min: 20, label: "合成配音" },
  { min: 30, label: "生成字幕" },
  { min: 40, label: "匹配素材" },
  { min: 80, label: "视频合成" },
  { min: 100, label: "完成" },
];
function genStageLabel(progress) {
  const p = Number(progress) || 0;
  let label = GEN_STAGES[0].label;
  for (const s of GEN_STAGES) if (p >= s.min) label = s.label;
  return label;
}

function fmtDuration(ms) {
  if (!ms) return "未知时长";
  const total = Math.round(ms / 1000);
  const m = Math.floor(total / 60), s = total % 60;
  return m > 0 ? `${m}分${s}秒` : `${s}秒`;
}

function CustomSelect({ value, onChange, options, label }) {
  const [open,setOpen]=useState(false);
  const ref=useRef(null);
  useEffect(()=>{function h(e){if(ref.current&&!ref.current.contains(e.target))setOpen(false);}document.addEventListener("mousedown",h);return()=>document.removeEventListener("mousedown",h);},[]);
  const current=options.find(o=>o.value===value);
  return <div ref={ref} className="custom-select-wrap">{label&&<span className="field-label">{label}</span>}<button type="button" className={"custom-select"+(open?" open":"")} onClick={()=>setOpen(!open)}><span>{current?.label ?? value}</span><CaretDown size={12} weight="bold"/></button>{open&&<div className="custom-select-dropdown">{options.map(opt=>{const active=opt.value===value;return <button key={String(opt.value)} type="button" className={"cs-option"+(active?" active":"")} onClick={()=>{onChange(opt.value);setOpen(false);}}><span>{opt.label}</span>{active&&<Check size={12} weight="bold"/>}</button>;})}</div>}</div>;
}
// 颜色选择控件（网站统一风格：整框可点弹调色板 + hex 文本 + 色块）
function ColorField({label,value,onChange,disabled}){
  return <label className={"color-field"+(disabled?" disabled":"")}><span>{label}</span><div className="color-box" onClick={e=>{if(!disabled)e.currentTarget.querySelector("input").click();}}><input type="color" value={value} onChange={e=>onChange(e.target.value)} disabled={disabled}/><span className="color-hex">{value}</span><span className="color-swatch" style={{background:value}}/></div></label>;
}

const recent = [
  { title: "AI 如何改变普通人的生活", type: "数字人口播", status: "生成中", time: "刚刚", tone: "violet" },
  { title: "为什么小习惯能带来大改变", type: "素材混剪", status: "已完成", time: "今天 14:32", tone: "blue" },
  { title: "三分钟了解清洁能源", type: "素材混剪", status: "已完成", time: "昨天 19:08", tone: "amber" },
];

// 统计数字滚动动画（值变化时 600ms 滚动，不变不触发）
function CountUp({value,duration=600,format}){
  const [display,setDisplay]=useState(value);
  const ref=useRef(value);
  useEffect(()=>{
    const start=ref.current; const end=Number(value)||0; const t0=performance.now();
    if(start===end){setDisplay(end);return;}
    let raf;
    const step=t=>{
      const p=Math.min(1,(t-t0)/duration);
      const eased=1-Math.pow(1-p,3);
      setDisplay(Math.round(start+(end-start)*eased));
      if(p<1){raf=requestAnimationFrame(step);}else{ref.current=end;}
    };
    raf=requestAnimationFrame(step);
    return ()=>{cancelAnimationFrame(raf);ref.current=end;};
  },[value,duration]);
  return <>{format?format(display):display}</>;
}
function Logo() {
  return <div className="brand"><div className="brand-mark"><VideoCamera weight="fill" /></div><div><strong>ZEUS</strong><span>VIDEO STUDIO</span></div></div>;
}

function Sidebar({ page, setPage, user, onLogout }) {
  return <aside className="sidebar">
    <Logo />
    <nav className="nav-list">
      <p className="nav-label">工作台</p>
      {nav.filter(item => item.id !== "admin" || user?.role === "admin").map(item => { const Icon = item.icon; return <button key={item.id} className={page === item.id ? "nav-item active" : "nav-item"} onClick={() => setPage(item.id)}><Icon size={19} weight={page === item.id ? "fill" : "regular"}/><span>{item.label}</span>{page === item.id && <i />}</button>; })}
    </nav>
    <div className="sidebar-bottom">
      <div className="mini-status"><span className="dot success"/><div><strong>系统运行正常</strong><small>本地服务 · 已连接</small></div></div>
      <button className="profile" onClick={onLogout}><UserCircle size={32} weight="fill"/><div><strong>{user?.username || "用户"}</strong><span>{user?.role === "admin" ? "管理员" : "普通用户"}</span></div><SignOut size={18}/></button>
    </div>
  </aside>;
}

export function Header({ title, eyebrow }) {
  const [notice,setNotice]=useState(false);
  return <header className="topbar"><div><span className="eyebrow">{eyebrow}</span><h1>{title}</h1></div><div className="top-actions"><div style={{position:"relative"}}><button className="icon-btn" onClick={()=>setNotice(!notice)}><Bell size={19}/></button>{notice&&<div className="notice-pop">暂无新通知<br/>任务进度请在“我的作品”中查看</div>}</div><button className="service-pill"><span className="dot success"/>系统在线</button></div></header>;
}

function Dashboard({ goCreate, goWorks, goSettings }) {
  const [tasks,setTasks]=useState([]);
  const [cfg,setCfg]=useState(null);
  const [credits,setCredits]=useState(null);
  useEffect(()=>{let live=true;async function load(){try{const d=await api.tasks(1,50);if(live)setTasks(d.tasks||[]);}catch(e){}}load();const t=setInterval(load,10000);api.getSettings().then(setCfg).catch(()=>{});api.digitalHumanCredits().then(d=>setCredits(d.credits)).catch(()=>{});return()=>{live=false;clearInterval(t);};},[]);
  const app=cfg?.app||{};
  const llmKey=(app.llm_provider||"moonshot").replace(/_provider$/, "")||"moonshot";
  const llmKeyField=llmKey==="openai"?"openai_api_key":llmKey==="gemini"?"gemini_api_key":llmKey==="deepseek"?"deepseek_api_key":llmKey==="qwen"?"qwen_api_key":llmKey==="grok"?"grok_api_key":"moonshot_api_key";
  const services=[
    ["大模型", (app.llm_provider||"Moonshot") + (app[llmKeyField]?"":" · 未配置 Key"), app[llmKeyField]?"ok":"warn"],
    ["视频素材", (app.pexels_api_keys?.[0]?"Pexels":"未配置") + (app.pixabay_api_keys?.[0]||app.coverr_api_keys?.[0]?" + 其他":"") , app.pexels_api_keys?.[0]?"ok":"warn"],
    ["语音合成", "Edge TTS" + (cfg?.azure?.speech_key?" + Azure":"") , "ok"],
    ["数字人", app.hifly_api_key?(credits!==null?`Hifly · ${Number(credits).toLocaleString()} 积分`:"Hifly · 已配置"):"Hifly · 未配置", app.hifly_api_key?"ok":"warn"],
  ];
  const total=tasks.length;
  const processing=tasks.filter(t=>t.state===4||(t.state!==-1&&t.state!==1&&t.progress<100)).length;
  const done=tasks.filter(t=>t.state===1||t.progress>=100).length;
  const failed=tasks.filter(t=>t.state===-1).length;
  const rate=total?Math.round(done/Math.max(done+failed,1)*100):0;
  const active=tasks.find(t=>t.state===4||(t.state!==-1&&t.state!==1&&t.progress<100));
  const recent=tasks.slice(0,3).map((task,index)=>{const raw=task.params?.video_subject||`视频任务 ${task.task_id.slice(0,8)}`;return {title:raw.length>24?raw.slice(0,24)+"…":raw,type:task.params?.video_source==="hifly"?"数字人口播":"素材混剪",status:task.state===-1?"失败":task.progress>=100?"已完成":"生成中",tone:["violet","blue","amber","cyan","green","rose"][index%6],task};});
  async function download(w){try{const t=await api.task(w.task_id);const u=t.videos?.[0];if(!u)return;const a=document.createElement("a");a.href=u;a.download="";a.click();}catch(e){}}
  return <div className="page-wrap">
    <Header title="创作总览" eyebrow="STUDIO OVERVIEW" />
    {active&&<section className="task-banner"><div className="task-thumb"><Waveform size={22}/></div><div><span>继续创作 · 生成中</span><strong>{active.params?.video_subject||"视频生成中"}</strong><small>正在后台生成，可前往“我的作品”查看进度</small></div><div className="progress-area"><span>{active.progress||0}%</span><div className="progress"><i style={{width:`${active.progress||0}%`}}/></div></div><button onClick={goWorks}>查看进度 <ArrowRight size={16}/></button></section>}
    <div className="dashboard-grid">
      <section className="hero-card">
        <div className="hero-glow"/><span className="eyebrow gold">ONE IDEA → ONE VIDEO</span><div className="hero-icon"><Sparkle size={30} weight="fill"/></div><h2>创建口播视频</h2><p>输入主题或文案，自动完成配音、画面、字幕、音乐与视频合成。</p><button className="primary" onClick={goCreate}>开始创作 <ArrowRight size={18}/></button>
      </section>
      <section className="metrics">
        <div className="metric large"><div><span>全部作品</span><strong><CountUp value={total}/></strong><small>{total?`共 ${total} 个任务`:"还没有作品"}</small></div><FilmSlate size={23}/></div>
        <div className="metric"><div><span>生成中</span><strong><CountUp value={processing}/></strong></div><Clock size={21}/></div>
        <div className="metric cyan"><div><span>成功率</span><strong><CountUp value={rate}/>%</strong></div><ListChecks size={21}/></div>
      </section>
      <section className="panel recent-panel"><div className="panel-title"><h3>最近作品</h3><button onClick={goWorks}>查看全部 <CaretRight/></button></div>{recent.length?recent.map((r,i)=><div className="work-row" key={r.title}><div className={`work-cover ${r.tone}`}><Play size={18} weight="fill"/></div><div className="work-main"><strong>{r.title}</strong><span>{r.type}</span></div><span className={r.status==="生成中"?"badge processing":r.status==="失败"?"badge failed":"badge done"}>{r.status}</span>{r.status==="已完成"&&<button className="row-action" data-tip="下载视频" onClick={()=>download(r.task)}><DownloadSimple size={18}/></button>}</div>):<div className="work-row"><div className="work-main"><strong>还没有作品</strong><span>完成一次视频生成后，作品会出现在这里</span></div></div>}</section>
      <section className="panel service-panel"><div className="panel-title"><h3>服务状态</h3><button onClick={goSettings}>管理服务 <CaretRight/></button></div>{services.map(s=><div className="service-row" key={s[0]}><div><span className={`dot ${s[2] === "ok" ? "success" : "warning"}`}/><span>{s[0]}</span></div><strong>{s[1]}</strong></div>)}</section>
    </div>
  </div>;
}

function StepRail({ active, setActive }) {
  return <div className="step-rail">{steps.map((s,i)=><button key={s} className={i === active ? "step active" : i < active ? "step done" : "step"} onClick={()=>setActive(i)}><span>{i < active ? <Check weight="bold"/> : i+1}</span><div><small>STEP 0{i+1}</small><strong>{s}</strong></div>{i < steps.length-1 && <i/>}</button>)}</div>;
}

function ScriptStep({ script, setScript, subject, setSubject, initialMode, terms, setTerms, generatingTerms, onGenerateTerms, language, setLanguage, paragraphNumber, setParagraphNumber, scriptPrompt, setScriptPrompt, systemPrompt, setSystemPrompt }) {
  const [mode,setMode]=useState("draft"); // "draft"（文案创作，主题+文案一体）| "douyin"
  const [advOpen,setAdvOpen]=useState(false);
  const [generating,setGenerating]=useState(false);
  const [showPreview,setShowPreview]=useState(false);
  const [defaultSysPrompt,setDefaultSysPrompt]=useState("");
  const [errMsg,setErrMsg]=useState("");
  const [douyinUrl,setDouyinUrl]=useState("");
  const [extracting,setExtracting]=useState(false);       // 提取任务进行中
  const [douyinTask,setDouyinTask]=useState(null);         // 提取任务状态（阶段/进度）
  const [douyinResult,setDouyinResult]=useState(null);     // 提取完成结果
  const [douyinError,setDouyinError]=useState("");
  const [rewriting,setRewriting]=useState(false);
  const [rewriteResult,setRewriteResult]=useState("");
  const [rewriteError,setRewriteError]=useState("");
  const [rewriteMode,setRewriteMode]=useState("dedup");
  const [rewriteStyle,setRewriteStyle]=useState("小红书种草");
  const [rewriteDuration,setRewriteDuration]=useState(60);
  const [splitCount,setSplitCount]=useState(3);
  const [appliedText,setAppliedText]=useState("");
  const pollRef=useRef(null);
  const paraPct=((paragraphNumber-1)/(10-1))*100;
  useEffect(()=>{api.scriptPrompts().then(d=>setDefaultSysPrompt(d.default_system_prompt||"")).catch(()=>{});},[]);
  // ---- 抖音异步任务：轮询 + 第一步草稿（切页面/刷新恢复）----
  function stopPoll(){if(pollRef.current){clearInterval(pollRef.current);pollRef.current=null;}}
  async function pollOnce(){
    const draft=getDraft();
    if(draft?.extractTaskId){
      try{
        const t=await api.douyinTaskStatus(draft.extractTaskId);
        setDouyinTask(t);
        if(t.status==="done"){setDouyinResult(t.result);setExtracting(false);setDouyinError("");}
        else if(t.status==="error"){setExtracting(false);setDouyinError(t.error||"提取失败");stopPoll();}
      }catch(e){setExtracting(false);setDouyinError("任务不存在或已过期，请重新提取");stopPoll();}
    }
    if(draft?.rewriteTaskId){
      try{
        const t=await api.douyinTaskStatus(draft.rewriteTaskId);
        if(t.status==="done"){setRewriting(false);setRewriteResult(t.result?.rewritten||"");setRewriteError("");}
        else if(t.status==="error"){setRewriting(false);setRewriteError(t.error||"改写失败");}
      }catch(e){setRewriting(false);}
    }
  }
  function startPoll(){stopPoll();pollRef.current=setInterval(pollOnce,2000);pollOnce();}
  // 切页面/刷新后恢复整个第一步草稿：自动回到之前的 tab，任务进度/结果接着展示。
  // 声明在保存 effect 之前；保存 effect 跳过首次渲染，避免初始空值覆盖草稿。
  useEffect(()=>{
    const draft=getDraft();
    if(!draft||initialMode)return; // 编辑作品模式不恢复草稿
    // 旧版草稿 mode 为 topic/script/douyin，合并后统一归一为 draft/douyin
    setMode(draft.mode==="douyin"?"douyin":"draft");
    if(typeof draft.subject==="string")setSubject(draft.subject);
    if(typeof draft.script==="string")setScript(draft.script);
    if(typeof draft.terms==="string")setTerms(draft.terms);
    if(draft.language)setLanguage(draft.language);
    if(draft.paragraphNumber)setParagraphNumber(draft.paragraphNumber);
    if(typeof draft.scriptPrompt==="string")setScriptPrompt(draft.scriptPrompt);
    if(typeof draft.systemPrompt==="string")setSystemPrompt(draft.systemPrompt);
    if(draft.dyUrl)setDouyinUrl(draft.dyUrl);
    if(draft.rewritten)setRewriteResult(draft.rewritten);
    if(draft.extractTaskId){
      api.douyinTaskStatus(draft.extractTaskId).then(t=>{
        setDouyinTask(t);
        if(t.status==="done"){setDouyinResult(t.result);}
        else if(t.status==="error"){setDouyinError(t.error||"提取失败");}
        else{setExtracting(true);startPoll();}
      }).catch(()=>setDouyinError("之前的提取任务已过期，可重新提取"));
    }
    if(draft.rewriteTaskId){
      api.douyinTaskStatus(draft.rewriteTaskId).then(t=>{
        if(t.status==="done"){setRewriteResult(t.result?.rewritten||"");}
        else if(t.status==="error"){setRewriteError(t.error||"改写失败");}
        else{setRewriting(true);startPoll();}
      }).catch(()=>{});
    }
    return stopPoll;
  },[]);
  // 第一步表单 + 抖音状态统一持久化（任务 id 由 douyinTask 驱动写入）。
  // 首次渲染跳过：恢复 effect 会把草稿值 setState 回来，本 effect 随后保存。
  const firstRender=useRef(true);
  useEffect(()=>{
    if(firstRender.current){firstRender.current=false;return;}
    if(initialMode)return; // 编辑作品模式不覆盖草稿
    saveDraft({
      ...(getDraft()||{}),
      mode, subject, script, terms, language, paragraphNumber, scriptPrompt, systemPrompt,
      dyUrl: douyinUrl,
      extractTaskId: douyinTask?.task_id||null,
      rewritten: rewriteResult,
    });
  },[mode,subject,script,terms,language,paragraphNumber,scriptPrompt,systemPrompt,douyinUrl,douyinTask,rewriteResult,initialMode]);
  async function startExtract(){
    if(!douyinUrl.trim()){setErrMsg("请先粘贴抖音链接或作品 ID");return;}
    setErrMsg("");setDouyinError("");setRewriteError("");setRewriteResult("");setAppliedText("");
    setDouyinResult(null);setDouyinTask(null);setExtracting(true);
    try{
      const d=await api.douyinExtract({url:douyinUrl.trim()});
      // 立即把任务 id 写入草稿：pollOnce 依赖它查询任务。
      // 不能等 douyinTask state 回写（那依赖轮询先查到任务，会死循环）。
      saveDraft({...(getDraft()||{}),dyUrl:douyinUrl.trim(),rewriteTaskId:null,extractTaskId:d.task_id});
      startPoll();
    }catch(e){setExtracting(false);setErrMsg(e.message||"提取失败");}
  }
  async function startRewrite(){
    if(!douyinResult?.text)return;
    setRewriting(true);setRewriteError("");setAppliedText("");
    const body={text:douyinResult.text,mode:rewriteMode};
    if(rewriteMode==="shorten")body.target_duration=rewriteDuration;
    if(rewriteMode==="style")body.style=rewriteStyle;
    if(rewriteMode==="split")body.split_count=splitCount;
    try{
      const d=await api.douyinRewrite(body);
      saveDraft({...(getDraft()||{}),rewriteTaskId:d.task_id});
      startPoll();
    }catch(e){setRewriting(false);setRewriteError(e.message||"改写失败");}
  }
  function useScript(text){
    // 保留草稿（切页面回来仍可查看原文/改写），仅停止轮询
    setScript(text);setAppliedText("已填入文案框，可继续编辑或进入下一步");
    stopPoll();setExtracting(false);
  }
  async function generateTermsLocal(){
    if(!script.trim()){setErrMsg("请先填写视频文案");return;}
    setErrMsg("");
    try{
      await onGenerateTerms();
    }catch(e){setErrMsg(e.message||"生成失败")}
  }
  async function generateScript(){
    if(!subject.trim()){setErrMsg("请先填写视频主题");return;}
    setGenerating(true);setErrMsg("");
    try{
      const d=await api.generateScript({video_subject:subject,video_language:language,paragraph_number:paragraphNumber,video_script_prompt:scriptPrompt,custom_system_prompt:systemPrompt});
      setScript(d.video_script||"");
    }catch(e){setErrMsg(e.message||"生成失败")}finally{setGenerating(false)}
  }
  function resetToDefault(){
    setScriptPrompt("");
    setSystemPrompt(defaultSysPrompt);
  }
  function buildPreviewPrompt(){
    const sys = systemPrompt.trim() || defaultSysPrompt || "";
    let user = `Video Subject: ${subject || "(未填写)"}\n\nNumber of paragraphs: ${paragraphNumber}`;
    if(language) user += `\n\nLanguage of the video script: ${language}`;
    if(scriptPrompt.trim()) user += `\n\nAdditional requirements for the script:\n${scriptPrompt.trim()}`;
    return `${sys}\n\n---\n\n${user}`;
  }
  return <div className="step-content">
    <div className="section-heading"><span>01</span><div><h2>从文案开始</h2><p>输入一个主题让 AI 撰写，粘贴完整口播文案，或从抖音链接提取文案并改写。</p></div></div>
    <div className="segmented"><button className={mode==="draft"?"active":""} onClick={()=>{setMode("draft");setErrMsg("");}}>文案创作</button><button className={mode==="douyin"?"active":""} onClick={()=>{setMode("douyin");setErrMsg("");}}>抖音链接</button></div>
    {errMsg && <div className="form-error">{errMsg}</div>}
    {mode==="douyin" ? <>
      <label className="field-label">抖音链接 / 作品 ID</label>
      <div className="douyin-input-row">
        <input className="douyin-url-input" value={douyinUrl} onChange={e=>setDouyinUrl(e.target.value)} placeholder="粘贴抖音分享链接或作品 ID，如 https://v.douyin.com/xxxxx/"/>
        <button className="primary" onClick={startExtract} disabled={extracting||!douyinUrl.trim()} style={{flexShrink:0}}><Sparkle/>{extracting?<span className="btn-spinner"/>:null}{extracting?"提取中…":"开始提取"}</button>
      </div>
      <small className="char-count">自动解析 → 查询数据 → 下载音频 → 本地语音识别，全程后台执行，可随时切换页面，回来接着看进度</small>
      {errMsg && <div className="form-error">{errMsg}</div>}

      {/* 提取进度：步骤指示器 */}
      {extracting && <div className="extract-panel">
        <div className="extract-steps">
          {EXTRACT_STEPS.map((s,i)=>{
            const idx=EXTRACT_STEPS.findIndex(x=>x.key===(douyinTask?.stage||"resolve"));
            const done=i<idx; const active=i===idx;
            return <div key={s.key} className={"extract-step"+(active?" active":"")+(done?" done":"")}><span>{done?<Check weight="bold"/>:i+1}</span><em>{s.label}</em></div>;
          })}
        </div>
        <div className="extract-status"><span className="dot pulse"/><span className="extract-msg">{douyinTask?.message||"正在准备…"}</span><strong>{douyinTask?.progress||0}%</strong></div>
        {douyinTask?.video_info?.title && <div className="douyin-found"><Check weight="bold"/>已找到视频：<strong>{douyinTask.video_info.title||"未命名视频"}</strong><span>{douyinTask.video_info.author||"未知作者"} · {fmtDuration(douyinTask.video_info.duration_ms)}</span></div>}
      </div>}

      {/* 提取失败 */}
      {douyinError && <div className="form-error">提取失败：{douyinError}<button className="ghost retry" onClick={()=>{setDouyinError("");startExtract();}}>重试</button></div>}

      {/* 结果区：原文 + 一键改写 + 风格选择 + 使用文案 */}
      {douyinResult && !extracting && <div className="douyin-result">
        <div className="douyin-meta">
          {douyinResult.cover_url && <img src={douyinResult.cover_url} alt="" className="douyin-cover" onError={e=>{e.target.style.display="none";}}/>}
          <div><strong>{douyinResult.title||"未命名视频"}</strong><span>{douyinResult.author||"未知作者"} · {fmtDuration(douyinResult.duration_ms)}</span></div>
        </div>
        <label className="field-label">提取的原文 · {douyinResult.text.length} 字</label>
        <div className="douyin-original"><pre>{douyinResult.text}</pre></div>
        <label className="field-label" style={{marginTop:"16px"}}>AI 改写风格</label>
        <div className="rewrite-modes">
          {REWRITE_OPTIONS.map(opt=>{const Icon=opt.icon;const active=rewriteMode===opt.value;return <button key={opt.value} type="button" className={"rewrite-mode"+(active?" active":"")} onClick={()=>setRewriteMode(opt.value)}><Icon size={15} weight={active?"fill":"regular"}/><span>{opt.label}</span><small>{opt.desc}</small></button>;})}
        </div>
        {(rewriteMode==="shorten"||rewriteMode==="style"||rewriteMode==="split") && <div className="rewrite-params">
          {rewriteMode==="shorten"&&<CustomSelect label="目标时长" value={String(rewriteDuration)} onChange={v=>setRewriteDuration(Number(v))} options={[{value:"30",label:"约 30 秒"},{value:"60",label:"约 60 秒"},{value:"90",label:"约 90 秒"},{value:"120",label:"约 120 秒"}]}/>}
          {rewriteMode==="style"&&<label>目标风格<input className="douyin-url-input" value={rewriteStyle} onChange={e=>setRewriteStyle(e.target.value)} placeholder="如：小红书种草 / 新闻稿 / 幽默"/></label>}
          {rewriteMode==="split"&&<CustomSelect label="拆条数量" value={String(splitCount)} onChange={v=>setSplitCount(Number(v))} options={[{value:"2",label:"2 条"},{value:"3",label:"3 条"},{value:"4",label:"4 条"},{value:"5",label:"5 条"}]}/>}
        </div>}
        <button className="primary rewrite-main" onClick={startRewrite} disabled={rewriting}><Sparkle weight="fill"/>{rewriting?<span className="btn-spinner"/>:null}{rewriting?"AI 改写中…":"AI 一键改写"}</button>
        {rewriteError && <div className="form-error">改写失败：{rewriteError}</div>}
        {rewriteResult && <div className="rewrite-result">
          <label className="field-label">改写结果 · {rewriteResult.length} 字</label>
          <textarea className="script-input tall" readOnly value={rewriteResult}/>
          <button className="primary" onClick={()=>useScript(rewriteResult)}><Check weight="bold"/>使用此文案</button>
        </div>}
        <div className="douyin-actions"><button className="ghost" onClick={()=>useScript(douyinResult.text)}><Check size={13}/>直接使用原文</button></div>
        {appliedText && <div className="douyin-applied"><Check weight="bold"/>{appliedText}</div>}
      </div>}
    </> : <>
      <label className="field-label">视频主题</label>
      <textarea className="script-input" value={subject} onChange={e=>setSubject(e.target.value)} placeholder="例如：AI 如何改变普通人的日常生活"/>
      <div className="form-grid">
        <CustomSelect label="文案语言" value={language} onChange={setLanguage} options={[{value:"",label:"自动检测"},{value:"zh-CN",label:"简体中文"},{value:"en-US",label:"English"},{value:"ja-JP",label:"日本語"},{value:"ko-KR",label:"한국어"}]}/>
        <label>段落数 <span className="v">{paragraphNumber} 段</span><input type="range" className="gold-range" style={{"--fill":paraPct+"%"}} min="1" max="10" value={paragraphNumber} onChange={e=>setParagraphNumber(Number(e.target.value))}/><div className="paragraph-scale"><span>1</span><span>10</span></div></label>
      </div>
      <div className="advanced-panel">
        <div className={`advanced-head ${advOpen?"open":""}`} onClick={()=>setAdvOpen(!advOpen)}>
          <CaretRight size={13}/><strong>高级脚本设置</strong><span>自定义文案要求 + 系统提示词</span>
        </div>
        {advOpen && <div className="advanced-body">
          <label>自定义文案要求（video_script_prompt）
            <textarea value={scriptPrompt} onChange={e=>setScriptPrompt(e.target.value)} placeholder={"例如：语气更轻松，适合小红书风格，面向年轻用户，\n开头更有悬念，每段结尾留钩子吸引继续观看..."}/>
            <div className="advanced-hint">影响 AI 生成文案的风格、结构和侧重，留空使用默认提示。</div>
          </label>
          <label>系统提示词（custom_system_prompt）
            <textarea value={systemPrompt} onChange={e=>setSystemPrompt(e.target.value)} placeholder="自定义 AI 助手的角色设定和行为准则，留空使用默认系统提示词..."/>
            <div className="advanced-hint">顶层系统消息，用于约束 AI 的整体人设和输出规范。</div>
          </label>
          <div className="advanced-actions">
            <button className="ghost" onClick={resetToDefault}><ArrowCounterClockwise size={12}/> 恢复默认提示词</button>
            <button className="ghost" onClick={()=>setShowPreview(true)}><Eye size={12}/> 预览最终提示词</button>
          </div>
        </div>}
      </div>
      <div className="script-main-action"><button className="primary" onClick={generateScript} disabled={generating||!subject.trim()}><Sparkle/>{generating?<span className="btn-spinner"/>:null}{generating?"正在生成…":"AI 生成视频文案"}</button></div>
      <label className="field-label" style={{marginTop:"22px"}}>视频文案（AI 生成结果自动填入，也可直接粘贴编辑）</label>
      <textarea className="script-input tall" value={script} onChange={e=>setScript(e.target.value)} placeholder="在这里粘贴完整文案，或点击上方按钮由 AI 生成…"/>
      <small className="char-count">{script.length} 字 · 预计配音 {Math.round(script.length/3.5)} 秒</small>
      <button className="secondary" onClick={generateTermsLocal} disabled={generatingTerms||!script.trim()} style={{marginTop:"16px",width:"100%",justifyContent:"center",height:"42px"}}><Sparkle/>{generatingTerms?<span className="btn-spinner"/>:null}{generatingTerms?"正在生成…":"AI 根据文案生成视频关键词"}</button>
      <label className="field-label" style={{marginTop:"20px"}}>视频关键词（英文，用于素材匹配）</label>
      <textarea className="script-input compact" value={terms} onChange={e=>setTerms(e.target.value)} placeholder="例如：ai, technology, future, robot…"/>
      <small className="char-count">{terms?terms.split(",").map(t=>t.trim()).filter(Boolean).length:0} 个关键词</small>
    </>}
    {showPreview && <div className="script-preview-modal" onClick={()=>setShowPreview(false)}>
      <div className="script-preview-box" onClick={e=>e.stopPropagation()}>
        <div className="script-preview-head"><strong>最终提示词预览</strong><button onClick={()=>setShowPreview(false)}><X size={16}/></button></div>
        <div className="script-preview-body">{buildPreviewPrompt()}</div>
      </div>
    </div>}
  </div>;
}

function VisualStep({
  source, setSource,
  avatar, setAvatar,
  drive, setDrive,
  rawOutput, setRawOutput,
  digitalHumanVoice, setDigitalHumanVoice,
  digitalHumanTemplate, setDigitalHumanTemplate,
  subShow, setSubShow,
  subFontName, setSubFontName,
  subFontSize, setSubFontSize,
  subPrimaryColor, setSubPrimaryColor,
  subOutlineColor, setSubOutlineColor,
  subWidth, setSubWidth,
  subHeight, setSubHeight,
  subPosX, setSubPosX,
  subPosY, setSubPosY,
  aspect, setAspect,
  concatMode, setConcatMode,
  clipDuration, setClipDuration,
  onNavigate,
  videoMaterials, setVideoMaterials,
  transitionMode, setTransitionMode,
  videoCount, setVideoCount,
  clipSpeed, setClipSpeed,
  matchMaterials, setMatchMaterials,
}) {
  const [avatars, setAvatars] = useState([]);
  const [hiflyVoices, setHiflyVoices] = useState([]);
  const [voiceLoading, setVoiceLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [libLoading, setLibLoading] = useState(false);
  const [subPanelOpen, setSubPanelOpen] = useState(true);
  const [fontCustom, setFontCustom] = useState(() => {
    const f = (typeof subFontName === "string" ? subFontName : "").trim();
    return f !== "" && !HIFLY_FONT_OPTIONS.includes(f);
  });
  const fileRef = useRef(null);

  useEffect(() => {
    if (source !== "hifly") return;
    let live = true;
    api.digitalHumans()
      .then(d => { if (live) setAvatars(d.digital_humans || []); })
      .catch(() => {});
    return () => { live = false; };
  }, [source]);

  useEffect(() => {
    if (source !== "hifly" || drive !== "tts") return;
    let live = true;
    setVoiceLoading(true);
    api.digitalHumanVoices()
      .then(d => { if (live) setHiflyVoices(d.voices || d.digital_human_voices || []); })
      .catch(() => {})
      .finally(() => { if (live) setVoiceLoading(false); });
    return () => { live = false; };
  }, [source, drive]);

  useEffect(() => {
    if (source !== "local") return;
    let live = true;
    setLibLoading(true);
    api.getMaterials()
      .then(d => {
        if (!live) return;
        const lib = (d.files || []).map(f => ({ provider: "local", url: f.file, duration: 0 }));
        setVideoMaterials(prev => {
          const urls = new Set((prev || []).map(m => m.url));
          return [...(prev || []), ...lib.filter(m => !urls.has(m.url))];
        });
      })
      .catch(() => {})
      .finally(() => { if (live) setLibLoading(false); });
    return () => { live = false; };
  }, [source]);

  async function upload(files) {
    setUploading(true);
    try {
      const uploaded = [];
      for (const file of files) {
        const d = await api.uploadMaterial(file);
        uploaded.push({ provider: "local", url: d.file, duration: 0 });
      }
      setVideoMaterials([...videoMaterials, ...uploaded]);
    } catch (e) {
      console.error(e);
    } finally {
      setUploading(false);
    }
  }

  function removeMaterial(url) {
    setVideoMaterials(videoMaterials.filter(m => m.url !== url));
  }

  function resetSubStyle() {
    setFontCustom(false);
    setSubFontName("");
    setSubFontSize(100);
    setSubPrimaryColor("#FFFFFF");
    setSubOutlineColor("#000000");
    setSubWidth(600);
    setSubHeight(100);
    setSubPosX(60);
    setSubPosY(900);
  }

  const choices = [
    { id: "pexels", name: "在线素材", desc: "Pexels / Pixabay / Coverr", icon: ImageSquare },
    { id: "local", name: "本地素材", desc: "上传你自己的视频或图片", icon: UploadSimple },
    { id: "hifly", name: "数字人", desc: "使用 Hifly 形象生成口播", icon: Robot },
  ];

  const clipSpeedPct = ((clipSpeed - 0.5) / (2 - 0.5)) * 100;
  // Hifly 字幕区域数值按后端 schema 范围钳制，避免越界提交 422
  const clampNum = (v, min, max) => { const n = Number(v); if (Number.isNaN(n)) return min; return Math.min(max, Math.max(min, n)); };
  // 数字输入框：输入过程中只过滤非数字（允许临时超出范围，如先敲 "2" 再补成 "25"），
  // 失焦时才钳位到 [min,max]。逐键钳位会让 20~199 之间的值永远敲不进去。
  const clampOnBlur = (setter, min, max) => ({
    onChange: e => setter(e.target.value.replace(/[^\d]/g, "")),
    onBlur: e => setter(clampNum(e.target.value, min, max)),
  });

  const commonOptions = (
    <>
      <div className="form-grid three">
        <CustomSelect label="视频画幅" value={aspect} onChange={setAspect} options={[
          { value: "9:16", label: "竖屏 9:16" },
          { value: "16:9", label: "横屏 16:9" },
          { value: "1:1", label: "方形 1:1" },
        ]} />
        <CustomSelect label="素材排序" value={concatMode} onChange={setConcatMode} options={[
          { value: "sequential", label: "按文案顺序匹配" },
          { value: "random", label: "随机拼接" },
        ]} />
        <CustomSelect label="单片时长" value={clipDuration} onChange={v => setClipDuration(Number(v))} options={[3,4,5,6,8].map(x => ({ value: x, label: x + " 秒" }))} />
        <CustomSelect label="转场" value={transitionMode || ""} onChange={v => setTransitionMode(v || null)} options={[
          { value: "", label: "无转场" },
          ...["Shuffle","FadeIn","FadeOut","SlideIn","SlideOut","ZoomIn","ZoomOut"].map(x => ({ value: x, label: x })),
        ]} />
        <CustomSelect label="同时生成" value={videoCount} onChange={v => setVideoCount(Number(v))} options={[1,2,3,4,5].map(x => ({ value: x, label: String(x) }))} />
        <label>
          播放速度 <strong>{clipSpeed}x</strong>
          <input type="range" className="gold-range" style={{"--fill": clipSpeedPct + "%"}} min=".5" max="2" step=".05" value={clipSpeed} onChange={e => setClipSpeed(Number(e.target.value))} />
        </label>
      </div>
      <label className="check-row">
        <input type="checkbox" checked={matchMaterials} onChange={e => setMatchMaterials(e.target.checked)} />
        <span className="check-mark"><Check weight="bold" /></span>
        按文案顺序匹配画面
      </label>
    </>
  );

  return (
    <div className="step-content">
      <div className="section-heading">
        <span>02</span>
        <div>
          <h2>选择画面来源</h2>
          <p>素材混剪或数字人口播，只展示当前模式需要的选项。</p>
        </div>
      </div>

      <div className="choice-grid">
        {choices.map(c => {
          const I = c.icon;
          return (
            <button key={c.id} className={source === c.id ? "choice active" : "choice"} onClick={() => setSource(c.id)}>
              <I size={25} />
              <strong>{c.name}</strong>
              <span>{c.desc}</span>
              {source === c.id && <b><Check /></b>}
            </button>
          );
        })}
      </div>

      {source === "hifly" ? (
        <div className="config-card">
          <div className="config-title">
            <Robot />
            <div>
              <strong>数字人设置</strong>
              <span>调用 Hifly 在线服务，将消耗积分</span>
            </div>
          </div>

          <div className="avatar-picker">
            {avatars.length ? (
              avatars.map((a, i) => {
                const id = a.avatar || a.id || a.digital_human || "";
                const title = a.title || a.name || `数字人 ${i + 1}`;
                const cat = classifyAvatar(title);
                const Icon = cat.icon;
                const isActive = avatar === id;
                return (
                  <button key={id || i} className={`av-item ${isActive ? "active" : ""}`} onClick={() => setAvatar(id)}>
                    <div className={`av-avatar ${cat.cls}`}><Icon size={16} weight="duotone" /></div>
                    <div className="av-info">
                      <strong>{title}</strong>
                      <span>{cat.label} · {a.kind === 1 ? "我的" : "公共"}</span>
                    </div>
                    {isActive && <div className="av-check"><Check /></div>}
                  </button>
                );
              })
            ) : (
              <button className="av-empty" onClick={onNavigate}>
                <UserCircle />未配置或加载失败
              </button>
            )}
            <button className="av-item av-add" onClick={onNavigate}>
              <div className="av-avatar cat-default"><Plus /></div>
              <div className="av-info">
                <strong>管理数字人</strong>
                <span>查看全部资产或克隆</span>
              </div>
            </button>
          </div>

          <div className="form-grid">
            <CustomSelect label="驱动方式" value={drive} onChange={setDrive} options={[
              { value: "audio", label: "项目配音驱动" },
              { value: "tts", label: "Hifly 文本音色" },
            ]} />
            <CustomSelect label="成片处理" value={rawOutput ? "raw" : "compose"} onChange={v => setRawOutput(v === "raw")} options={[
              { value: "compose", label: "叠加字幕和音乐" },
              { value: "raw", label: "原样输出" },
            ]} />
            <CustomSelect label="视频画幅" value={aspect} onChange={setAspect} options={[
              { value: "9:16", label: "竖屏 9:16" },
              { value: "16:9", label: "横屏 16:9" },
              { value: "1:1", label: "方形 1:1" },
            ]} />
            <div className="form-note span-2">
              Hifly 按数字人原始画幅输出，「叠加字幕和音乐」时会按此处画幅自动裁切适配。
            </div>
          </div>

          {drive === "tts" && (
            <div className="tts-config-block">
              <div className="tts-block-head">
                <div className="tts-block-icon"><Sliders size={16} /></div>
                <div>
                  <strong>文本音色配置</strong>
                  <span>Hifly 直接用文案生成语音与口型</span>
                </div>
              </div>

              <div className="tts-block-body">
                <CustomSelect
                  label="Hifly 音色"
                  value={digitalHumanVoice}
                  onChange={setDigitalHumanVoice}
                  options={hiflyVoices.map(v => ({
                    value: v.voice,
                    label: (v.title || v.name || v.voice) + (v.kind === 1 ? " · 我的" : " · 公共"),
                  }))}
                  placeholder={voiceLoading ? "正在加载音色…" : (hiflyVoices.length ? "请选择音色" : "未加载到音色，请检查 Hifly 配置")}
                />

                <label className="tpl-input-wrap">
                  <span className="field-label">网感模板 ID <em>（可选）</em></span>
                  <input
                    value={digitalHumanTemplate}
                    onChange={e => setDigitalHumanTemplate(e.target.value)}
                    placeholder="填写模板 ID，留空则不使用"
                  />
                  <small>模板 ID 可在 Hifly 个人中心 → 网感模板 中查看</small>
                </label>

                <div className="sub-source-switch">
                  <span className="field-label">字幕来源</span>
                  <div className="pill-switch">
                    <button className={subShow ? "active" : ""} onClick={() => setSubShow(true)}>
                      <Subtitles size={12} />Hifly 内置字幕
                    </button>
                    <button className={!subShow ? "active" : ""} onClick={() => setSubShow(false)}>
                      <VideoCamera size={12} />本地字幕（第 4 步）
                    </button>
                  </div>
                  <p className="pill-hint">
                    {subShow
                      ? "Hifly 端渲染字幕，速度快，样式可在下方自定义"
                      : "关闭内置字幕后，将使用第 4 步「字幕与音乐」的配置由本地生成"}
                  </p>
                </div>

                {subShow && (
                  <div className="sub-style-panel">
                    <div className="ssp-head" onClick={() => setSubPanelOpen(!subPanelOpen)}>
                      <span className="ssp-arrow" style={{ transform: subPanelOpen ? "rotate(90deg)" : "rotate(0)" }}>▶</span>
                      <strong>字幕样式</strong>
                      <button type="button" className="ssp-reset" onClick={e => { e.stopPropagation(); resetSubStyle(); }}>
                        <ArrowClockwise size={11} />重置
                      </button>
                    </div>

                    {subPanelOpen && (
                      <div className="ssp-body">
                        <div className="ssp-row">
                          <div className="ssp-field ssp-font-field">
                            <span className="ssp-label">字体</span>
                            <CustomSelect
                              value={fontCustom ? "__custom__" : (subFontName || "__custom__")}
                              onChange={f => {
                                if (f === "__custom__") {
                                  setFontCustom(true);
                                } else {
                                  setFontCustom(false);
                                  setSubFontName(f);
                                }
                              }}
                              options={[...HIFLY_FONT_OPTIONS, "__custom__"].map(f => ({ value: f, label: f === "__custom__" ? "自定义…" : f }))}
                            />
                            {fontCustom && (
                              <input
                                className="ssp-input ssp-font-custom"
                                type="text"
                                value={subFontName}
                                onChange={e => setSubFontName(e.target.value)}
                                placeholder="输入字体名称（在飞影后台查看）"
                              />
                            )}
                          </div>
                          <div className="ssp-field">
                            <span className="ssp-label">字号</span>
                            <input className="ssp-input" type="text" inputMode="numeric" value={subFontSize} {...clampOnBlur(setSubFontSize, 20, 200)} />
                          </div>
                          <div className="ssp-field ssp-color-field" onClick={e => e.currentTarget.querySelector('input').click()}>
                            <span className="ssp-label">主色</span>
                            <div className="ssp-color-box">
                              <input type="color" value={subPrimaryColor} onChange={e => setSubPrimaryColor(e.target.value)} />
                              <span className="ssp-color-swatch" style={{background: subPrimaryColor}}></span>
                            </div>
                          </div>
                          <div className="ssp-field ssp-color-field" onClick={e => e.currentTarget.querySelector('input').click()}>
                            <span className="ssp-label">描边</span>
                            <div className="ssp-color-box">
                              <input type="color" value={subOutlineColor} onChange={e => setSubOutlineColor(e.target.value)} />
                              <span className="ssp-color-swatch" style={{background: subOutlineColor}}></span>
                            </div>
                          </div>
                        </div>

                        <div className="ssp-row">
                          <div className="ssp-field">
                            <span className="ssp-label">宽</span>
                            <input className="ssp-input" type="text" inputMode="numeric" value={subWidth} {...clampOnBlur(setSubWidth, 0, 2000)} />
                          </div>
                          <div className="ssp-field">
                            <span className="ssp-label">高</span>
                            <input className="ssp-input" type="text" inputMode="numeric" value={subHeight} {...clampOnBlur(setSubHeight, 0, 1000)} />
                          </div>
                          <div className="ssp-field">
                            <span className="ssp-label">X</span>
                            <input className="ssp-input" type="text" inputMode="numeric" value={subPosX} {...clampOnBlur(setSubPosX, 0, 4000)} />
                          </div>
                          <div className="ssp-field">
                            <span className="ssp-label">Y</span>
                            <input className="ssp-input" type="text" inputMode="numeric" value={subPosY} {...clampOnBlur(setSubPosY, 0, 4000)} />
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="config-card">
          {source === "local" && (
            <div className="upload-card">
              <input ref={fileRef} type="file" multiple hidden accept="video/*,image/*" onChange={e => {
                if (e.target.files?.length) upload([...e.target.files]);
                e.target.value = "";
              }} />
              <div className="upload-card-top">
                <div className="upload-card-icon"><UploadSimple size={20} /></div>
                <div className="upload-card-info">
                  <strong>本地素材</strong>
                  <span>{libLoading ? "正在加载素材库…" : `已选择 ${videoMaterials.length} 个素材${videoMaterials.length ? "（含服务端素材库）" : ""}`}</span>
                </div>
                <button className="upload-btn" onClick={() => fileRef.current?.click()} disabled={uploading || libLoading}>
                  {uploading ? "正在上传…" : "选择本地素材"}
                </button>
              </div>
              {videoMaterials.length > 0 ? (
                <div className="local-materials-list">
                  {videoMaterials.map((m, i) => (
                    <span className="mat-chip" key={i}>
                      {m.url.split(/[\\/]/).pop()}
                      <button onClick={() => removeMaterial(m.url)} className="chip-remove" data-tip="移除素材"><X size={10} /></button>
                    </span>
                  ))}
                </div>
              ) : (
                <div className="upload-hint">
                  支持 mp4 / mov / avi / mkv / jpg / png，可多选。之前上传过的素材会自动出现在这里。
                </div>
              )}
            </div>
          )}
          {commonOptions}
        </div>
      )}
    </div>
  );
}
function VoiceStep({ voiceMode,setVoiceMode,voiceName,setVoiceName,rate,setRate,volume,setVolume,customAudioFile,setCustomAudioFile,audioUploading,onUploadAudio,onPreview,previewing,previewUrl,script,isHiflyTts }) {
  const [voiceGroups,setVoiceGroups]=useState([]);
  const [voiceLoading,setVoiceLoading]=useState(true);
  const audioRef=useRef(null);
  const fileRef=useRef(null);
  const ratePct=((rate-0.5)/(2-0.5))*100;
  const volPct=(volume/1.5)*100;
  useEffect(()=>{let live=true;api.voices().then(d=>{if(live){setVoiceGroups(d.groups||[]);setVoiceLoading(false);}}).catch(()=>setVoiceLoading(false));return()=>{live=false};},[]);
  const flatVoices=voiceGroups.flatMap(g=>g.voices||[]);
  const currentVoice=flatVoices.find(v=>v.value===voiceName);
  function playPreview(){
    if(voiceMode!=="tts")return;
    onPreview();
  }
  return <div className="step-content">
    <div className="section-heading"><span>03</span><div><h2>配置配音</h2><p>选择 AI 音色、上传录音，或制作无声视频。</p></div></div>
    {isHiflyTts&&<div className="hifly-voice-notice"><Robot size={16}/><div><strong>当前使用 Hifly 文本音色驱动</strong><span>配音由 Hifly 在生成数字人时直接合成，无需在此处配置。以下设置仅在「项目配音驱动」模式生效。</span></div></div>}
    <div className="segmented">
      <button className={voiceMode==="tts"?"active":""} onClick={()=>setVoiceMode("tts")}>AI 配音</button>
      <button className={voiceMode==="upload"?"active":""} onClick={()=>setVoiceMode("upload")}>上传音频</button>
      <button className={voiceMode==="none"?"active":""} onClick={()=>setVoiceMode("none")}>无配音</button>
    </div>

    {voiceMode==="tts" && <div className="voice-step-box">
      <div className="voice-tabs">
        {voiceGroups.map(g=><button key={g.provider} className={voiceGroups.find(x=>x.voices?.some(v=>v.value===voiceName))?.provider===g.provider?"active":""} onClick={()=>{const first=g.voices?.[0];if(first)setVoiceName(first.value);}}>{g.name}</button>)}
      </div>
      <div className="voice-list">
        {voiceLoading?<div className="voice-empty">加载中…</div>:
         voiceGroups.map(g=>{
           const isActive=g.voices?.some(v=>v.value===voiceName);
           if(!isActive)return null;
           return g.voices?.map(v=>
             <button key={v.value} className={voiceName===v.value?"voice active":"voice"} onClick={()=>setVoiceName(v.value)}>
               <div className="voice-play" onClick={e=>{e.stopPropagation();if(voiceName===v.value)playPreview();else{setVoiceName(v.value);setTimeout(playPreview,50);}}}><Play weight="fill"/></div>
               <div><strong>{v.label}</strong><span>{v.meta}</span></div>
               <Waveform/>
               {voiceName===v.value&&<Check/>}
             </button>
           );
         })}
      </div>
      <div className="range-grid">
        <label>语速 <strong>{Number(rate).toFixed(2)}x</strong><input type="range" className="gold-range" style={{"--fill":ratePct+"%"}} min=".5" max="2" step=".05" value={rate} onChange={e=>setRate(Number(e.target.value))}/></label>
        <label>音量 <strong>{Math.round(volume*100)}%</strong><input type="range" className="gold-range" style={{"--fill":volPct+"%"}} min="0" max="1.5" step=".05" value={volume} onChange={e=>setVolume(Number(e.target.value))}/></label>
      </div>
      <button className="secondary" onClick={playPreview} disabled={previewing||!script?.trim()}><Play weight="fill"/>{previewing?"正在生成试听…":"试听当前音色"}</button>
      {previewUrl&&<audio ref={audioRef} src={previewUrl} controls style={{width:"100%",marginTop:"12px",height:"36px"}}/>}
    </div>}

    {voiceMode==="upload" && <div className="voice-step-box">
      <input ref={fileRef} type="file" accept="audio/*" hidden onChange={e=>{if(e.target.files?.[0])onUploadAudio(e.target.files[0]);e.target.value="";}}/>
      <div className="upload-card" style={{marginBottom:0}}>
        <div className="upload-card-top">
          <div className="upload-card-icon"><UploadSimple size={20}/></div>
          <div className="upload-card-info"><strong>上传你的配音文件</strong><span>{customAudioFile?customAudioFile.split(/[\\/]/).pop():"支持 mp3 / m4a / aac / wav / flac / ogg"}</span></div>
          <button className="upload-btn" onClick={()=>fileRef.current?.click()} disabled={audioUploading}>{audioUploading?"上传中…":"选择文件"}</button>
        </div>
        <div className="upload-hint">上传后将直接作为视频配音，不经过 TTS 生成。最大 100 MB。</div>
      </div>
    </div>}

    {voiceMode==="none" && <div className="voice-step-box">
      <div className="mode-note"><X/>将生成无声视频；字幕仍将根据文案自动生成。</div>
    </div>}
  </div>;
}

function PreviewStep({ source, script, aspect, voiceMode, voiceName, customAudioFile, rate, subtitleEnabled, subtitleRenderer, bgmType, bgmVolume, avatar, digitalHumanDrive, submit, submitting, submitError, genTaskId, genTask, genPolling, onRestart }) {
  const voiceShort = voiceMode==="upload"?(customAudioFile?customAudioFile.split(/[\/]/).pop().slice(0,16)+"…":"自定义音频"):voiceMode==="none"?"无配音":(voiceName||"AI 音色").split(":").pop().replace(/-(Female|Male|Neural)$/i,"");
  const aspectLabel = aspect==="16:9"?"横屏 16:9 · 1920 × 1080":aspect==="1:1"?"方形 1:1 · 1080 × 1080":"竖屏 9:16 · 1080 × 1920";
  const subLabel = !subtitleEnabled?"字幕已关闭":subtitleRenderer==="vox"?"Vox 纸艺字幕":"经典字幕";
  const bgmLabel = bgmType==="random"?"随机本地音乐":bgmType==="custom"?"上传音乐":"不使用音乐";
  const done = genTask?.state===1;
  const failed = genTask?.state===-1;
  const generating = Boolean(genTaskId) && !done && !failed;
  const progress = Number(genTask?.progress||0);
  const videoUrl = done ? (genTask.videos?.[0]||"") : "";
  return <div className="step-content">
    <div className="section-heading"><span>05</span><div><h2>预览生成</h2><p>提交后原地查看生成进度，完成后直接预览成片并进入发布。</p></div></div>

    {!genTaskId && <>
      <div className="checklist"><div><span>文案</span><strong>{(script||"未填写").slice(0,40)}{script&&script.length>40?"…":""}</strong><small>{script.length} 字</small></div><div><span>画面</span><strong>{source==="hifly"?(avatar?"Hifly 数字人":"未选择数字人"):source==="local"?"本地素材":"在线素材 · Pexels"}</strong><small>{aspectLabel}</small></div><div><span>配音</span><strong>{voiceShort}</strong><small>{voiceMode==="tts"?`TTS · 语速 ${Number(rate).toFixed(2)}x`:voiceMode==="upload"?"自定义音频":"无声视频"}</small></div><div><span>字幕与音乐</span><strong>{subLabel} · {bgmLabel}</strong><small>{subtitleEnabled?"字幕开启":"无字幕"} · 音乐音量 {Math.round(bgmVolume*100)}%</small></div></div>
      {source==="hifly"&&<div className="cost-note"><Robot/><div><strong>本次将调用 Hifly 数字人服务</strong><span>{digitalHumanDrive==="tts"?"使用 Hifly 文本音色驱动":"使用项目配音驱动"}，请确保已配置 Token 和数字人形象。</span></div></div>}
      {submitError&&<div className="form-error">{submitError}</div>}
      <button className="primary submit" onClick={submit} disabled={submitting}>{submitting?"正在提交…":source==="hifly"?"生成数字人口播":"开始生成视频"}<ArrowRight/></button>
    </>}

    {generating && <div className="extract-panel">
      <div className="extract-status"><span className="dot pulse"/><span className="extract-msg">{genStageLabel(progress)} · 任务 {String(genTaskId).slice(0,8)}…</span><strong>{progress}%</strong></div>
      <div className="gen-progress"><i style={{width:progress+"%"}}/></div>
      <small className="char-count">生成全程后台执行，可随时切换页面，回来自动恢复进度；完成后右侧同步出成片预览</small>
    </div>}

    {done && <div className="gen-done">
      <div className="form-notice"><Check weight="bold"/> 视频生成完成 · {fmtDuration(genTask.audio_duration)} · {String(genTask.videos?.length||1)} 支成片</div>
      <div className="gen-player"><video src={videoUrl} controls autoPlay playsInline loop/></div>
      <div className="gen-actions">
        <a className="secondary" href={videoUrl} download target="_blank" rel="noreferrer"><DownloadSimple size={14}/> 下载成片</a>
        <button className="ghost" onClick={onRestart}><ArrowCounterClockwise size={13}/> 重新生成</button>
      </div>
      <small className="char-count">确认成片满意后，点击下方「下一步」进入一键发布</small>
    </div>}

    {failed && <div className="form-error">生成失败：{genTask.error||"未知错误"}{genTask.failed_stage?`（失败阶段：${genTask.failed_stage}）`:""}<button className="ghost retry" onClick={onRestart}>返回修改</button></div>}
  </div>;
}

// 平台展示元信息：phosphor 线性图标 + 统一金色体系（深色底金图标，
// 与全站调性一致；平台靠图标形状区分，不再使用品牌色块）
const PLATFORM_META = {
  douyin: { icon: MusicNotes, name: "抖音", desc: "视频 · 定时" },
  xiaohongshu: { icon: BookOpen, name: "小红书", desc: "视频 · 定时" },
  bilibili: { icon: Television, name: "B站", desc: "视频 · 分区" },
  tencent: { icon: ChatCircle, name: "视频号", desc: "视频 · 可存草稿" },
};
const RECORD_STATUS = {
  pending: { label: "排队中", cls: "pending" },
  running: { label: "发布中", cls: "running" },
  success: { label: "已发布", cls: "success" },
  failed: { label: "失败", cls: "failed" },
  canceled: { label: "已取消", cls: "canceled" },
};

// ---- AI 封面生成 ----
// 风格预设（key 对齐后端 llm.COVER_STYLES，生成提示词时原样传递）
const COVER_STYLES = [
  { key: "科技极简", icon: Cpu, desc: "深色底 · 金色线条" },
  { key: "温暖治愈", icon: Sun, desc: "暖色 · 奶油金" },
  { key: "国风雅致", icon: Feather, desc: "水墨 · 留白" },
  { key: "商务大气", icon: Briefcase, desc: "深蓝黑金 · 专业" },
  { key: "赛博霓虹", icon: Lightning, desc: "霓虹 · 高饱和" },
];
// 方向固定 2+1+1：竖版 3:4 ×2（主封面有备选）+ 16:9（抖音横封面）+ 4:3（视频号横封面）
const DEFAULT_COVER_ASPECTS = ["3:4", "3:4", "16:9", "4:3"];
const COVER_SLOT_LABELS = {
  "3:4": { label: "竖版 3:4", desc: "主封面 · 抖音/视频号竖封面 + 小红书/B站" },
  "16:9": { label: "横版 16:9", desc: "抖音横封面" },
  "4:3": { label: "横版 4:3", desc: "视频号横封面" },
};
const COVER_FAIL_HINTS = {
  "3:4": "主封面将使用视频抽帧",
  "16:9": "抖音横封面将从竖版裁剪降级",
  "4:3": "视频号横封面将从竖版裁剪降级",
};
// 封面相关 sessionStorage（切页面/刷新恢复，关闭浏览器自动清理）
const COVER_TASK_KEY = "zeus_cover_task";          // 进行中的生图任务
const COVER_SELECT_KEY = "zeus_publish_cover";     // 步骤6选中的封面
const COVER_REFQUEUE_KEY = "zeus_cover_refqueue";  // i2i 参考图队列
const COVER_PROMPTED_KEY = "zeus_cover_prompted";  // 已生成的提示词（按风格缓存）
const getCoverTask = () => { try { return JSON.parse(sessionStorage.getItem(COVER_TASK_KEY) || "null"); } catch { return null; } };
const saveCoverTask = v => { try { sessionStorage.setItem(COVER_TASK_KEY, JSON.stringify(v)); } catch { /* 忽略 */ } };
const getCoverPrompted = () => { try { return JSON.parse(sessionStorage.getItem(COVER_PROMPTED_KEY) || "{}"); } catch { return {}; } };
const saveCoverPrompted = m => { try { sessionStorage.setItem(COVER_PROMPTED_KEY, JSON.stringify(m)); } catch { /* 忽略 */ } };
const getCoverRefqueue = () => { try { return JSON.parse(sessionStorage.getItem(COVER_REFQUEUE_KEY) || "[]"); } catch { return []; } };
const saveCoverRefqueue = q => { try { sessionStorage.setItem(COVER_REFQUEUE_KEY, JSON.stringify(q)); } catch { /* 忽略 */ } };

function coverSlotKey(aspect, idx) { return aspect === "3:4" ? `3:4:${idx}` : aspect; }

// 封面生成区：当前封面行（9:16 预览）+ 生成面板（槽位流式/点选即应用/补生成/换一张）+ 规格预览 + 素材库抽屉
function CoverSection({ genTaskId, genTask, subject, script, coverRel, setCoverRel }) {
  const [panelOpen, setPanelOpen] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [style, setStyle] = useState("科技极简");
  const [mode, setMode] = useState("t2i");
  const [refImages, setRefImages] = useState(getCoverRefqueue);
  const [coverTask, setCoverTask] = useState(getCoverTask);
  const [slotMap, setSlotMap] = useState({});
  const [assetsOpen, setAssetsOpen] = useState(false);
  const [assets, setAssets] = useState([]);
  const [assetTotal, setAssetTotal] = useState(0);
  const [zoomImg, setZoomImg] = useState("");
  const [err, setErr] = useState("");
  const [promptLoading, setPromptLoading] = useState(false);
  const [refUploading, setRefUploading] = useState(false);
  const [genBusy, setGenBusy] = useState(false);
  const pollTimer = useRef(null);
  const fileRef = useRef(null);
  const replaceRef = useRef(null); // {槽位key: aspect} 补生成/换一张的落位映射
  const subjRef = useRef(""); subjRef.current = subject || genTask?.params?.video_subject || "";
  const scriptRef = useRef(""); scriptRef.current = script || "";

  // 参考图队列持久化
  useEffect(() => { saveCoverRefqueue(refImages); }, [refImages]);
  // 任务状态持久化（切页面回来自动恢复轮询）
  useEffect(() => { coverTask ? saveCoverTask(coverTask) : sessionStorage.removeItem(COVER_TASK_KEY); }, [coverTask]);
  // 恢复任务时同步槽位（已完成任务不轮询，直接展示）
  useEffect(() => {
    if (!coverTask?.slots?.length) return;
    setSlotMap(prev => {
      const next = { ...prev };
      const counters = {};
      coverTask.slots.forEach(s => {
        const idx = counters[s.aspect] = (counters[s.aspect] ?? 0);
        counters[s.aspect] += 1;
        next[coverSlotKey(s.aspect, idx)] = { ...s };
      });
      return next;
    });
  }, [coverTask?.task_id]);

  // 轮询生图任务（每 2s；槽位逐张更新，填一张显一张）
  useEffect(() => {
    if (!coverTask || coverTask.status === "done" || coverTask.status === "error") return;
    const poll = async () => {
      try {
        const d = await api.coverTaskStatus(coverTask.task_id);
        setCoverTask(prev => ({ ...prev, ...d }));
        if (d.slots?.length) {
          setSlotMap(prev => {
            const next = { ...prev };
            const rep = replaceRef.current || {};
            const usedKeys = new Set();
            const counters = {};
            d.slots.forEach(s => {
              // 补生成/换一张：优先落到 replaceRef 指定的槽位
              let key = null;
              for (const [k, a] of Object.entries(rep)) {
                if (a === s.aspect && !usedKeys.has(k)) { key = k; break; }
              }
              if (!key) {
                const idx = counters[s.aspect] = (counters[s.aspect] ?? 0);
                counters[s.aspect] += 1;
                key = coverSlotKey(s.aspect, idx);
              }
              usedKeys.add(key);
              next[key] = { ...s };
            });
            return next;
          });
        }
        if (d.status === "done" || d.status === "error") { clearInterval(pollTimer.current); pollTimer.current = null; }
      } catch (e) {
        clearInterval(pollTimer.current); pollTimer.current = null;
        // 任务已过期/服务端重启：自动清除失效任务，避免进度卡死
        if (e.status === 404 || String(e.message || "").includes("不存在或已过期")) { setCoverTask(null); return; }
        setErr(e.message || "封面任务查询失败");
      }
    };
    poll();
    pollTimer.current = setInterval(poll, 2000);
    return () => { clearInterval(pollTimer.current); pollTimer.current = null; };
  }, [coverTask?.task_id, coverTask?.status]);

  // 生成完成 → 16:9 / 4:3 自动采用（竖版始终由用户点选）；再生成保留已应用封面
  useEffect(() => {
    if (coverTask?.status !== "done") return;
    const slots = coverTask.slots || [];
    const done169 = slots.find(s => s.aspect === "16:9" && s.status === "done");
    const done43 = slots.find(s => s.aspect === "4:3" && s.status === "done");
    setCoverRel(prev => {
      const base = prev || {};
      return {
        ...base,
        landscape: done169 ? { rel: done169.path, url: done169.url } : (base.landscape || null),
        c43: done43 ? { rel: done43.path, url: done43.url } : (base.c43 || null),
      };
    });
  }, [coverTask?.status]);

  // 打开面板时按当前风格自动生成提示词（有缓存直接用）
  useEffect(() => {
    if (!panelOpen) return;
    const cached = getCoverPrompted()[style];
    if (cached) { setPrompt(cached); return; }
    setPromptLoading(true); setErr("");
    api.coverPrompt({ subject: subjRef.current || "短视频", script: scriptRef.current || "", style })
      .then(d => { if (d.prompt) { setPrompt(d.prompt); const m = getCoverPrompted(); m[style] = d.prompt; saveCoverPrompted(m); } })
      .catch(e => setErr(e.message || "提示词生成失败，可手动填写"))
      .finally(() => setPromptLoading(false));
  }, [style, panelOpen]);

  async function genPrompt() {
    setPromptLoading(true); setErr("");
    try {
      const d = await api.coverPrompt({ subject: subjRef.current || "短视频", script: scriptRef.current || "", style });
      if (d.prompt) { setPrompt(d.prompt); const m = getCoverPrompted(); m[style] = d.prompt; saveCoverPrompted(m); }
    } catch (e) { setErr(e.message || "提示词生成失败"); }
    finally { setPromptLoading(false); }
  }
  // aspects：本次要生成的方向；replaceKey：补生成/换一张时落位到指定槽位
  async function startGenerate(aspects, replaceKey) {
    setErr("");
    if (!prompt.trim()) { setErr("请先填写封面提示词"); return; }
    if (mode === "i2i" && refImages.length === 0) { setErr("图生图模式需要至少一张参考图"); return; }
    setGenBusy(true);
    try {
      const d = await api.coverGenerate({
        gen_task_id: genTaskId || "",
        mode, prompt: prompt.trim(),
        // 文生图不传参考图（历史队列可能残留已失效文件，后端 t2i 也会忽略）
        aspects: aspects || undefined,
        ref_images: mode === "i2i" ? refImages.map(r => r.path).filter(Boolean) : [],
        source_title: (subjRef.current || "").slice(0, 40),
      });
      const list = aspects || DEFAULT_COVER_ASPECTS;
      replaceRef.current = replaceKey ? { [replaceKey]: list[0] } : null;
      // 槽位占位：整批重置对应方向；补生成/换一张只重置目标槽位
      setSlotMap(prev => {
        const next = { ...prev };
        list.forEach((a, i) => {
          const key = replaceKey || coverSlotKey(a, i);
          next[key] = { aspect: a, status: "running", path: "", thumb_rel: "", url: "", thumb_url: "", error: "" };
        });
        return next;
      });
      setCoverTask({ task_id: d.task_id, status: "running", stage: 0, progress: 0, message: "创建生图任务…", slots: [], aspects: list });
    } catch (e) { setErr(e.message || "生图任务提交失败"); }
    finally { setGenBusy(false); }
  }
  function openAssets() { setErr(""); setAssetsOpen(true); loadAssets(); }
  async function loadAssets() {
    try { const d = await api.coverAssets({ page: 1, page_size: 100 }); setAssets(d.assets || []); setAssetTotal(d.total || 0); } catch (e) { setErr(e.message || "素材库加载失败"); }
  }
  async function onUploadRef(e) {
    const f = e.target.files?.[0]; e.target.value = "";
    if (!f) return;
    if (refImages.length >= 3) { setErr("最多 3 张参考图"); return; }
    setRefUploading(true); setErr("");
    try { const d = await api.coverUploadReference(f); setRefImages(prev => [...prev, { path: d.path, url: d.url, name: f.name.slice(0, 24) }]); }
    catch (e2) { setErr(e2.message || "参考图上传失败"); }
    finally { setRefUploading(false); }
  }

  const taskActive = coverTask && coverTask.status === "running";
  const doneTask = coverTask?.status === "done";
  const failedTask = coverTask?.status === "error";
  const slotValues = Object.values(slotMap);
  const hasSlots = slotValues.length > 0;
  const portraitSlots = [slotMap["3:4:0"], slotMap["3:4:1"]].filter(Boolean);
  const slot169 = slotMap["16:9"];
  const slot43 = slotMap["4:3"];
  const failedCount = slotValues.filter(s => s.status === "failed").length;
  const currentUrl = coverRel?.portrait?.url || genTask?.cover || "";
  const applied = {
    portrait: coverRel?.portrait?.rel || "",
    landscape: coverRel?.landscape?.rel || "",
    c43: coverRel?.c43?.rel || "",
  };

  function applySlot(slot) {
    if (!slot || slot.status !== "done") return;
    const entry = { rel: slot.path, url: slot.url };
    if (slot.aspect === "3:4") setCoverRel(prev => ({ ...prev, portrait: entry }));
    else if (slot.aspect === "16:9") setCoverRel(prev => ({ ...prev, landscape: entry }));
    else if (slot.aspect === "4:3") setCoverRel(prev => ({ ...prev, c43: entry }));
  }

  function renderSlot(slot, idx = 0) {
    const meta = COVER_SLOT_LABELS[slot.aspect] || { label: slot.aspect, desc: "" };
    if (slot.status === "running") {
      // key 必须唯一：两个 3:4 槽位同时生成中时，仅用 aspect 会导致 React key 重复，
      // 更新后旧 loading 节点卸载失败残留（4 张全完成仍有一个槽位转三点）
      return <div className="cover-slot loading" key={`${slot.aspect}-run-${idx}`}>
        <span className="cover-dots"><i/><i/><i/></span>
        <span className="cover-slot-label">{meta.label}</span>
        <small>生成中</small>
      </div>;
    }
    if (slot.status === "failed") {
      return <div className="cover-slot failed" key={`${slot.aspect}-fail-${idx}`}>
        <span className="cover-slot-x"><X size={14} weight="bold"/></span>
        <span className="cover-slot-label">{meta.label}</span>
        <small>{COVER_FAIL_HINTS[slot.aspect] || "生成失败"}</small>
        <button className="ghost" disabled={genBusy} onClick={() => startGenerate([slot.aspect], coverSlotKey(slot.aspect, 0))}>补生成 · 17积分</button>
      </div>;
    }
    // done
    const isApplied = applied[slot.aspect === "3:4" ? "portrait" : (slot.aspect === "16:9" ? "landscape" : "c43")] === slot.path;
    return <div key={slot.path} className={"cover-slot done" + (isApplied ? " applied" : "")}
      onClick={() => applySlot(slot)} title={slot.aspect === "3:4" ? "点选即应用为主封面" : "点击应用"}>
      <img src={slot.thumb_url || slot.url} alt={meta.label} onError={e => { e.target.style.display = "none"; }}/>
      <span className="cover-slot-label">{meta.label}</span>
      {isApplied && <span className="cover-slot-check"><Check size={12} weight="bold"/>已采用</span>}
      <div className="cover-slot-actions">
        <button onClick={e => { e.stopPropagation(); setZoomImg(slot.url); }} title="放大预览"><Eye size={13}/></button>
        <button onClick={e => { e.stopPropagation(); startGenerate([slot.aspect], coverSlotKey(slot.aspect, slot.aspect === "3:4" && portraitSlots.indexOf(slot) === 1 ? 1 : 0)); }} title="换一张（重新生成该方向）"><ArrowClockwise size={13}/></button>
      </div>
    </div>;
  }

  const specPreviews = [
    { key: "portrait", label: "竖版 3:4", sub: "抖音/视频号竖封面 · 小红书/B站", img: coverRel?.portrait?.url, degraded: false },
    { key: "landscape", label: "横版 16:9", sub: "抖音横封面", img: coverRel?.landscape?.url, degraded: !coverRel?.landscape && Boolean(coverRel?.portrait) },
    { key: "c43", label: "横版 4:3", sub: "视频号横封面", img: coverRel?.c43?.url, degraded: !coverRel?.c43 && Boolean(coverRel?.landscape || coverRel?.portrait) },
  ];

  return <div className="cover-section">
    <div className="cover-head">
      <div className="cover-title"><ImageSquare size={16} weight="duotone"/><div><strong>视频封面</strong><span>{coverRel?.portrait ? "已使用 AI 封面" : "默认使用视频抽帧画面"}</span></div></div>
      <div className="cover-head-actions">
        {coverRel?.portrait && <button className="ghost" onClick={() => setCoverRel(null)}><ArrowCounterClockwise size={12}/>恢复视频抽帧</button>}
        <button className={"ghost" + (panelOpen ? " on" : "")} onClick={() => setPanelOpen(o => !o)}><Sparkle size={12}/>{panelOpen ? "收起生成面板" : "AI 生成封面"}</button>
        <button className="ghost" onClick={openAssets}><Images size={12}/>素材库{assetTotal > 0 ? `（${assetTotal}/20）` : ""}</button>
      </div>
    </div>

    <div className="cover-current">
      <div className="cover-frame916">
        {currentUrl && <>
          <img className="cover-frame-blur" src={currentUrl} alt="" onError={e => { e.target.style.display = "none"; }}/>
          <img className="cover-frame-main" src={currentUrl} alt="当前封面" onError={e => { e.target.style.display = "none"; }}/>
        </>}
      </div>
      <div className="cover-current-meta">
        <strong>{coverRel?.portrait ? "AI 封面已应用" : "使用视频抽帧画面"}</strong>
        <span>{coverRel?.portrait ? "发布时按各平台封面位自动对位（3:4 / 16:9 / 4:3），比例精确、零裁剪" : "如需专属封面，点击「AI 生成封面」"}</span>
        {coverRel?.portrait && <small className="cover-current-note">9:16 为全屏预览效果（视频比例），实际上传规格见下方预览</small>}
      </div>
      {taskActive && <div className="cover-mini-progress"><i style={{ width: (coverTask.progress || 0) + "%" }}/></div>}
    </div>

    {panelOpen && <div className="cover-panel">
      <label className="field-label">封面提示词（AI 生成，可编辑）</label>
      <div className="cover-prompt-row">
        <textarea className="script-input compact" value={prompt} onChange={e => setPrompt(e.target.value)} placeholder="描述封面画面：主体、场景、色调、构图、标题文字…"/>
        <button className="ghost" onClick={genPrompt} disabled={promptLoading}><ArrowClockwise size={12}/>{promptLoading ? "生成中…" : "换一个提示词"}</button>
      </div>
      <div className="cover-style-grid">
        {COVER_STYLES.map(s => { const SI = s.icon; return <button key={s.key} className={"cover-style" + (style === s.key ? " active" : "")} onClick={() => setStyle(s.key)}><SI size={15}/><strong>{s.key}</strong><span>{s.desc}</span></button>; })}
      </div>
      <div className="cover-opts">
        <div><label className="field-label">生成方式</label>
          <div className="segmented" style={{ marginBottom: 0 }}>
            <button className={mode === "t2i" ? "active" : ""} onClick={() => setMode("t2i")}>文生图</button>
            <button className={mode === "i2i" ? "active" : ""} onClick={() => setMode("i2i")}>图生图</button>
          </div>
        </div>
        <div className="cover-aspect-note"><strong>方向固定 2+1+1</strong><span>竖版 3:4 ×2（主封面，可选）· 16:9（抖音横）· 4:3（视频号横）</span></div>
      </div>
      {mode === "i2i" && <div className="cover-refs">
        {refImages.map(r => <div key={r.path} className="cover-ref"><img src={r.url} alt="" onError={e => { e.target.style.display = "none"; }}/><span title={r.name}>{r.name}</span><button onClick={() => setRefImages(prev => prev.filter(x => x.path !== r.path))}><X size={11}/></button></div>)}
        {refImages.length < 3 && <button className="cover-ref-add" onClick={() => fileRef.current?.click()} disabled={refUploading}><input ref={fileRef} type="file" hidden accept=".jpg,.jpeg,.png,.webp" onChange={onUploadRef}/><UploadSimple size={14}/>{refUploading ? "上传中…" : "上传参考图"}</button>}
      </div>}
      {err && <div className="form-error">{err}</div>}

      {taskActive && <div className="extract-panel" style={{ marginTop: "12px" }}>
        <div className="extract-status"><span className="dot pulse"/><span className="extract-msg">{coverTask.message || "AI 生成中…"}</span><strong>{coverTask.progress || 0}%</strong></div>
        <div className="gen-progress"><i style={{ width: (coverTask.progress || 0) + "%" }}/></div>
        <small className="char-count">每张约 60 秒，逐张生成逐张显示；可关闭面板或切换页面，结果自动存入素材库</small>
        <button className="ghost" style={{ height: "28px", marginTop: "8px" }} onClick={() => setCoverTask(null)}>取消等待（后台继续生成）</button>
      </div>}

      {/* 槽位区：流式占位 → 逐张显图 → 点选应用/补生成/换一张 */}
      {hasSlots && <div className="cover-slots">
        <div className="cover-slot-group">
          <div className="cover-slot-title"><span>竖版候选 · 3:4</span><small>点选即应用为主封面（2 选 1）</small></div>
          <div className="cover-slot-row">{portraitSlots.map((s, i) => renderSlot(s, i))}</div>
        </div>
        <div className="cover-slot-group">
          <div className="cover-slot-title"><span>横版候选</span><small>完成自动采用 · 可点击切换</small></div>
          <div className="cover-slot-row">
            {slot169 ? renderSlot(slot169, 0) : (taskActive && DEFAULT_COVER_ASPECTS.includes("16:9") ? <div className="cover-slot loading ghost-slot"><span className="cover-dots"><i/><i/><i/></span><span className="cover-slot-label">横版 16:9</span></div> : null)}
            {slot43 ? renderSlot(slot43, 1) : (taskActive && DEFAULT_COVER_ASPECTS.includes("4:3") ? <div className="cover-slot loading ghost-slot"><span className="cover-dots"><i/><i/><i/></span><span className="cover-slot-label">横版 4:3</span></div> : null)}
          </div>
        </div>
        {failedCount > 0 && <div className="cover-slots-fail"><Warning size={13}/>{failedCount} 个方向生成失败{failedCount < 4 ? "，发布时将按兜底链自动降级（见上方提示）" : "，发布将使用视频抽帧"}；可点失败槽位「补生成」</div>}
      </div>}

      {failedTask && <div className="form-error">封面生成失败：{coverTask.error || "未知错误"}
        <button className="ghost retry" disabled={genBusy} onClick={() => startGenerate()}>重新生成</button>
        <button className="ghost retry" onClick={() => setCoverTask(null)}>关闭</button>
      </div>}

      {!taskActive && !doneTask && !failedTask && <div className="cover-gen-btn">
        <button className="primary" onClick={() => startGenerate()} disabled={genBusy || !prompt.trim()}><Sparkle size={13}/>{genBusy ? "提交中…" : "开始生成 4 张（68 积分）"}</button>
        <small className="char-count" style={{ textAlign: "left" }}>使用已配置的抖音 API Key 生图，每次生成消耗平台积分；方向固定 3:4×2 + 16:9 + 4:3</small>
      </div>}
      {doneTask && <div className="cover-cand-btns">
        <button className="ghost" onClick={() => startGenerate()} disabled={genBusy}><Sparkle size={13}/>{genBusy ? "提交中…" : "这批不满意，再生成 4 张"}</button>
        <small className="char-count" style={{ marginLeft: "auto" }}>已应用封面保留，新图生成后可重新点选</small>
      </div>}
    </div>}

    {/* 平台规格预览：发布时实际上传效果 */}
    {(coverRel?.portrait || coverRel?.landscape || coverRel?.c43) && <div className="cover-spec-preview">
      <div className="cover-spec-title"><span className="eyebrow gold">PLATFORM PREVIEW</span><small>发布时上传到各平台的最终效果（比例精确、零裁剪）</small></div>
      <div className="cover-spec-row">
        {specPreviews.map(s => <div key={s.key} className={"cover-spec" + (s.img ? "" : " empty")}>
          <div className={"cover-spec-frame " + s.key}>
            {s.img ? <img src={s.img} alt={s.label}/> : <span className="cover-spec-empty">未选择</span>}
            {s.degraded && <span className="cover-spec-badge">已降级</span>}
          </div>
          <strong>{s.label}</strong>
          <small>{s.sub}</small>
        </div>)}
      </div>
    </div>}

    {/* 素材库抽屉 */}
    {assetsOpen && <div className="drawer-backdrop" onMouseDown={e => e.target === e.currentTarget && setAssetsOpen(false)}>
      <aside className="drawer">
        <div className="drawer-head"><div><span className="eyebrow gold">COVER LIBRARY</span><h2>封面素材库</h2></div><button onClick={() => setAssetsOpen(false)}><X/></button></div>
        <div className="drawer-note"><ShieldCheck/><span>已生成的封面统一保存在这里（上限 20 张），可复用为图生图参考素材；发布中正在使用的封面不可删除。</span></div>
        <div className="cover-assets-head"><span>全部素材</span><strong>{assetTotal}/20</strong></div>
        <div className="cover-assets-grid">
          {assets.length === 0 && <div className="pp-empty">还没有素材，先生成或上传封面</div>}
          {assets.map(a => <div key={a.id} className="cover-asset">
            <img src={a.thumb_url || a.url} alt="" onError={e => { e.target.style.display = "none"; }}/>
            {a.in_use && <span className="badge processing">发布中</span>}
            {a.kind === "reference" && <span className="badge pending">参考图</span>}
            <div className="cover-asset-meta"><strong>{a.source_title || "未命名"}</strong><span>{COVER_SLOT_LABELS[a.aspect]?.label || a.aspect} · {a.mode === "i2i" ? "图生图" : "文生图"}</span></div>
            <div className="cover-asset-actions">
              <button className="ghost" onClick={() => { const entry = { rel: a.path, url: a.url }; if (a.aspect === "16:9") setCoverRel(prev => ({ ...prev, landscape: entry })); else if (a.aspect === "4:3") setCoverRel(prev => ({ ...prev, c43: entry })); else setCoverRel(prev => ({ ...prev, portrait: entry })); setAssetsOpen(false); }}>用作封面</button>
              <button className="ghost" onClick={() => { setMode("i2i"); if (refImages.length < 3 && !refImages.some(r => r.path === a.path)) setRefImages(prev => [...prev, { path: a.path, url: a.url, name: a.source_title || "素材" }]); setAssetsOpen(false); }}>作参考图</button>
              <button className="ghost danger" onClick={async () => { if (!window.confirm("删除该素材？")) return; try { await api.coverAssetDelete(a.id); loadAssets(); } catch (e2) { setErr(e2.message || "删除失败"); } }}><Trash size={12}/></button>
            </div>
          </div>)}
        </div>
      </aside>
    </div>}

    {/* 放大预览 */}
    {zoomImg && <div className="modal-backdrop" onClick={() => setZoomImg("")}>
      <div className="video-modal" onClick={e => e.stopPropagation()} style={{ maxWidth: "640px", textAlign: "center" }}>
        <img src={zoomImg} alt="" style={{ maxWidth: "100%", maxHeight: "70vh", borderRadius: "10px" }}/>
        <button className="ghost" style={{ marginTop: "12px" }} onClick={() => setZoomImg("")}>关闭</button>
      </div>
    </div>}
  </div>;
}
function PublishStep({ genTaskId, genTask, subject, script, onGoBack }) {
  const [platforms,setPlatforms]=useState([]);          // 平台能力列表
  const [tids,setTids]=useState([]);                    // B站分区
  const [accounts,setAccounts]=useState({});            // platform -> [display]
  const [selected,setSelected]=useState({});            // platform -> display
  const [enabled,setEnabled]=useState({});              // platform -> bool
  const [tid,setTid]=useState({});                      // platform -> tid
  const [isDraft,setIsDraft]=useState({});              // platform -> bool
  const [title,setTitle]=useState("");
  const [description,setDescription]=useState("");
  const [tags,setTags]=useState("");
  const [scheduleOn,setScheduleOn]=useState(false);
  const [scheduleAt,setScheduleAt]=useState("");
  const [videoIndex,setVideoIndex]=useState(0);
  const [coverRel,setCoverRel]=useState(null);       // 选中的 AI 封面 {rel,url}（持久化 zeus_publish_cover）
  const [publishing,setPublishing]=useState(false);
  const [publishError,setPublishError]=useState("");
  const [metaGenerating,setMetaGenerating]=useState(false);
  const [records,setRecords]=useState([]);              // 该任务发布记录（恢复/轮询）
  const [recordsTotal,setRecordsTotal]=useState(0);     // 发布记录总数（用于分页）
  const [recordsPage,setRecordsPage]=useState(1);       // 当前页码
  const RECORDS_PAGE_SIZE = 5;
  const [schedules,setSchedules]=useState([]);          // 该任务定时任务
  const [confirmOpen,setConfirmOpen]=useState(false);
  const [verifyInput,setVerifyInput]=useState({});      // record_id -> code
  const [loginOpen,setLoginOpen]=useState(false);
  const [loginPlatform,setLoginPlatform]=useState("");
  const [loginAccount,setLoginAccount]=useState("");
  const [loginSession,setLoginSession]=useState(null);  // {mode, login_id, message, command}
  const [loginStatus,setLoginStatus]=useState(null);
  const [loginBusy,setLoginBusy]=useState(false);
  const pollRef=useRef(null);
  const videos=genTask?.videos||[];
  const done = genTask?.state===1;

  // 发布记录时间格式化：已结束用 finished_at，进行中用 created_at；紧凑 MM-DD HH:mm
  function fmtRecordTime(r){
    const t = (r.status==="success"||r.status==="failed"||r.status==="canceled") ? (r.finished_at||r.created_at) : r.created_at;
    if(!t)return "";
    const d = new Date(t*1000);
    const mm = String(d.getMonth()+1).padStart(2,"0");
    const dd = String(d.getDate()).padStart(2,"0");
    const hh = String(d.getHours()).padStart(2,"0");
    const mi = String(d.getMinutes()).padStart(2,"0");
    return `${mm}-${dd} ${hh}:${mi}`;
  }

  // ---- 数据加载：平台/账号/该任务发布记录（切页面回来恢复全部状态） ----
  async function loadAccounts(){
    try{const d=await api.publishAccounts();const map={};for(const a of d.accounts||[]){map[a.platform]=map[a.platform]||[];if(!map[a.platform].includes(a.display))map[a.platform].push(a.display);}setAccounts(map);}catch(e){}
  }
  useEffect(()=>{
    let live=true;
    async function load(){
      try{
        const [p,t]=await Promise.all([api.publishPlatforms(),api.publishTids()]);
        if(!live)return;
        setPlatforms(p.platforms||[]);setTids(t.tids||[]);
        const map={};for(const pl of p.platforms||[]){map[pl.platform]=pl.accounts?pl.accounts.map(a=>a.display):[];}
        setAccounts(map);
      }catch(e){setPublishError(e.message||"发布服务加载失败");}
      await loadAccounts();
    }
    load();
    return ()=>{live=false;};
  },[]);
  // 标题默认值：主题/文案 前 40 字
  useEffect(()=>{
    if(!title && genTask?.params?.video_subject){setTitle(String(genTask.params.video_subject).slice(0,40));}
  },[genTask]);
  // 恢复该任务发布记录 + 定时任务
  function refreshRecords(page = recordsPage){
    if(!genTaskId)return;
    api.publishRecords({task_id:genTaskId, page, page_size: RECORDS_PAGE_SIZE}).then(d=>{setRecords(d.records||[]);setRecordsTotal(d.total||0);}).catch(()=>{});
    api.publishSchedules({task_id:genTaskId}).then(d=>setSchedules(d.schedules||[])).catch(()=>{});
  }
  useEffect(()=>{setRecordsPage(1);refreshRecords(1);},[genTaskId]);
  // 选中封面持久化：只对当前任务恢复（换新任务自动清空，避免串用上个任务的封面）
  useEffect(()=>{
    if(!genTaskId)return;
    try{
      const s=sessionStorage.getItem(COVER_SELECT_KEY);
      if(!s)return;
      const v=JSON.parse(s);
      if(!v||v.task_id!==genTaskId)return;
      // 旧格式 {rel,url} → 迁移为 {portrait:{rel,url}}（2+1+1 三封面结构）
      if(v.rel&&!v.portrait)setCoverRel({portrait:{rel:v.rel,url:v.url},landscape:null,c43:null});
      else setCoverRel(v);
    }catch{}
  },[genTaskId]);
  useEffect(()=>{
    if(coverRel)sessionStorage.setItem(COVER_SELECT_KEY,JSON.stringify({...coverRel,task_id:genTaskId||""}));
    // 仅当任务上下文就绪且确实无封面时才清除：挂载初期 genTaskId 尚为 null，
    // 此时删除会把恢复源清掉（恢复 effect 依赖 genTaskId 就绪后才生效）
    else if(genTaskId)sessionStorage.removeItem(COVER_SELECT_KEY);
  },[coverRel,genTaskId]);
  // 发布中轮询（有 pending/running 记录时每 2s）
  useEffect(()=>{
    if(!genTaskId)return;
    const active=()=>records.some(r=>r.status==="pending"||r.status==="running");
    if(!active())return;
    pollRef.current=setInterval(refreshRecords,2000);
    return ()=>{clearInterval(pollRef.current);pollRef.current=null;};
  },[records,genTaskId]);

  const selectedCount = Object.keys(enabled).filter(p=>enabled[p]&&selected[p]).length;
  const hasActive = records.some(r=>r.status==="pending"||r.status==="running");

  // ---- 登录 ----
  async function startLogin(platform){
    if(!loginAccount.trim()){setLoginStatus({type:"error",text:"请先输入账号名"});return;}
    setLoginBusy(true);setLoginStatus(null);setLoginSession(null);
    try{
      const d=await api.publishAccountLogin({platform,account:loginAccount.trim()});
      setLoginSession(d);
      if(d.mode==="terminal"){
        setLoginStatus({type:"info",text:d.message});
      }else{
        // 轮询登录状态 + 二维码
        const poll=async()=>{
          try{
            const s=await api.publishLoginStatus(d.login_id);
            setLoginStatus(s.done
              ? {type:s.success?"success":"error",text:s.success?"登录成功":"登录失败："+(s.message||"")}
              : null);
            if(s.image_data_url)setLoginSession(prev=>({...prev,qrcode:s.image_data_url}));
            if(s.done){clearInterval(timer);if(s.success){await loadAccounts();setTimeout(()=>{setLoginOpen(false);setLoginSession(null);setLoginStatus(null);setLoginAccount("");},600);}}
          }catch(e){clearInterval(timer);setLoginStatus({type:"error",text:"登录会话失效，请重试"});}
        };
        poll();
        const timer=setInterval(poll,3000);
      }
    }catch(e){setLoginStatus({type:"error",text:e.message});}
    finally{setLoginBusy(false);}
  }
  function copyCommand(){
    if(loginSession?.command){navigator.clipboard?.writeText(loginSession.command).then(()=>setLoginStatus({type:"info",text:"命令已复制，请到终端执行"})).catch(()=>{});}
  }

  // ---- 内容 ----
  async function generateMeta(){
    setMetaGenerating(true);setPublishError("");
    try{
      const d=await api.generateSocialMetadata({video_subject:(subject||script||"").slice(0,200),video_script:script||"",language:"zh-CN",platform:"douyin"});
      if(d.title)setTitle(String(d.title).slice(0,60));
      if(d.caption)setDescription(d.caption||"");
      if(d.hashtags)setTags(Array.isArray(d.hashtags)?d.hashtags.join(", "):String(d.hashtags||""));
    }catch(e){setPublishError(e.message||"元数据生成失败");}
    finally{setMetaGenerating(false);}
  }
  async function doPublish(){
    setPublishing(true);setPublishError("");
    const items=platforms
      .filter(p=>enabled[p.platform]&&selected[p.platform])
      .map(p=>({platform:p.platform,account:selected[p.platform],tid:p.platform==="bilibili"?tid[p.platform]||null:null,is_draft:Boolean(isDraft[p.platform])}));
    try{
      await api.publishCreate({
        task_id:genTaskId,video_index:videoIndex,platforms:items,
        title:title.trim(),description:description.trim(),
        tags:tags.split(/[,，]/).map(t=>t.trim()).filter(Boolean),
        schedule_at:scheduleOn?scheduleAt:null,
        cover:coverRel?.portrait?.rel||"",
        cover_landscape:coverRel?.landscape?.rel||"",
        cover_landscape_43:coverRel?.c43?.rel||"",
      });
      setConfirmOpen(false);setPublishing(false);
      refreshRecords();
    }catch(e){setPublishError(e.message||"发布失败");setPublishing(false);}
  }
  // 发布确认弹窗
  const confirmTargets=platforms.filter(p=>enabled[p.platform]&&selected[p.platform]);

  // ---- 状态卡操作 ----
  async function retryRecord(id){try{await api.publishRetry(id);refreshRecords();}catch(e){setPublishError(e.message);}}
  async function cancelRecord(id){try{await api.publishCancel(id);refreshRecords();}catch(e){setPublishError(e.message);}}
  async function submitVerify(id){
    const code=(verifyInput[id]||"").trim();
    if(!code){setPublishError("请先输入短信验证码");return;}
    try{await api.publishVerifyCode(id,code);setVerifyInput(prev=>({...prev,[id]:""}));setPublishError("");}catch(e){setPublishError(e.message);}
  }
  function deleteAccount(platform,display){
    if(!window.confirm(`确定删除平台账号「${display}」？删除后需重新扫码登录。`))return;
    api.publishAccountDelete({platform,account:display}).then(()=>loadAccounts()).catch(e=>setPublishError(e.message));
  }

  const minSchedule = new Date(Date.now()+2*3600*1000).toISOString().slice(0,16);

  return <div className="step-content">
    <div className="section-heading"><span>06</span><div><h2>一键发布</h2><p>把刚生成的成片发布到抖音、小红书、B站、视频号（需先扫码登录账号）。</p></div></div>

    {!done&&<div className="form-notice"><Robot/>视频还在生成中或未生成，请先在「预览生成」步骤完成视频制作。</div>}

    {done&&<>
      {/* 任务信息 + 成片选择 */}
      <div className="douyin-meta" style={{marginBottom:"16px"}}>
        {genTask?.cover?<img src={genTask.cover} alt="" className="douyin-cover" onError={e=>{e.target.style.display="none";}}/>:<div className="publish-thumb"><FilmSlate size={22}/></div>}
        <div><strong>{(genTask?.params?.video_subject||subject||"未命名视频").slice(0,40)}</strong>
          <span>{videos.length>1?`共 ${videos.length} 支成片 · `:""}发布时使用 {videos.length>1?<select className="publish-video-select" value={videoIndex} onChange={e=>setVideoIndex(Number(e.target.value))}>{videos.map((v,i)=><option key={i} value={i}>成片 {i+1}</option>)}</select>:"唯一成片"}</span>
        </div>
      </div>

      {/* AI 封面（生成/选择/素材库） */}
      <CoverSection genTaskId={genTaskId} genTask={genTask} subject={subject} script={script} coverRel={coverRel} setCoverRel={setCoverRel}/>

      {/* 平台选择 */}
      <label className="field-label">发布平台（勾选启用，需已登录账号）</label>
      <div className="publish-platforms">
        {platforms.map(p=>{
          const meta=PLATFORM_META[p.platform]||{icon:ImageSquare,name:p.platform,desc:""};
          const MetaIcon=meta.icon;
          const list=accounts[p.platform]||[];
          const on=enabled[p.platform];
          const rec=records.filter(r=>r.platform===p.platform).sort((a,b)=>b.record_id-a.record_id)[0];
          return <div key={p.platform} className={"publish-platform"+(on?" on":"")}>
            <label className="check-row pp-head">
              <input type="checkbox" checked={Boolean(on)} onChange={e=>setEnabled(prev=>({...prev,[p.platform]:e.target.checked}))}/>
              <span className="check-mark"><Check size={12} weight="bold"/></span>
              <span className="pp-icon"><MetaIcon size={18} weight="duotone"/></span>
              <span className="pp-title"><strong>{meta.name}</strong><small>{meta.desc}</small></span>
              {rec&&rec.status==="success"&&<span className="badge done">已发布</span>}
              {rec&&rec.status==="failed"&&<span className="badge failed">失败</span>}
              {(rec?.status==="pending"||rec?.status==="running")&&<span className="badge processing">{RECORD_STATUS[rec.status].label}</span>}
            </label>
            {on&&<div className="pp-body">
              {list.length===0
                ? <div className="pp-empty">未登录账号 <button className="ghost" style={{height:"28px",padding:"0 10px"}} onClick={()=>{setLoginPlatform(p.platform);setLoginAccount("");setLoginStatus(null);setLoginSession(null);setLoginOpen(true);}}>去登录</button></div>
                : <div className="pp-row"><span className="pp-label">账号</span>
                    <div className="pp-select"><CustomSelect value={selected[p.platform]||""} onChange={v=>setSelected(prev=>({...prev,[p.platform]:v}))} options={list.map(a=>({value:a,label:a}))}/>
                    <span className="pp-manage" onClick={()=>{setLoginPlatform(p.platform);setLoginAccount("");setLoginStatus(null);setLoginSession(null);setLoginOpen(true);}}>添加账号</span>
                    {selected[p.platform]&&<span className="pp-manage danger" onClick={()=>deleteAccount(p.platform,selected[p.platform])}>删除</span>}</div>
                  </div>}
              {p.platform==="bilibili"&&<div className="pp-row"><span className="pp-label">分区</span><div className="pp-select"><CustomSelect value={String(tid[p.platform]||"")} onChange={v=>setTid(prev=>({...prev,[p.platform]:v}))} options={tids.map(t=>({value:String(t.id),label:t.name}))}/></div></div>}
              {p.platform==="tencent"&&<label className="check-row" style={{marginTop:"6px"}}><input type="checkbox" checked={Boolean(isDraft[p.platform])} onChange={e=>setIsDraft(prev=>({...prev,[p.platform]:e.target.checked}))}/><span className="check-mark"><Check size={12} weight="bold"/></span>存为草稿（不公开）</label>}
              {rec&&(rec.status==="pending"||rec.status==="running")&&<div className="pp-status"><span className="dot pulse"/>{RECORD_STATUS[rec.status].label}…{rec.status==="running"&&p.platform==="douyin"&&<div className="pp-verify"><input className="douyin-url-input" style={{height:"32px",fontSize:"11px"}} value={verifyInput[rec.record_id]||""} onChange={e=>setVerifyInput(prev=>({...prev,[rec.record_id]:e.target.value}))} placeholder="抖音短信验证码（如弹出验证）"/><button className="ghost" style={{height:"32px"}} onClick={()=>submitVerify(rec.record_id)}>提交</button></div>}</div>}
              {rec&&rec.status==="failed"&&<div className="pp-status failed">
                <span>{rec.error||"发布失败"}</span>
                <button className="ghost" style={{height:"26px",padding:"0 10px"}} onClick={()=>retryRecord(rec.record_id)}><ArrowClockwise size={12}/>重试</button>
                {rec.screenshot_path&&<ScreenshotLink record={rec}/>}
              </div>}
              {rec&&rec.status==="running"&&<button className="ghost" style={{height:"26px",padding:"0 10px",marginTop:"6px"}} onClick={()=>cancelRecord(rec.record_id)}>取消发布</button>}
            </div>}
          </div>;
        })}
      </div>

      {/* 内容设置 */}
      <div className="publish-content">
        <div className="publish-title-row">
          <div style={{flex:1,minWidth:0}}><label className="field-label">发布标题</label><input className="douyin-url-input" value={title} onChange={e=>setTitle(e.target.value)} placeholder="一句话介绍这条视频"/></div>
          <button className="ghost" style={{height:"44px",marginTop:"23px",flexShrink:0}} onClick={generateMeta} disabled={metaGenerating}><Sparkle size={13}/>{metaGenerating?"生成中…":"AI 生成标题简介"}</button>
        </div>
        <label className="field-label" style={{marginTop:"12px"}}>发布简介（可留空）</label>
        <textarea className="script-input compact" value={description} onChange={e=>setDescription(e.target.value)} placeholder="补充说明文字，各平台会作为正文/描述展示"/>
        <label className="field-label" style={{marginTop:"12px"}}>话题标签（逗号分隔）</label>
        <input className="douyin-url-input" value={tags} onChange={e=>setTags(e.target.value)} placeholder="例如：AI, 数字人, 知识分享"/>
        {/* 定时发布 */}
        <div className="publish-schedule">
          <label className="check-row" style={{marginTop:0}}><input type="checkbox" checked={scheduleOn} onChange={e=>{setScheduleOn(e.target.checked);if(e.target.checked&&!scheduleAt)setScheduleAt(minSchedule);}}/><span className="check-mark"><Check size={12} weight="bold"/></span>定时发布（至少提前 2 小时）</label>
          {scheduleOn&&<input type="datetime-local" className="douyin-url-input" style={{width:"220px",marginTop:"8px"}} min={minSchedule} value={scheduleAt} onChange={e=>setScheduleAt(e.target.value)}/>}
        </div>
      </div>

      {publishError&&<div className="form-error">{publishError}</div>}

      {/* 主按钮 */}
      <div className="script-main-action">
        <button className="primary" style={{width:"100%",justifyContent:"center",height:"46px",fontSize:"13px"}}
          disabled={selectedCount===0||publishing||hasActive||scheduleOn&&!scheduleAt}
          onClick={()=>setConfirmOpen(true)}>
          <Sparkle weight="fill"/>{publishing?"提交中…":hasActive?"发布进行中…":scheduleOn?`定时发布到 ${selectedCount} 个平台`:`立即发布到 ${selectedCount} 个平台`}
        </button>
      </div>
      {selectedCount===0&&<small className="char-count">勾选平台并选择账号后即可发布；发布前请确认内容合规</small>}

      {/* 发布结果汇总 */}
      {(records.length>0||schedules.length>0)&&<div className="publish-summary">
        <div className="summary-top"><span className="eyebrow">PUBLISH RECORDS</span><span>{records.filter(r=>r.status==="success").length}/{recordsTotal} 成功</span></div>
        {records.map(r=>{
          const m=PLATFORM_META[r.platform]; const RecIcon=m?.icon||ImageSquare;
          return <div key={r.record_id} className={"publish-record "+(RECORD_STATUS[r.status]?.cls||"")}>
          <span className="pr-icon"><RecIcon size={14} weight="duotone"/></span>
          <div className="pr-main"><strong>{m?.name||r.platform} · {r.account}</strong>
            <span>{fmtRecordTime(r)} · {RECORD_STATUS[r.status]?.label||r.status}{r.is_scheduled?` · 定时 ${r.schedule_at}`:""}{r.error?` · ${r.error}`:""}</span></div>
          {r.status==="failed"&&<div className="pr-actions"><button className="ghost" style={{height:"26px",padding:"0 10px"}} onClick={()=>retryRecord(r.record_id)}>重试</button>{r.screenshot_path&&<ScreenshotLink record={r}/>}</div>}
        </div>;
        })}
        {schedules.map(s=>{
          const m=PLATFORM_META[s.platform]; const SchIcon=m?.icon||ImageSquare;
          return <div key={`s${s.id}`} className="publish-record pending">
          <span className="pr-icon"><Clock size={14} weight="duotone"/></span>
          <div className="pr-main"><strong>定时 · {m?.name||s.platform} · {s.account}</strong><span>{s.status==="pending"?`将于 ${s.run_at} 自动发布`:s.status}</span></div>
          {s.status==="pending"&&<div className="pr-actions"><button className="ghost" style={{height:"26px",padding:"0 10px"}} onClick={()=>{api.publishScheduleDelete(s.id).then(()=>refreshRecords()).catch(e=>setPublishError(e.message));}}>取消定时</button></div>}
        </div>;
        })}
        {recordsTotal>RECORDS_PAGE_SIZE&&<div className="pagination">
          <button className="page-btn" disabled={recordsPage<=1} onClick={()=>{const p=recordsPage-1;setRecordsPage(p);refreshRecords(p);}}><CaretLeft size={12}/></button>
          <span className="page-info">第 {recordsPage} / {Math.ceil(recordsTotal/RECORDS_PAGE_SIZE)} 页</span>
          <button className="page-btn" disabled={recordsPage>=Math.ceil(recordsTotal/RECORDS_PAGE_SIZE)} onClick={()=>{const p=recordsPage+1;setRecordsPage(p);refreshRecords(p);}}><CaretRight size={12}/></button>
        </div>}
      </div>}
    </>}

    {/* 确认弹窗 */}
    {confirmOpen&&<div className="modal-backdrop" onClick={()=>setConfirmOpen(false)}>
      <div className="success-modal" style={{width:"440px"}} onClick={e=>e.stopPropagation()}>
        <div className="success-icon" style={{background:"rgba(231,189,62,.1)",border:"1px solid rgba(231,189,62,.3)",color:"var(--gold)"}}><Sparkle size={26} weight="fill"/></div>
        <span className="eyebrow gold">PUBLISH CONFIRM</span>
        <h2>{scheduleOn?"确认定时发布":"确认立即发布"}</h2>
        <p>将把「{(title||genTask?.params?.video_subject||"未命名视频").slice(0,30)}」{scheduleOn?`于 ${scheduleAt} `:""}发布到以下 {confirmTargets.length} 个平台，发布后不可撤回：</p>
        <div className="confirm-platforms">{confirmTargets.map(p=>{
          const m=PLATFORM_META[p.platform]||{icon:ImageSquare,name:p.platform}; const CIcon=m.icon;
          return <span key={p.platform} className="confirm-platform"><b><CIcon size={12} weight="bold"/></b>{m.name}<small>{selected[p.platform]}</small></span>;
        })}</div>
        {coverRel?.portrait&&<div className="confirm-cover">
          <img src={coverRel.portrait.url} alt="封面"/>
          <div><strong>发布封面</strong><span>{coverRel.landscape?"竖版 3:4 + 横版 16:9/4:3 自动对位":"仅竖版 3:4 主封面（横封面按兜底自动降级）"}</span></div>
        </div>}
        <button className="primary" style={{width:"100%",marginTop:"14px"}} onClick={doPublish} disabled={publishing}>{publishing?"提交中…":"确认发布"}</button>
        <button className="ghost" style={{width:"100%",marginTop:"8px"}} onClick={()=>setConfirmOpen(false)}>再检查一下</button>
      </div>
    </div>}

    {/* 登录弹窗 */}
    {loginOpen&&<div className="modal-backdrop" onClick={()=>setLoginOpen(false)}>
      <div className="success-modal" style={{width:"440px"}} onClick={e=>e.stopPropagation()}>
        <span className="eyebrow gold">ACCOUNT LOGIN</span>
        <h2>登录{PLATFORM_META[loginPlatform]?.name||loginPlatform}</h2>
        {!loginSession
          ? <div className="login-form-inline">
              <label>账号名（用于区分多个账号，仅本机可见）<input value={loginAccount} onChange={e=>setLoginAccount(e.target.value)} placeholder="例如：主号"/></label>
              {loginStatus?.type==="error"&&<div className="form-error" style={{margin:"10px 0 0"}}>{loginStatus.text}</div>}
              <button className="primary" style={{width:"100%",marginTop:"14px"}} onClick={()=>startLogin(loginPlatform)} disabled={loginBusy||!loginAccount.trim()}>{loginBusy?"正在发起…":"获取二维码"}</button>
            </div>
          : loginSession.mode==="terminal"
            ? <div>
                <div className="drawer-note" style={{whiteSpace:"pre-wrap"}}>{loginSession.message}</div>
                <button className="secondary" style={{width:"100%",marginTop:"12px"}} onClick={copyCommand}>复制命令</button>
                <button className="ghost" style={{width:"100%",marginTop:"8px"}} onClick={()=>{loadAccounts();setLoginOpen(false);setLoginSession(null);setLoginStatus(null);}}>我已登录，刷新</button>
              </div>
            : <div className="login-qr">
                {loginSession.qrcode
                  ? <img src={loginSession.qrcode} alt="登录二维码"/>
                  : <div className="login-qr-loading"><span className="dot pulse"/>正在获取二维码…</div>}
                <p>请使用手机 App 扫码登录（二维码每 3 秒自动刷新）</p>
                {loginStatus?.type==="success"&&<div className="form-notice">{loginStatus.text}</div>}
                {loginStatus?.type==="error"&&<div className="form-error">{loginStatus.text}</div>}
              </div>}
      </div>
    </div>}
  </div>;
}

// 失败截图：fetch blob → objectURL（鉴权图片无法用 <img> 直接带 token）
function ScreenshotLink({ record }) {
  const [url,setUrl]=useState(null);
  useEffect(()=>{
    let live=true;
    fetch(api.publishScreenshotUrl(record.record_id),{headers:{"Authorization":`Bearer ${getToken()}`}})
      .then(r=>r.ok?r.blob():null).then(b=>{if(b&&live)setUrl(URL.createObjectURL(b));}).catch(()=>{});
    return ()=>{live=false;};
  },[record.record_id]);
  if(!url)return null;
  return <a className="ghost" style={{height:"26px",padding:"0 10px"}} href={url} target="_blank" rel="noreferrer">查看截图</a>;
}

function MusicStep({ subtitleEnabled,setSubtitleEnabled,subtitleRenderer,setSubtitleRenderer,subtitlePosition,setSubtitlePosition,fontSize,setFontSize,fontName,setFontName,textColor,setTextColor,strokeColor,setStrokeColor,strokeWidth,setStrokeWidth,textBgEnabled,setTextBgEnabled,textBgColor,setTextBgColor,roundedBg,setRoundedBg,bgmType,setBgmType,bgmVolume,setBgmVolume,bgmFile,setBgmFile,musicUploading,onUploadMusic }){
  const volPct=(bgmVolume/1)*100; const strokePct=(strokeWidth/5)*100; const sizePct=((fontSize-20)/(120-20))*100;
  const voxActive=subtitleRenderer==="vox";
  const [bgmLib,setBgmLib]=useState(null);
  const [showLib,setShowLib]=useState(false);
  const [libErr,setLibErr]=useState("");
  function openLib(){if(bgmLib!==null){setShowLib(true);return;}api.getMusics().then(d=>{setBgmLib(d.files||[]);setShowLib(true);}).catch(e=>setLibErr("音乐库加载失败："+e.message));}
  function resetSubtitle(){setSubtitleEnabled(true);setSubtitleRenderer("vox");setSubtitlePosition("bottom");setFontSize(60);setFontName("MicrosoftYaHeiBold.ttc");setTextColor("#FFFFFF");setStrokeColor("#000000");setStrokeWidth(0);setTextBgEnabled(false);setTextBgColor("#000000");setRoundedBg(false);}
  return <div className="step-content"><div className="section-heading"><span>04</span><div><h2>字幕与音乐</h2><p>让文字清晰可读，并为成片增加合适的氛围。</p></div></div><div className="dual-card">
    <div className="config-card">
      <div className="config-title"><Subtitles/><div><strong>字幕样式</strong><span>{subtitleEnabled?"已开启":"已关闭"}</span></div><label className="switch-sm"><input type="checkbox" checked={subtitleEnabled} onChange={e=>setSubtitleEnabled(e.target.checked)}/></label></div>
      {subtitleEnabled&&<>
        <div className="style-options"><button className={subtitleRenderer==="moviepy"?"active":""} onClick={()=>setSubtitleRenderer("moviepy")}>经典字幕</button><button className={subtitleRenderer==="vox"?"active":""} onClick={()=>setSubtitleRenderer("vox")}>Vox 纸艺风 <Check/></button></div>
        <div className="subtitle-preview"><span style={{color:textColor,fontSize:`${Math.max(12,fontSize/4)}px`,WebkitTextStroke:`${strokeWidth/2}px ${strokeColor}`,backgroundColor:textBgEnabled?textBgColor:"transparent",padding:textBgEnabled?"4px 10px":"5px 10px",borderRadius:roundedBg&&textBgEnabled?"8px":"5px"}}>让每一句话，都清晰有力。</span></div>
        <div className="form-grid"><CustomSelect label="字幕字体" value={fontName} onChange={setFontName} options={FONT_OPTIONS}/><CustomSelect label="字幕位置" value={subtitlePosition} onChange={setSubtitlePosition} options={[{value:"bottom",label:"底部"},{value:"center",label:"居中"},{value:"top",label:"顶部"}]}/></div>
        <div className="form-grid"><ColorField label="文字颜色" value={textColor} onChange={setTextColor}/><label>字幕大小 <strong>{fontSize}</strong><input type="range" className="gold-range" style={{"--fill":sizePct+"%"}} min="20" max="120" value={fontSize} onChange={e=>setFontSize(Number(e.target.value))}/></label></div>
        <div className="form-grid"><ColorField label="描边颜色" value={strokeColor} onChange={setStrokeColor}/><label className={voxActive?"ctrl-disabled":""}>描边粗细 <strong>{Number(strokeWidth).toFixed(1)}</strong><input type="range" className="gold-range" style={{"--fill":strokePct+"%"}} min="0" max="5" step=".5" value={strokeWidth} onChange={e=>setStrokeWidth(Number(e.target.value))} disabled={voxActive}/>{voxActive&&<small className="ctrl-hint">Vox 纸艺风固定描边，仅经典字幕可调</small>}</label></div>
        <label className={"check-row"+(voxActive?" ctrl-disabled":"")}><input type="checkbox" checked={textBgEnabled} onChange={e=>setTextBgEnabled(e.target.checked)} disabled={voxActive}/><span className="check-mark"><Check weight="bold"/></span>启用字幕背景{voxActive&&<small className="ctrl-hint">仅经典字幕支持</small>}</label>
        {textBgEnabled&&<div className={"bg-options"+(voxActive?" disabled":"")}><ColorField label="背景颜色" value={textBgColor} onChange={setTextBgColor} disabled={voxActive}/><label className={"check-row bg-rounded"+(voxActive?" ctrl-disabled":"")}><input type="checkbox" checked={roundedBg} onChange={e=>setRoundedBg(e.target.checked)} disabled={voxActive}/><span className="check-mark"><Check weight="bold"/></span>圆角半透明背景</label></div>}
        <button className="ghost reset-btn" onClick={resetSubtitle}>↺ 恢复默认字幕设置</button>
      </>}
    </div>
    <div className="config-card">
      <div className="config-title"><MusicNotes/><div><strong>背景音乐</strong><span>音量 {Math.round(bgmVolume*100)}%</span></div></div>
      <div className="music-list">{[["random","随机本地音乐",MusicNotes],["custom","上传音乐",UploadSimple],["","不使用音乐",X]].map(([id,name,I])=><button key={name} className={bgmType===id?"music-row active":"music-row"} onClick={()=>setBgmType(id)}><div><I size={14}/><span>{name}</span></div>{bgmType===id&&<Check size={12}/>}</button>)}{bgmType==="random"&&<button className="music-lib-btn" onClick={openLib}>🎵 查看音乐库</button>}{showLib&&<div className="music-lib-panel"><div className="music-lib-head"><strong>本地音乐库（{bgmLib?bgmLib.length:0} 首）</strong><button onClick={()=>setShowLib(false)}><X size={12}/></button></div><div className="music-lib-list">{libErr?<span className="lib-empty">{libErr}</span>:bgmLib&&bgmLib.length?bgmLib.map(f=><span key={f.name}><MusicNotes size={12}/>{f.name}</span>):<span className="lib-empty">暂无音乐文件，可上传或放入 storage/bgm</span>}</div></div>}</div>
      {bgmType==="custom"&&<div className="music-upload-row"><input type="file" accept="audio/*" hidden id="bgm-upload-input" onChange={e=>{if(e.target.files?.[0])onUploadMusic(e.target.files[0]);e.target.value="";}}/><label htmlFor="bgm-upload-input" className="upload-btn" style={{width:"100%",justifyContent:"center",height:"40px",cursor:musicUploading?"not-allowed":"pointer",opacity:musicUploading?.5:1}}>{musicUploading?"上传中…":bgmFile?bgmFile.split(/[\\/]/).pop():"选择音乐文件"}</label>{bgmFile&&<div className="upload-hint" style={{textAlign:"center",marginTop:"8px"}}>已上传：{bgmFile.split(/[\\/]/).pop()}</div>}</div>}
      {bgmType&&<div className="bgm-volume"><label style={{fontSize:"10px",color:"#858681"}}>音乐音量 <strong style={{float:"right",color:"#d2cfc8"}}>{Math.round(bgmVolume*100)}%</strong><input type="range" className="gold-range" style={{"--fill":volPct+"%"}} min="0" max="1" step=".05" value={bgmVolume} onChange={e=>setBgmVolume(Number(e.target.value))}/></label></div>}
    </div>
  </div></div>;}

function Summary({ source, active, script, aspect, voiceMode, voiceName, customAudioFile, subtitleEnabled, subtitleRenderer, fontSize, textColor, bgmType, avatar, genTask }) {
  const sourceLabel = source==="hifly"?"Hifly 数字人":source==="local"?"本地素材":"Pexels 在线素材";
  const aspectLabel = aspect==="16:9"?"16:9 横屏":aspect==="1:1"?"1:1 方形":"9:16 竖屏";
  const aspectShort = aspect==="16:9"?"LANDSCAPE":aspect==="1:1"?"SQUARE":"VERTICAL";
  // 配音显示
  let voiceLabel = "无配音";
  if(voiceMode==="tts"){
    const name = voiceName||"";
    let provider = "Edge";
    if(name.startsWith("azure-v2:"))provider="Azure V2";
    else if(name.startsWith("siliconflow:"))provider="SiliconFlow";
    else if(name.startsWith("elevenlabs:"))provider="ElevenLabs";
    else if(name.startsWith("gemini:"))provider="Gemini";
    else if(name.startsWith("mimo:"))provider="MiMo";
    else if(name.startsWith("chatterbox:"))provider="Chatterbox";
    const short = name.split(":").pop().replace(/-(Female|Male|Neural)$/i,"").replace(/zh-CN-|en-US-|ja-JP-|ko-KR-/i,"");
    voiceLabel = short? `${short} · ${provider}` : provider;
  } else if(voiceMode==="upload"){
    voiceLabel = customAudioFile ? customAudioFile.split(/[\\/]/).pop().slice(0,14)+"…" : "待上传";
  }
  const subtitleLabel = !subtitleEnabled?"已关闭":subtitleRenderer==="vox"?"Vox 纸艺风":"经典字幕";
  // 预计时长（按字数估算）
  const chars = (script||"").length;
  const estSec = Math.max(3, Math.round(chars/3.5));
  const mm = String(Math.floor(estSec/60)).padStart(2,"0");
  const ss = String(estSec%60).padStart(2,"0");
  const timecode = `00:${mm}:${ss}:00`;
  const durationLabel = estSec>=60?`约 ${Math.floor(estSec/60)} 分 ${estSec%60} 秒`:`约 ${estSec} 秒`;
  // 配置检查
  let checks = [];
  if(script && script.trim().length>=5) checks.push("文案");
  if(source==="hifly"?avatar:true) checks.push("画面");
  if(voiceMode==="none"||voiceMode==="tts"&&voiceName||voiceMode==="upload"&&customAudioFile) checks.push("配音");
  checks.push("字幕");
  checks.push("音乐");
  const allPass = checks.length>=4 && script && script.trim().length>=5 && (source!=="hifly"||avatar) && (voiceMode!=="upload"||customAudioFile);
  // 预览字幕文本
  const captionPreview = script?.trim()?.slice(0,20)||"AI 正在改变我们的生活";
  // 预览画面背景
  const previewBg = source==="hifly"
    ? "radial-gradient(circle at 50% 30%,#2b3341,#0c1017 70%)"
    : source==="local"
    ? "repeating-linear-gradient(45deg,#1a1d22,#1a1d22 8px,#141619 8px,#141619 16px)"
    : "linear-gradient(160deg,#2a3540 0%,#0e1418 60%,#1a252b 100%)";
  // 完成态：右侧直接渲染真实成片预览（替换 CSS 示意图）
  const doneVideo = genTask?.state===1 ? (genTask.videos?.[0]||"") : "";
  return <aside className="summary">
    <div className="summary-top"><span className="eyebrow">LIVE CONFIG</span><span>STEP {active+1}/{steps.length}</span></div>
    <div className="preview-frame">
      {doneVideo
        ? <div className={"preview-screen real-video"+(genTask?.aspect==="16:9"?"":"")} style={{aspectRatio: aspect==="16:9"?"16/10":aspect==="1:1"?"1/1.1":"9/13.2"}}>
            <video src={doneVideo} controls playsInline loop/>
          </div>
        : <div className="preview-screen" style={{background:previewBg, aspectRatio: aspect==="16:9"?"16/10":aspect==="1:1"?"1/1.1":"9/13.2"}}>
          {source==="hifly" && <div className="preview-person"><Robot size={64} weight="thin"/></div>}
          {source==="pexels" && <div className="preview-pexels"><ImageSquare size={48} weight="thin"/></div>}
          {source==="local" && <div className="preview-local"><UploadSimple size={48} weight="thin"/></div>}
          {subtitleEnabled && <span className="preview-caption" style={{
            color: subtitleRenderer==="vox"?"#1a1a1a":"#fff",
            background: subtitleRenderer==="vox"?"linear-gradient(180deg,#f5e9c2,#e4c974)":"transparent",
            textShadow: subtitleRenderer==="vox"?"none":"0 2px 4px #000",
            padding: subtitleRenderer==="vox"?"6px 14px":"0",
            borderRadius: subtitleRenderer==="vox"?"4px":"0",
            fontSize: Math.max(9, Math.round(fontSize/6))+"px",
          }}>{captionPreview}{script?.length>20?"…":""}</span>}
        </div>}
      <div className="timecode"><span>{aspect.replace(":","\:")} · {aspectShort}</span><strong>{doneVideo?"成片已生成":timecode}</strong></div>
    </div>
    <div className="readout">
      <div><span>画面来源</span><strong>{sourceLabel}</strong></div>
      <div><span>画幅</span><strong>{aspectLabel}</strong></div>
      <div><span>配音</span><strong>{voiceLabel}</strong></div>
      <div><span>字幕</span><strong>{subtitleLabel}</strong></div>
      <div><span>预计时长</span><strong>{durationLabel}</strong></div>
    </div>
    <div className="summary-note"><span className={`dot ${allPass?"success":"warn"}`}/><span>{allPass?"配置检查通过":`已完成 ${checks.length}/5 项配置`}</span></div>
  </aside>;
}

function CreatePage({ onNavigate, initParams }) {
  const p0=initParams||{};
  const [active,setActive]=useState(p0.digital_human_avatar||p0.digital_human_voice?1:0); const [source,setSource]=useState(p0.video_source||"pexels"); const [script,setScript]=useState(p0.video_script||""); const [subject,setSubject]=useState(p0.video_subject||"AI 如何改变普通人的生活"); const [terms,setTerms]=useState(Array.isArray(p0.video_terms)?p0.video_terms.join(", "):p0.video_terms||""); const [generatingTerms,setGeneratingTerms]=useState(false); const [language,setLanguage]=useState(p0.video_language||""); const [paragraphNumber,setParagraphNumber]=useState(p0.paragraph_number||1); const [scriptPrompt,setScriptPrompt]=useState(p0.video_script_prompt||""); const [systemPrompt,setSystemPrompt]=useState(p0.custom_system_prompt||"");
  const [avatar,setAvatar]=useState(p0.digital_human_avatar||""); const [drive,setDrive]=useState(p0.digital_human_drive||"audio"); const [rawOutput,setRawOutput]=useState(Boolean(p0.digital_human_raw_output)); const [digitalHumanVoice,setDigitalHumanVoice]=useState(p0.digital_human_voice||""); const [digitalHumanTemplate,setDigitalHumanTemplate]=useState(p0.digital_human_template||""); const [subShow,setSubShow]=useState(p0.digital_human_subtitle_show!==false); const [subFontName,setSubFontName]=useState(p0.digital_human_subtitle_font_name||""); const [subFontSize,setSubFontSize]=useState(p0.digital_human_subtitle_font_size||100); const [subPrimaryColor,setSubPrimaryColor]=useState(p0.digital_human_subtitle_primary_color||"#FFFFFF"); const [subOutlineColor,setSubOutlineColor]=useState(p0.digital_human_subtitle_outline_color||"#000000"); const [subWidth,setSubWidth]=useState(p0.digital_human_subtitle_width||600); const [subHeight,setSubHeight]=useState(p0.digital_human_subtitle_height||100); const [subPosX,setSubPosX]=useState(p0.digital_human_subtitle_pos_x||60); const [subPosY,setSubPosY]=useState(p0.digital_human_subtitle_pos_y||900);
  const [aspect,setAspect]=useState(p0.video_aspect||"9:16"); const [concatMode,setConcatMode]=useState(p0.video_concat_mode==="sequential"?"sequential":"random"); const [clipDuration,setClipDuration]=useState(p0.video_clip_duration||3);
  const [voiceMode,setVoiceMode]=useState(p0.custom_audio_file?"upload":(p0.voice_name==="NO_VOICE"||p0.voice_name==="no-voice")?"none":"tts"); const [voiceName,setVoiceName]=useState(p0.voice_name||"zh-CN-XiaoxiaoNeural-Female"); const [rate,setRate]=useState(p0.voice_rate||1); const [volume,setVolume]=useState(p0.voice_volume||1); const [customAudioFile,setCustomAudioFile]=useState(p0.custom_audio_file||""); const [audioUploading,setAudioUploading]=useState(false);
  const [subtitleEnabled,setSubtitleEnabled]=useState(p0.subtitle_enabled!==false); const [subtitleRenderer,setSubtitleRenderer]=useState(p0.subtitle_renderer||"vox"); const [subtitlePosition,setSubtitlePosition]=useState(p0.subtitle_position||"bottom"); const [fontSize,setFontSize]=useState(p0.font_size||60); const [fontName,setFontName]=useState(p0.font_name||"MicrosoftYaHeiBold.ttc"); const [textColor,setTextColor]=useState(p0.text_fore_color||"#FFFFFF"); const [strokeColor,setStrokeColor]=useState(p0.stroke_color||"#000000"); const [strokeWidth,setStrokeWidth]=useState(p0.stroke_width??0); const [textBgEnabled,setTextBgEnabled]=useState(Boolean(p0.text_background_color)); const [textBgColor,setTextBgColor]=useState(typeof p0.text_background_color==="string"?p0.text_background_color:"#000000"); const [roundedBg,setRoundedBg]=useState(Boolean(p0.rounded_subtitle_background));
  const [bgmType,setBgmType]=useState(p0.bgm_type==="custom"?"custom":(p0.bgm_type===null||p0.bgm_type==="")?"":"random"); const [bgmVolume,setBgmVolume]=useState(p0.bgm_volume!==undefined?Number(p0.bgm_volume):.2); const [bgmFile,setBgmFile]=useState(p0.bgm_file||""); const [musicUploading,setMusicUploading]=useState(false);
  const [videoMaterials,setVideoMaterials]=useState(p0.video_materials||[]);
  const [transitionMode,setTransitionMode]=useState(p0.video_transition_mode||null);
  const [videoCount,setVideoCount]=useState(p0.video_count||1);
  const [clipSpeed,setClipSpeed]=useState(p0.video_clip_speed||1);
  const [matchMaterials,setMatchMaterials]=useState(Boolean(p0.match_materials_to_script));
  const [submitting,setSubmitting]=useState(false); const [submitError,setSubmitError]=useState("");
  // 步骤5「预览生成」：提交后就地轮询进度、完成后预览成片；task_id 写入
  // sessionStorage（zeus_step5_task），切页面/刷新回来自动恢复。
  const [genTaskId,setGenTaskId]=useState(null); const [genTask,setGenTask]=useState(null); const [genPolling,setGenPolling]=useState(false);
  const genPollRef=useRef(null);
  // 轮询回调闭包陷阱修复：setInterval 注册的是提交时的函数引用，直接读 state
  // 会永远拿到旧值（setState 异步）。用 ref 保存最新 task_id，回调每次读 ref。
  const genTaskIdRef=useRef(null);
  useEffect(()=>{genTaskIdRef.current=genTaskId;});
  function stopGenPoll(){if(genPollRef.current){clearInterval(genPollRef.current);genPollRef.current=null;}}
  async function genPollOnce(){
    const id=genTaskIdRef.current;
    if(!id)return;
    try{
      const t=await api.task(id);
      setGenTask(t);
      if(t.state===-1||t.progress>=100){setGenPolling(false);stopGenPoll();}
    }catch(e){setGenPolling(false);stopGenPoll();setSubmitError("任务查询失败，可到「我的作品」查看进度");}
  }
  function startGenPoll(){stopGenPoll();setGenPolling(true);genPollRef.current=setInterval(genPollOnce,2000);genPollOnce();}
  // 恢复：切页面/刷新回来自动找回生成中的任务（编辑态不恢复；
  // 但「加载配置」恢复任务时带 _restore_task_id，同样找回 genTask，发布页才可用）
  useEffect(()=>{
    if(initParams&&!initParams._restore_task_id)return;
    const saved=initParams?._restore_task_id?{task_id:initParams._restore_task_id}:getStep5Task();
    if(saved?.task_id){
      setGenTaskId(saved.task_id);genTaskIdRef.current=saved.task_id;setTrackingTaskId(saved.task_id);
      api.task(saved.task_id).then(t=>{
        setGenTask(t);
        if(t.state===-1||t.progress>=100){setGenPolling(false);}
        else{setGenPolling(true);genPollRef.current=setInterval(genPollOnce,2000);genPollOnce();}
        // 生成中自动切到步骤5 看进度；已完成/失败由用户自行选择
        if(t.state===4||(t.state===1&&t.progress<100))setActive(4);
      }).catch(()=>{setGenPolling(false);setSubmitError("之前的生成任务已失效，请重新生成");});
    }
    return stopGenPoll;
  },[]);
  // 持久化 task_id；卸载时停止轮询并释放全局跟踪
  useEffect(()=>{ if(genTaskId)saveStep5Task({task_id:genTaskId}); else sessionStorage.removeItem(STEP5_TASK_KEY); },[genTaskId]);
  useEffect(()=>()=>{stopGenPoll();setTrackingTaskId(null);},[]);
  const [previewing,setPreviewing]=useState(false); const [previewUrl,setPreviewUrl]=useState("");
  async function uploadAudioFile(file){setAudioUploading(true);try{const d=await api.uploadAudio(file);setCustomAudioFile(d.file);}catch(e){setSubmitError(e.message)}finally{setAudioUploading(false)}}
  async function uploadMusicFile(file){setMusicUploading(true);try{const d=await api.uploadMusic(file);setBgmFile(d.file);setBgmType("custom");}catch(e){setSubmitError(e.message)}finally{setMusicUploading(false)}}
  async function generateTerms(){
    if(!script.trim()){setSubmitError("请先填写或生成视频文案");return;}
    setGeneratingTerms(true);setSubmitError("");
    try{
      const d=await api.generateTerms({video_subject:subject.slice(0,80),video_script:script,amount:5,match_materials_to_script:false});
      setTerms(Array.isArray(d.video_terms)?d.video_terms.join(", "):d.video_terms||"");
    }catch(e){setSubmitError(e.message||"生成失败");}
    finally{setGeneratingTerms(false)}
  }
async function previewVoice(){
    if(voiceMode==="none")return;
    if(voiceMode==="upload"){
      if(customAudioFile){const af=customAudioFile.split(/[\\/]/).pop();new Audio(`/custom_audio/${encodeURIComponent(af)}`).play().catch(()=>{});}
      return;
    }
    if(!script.trim()){setSubmitError("请先在第一步填写视频文案");return;}
    setPreviewing(true);setSubmitError("");setPreviewUrl("");
    try{
      const d=await api.createAudio({video_script:script.slice(0,100),video_language:"",voice_name:voiceName,voice_volume:volume,voice_rate:rate,bgm_type:"",bgm_volume:0,video_source:"local"});
      let done=false;
      for(let i=0;i<60;i++){
        await new Promise(r=>setTimeout(r,1000));
        const t=await api.task(d.task_id);
        if(t.state===-1)throw new Error(t.error||"试听生成失败");
        if(t.progress>=100){
          const af=(t.audio_file||"audio.mp3").split(/[\\/]/).pop();
          const url=`/tasks/${d.task_id}/${encodeURIComponent(af)}`;
          try{
            // 先完整拉取为 blob 再播放：删除服务端任务会连文件一起移除，
            // 直接删除会掐断正在播放的音频流。
            const resp=await fetch(url);
            if(!resp.ok) throw new Error("试听音频加载失败");
            const blob=await resp.blob();
            const objectUrl=URL.createObjectURL(blob);
            setPreviewUrl(objectUrl);
            new Audio(objectUrl).play().catch(()=>{});
          }finally{
            // 试听任务产物已完整加载，删除服务端任务避免堆积
            api.deleteTask(d.task_id).catch(()=>{});
          }
          done=true;
          break;
        }
      }
      if(!done)throw new Error("试听生成超时，请稍后重试");
      // 试听任务产物已加载，删除服务端任务避免堆积
      api.deleteTask(d.task_id).catch(()=>{});
    }catch(e){setSubmitError(e.message)}finally{setPreviewing(false)}
  }
  async function submit(){if(source==="hifly"&&!avatar){setSubmitError("请先在“画面”步骤选择数字人形象");return;}if(source==="hifly"&&drive==="tts"&&!digitalHumanVoice){setSubmitError("Hifly 文本音色驱动需要先在“画面”步骤选择音色");return;}if(voiceMode==="upload"&&!customAudioFile){setSubmitError("请先上传配音文件");return;}if(bgmType==="custom"&&!bgmFile){setSubmitError("请先上传背景音乐文件，或改用“随机曲库”");return;}if(videoMaterials.length>50){setSubmitError(`本地素材最多选择 50 个（当前 ${videoMaterials.length} 个），请先移除部分素材`);return;}setSubmitting(true);setSubmitError("");try{const data=await api.createVideo({video_subject:(subject.trim()||script).slice(0,200)||"未命名视频",video_script:script,paragraph_number:paragraphNumber,video_script_prompt:scriptPrompt,custom_system_prompt:systemPrompt,video_terms:terms?terms.split(",").map(t=>t.trim()).filter(Boolean):[],video_source:source,video_aspect:aspect,video_concat_mode:concatMode,video_transition_mode:transitionMode,video_clip_duration:clipDuration,video_clip_speed:clipSpeed,match_materials_to_script:matchMaterials,video_count:videoCount,video_materials:videoMaterials,voice_name:voiceMode==="none"?"no-voice":voiceMode==="upload"?"":voiceName,custom_audio_file:voiceMode==="upload"?customAudioFile:null,voice_volume:volume,voice_rate:rate,bgm_type:bgmType==="custom"?"custom":bgmType,bgm_file:bgmType==="custom"?bgmFile:"",bgm_volume:bgmVolume,subtitle_enabled:subtitleEnabled,subtitle_renderer:subtitleRenderer,subtitle_position:subtitlePosition,font_name:fontName,text_fore_color:textColor,font_size:fontSize,stroke_color:strokeColor,stroke_width:strokeWidth,text_background_color:textBgEnabled?textBgColor:false,rounded_subtitle_background:textBgEnabled&&roundedBg,digital_human_drive:drive,digital_human_avatar:source==="hifly"?avatar:"",digital_human_voice:source==="hifly"&&drive==="tts"?digitalHumanVoice:"",digital_human_template:source==="hifly"&&drive==="tts"?digitalHumanTemplate:"",digital_human_subtitle_show:source==="hifly"&&drive==="tts"?subShow:true,digital_human_subtitle_font_name:source==="hifly"&&drive==="tts"?subFontName:"",digital_human_subtitle_font_size:source==="hifly"&&drive==="tts"?subFontSize:100,digital_human_subtitle_primary_color:source==="hifly"&&drive==="tts"?subPrimaryColor:"#FFFFFF",digital_human_subtitle_outline_color:source==="hifly"&&drive==="tts"?subOutlineColor:"#000000",digital_human_subtitle_width:source==="hifly"&&drive==="tts"?subWidth:600,digital_human_subtitle_height:source==="hifly"&&drive==="tts"?subHeight:100,digital_human_subtitle_pos_x:source==="hifly"&&drive==="tts"?subPosX:60,digital_human_subtitle_pos_y:source==="hifly"&&drive==="tts"?subPosY:900,digital_human_raw_output:rawOutput});
      // 提交成功：留在步骤5 就地看进度，task_id 持久化供切页恢复
      setGenTaskId(data.task_id);setTrackingTaskId(data.task_id);setGenPolling(true);startGenPoll();setActive(4);
    }catch(e){setSubmitError(e.message||"任务提交失败");}finally{setSubmitting(false);}}
  const content=useMemo(()=> active===0?<ScriptStep script={script} setScript={setScript} subject={subject} setSubject={setSubject} initialMode={initParams?"edit":""} terms={terms} setTerms={setTerms} generatingTerms={generatingTerms} onGenerateTerms={generateTerms} language={language} setLanguage={setLanguage} paragraphNumber={paragraphNumber} setParagraphNumber={setParagraphNumber} scriptPrompt={scriptPrompt} setScriptPrompt={setScriptPrompt} systemPrompt={systemPrompt} setSystemPrompt={setSystemPrompt}/>:active===1?<VisualStep source={source} setSource={setSource} avatar={avatar} setAvatar={setAvatar} drive={drive} setDrive={setDrive} rawOutput={rawOutput} setRawOutput={setRawOutput} digitalHumanVoice={digitalHumanVoice} setDigitalHumanVoice={setDigitalHumanVoice} digitalHumanTemplate={digitalHumanTemplate} setDigitalHumanTemplate={setDigitalHumanTemplate} subShow={subShow} setSubShow={setSubShow} subFontName={subFontName} setSubFontName={setSubFontName} subFontSize={subFontSize} setSubFontSize={setSubFontSize} subPrimaryColor={subPrimaryColor} setSubPrimaryColor={setSubPrimaryColor} subOutlineColor={subOutlineColor} setSubOutlineColor={setSubOutlineColor} subWidth={subWidth} setSubWidth={setSubWidth} subHeight={subHeight} setSubHeight={setSubHeight} subPosX={subPosX} setSubPosX={setSubPosX} subPosY={subPosY} setSubPosY={setSubPosY} aspect={aspect} setAspect={setAspect} concatMode={concatMode} setConcatMode={setConcatMode} clipDuration={clipDuration} setClipDuration={setClipDuration} onNavigate={()=>onNavigate("avatars")} videoMaterials={videoMaterials} setVideoMaterials={setVideoMaterials} transitionMode={transitionMode} setTransitionMode={setTransitionMode} videoCount={videoCount} setVideoCount={setVideoCount} clipSpeed={clipSpeed} setClipSpeed={setClipSpeed} matchMaterials={matchMaterials} setMatchMaterials={setMatchMaterials}/>:active===2?<VoiceStep voiceMode={voiceMode} setVoiceMode={setVoiceMode} voiceName={voiceName} setVoiceName={setVoiceName} rate={rate} setRate={setRate} volume={volume} setVolume={setVolume} customAudioFile={customAudioFile} setCustomAudioFile={setCustomAudioFile} audioUploading={audioUploading} onUploadAudio={uploadAudioFile} onPreview={previewVoice} previewing={previewing} previewUrl={previewUrl} script={script} isHiflyTts={source==="hifly"&&drive==="tts"}/>:active===3?<MusicStep subtitleEnabled={subtitleEnabled} setSubtitleEnabled={setSubtitleEnabled} subtitleRenderer={subtitleRenderer} setSubtitleRenderer={setSubtitleRenderer} subtitlePosition={subtitlePosition} setSubtitlePosition={setSubtitlePosition} fontSize={fontSize} setFontSize={setFontSize} fontName={fontName} setFontName={setFontName} textColor={textColor} setTextColor={setTextColor} strokeColor={strokeColor} setStrokeColor={setStrokeColor} strokeWidth={strokeWidth} setStrokeWidth={setStrokeWidth} textBgEnabled={textBgEnabled} setTextBgEnabled={setTextBgEnabled} textBgColor={textBgColor} setTextBgColor={setTextBgColor} roundedBg={roundedBg} setRoundedBg={setRoundedBg} bgmType={bgmType} setBgmType={setBgmType} bgmVolume={bgmVolume} setBgmVolume={setBgmVolume} bgmFile={bgmFile} setBgmFile={setBgmFile} musicUploading={musicUploading} onUploadMusic={uploadMusicFile}/>:active===4?<PreviewStep source={source} script={script} aspect={aspect} voiceMode={voiceMode} voiceName={voiceName} customAudioFile={customAudioFile} rate={rate} subtitleEnabled={subtitleEnabled} subtitleRenderer={subtitleRenderer} bgmType={bgmType} bgmVolume={bgmVolume} avatar={avatar} digitalHumanDrive={drive} submit={submit} submitting={submitting} submitError={submitError} genTaskId={genTaskId} genTask={genTask} genPolling={genPolling} onRestart={()=>{stopGenPoll();setGenTaskId(null);setGenTask(null);setGenPolling(false);setTrackingTaskId(null);setSubmitError("");}}/>:<PublishStep genTaskId={genTaskId} genTask={genTask} subject={subject} script={script} onGoBack={()=>setActive(4)}/>,[active,source,script,subject,avatar,drive,rawOutput,digitalHumanVoice,digitalHumanTemplate,subShow,subFontName,subFontSize,subPrimaryColor,subOutlineColor,subWidth,subHeight,subPosX,subPosY,aspect,concatMode,clipDuration,videoMaterials,transitionMode,videoCount,clipSpeed,matchMaterials,voiceMode,voiceName,rate,volume,customAudioFile,subtitleEnabled,subtitleRenderer,subtitlePosition,fontSize,fontName,textColor,strokeColor,strokeWidth,textBgEnabled,textBgColor,roundedBg,bgmType,bgmVolume,bgmFile,musicUploading,submitting,submitError,previewing,previewUrl,audioUploading,terms,language,paragraphNumber,scriptPrompt,systemPrompt,generatingTerms,genTaskId,genTask,genPolling]);
  return <div className="page-wrap create-page"><Header title="创建视频" eyebrow="NEW PRODUCTION"/><StepRail active={active} setActive={setActive}/><div className="creation-layout"><main className="creation-main">{submitError&&<div className="form-error">{submitError}</div>}{content}<div className="step-actions"><button className="ghost" disabled={active===0} onClick={()=>setActive(active-1)}>上一步</button>{active<5&&<button className="primary" onClick={()=>setActive(active+1)}>下一步 <ArrowRight/></button>}</div></main><Summary source={source} active={active} script={script} aspect={aspect} voiceMode={voiceMode} voiceName={voiceName} customAudioFile={customAudioFile} subtitleEnabled={subtitleEnabled} subtitleRenderer={subtitleRenderer} fontSize={fontSize} textColor={textColor} bgmType={bgmType} avatar={avatar} genTask={genTask}/></div></div>
}

function Placeholder({page}) {const item=nav.find(n=>n.id===page); const Icon=item?.icon||Gear; return <div className="page-wrap"><Header title={item?.label||"页面"} eyebrow="ZEUS STUDIO"/><div className="placeholder-page"><Icon size={48}/><h2>{item?.label}</h2><p>Demo 已保留此入口，正式版将根据设计方案接入现有后端能力。</p><button className="secondary">查看设计说明</button></div></div>}

// 强制改密弹窗：引导管理员（admin/admin123）首次登录必须修改默认密码，
// 不可关闭；改密成功后签发新 token 并刷新用户状态。
function ForceChangePasswordModal({ onDone }){
  const [oldPw,setOldPw]=useState("");
  const [pw,setPw]=useState("");
  const [confirm,setConfirm]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  async function submit(e){
    e.preventDefault(); setBusy(true); setError("");
    try{
      if(!oldPw) throw new Error("请输入当前密码");
      if(pw.length<6) throw new Error("新密码至少 6 位");
      if(pw!==confirm) throw new Error("两次输入的新密码不一致");
      const fresh=await api.changePassword(oldPw,pw);
      setToken(fresh.token);
      onDone(fresh);
    }catch(err){setError(err.message||"修改密码失败");}
    finally{setBusy(false);}
  }
  return <div className="modal-mask" onMouseDown={e=>e.preventDefault()}>
    <div className="modal-dialog" onClick={e=>e.stopPropagation()}>
      <span className="eyebrow gold">SECURITY REQUIRED</span>
      <h2>请修改默认密码</h2>
      <p style={{fontSize:"12px",color:"#8a8a84",lineHeight:"1.8",margin:"10px 0 16px"}}>你正在使用默认管理员密码（admin123）。为了账号安全，请设置一个新密码后再继续使用。</p>
      <form onSubmit={submit}>
        <label>当前密码<input type="password" value={oldPw} onChange={e=>setOldPw(e.target.value)} autoComplete="current-password" required/></label>
        <label>新密码<input type="password" value={pw} onChange={e=>setPw(e.target.value)} autoComplete="new-password" required/></label>
        <label>确认新密码<input type="password" value={confirm} onChange={e=>setConfirm(e.target.value)} autoComplete="new-password" required/></label>
        {error&&<div className="form-error">{error}</div>}
        <button className="primary" style={{width:"100%",marginTop:"12px"}} disabled={busy}>{busy?"正在保存…":"保存新密码"}</button>
      </form>
    </div>
  </div>;
}

function LoginPage({ onLogin }) {
  const [mode,setMode]=useState("login");
  const [showDialog,setShowDialog]=useState(false);
  const [username,setUsername]=useState("");
  const [password,setPassword]=useState("");
  const [confirm,setConfirm]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  async function submit(event){
    event.preventDefault(); setBusy(true); setError("");
    try {
      if(mode==="register"){
        if(!username.trim()||!password) throw new Error("请填写用户名和密码");
        if(password.length<6) throw new Error("密码至少 6 位");
        if(password!==confirm) throw new Error("两次输入的密码不一致");
        const user=await api.register(username,password);
        setToken(user.token); setShowDialog(false); onLogin(user);
      } else {
        const user=await api.login(username,password);
        setToken(user.token); setShowDialog(false); onLogin(user);
      }
    }
    catch (e) { setError(e.message || (mode==="login"?"登录失败":"注册失败")); }
    finally { setBusy(false); }
  }
  function switchMode(m){setMode(m);setError("");}
  return <main className="login-page">
    <header className="login-topbar"><Logo/><div className="topbar-right"><button className="ghost-btn" onClick={()=>setShowDialog(true)}>登录 <SignIn size={14}/></button></div></header>
    <div className="hero-bg-grid"/>
    <section className="hero-content">
      <div className="hero-left">
        <span className="hero-eyebrow"><span className="he-dot"/><span>LOCAL AI VIDEO STUDIO · 本地部署 · 数据私有</span></span>
        <h1 className="hero-title">从文案到数字人<br/><span className="gold-gradient">一站式口播成片</span></h1>
        <p className="hero-desc">自动完成配音、素材、字幕、音乐与视频合成。输入一段主题，几分钟交付一条完整的数字人口播视频。</p>
        <div className="hero-cta"><button className="primary lg" onClick={()=>{setMode("register");setShowDialog(true);}}>立即开始 <ArrowRight/></button><button className="ghost-btn lg" onClick={()=>{setMode("login");setShowDialog(true);}}>已有账号，登录</button></div>
        <div className="hero-stats"><div><strong>7</strong><span>步流水线</span></div><em/><div><strong>100%</strong><span>本地数据</span></div><em/><div><strong>多</strong><span>数字人形象</span></div></div>
      </div>
      <div className="hero-right">
        <div className="preview-frame hero-preview-float">
          <div className="preview-bar"><span className="dot red"/><span className="dot yellow"/><span className="dot green"/><span className="preview-title">ZEUS · 实时预览</span></div>
          <div className="preview-body">
            <div className="pv-avatar"><div className="pv-avatar-glow"/><Robot size={64} weight="fill"/></div>
            <div className="pv-subtitle">正在生成你的数字人视频…</div>
            <div className="pv-timeline"><div className="pv-tl-fill"/><span/><span/><span/><span/></div>
            <div className="pv-meta"><span><FilmSlate size={14}/> 1080 × 1920</span><span><MusicNotes size={14}/> 内置 BGM</span><span><Clock size={14}/> 约 60 秒</span></div>
          </div>
          <div className="preview-glow"/>
          <div className="float-card fc-1"><Sparkle size={18}/><div><strong>AI 文案</strong><span>60 字/秒</span></div></div>
          <div className="float-card fc-2"><Subtitles size={18}/><div><strong>字幕生成</strong><span>逐字对齐</span></div></div>
        </div>
      </div>
    </section>
    <div className="hero-steps-strip">{[{icon:Sparkle,label:"AI 文案生成"},{icon:Robot,label:"数字人驱动"},{icon:Subtitles,label:"智能字幕"},{icon:MusicNotes,label:"配乐合成"},{icon:FilmSlate,label:"成片输出"}].map((s,i)=>{const I=s.icon;return <div className="hss-item" key={i}><div className="hss-icon"><I weight="regular"/></div><span>{s.label}</span>{i<4&&<div className="hss-line"/>}</div>;})}</div>
    {showDialog&&<div className="modal-mask" onClick={()=>setShowDialog(false)}><div className="modal-dialog" onClick={e=>e.stopPropagation()}><button className="modal-close" onClick={()=>setShowDialog(false)}><X size={18}/></button><form className="login-card modal-card" onSubmit={submit}><div className="login-tabs"><button type="button" className={mode==="login"?"active":""} onClick={()=>switchMode("login")}>登录</button><button type="button" className={mode==="register"?"active":""} onClick={()=>switchMode("register")}>注册</button></div>{mode==="login"?(<><span className="eyebrow">WELCOME BACK</span><h2>登录工作台</h2><p>使用你的 Zeus 账号继续创作</p></>):(<><span className="eyebrow">JOIN US</span><h2>创建账号</h2><p>注册后即可开始创作视频</p></>)}<label>用户名<input value={username} onChange={e=>setUsername(e.target.value)} autoComplete="username" required/></label><label>密码<input type="password" value={password} onChange={e=>setPassword(e.target.value)} autoComplete={mode==="login"?"current-password":"new-password"} required/></label>{mode==="register"&&<label>确认密码<input type="password" value={confirm} onChange={e=>setConfirm(e.target.value)} autoComplete="new-password" required/></label>}{error&&<div className="form-error">{error}</div>}<button className="primary" disabled={busy}>{busy?(mode==="login"?"正在登录…":"正在注册…"):mode==="login"?"登录":"注册"}<ArrowRight/></button></form></div></div>}
  </main>;
}

export function App() {
  const [page,setPage]=useState("home"); const [createInit,setCreateInit]=useState(null);
  const [user,setUser]=useState(null); const [authLoading,setAuthLoading]=useState(Boolean(getToken()));
  const [forcePw,setForcePw]=useState(false); // 引导 admin 强制改密弹窗
  const [toast,setToast]=useState(null); const toastTimer=useRef(null); const taskStatusRef=useRef(null);
  useEffect(()=>{ if(!getToken()){setAuthLoading(false);return;} api.me().then(setUser).catch(()=>setToken("")).finally(()=>setAuthLoading(false)); },[]);
  // 任意请求返回 401（token 过期/被吊销/账号被禁用）时立即回到登录页，
  // 不再停留在旧页面等待下一次手动操作。
  useEffect(()=>{
    const onUnauthorized=()=>{setUser(null);setAuthLoading(false);setToast(null);};
    window.addEventListener("zeus:unauthorized",onUnauthorized);
    return ()=>window.removeEventListener("zeus:unauthorized",onUnauthorized);
  },[]);
  useEffect(()=>{ window.scrollTo({top:0,behavior:"instant"}); },[page]);
  // 全局任务状态轮询：发现任务从"生成中"变为"已完成/失败"时弹通知（任何页面都生效）
  useEffect(()=>{
    if(!getToken()) return;
    let live=true;
    async function poll(){
      // 登出后立即停止轮询，避免空 token 请求持续空转
      if(!getToken()) return;
      try{
        const data=await api.tasks(1,10);
        if(!live) return;
        const tasks=data.tasks||[];
        const now=new Map(tasks.map(t=>[t.task_id,{state:t.state,progress:t.progress||0}]));
        if(taskStatusRef.current){
          for(const [id,cur] of now){
            const prev=taskStatusRef.current.get(id);
            if(!prev||prev.state===1||prev.state===-1) continue; // 首轮或之前已结束的不重复提醒
            // 创建页步骤5 正在跟踪的任务：进度/结果已在页内就地展示，跳过全局 toast
            if(id===getTrackingTaskId()) continue;
            if(cur.state===1){
              const title=(tasks.find(t=>t.task_id===id)?.params?.video_subject||"").slice(0,24)||`任务 ${id.slice(0,8)}`;
              setToast({id:id+"-"+Date.now(),type:"done",title:"视频生成完成",desc:title,taskId:id});
            }else if(cur.state===-1){
              const title=(tasks.find(t=>t.task_id===id)?.params?.video_subject||"").slice(0,24)||`任务 ${id.slice(0,8)}`;
              setToast({id:id+"-"+Date.now(),type:"failed",title:"视频生成失败",desc:title,taskId:id});
            }
          }
        }
        taskStatusRef.current=now;
      }catch(e){/* 网络抖动忽略 */} 
    }
    poll();
    const t=setInterval(poll,5000);
    return ()=>{live=false;clearInterval(t);};
  },[]);
  useEffect(()=>{
    if(!toast) return;
    clearTimeout(toastTimer.current);
    toastTimer.current=setTimeout(()=>setToast(null),7000);
    return ()=>clearTimeout(toastTimer.current);
  },[toast]);
  async function logout(){ try{await api.logout();}catch{} setToken(""); setUser(null); }
  if(authLoading) return <div className="auth-loading"><Logo/><span>正在连接本地服务…</span></div>;
  if(!user) return <LoginPage onLogin={u=>{if(u?.notice){setToast({id:"pw-"+Date.now(),type:"done",title:"安全提醒",desc:u.notice});}if(u?.must_change_password){setForcePw(true);}setUser(u);}}/>;
  let content = <Placeholder page={page}/>;
  if(page==="home") content=<Dashboard goCreate={()=>{setCreateInit(null);setPage("create")}} goWorks={()=>setPage("works")} goSettings={()=>setPage("settings")}/>;
  if(page==="create") content=<CreatePage onNavigate={setPage} initParams={createInit}/>;
  if(page==="avatars") content=<AssetsPage selectedAvatar={createInit?.digital_human_avatar} selectedVoice={createInit?.digital_human_voice} onNavigate={(avatarId)=>{setCreateInit({video_source:"hifly",digital_human_avatar:avatarId||""});setPage("create");}} onUseVoice={(v)=>{setCreateInit({video_source:"hifly",digital_human_drive:"tts",digital_human_voice:v.voice||""});setPage("create");}}/>;
  if(page==="works") content=<WorksPage goCreate={()=>{setCreateInit(null);setPage("create")}} onRestore={(task)=>{setCreateInit({...(task.params||{}),_restore_task_id:task.task_id});setPage("create")}}/>;
  if(page==="settings") content=<SettingsPage/>;
  if(page==="admin") content=user?.role==="admin"?<AdminPage/>:<Dashboard goCreate={()=>{setCreateInit(null);setPage("create")}} goWorks={()=>setPage("works")} goSettings={()=>setPage("settings")}/>;
  return <div className="app-shell"><Sidebar page={page} setPage={setPage} user={user} onLogout={logout}/><div className="app-main">{content}</div>{forcePw&&<ForceChangePasswordModal onDone={u=>{setForcePw(false);setUser(u);setToast({id:"pw-ok-"+Date.now(),type:"done",title:"密码已更新",desc:"新密码已生效，请妥善保管。"});}}/>}{toast&&<div className={`task-toast ${toast.type}`} onClick={()=>{if(toast.taskId){setToast(null);setPage("works");}}}><div className="task-toast-icon">{toast.type==="done"?<Check weight="bold"/>:<X weight="bold"/>}</div><div className="task-toast-body"><strong>{toast.title}</strong><span>{toast.desc}</span></div><button onClick={e=>{e.stopPropagation();setToast(null);}} className="toast-close" data-tip="关闭提醒"><X size={12}/></button></div>}</div>;
}
