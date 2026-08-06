import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowClockwise, ArrowRight, Bell, BookOpen, BowlFood, CaretDown, CaretLeft, CaretRight, ChalkboardTeacher, ChatCircle, Check, Clock, CloudArrowUp,
  Copy, DotsThree, DownloadSimple, Eye, FilmSlate, Funnel, Gear, HardDrives, ImageSquare, Images,
  Key, LinkSimple, MagnifyingGlass, MicrophoneStage, MusicNotes, PencilSimple, Play, Plus, Robot,
  ShieldCheck, SlidersHorizontal, Sparkle, Television, Trash, UploadSimple, UserCircle, Users,
  VideoCamera, Warning, Waveform, X,
} from "@phosphor-icons/react";
import { api, getToken } from "./api.js";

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

function Header({ title, eyebrow }) {
  const [notice,setNotice]=useState(false);
  return <header className="topbar"><div><span className="eyebrow">{eyebrow}</span><h1>{title}</h1></div><div className="top-actions"><div style={{position:"relative"}}><button className="icon-btn" onClick={()=>setNotice(!notice)}><Bell size={19}/></button>{notice&&<div className="notice-pop">暂无新通知<br/>任务进度请在“我的作品”中查看</div>}</div><button className="service-pill"><span className="dot success"/>系统在线</button></div></header>;
}

// 根据数字人标题判断职业分类，返回图标组件和颜色类
export function classifyAvatar(title="") {
  const t = title.toLowerCase();
  const cats = [
    { test:["教师","老师","教练","教授","讲师","培训","教育"], icon:ChalkboardTeacher, cls:"cat-teacher", label:"教育" },
    { test:["咖啡","师-","咖啡师","厨师","美食","料理","烘焙"], icon:BowlFood, cls:"cat-food", label:"生活服务" },
    { test:["医生","医师","药师","牙医","诊所","医疗","健康","护士","医美","皮肤","整形"], icon:UserCircle, cls:"cat-medical", label:"医疗健康" },
    { test:["律师","法律","法官","法务"], icon:UserCircle, cls:"cat-law", label:"法律" },
    { test:["博主","达人","主播","网红","vlog","自媒体","知识博主","职场博主","自驾博主","时尚","美妆","穿搭","旅行","旅游"], icon:VideoCamera, cls:"cat-creator", label:"创作者" },
    { test:["政务","公务员","政府","政策","行政"], icon:Users, cls:"cat-gov", label:"政务" },
    { test:["阅读","读书","书店","作家","编辑","记者","新闻","媒体"], icon:ImageSquare, cls:"cat-reading", label:"文化" },
    { test:["金融","财经","股票","投资","银行","保险","老周财经","基金"], icon:Sparkle, cls:"cat-finance", label:"财经" },
    { test:["科技","程序员","工程师","产品经理","互联网","IT","数据","AI","人工智能"], icon:Robot, cls:"cat-tech", label:"科技" },
    { test:["健身","体育","运动","瑜伽","教练","跑步","游泳"], icon:HardDrives, cls:"cat-sports", label:"运动" },
    { test:["园艺","花","种植","农场","农业"], icon:Sparkle, cls:"cat-green", label:"自然" },
    { test:["钟表","维修","修表","匠心","手工艺","手作"], icon:Gear, cls:"cat-craft", label:"手工艺" },
  ];
  for (const c of cats) {
    if (c.test.some(k => t.includes(k.toLowerCase()))) return c;
  }
  return { icon:UserCircle, cls:"cat-default", label:"通用" };
}

function Tabs({items,value,setValue}){return <div className="page-tabs">{items.map(i=><button key={i} className={value===i?"active":""} onClick={()=>setValue(i)}>{i}</button>)}</div>}
function Toolbar({placeholder="搜索",value,onChange,extraRight,filter,setFilter,sort,setSort}){return <div className="toolbar"><label className="search-box"><MagnifyingGlass/><input placeholder={placeholder} value={value||""} onChange={e=>onChange?.(e.target.value)}/></label>{filter!==undefined&&<button className="tool-button tip" onClick={()=>setFilter(filter==="全部"?"我的":filter==="我的"?"公共":"全部")} data-tip="切换筛选范围">{filter==="全部"?"全部资产":filter==="我的"?"仅我的":"仅公共"}</button>}{sort!==undefined&&<button className="tool-button tip" onClick={()=>setSort(sort==="名称"?"默认":"名称")} data-tip="切换排序方式"><SlidersHorizontal/>按{sort==="名称"?"时间":"名称"}</button>}<div className="toolbar-right">{extraRight}</div></div>}
function EmptyHint({icon:Icon,title,desc,action,onAction}){return <div className="empty-hint"><div className="empty-icon"><Icon size={28} weight="thin"/></div><h3>{title}</h3><p>{desc}</p>{action&&<button className="primary" onClick={onAction}>{action}</button>}</div>}
function CustomSelect({label,value,onChange,options,placeholder="请选择"}){
  const [open,setOpen]=useState(false);
  const ref=useRef(null);
  const sel=options.find(o=>o.value===value);
  useEffect(()=>{
    function onDoc(e){if(ref.current&&!ref.current.contains(e.target))setOpen(false);}
    document.addEventListener("mousedown",onDoc);
    return ()=>document.removeEventListener("mousedown",onDoc);
  },[]);
  return <div className="custom-select-wrap" ref={ref}>
    {label&&<span className="cs-label">{label}</span>}
    <div className={`custom-select ${open?"open":""}`} onClick={()=>setOpen(!open)}>
      <span className={sel?"":"ph"}>{sel?sel.label:placeholder}</span>
      <CaretDown size={12} weight="bold"/>
    </div>
    {open&&<div className="custom-select-dropdown">
      {options.map(o=><div key={String(o.value)} className={`cs-option ${o.value===value?"active":""}`} onClick={()=>{onChange(o.value);setOpen(false);}}>
        <span>{o.label}</span>
        {o.value===value&&<Check size={13} weight="bold"/>}
      </div>)}
    </div>}
  </div>;
}

export function WorksPage({goCreate,onRestore}){
  const [tab,setTab]=useState("全部"); const [search,setSearch]=useState("");
  const [items,setItems]=useState([]); const [loading,setLoading]=useState(true); const [error,setError]=useState("");
  const [delTarget,setDelTarget]=useState(null); const [delBusy,setDelBusy]=useState(false);
  const [playTarget,setPlayTarget]=useState(null);
  const [publishTask,setPublishTask]=useState(null); // 发布详情抽屉
  const load=useCallback(()=>{api.tasks().then(data=>{setItems((data.tasks||[]).map((task,index)=>({id:task.task_id,title:task.params?.video_subject||task.video_subject||`视频任务 ${task.task_id.slice(0,8)}`,kind:task.params?.video_source==="hifly"?"数字人口播":"视频生成",status:task.state===-1?"失败":task.progress>=100?"已完成":"生成中",progress:task.progress||0,aspect:task.params?.video_aspect||"9:16",tone:["violet","blue","amber","cyan","green","rose"][index%6],cover:task.cover||"",videoUrl:task.videos?.[0]||"",publishSummary:task.publish_summary||[],task})));}).catch(e=>setError(e.message)).finally(()=>setLoading(false));},[]);
  useEffect(()=>{load();const t=setInterval(load,5000);return()=>clearInterval(t);},[load]);
  function play(w){const u=w.videoUrl;if(u)setPlayTarget(w);}
  async function download(w){try{const t=await api.task(w.id);const u=t.videos?.[0];if(!u)return;const a=document.createElement("a");a.href=u;a.download="";a.click();}catch(e){setError(e.message)}}
  async function confirmDelete(){if(!delTarget)return;setDelBusy(true);try{await api.deleteTask(delTarget.id);setDelTarget(null);load();}catch(e){setError(e.message)}finally{setDelBusy(false)}}
  function publishBadge(w){
    const s=w.publishSummary||[];
    if(!s.length)return null;
    const active=s.some(r=>r.status==="pending"||r.status==="running");
    const ok=s.filter(r=>r.status==="success").length;
    if(active)return <span className="badge processing">发布中</span>;
    if(ok===s.length)return <span className="badge done">已发布 {ok} 平台</span>;
    if(s.some(r=>r.status==="failed"))return <span className="badge failed">部分失败</span>;
    return <span className="badge muted">发布 {ok}/{s.length}</span>;
  }
  const filtered=(tab==="全部"?items:items.filter(w=>w.status===tab)).filter(w=>search?w.title.toLowerCase().includes(search.toLowerCase())||w.id.toLowerCase().includes(search.toLowerCase()):true);
  return <div className="page-wrap"><Header title="我的作品" eyebrow="PROJECT LIBRARY"/><div className="page-command"><Tabs items={["全部","生成中","已完成","失败"]} value={tab} setValue={setTab}/><button className="primary" onClick={goCreate}><Plus/>创建视频</button></div><Toolbar placeholder="搜索任务标题或编号" value={search} onChange={setSearch}/>{error&&<div className="form-error">任务加载失败：{error}</div>}{loading?<div className="page-loading">正在加载任务…</div>:<div className="works-grid">{filtered.map(w=><article className="work-card" key={w.id}><div className={`project-cover ${w.tone}`}>{w.cover&&<img className="work-cover-img" src={w.cover} alt="" onError={e=>{e.currentTarget.style.display="none";}}/>}<FilmSlate size={34} weight="thin"/><span>{w.aspect}</span>{w.status==="已完成"&&w.videoUrl&&<button className="cover-play" onClick={()=>play(w)}><Play weight="fill"/></button>}</div><div className="project-info"><div className="project-meta"><span>{w.id.slice(0,8)}</span>{publishBadge(w)}</div><h3>{w.title}</h3><p>{w.kind}</p>{w.status==="生成中"&&<div className="card-progress processing"><div><i style={{width:`${w.progress}%`}}/></div><span>{w.progress}%</span></div>}{w.status==="失败"&&<p className="error-copy"><Warning/>{w.task.error||"任务生成失败"}</p>}<div className="project-actions"><span className={`badge ${w.status==="已完成"?"done":w.status==="失败"?"failed":"processing"}`}>{w.status}</span><div>{(w.publishSummary||[]).length>0&&<button className="act-btn" data-tip="发布详情" onClick={()=>setPublishTask(w)}><ArrowClockwise size={17}/></button>}{w.status==="已完成"&&<button className="act-btn" data-tip="下载视频" onClick={()=>download(w)}><DownloadSimple size={18}/></button>}<button className="act-btn" data-tip="加载配置" onClick={()=>onRestore(w.task)}><Copy size={18}/></button><button className="act-btn danger" data-tip="删除任务" onClick={()=>setDelTarget(w)}><DotsThree size={18}/></button></div></div></div></article>)}</div>}{!loading&&filtered.length===0&&<EmptyHint icon={FilmSlate} title="这里还没有作品" desc="完成一次视频生成后，作品会出现在这里。" action="开始创建" onAction={goCreate}/>}{delTarget&&<div className="modal-backdrop" onMouseDown={e=>e.target===e.currentTarget&&!delBusy&&setDelTarget(null)}><div className="success-modal del-modal"><div className="del-icon"><Trash/></div><span className="eyebrow gold">DELETE TASK</span><h2>确认删除任务？</h2><p className="del-title">{delTarget.title}</p><p>删除后任务记录、成片视频及封面将一并移除，<strong style={{color:"#e35d6a"}}>该操作不可恢复</strong>。</p><div className="del-actions"><button className="primary danger-btn" onClick={confirmDelete} disabled={delBusy}>{delBusy?"正在删除…":"确认删除"}</button><button className="ghost" onClick={()=>setDelTarget(null)} disabled={delBusy}>取消</button></div></div></div>}{playTarget&&<VideoModal task={playTarget} close={()=>setPlayTarget(null)}/>}{publishTask&&<PublishDrawer task={publishTask} close={()=>setPublishTask(null)}/>}</div>
}
function VideoModal({task,close}){
  const url=task?.videoUrl;
  const title=task?.title||"视频播放";
  return <div className="modal-backdrop" onMouseDown={e=>e.target===e.currentTarget&&close()}><div className="video-modal"><div className="video-modal-head"><span className="eyebrow gold">PLAYBACK</span><h3>{title}</h3><button onClick={close} className="tip" data-tip="关闭播放"><X size={16}/></button></div><div className="video-modal-body">{url?<video src={url} controls autoPlay playsInline/>:<div className="video-modal-empty"><FilmSlate size={34}/><p>视频文件不存在或已被删除</p></div>}</div></div></div>;
}

// 平台展示元信息（与创建页步骤6 同款：phosphor 图标 + 统一金色体系）
const P_PLATFORM = {
  douyin:{icon:MusicNotes,name:"抖音"},
  xiaohongshu:{icon:BookOpen,name:"小红书"},
  bilibili:{icon:Television,name:"B站"},
  tencent:{icon:ChatCircle,name:"视频号"},
};
const P_STATUS = {
  pending:{label:"排队中",cls:"pending"},
  running:{label:"发布中",cls:"running"},
  success:{label:"已发布",cls:"success"},
  failed:{label:"失败",cls:"failed"},
  canceled:{label:"已取消",cls:"canceled"},
};

// 发布详情抽屉：该任务在各平台的发布记录 + 定时任务（失败原因/截图/重试/验证码）
function PublishDrawer({task,close}){
  const [records,setRecords]=useState([]);
  const [recordsTotal,setRecordsTotal]=useState(0);
  const [page,setPage]=useState(1);
  const PAGE_SIZE=10;
  const [schedules,setSchedules]=useState([]);
  const [verifyInput,setVerifyInput]=useState({});
  const [error,setError]=useState("");
  const [screenshots,setScreenshots]=useState({});
  function fmtTime(ts){
    if(!ts)return "";
    const d=new Date(ts*1000);
    return d.toLocaleString("zh-CN");
  }
  const refresh=useCallback((p=page)=>{
    api.publishRecords({task_id:task.id, page:p, page_size:PAGE_SIZE}).then(d=>{setRecords(d.records||[]);setRecordsTotal(d.total||0);}).catch(()=>{});
    api.publishSchedules({task_id:task.id}).then(d=>setSchedules(d.schedules||[])).catch(()=>{});
  },[task.id, page]);
  useEffect(()=>{setPage(1);refresh(1);const t=setInterval(()=>refresh(page),5000);return()=>clearInterval(t);},[refresh, page]);
  // 失败截图：fetch blob → objectURL（鉴权图片）
  useEffect(()=>{
    const failed=records.filter(r=>r.status==="failed"&&r.screenshot_path);
    failed.forEach(r=>{
      if(screenshots[r.record_id])return;
      fetch(api.publishScreenshotUrl(r.record_id),{headers:{"Authorization":`Bearer ${getToken()}`}})
        .then(res=>res.ok?res.blob():null).then(b=>{if(b)setScreenshots(prev=>({...prev,[r.record_id]:URL.createObjectURL(b)}));}).catch(()=>{});
    });
  },[records]);
  async function retry(id){try{await api.publishRetry(id);setError("");refresh();}catch(e){setError(e.message)}}
  async function cancelRec(id){try{await api.publishCancel(id);refresh();}catch(e){setError(e.message)}}
  async function submitVerify(id){
    const code=(verifyInput[id]||"").trim();
    if(!code){setError("请先输入短信验证码");return;}
    try{await api.publishVerifyCode(id,code);setVerifyInput(prev=>({...prev,[id]:""}));setError("");}catch(e){setError(e.message)}
  }
  function cancelSchedule(id){api.publishScheduleDelete(id).then(refresh).catch(e=>setError(e.message));}
  function goPage(p){setPage(p);refresh(p);}
  const okCount=recordsTotal? records.filter(r=>r.status==="success").length : 0;
  const totalPages=Math.ceil(recordsTotal/PAGE_SIZE)||1;
  return <div className="drawer-backdrop" onMouseDown={e=>e.target===e.currentTarget&&close()}>
    <aside className="drawer">
      <div className="drawer-head"><div><span className="eyebrow gold">PUBLISH DETAILS</span><h2>发布详情</h2></div><button onClick={close}><X size={18}/></button></div>
      <p style={{fontSize:"11px",color:"#777",margin:"10px 0 0",wordBreak:"break-all"}}>{task.title} · <span style={{color:"#bca552"}}>{recordsTotal?`${okCount}/${recordsTotal} 成功`:"未发布"}</span></p>
      {error&&<div className="form-error">{error}</div>}
      {records.length===0&&schedules.length===0&&<div className="drawer-note"><FilmSlate size={16}/>该任务还没有发布记录。完成「创建视频 → 一键发布」后，各平台发布状态会显示在这里。</div>}
      <div className="drawer-publish-list">
        {records.map(r=>{
          const m=P_PLATFORM[r.platform]||{icon:ImageSquare,name:r.platform};
          const RI=m.icon;
          const st=P_STATUS[r.status]||{label:r.status,cls:""};
          const isRunning=(r.status==="pending"||r.status==="running");
          const timeTs = (r.status==="success"||r.status==="failed"||r.status==="canceled") ? (r.finished_at||r.created_at) : r.created_at;
          return <div key={r.record_id} className={`pub-item ${st.cls}`}>
            <div className="pub-item-head">
              <span className="pub-icon"><RI size={15} weight="duotone"/></span>
              <div><strong>{m.name} · {r.account}</strong><small>{fmtTime(timeTs)}{r.is_scheduled?` · 定时 ${r.schedule_at}`:""}</small></div>
              <span className={`badge ${r.status==="success"?"done":r.status==="failed"?"failed":isRunning?"processing":"muted"}`}>{st.label}</span>
            </div>
            {r.status==="failed"&&r.error&&<p className="pub-error">{r.error}</p>}
            {r.status==="failed"&&screenshots[r.record_id]&&<a className="pub-shot" href={screenshots[r.record_id]} target="_blank" rel="noreferrer"><Eye size={13}/>查看失败截图</a>}
            <div className="pub-actions">
              {r.status==="failed"&&<button className="ghost" style={{height:"28px",padding:"0 12px"}} onClick={()=>retry(r.record_id)}><ArrowClockwise size={12}/>重试</button>}
              {isRunning&&<button className="ghost" style={{height:"28px",padding:"0 12px"}} onClick={()=>cancelRec(r.record_id)}>取消</button>}
              {r.status==="running"&&r.platform==="douyin"&&<span className="pub-verify"><input className="douyin-url-input" style={{height:"30px",fontSize:"11px"}} value={verifyInput[r.record_id]||""} onChange={e=>setVerifyInput(prev=>({...prev,[r.record_id]:e.target.value}))} placeholder="抖音短信验证码"/><button className="ghost" style={{height:"30px"}} onClick={()=>submitVerify(r.record_id)}>提交</button></span>}
            </div>
            {r.task_log&&<pre className="pub-log">{r.task_log}</pre>}
          </div>;
        })}
        {schedules.map(s=>{
          const m=P_PLATFORM[s.platform]||{icon:ImageSquare,name:s.platform};
          return <div key={`s${s.id}`} className={`pub-item ${s.status==="pending"?"pending":""}`}>
            <div className="pub-item-head">
              <span className="pub-icon"><Clock size={15} weight="duotone"/></span>
              <div><strong>定时 · {m.name} · {s.account}</strong><small>{s.status==="pending"?`将于 ${s.run_at} 自动发布`:`状态：${s.status}`}{s.last_error?` · ${s.last_error}`:""}</small></div>
              <span className="badge processing">定时</span>
            </div>
            {s.status==="pending"&&<div className="pub-actions"><button className="ghost" style={{height:"28px",padding:"0 12px"}} onClick={()=>cancelSchedule(s.id)}>取消定时</button></div>}
          </div>;
        })}
        {recordsTotal>PAGE_SIZE&&<div className="pagination">
          <button className="page-btn" disabled={page<=1} onClick={()=>goPage(page-1)}><CaretLeft size={12}/></button>
          <span className="page-info">第 {page} / {totalPages} 页</span>
          <button className="page-btn" disabled={page>=totalPages} onClick={()=>goPage(page+1)}><CaretRight size={12}/></button>
        </div>}
      </div>
    </aside>
  </div>;
}

export function AssetsPage({onNavigate,selectedAvatar,selectedVoice,onUseVoice}){
 const [tab,setTab]=useState("数字人形象"); const [clone,setClone]=useState(false); const [search,setSearch]=useState(""); const [editVoice,setEditVoice]=useState(null);
 const [filter,setFilter]=useState("全部"); const [sort,setSort]=useState("默认");
 const [avatars,setAvatars]=useState([]); const [voices,setVoices]=useState([]); const [credits,setCredits]=useState(null);
 const [cloneHistory,setCloneHistory]=useState(()=>{try{return JSON.parse(localStorage.getItem("zeus_clone_history")||"[]")}catch(e){return[]}});
 const [loading,setLoading]=useState(true); const [error,setError]=useState("");
 const [audioVoice,setAudioVoice]=useState(null);
 const [notice,setNotice]=useState(""); const [confirmClear,setConfirmClear]=useState(false);
 const [covers,setCovers]=useState([]); const [coverTotal,setCoverTotal]=useState(0); const coverRef=useRef(null);
 const loadCovers=useCallback(()=>{api.coverAssets({page:1,page_size:100}).then(d=>{setCovers(d.assets||[]);setCoverTotal(d.total||0)}).catch(e=>setError(e.message));},[]);
 useEffect(()=>{if(tab==="封面素材")loadCovers();},[tab,loadCovers]);
 async function onUploadCover(e){const f=e.target.files?.[0];e.target.value="";if(!f)return;try{const q=JSON.parse(sessionStorage.getItem("zeus_cover_refqueue")||"[]");if(q.length>=3){setError("参考图队列已满（最多 3 张），请先在创建视频页移除");return;}const d=await api.coverUploadReference(f);const item={path:d.path,url:d.url,name:f.name.slice(0,24)};if(!q.some(x=>x.path===item.path))q.push(item);sessionStorage.setItem("zeus_cover_refqueue",JSON.stringify(q));setNotice(`「${f.name.slice(0,24)}」已上传并加入图生图参考队列（创建视频 → 一键发布 → AI 生成封面 中可用）`);}catch(err){setError(err.message||"参考图上传失败")}}
 useEffect(()=>{if(!notice)return;const t=setTimeout(()=>setNotice(""),3500);return()=>clearTimeout(t);},[notice]);
 const load=useCallback(()=>{setLoading(true);setError("");Promise.all([api.digitalHumans(),api.digitalHumanVoices()]).then(([a,v])=>{const mine=cloneHistory.filter(h=>h.avatar).map(h=>({avatar:h.avatar,kind:1,title:h.title}));setAvatars([...mine,...(a.digital_humans||[])]);setVoices(v.voices||[])}).catch(e=>setError(e.message)).finally(()=>setLoading(false));api.digitalHumanCredits().then(d=>setCredits(d.credits)).catch(()=>{});},[cloneHistory]);
 useEffect(()=>{load();},[load]);
 function playVoice(v){if(v.demo_url)window.open(v.demo_url,"_blank");else setNotice("该音色暂不支持在线试听，可在创建视频时选择使用。")}
 function recordClone(entry){const next=[{...entry,time:new Date().toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"})},...cloneHistory].slice(0,20);setCloneHistory(next);try{localStorage.setItem("zeus_clone_history",JSON.stringify(next))}catch(e){}}
 function clearHistory(){setConfirmClear(true);}
 function doClearHistory(){setCloneHistory([]);localStorage.removeItem("zeus_clone_history");setConfirmClear(false);setNotice("本机克隆记录已清空");}
 const filteredAvatars=(search?avatars.filter(a=>(a.title||"").toLowerCase().includes(search.toLowerCase())):avatars).filter(a=>filter==="全部"||(filter==="我的"?a.kind===1:a.kind!==1));
 const filteredVoices=(search?voices.filter(v=>(v.title||"").toLowerCase().includes(search.toLowerCase())):voices).filter(v=>filter==="全部"||(filter==="我的"?v.kind===1:v.kind!==1));
 if(sort==="名称"){filteredAvatars.sort((a,b)=>(a.title||"").localeCompare(b.title||"","zh"));filteredVoices.sort((a,b)=>(a.title||"").localeCompare(b.title||"","zh"));}
 return <div className="page-wrap"><Header title="数字人资产" eyebrow="DIGITAL HUMAN ASSETS"/><div className="asset-summary"><div><Robot/><span>可用数字人<strong><CountUp value={avatars.length}/></strong></span></div><div><MicrophoneStage/><span>可用声音<strong><CountUp value={voices.length}/></strong></span></div><div><Sparkle/><span>Hifly 积分<strong>{credits===null?"—":<CountUp value={credits} format={v=>v.toLocaleString()}/>}</strong></span></div></div><div className="page-command"><Tabs items={["数字人形象","声音资产","克隆任务","封面素材"]} value={tab} setValue={setTab}/><button className="primary" onClick={()=>tab==="封面素材"?coverRef.current?.click():setClone(true)}><Plus/>{tab==="声音资产"?"克隆声音":tab==="封面素材"?"上传参考图":"克隆数字人"}</button></div>{error&&<div className="form-error">资产加载失败：{error}</div>}{loading&&!error&&<div className="page-loading">正在加载资产…</div>}{tab!=="克隆任务"&&tab!=="封面素材"&&!loading&&<Toolbar placeholder={tab==="声音资产"?"搜索音色名称":"搜索数字人名称"} value={search} onChange={setSearch} filter={filter} setFilter={setFilter} sort={sort} setSort={setSort} extraRight={<button className="tool-button tip" onClick={load} data-tip="刷新资产"><ArrowClockwise/>刷新</button>}/>}{tab==="封面素材"&&<div className="cover-assets-tab"><div className="cover-assets-head"><span>封面素材库（上限 20 张，可复用为图生图参考）</span><strong>{coverTotal}/20</strong></div><div className="cover-assets-grid">{covers.length===0?<EmptyHint icon={Images} title="还没有封面素材" desc="创建视频 → 一键发布 → AI 生成封面，生成结果会自动存入这里。" action="上传参考图" onAction={()=>coverRef.current?.click()}/>:covers.map(a=>{const coverImg=a.thumb_url||a.url;const aspLabel={"3:4":"竖版 3:4","16:9":"横版 16:9","4:3":"横版 4:3","9:16":"竖版 9:16","1:1":"方形 1:1"}[a.aspect]||a.aspect;return <div key={a.id} className="cover-asset"><img src={coverImg} alt="" onError={e=>{e.target.style.display="none";}}/>{a.in_use&&<span className="badge processing">发布中</span>}<div className="cover-asset-meta"><strong>{a.source_title||"未命名"}</strong><span>{aspLabel} · {a.mode==="i2i"?"图生图":"文生图"}</span></div><div className="cover-asset-actions"><button className="tool-button tip" data-tip="加入图生图参考队列（创建视频封面部使用）" onClick={()=>{try{const q=JSON.parse(sessionStorage.getItem("zeus_cover_refqueue")||"[]");if(q.length>=3){setError("参考图队列已满（最多 3 张），请先在创建视频页移除");return;}if(!q.some(x=>x.path===a.path))q.push({path:a.path,url:a.url,name:a.source_title||"素材"});sessionStorage.setItem("zeus_cover_refqueue",JSON.stringify(q));setNotice("已加入图生图参考队列，可在「创建视频 → 一键发布 → AI 生成封面」中使用");}catch(e2){setError("加入失败："+e2.message)}}}><ImageSquare/>作参考图</button><button className="tool-button tip" data-tip="删除素材" onClick={async()=>{if(!window.confirm("删除该素材？"))return;try{await api.coverAssetDelete(a.id);loadCovers();}catch(e2){setError(e2.message||"删除失败")}}}><Trash/>删除</button></div></div>})}</div></div>}{tab==="数字人形象"&&!loading&&<div className="avatar-list">{filteredAvatars.length?filteredAvatars.map((a,i)=>{const id=a.avatar||a.id||a.digital_human||"";const title=a.title||a.name||`数字人 ${i+1}`;const cat=classifyAvatar(title);const Icon=cat.icon;const selected=selectedAvatar===id;return <article className={`avatar-row ${selected?"selected":""}`} key={id||i}><div className={`avatar-avatar ${cat.cls}`}><Icon size={20} weight="duotone"/></div><div><h3>{title}</h3><p>{cat.label} · {a.kind===1?"我的数字人":"公共数字人"}</p></div><span className="badge-pill">{a.kind===1?"Hifly · 我的":"Hifly · 公共"}</span><button className="asset-use-btn" onClick={()=>onNavigate?.(a.avatar)}>{selected?"已选中":"使用"}<ArrowRight/></button></article>}):<EmptyHint icon={Robot} title="还没有数字人" desc="点击右上角“克隆数字人”，或用视频/图片创建你的专属形象。" action="克隆数字人" onAction={()=>setClone(true)}/>}</div>}{tab==="声音资产"&&!loading&&<div className="voice-assets">{filteredVoices.length?filteredVoices.map((v,i)=>{const vid=v.voice||"";const vSel=selectedVoice===vid;return <article className={`voice-asset ${vSel?"selected":""}`} key={vid||i}><button className="round-play" onClick={()=>playVoice(v)}><Play weight="fill"/></button><div><h3>{v.title}</h3><p>{v.kind===1?"我的克隆音色":"Hifly 官方音色"}</p></div><span>Hifly</span><Waveform/><button className="tool-button" onClick={()=>setEditVoice(v)}><PencilSimple/>调整参数</button><button className="tool-button" onClick={()=>setAudioVoice(v)}><MicrophoneStage/>生成音频</button><button className="asset-use-btn" onClick={()=>onUseVoice?.(v)}>{vSel?"已选中":"使用"}<ArrowRight/></button></article>}):<EmptyHint icon={MicrophoneStage} title="还没有音色" desc="点击右上角“克隆声音”，上传一段录音创建专属音色。" action="克隆声音" onAction={()=>setClone(true)}/>}</div>}{tab==="克隆任务"&&<div className="jobs-table"><div className="table-head"><span>类型</span><span>名称</span><span>提交时间</span><span>状态</span><span>说明</span></div>{cloneHistory.length?cloneHistory.map((h,i)=><div className="table-row" key={i}><span>{h.type}</span><span>{h.title}</span><span>{h.time}</span><span className="badge done">已完成</span><span>已同步到 Hifly，可在上方资产列表查看</span></div>):<div className="table-row empty"><span>克隆任务同步执行，完成后直接出现在上方资产列表中。本机记录会在发起克隆后显示在这里。</span></div>}{cloneHistory.length>0&&<button className="tool-button" style={{margin:10}} onClick={clearHistory}><Trash/>清空本机记录</button>}</div>}{clone&&<CloneDrawer type={tab} close={()=>setClone(false)} onDone={(res)=>{load();recordClone(res);}}/>}{editVoice&&<VoiceEditModal voice={editVoice} close={()=>setEditVoice(null)} onDone={()=>setNotice("音色参数已保存")}/>}{audioVoice&&<AudioTtsModal voice={audioVoice} close={()=>setAudioVoice(null)}/>}{notice&&<div className="form-notice">{notice}</div>}{confirmClear&&<div className="modal-backdrop" onMouseDown={e=>e.target===e.currentTarget&&setConfirmClear(false)}><div className="success-modal del-modal"><div className="del-icon"><Trash/></div><span className="eyebrow gold">CLEAR HISTORY</span><h2>清空本机克隆记录？</h2><p>将清除「克隆任务」页的本机记录，<strong style={{color:"#e35d6a"}}>已同步到 Hifly 的数字人/声音不受影响</strong>。</p><div className="del-actions"><button className="primary danger-btn" onClick={doClearHistory}><Trash/>确认清空</button><button className="ghost" onClick={()=>setConfirmClear(false)}>取消</button></div></div></div>}</div>
}
function VoiceEditModal({voice,close,onDone}){const [rate,setRate]=useState(1);const [volume,setVolume]=useState(1);const [pitch,setPitch]=useState(1);const [busy,setBusy]=useState(false);const [err,setErr]=useState("");
 async function save(){setBusy(true);setErr("");try{await api.editVoice(voice.voice||voice.title,{rate,volume,pitch});onDone?.();close();}catch(e){setErr(e.message)}finally{setBusy(false)}}
 return <div className="modal-backdrop" onMouseDown={e=>e.target===e.currentTarget&&close()}><div className="success-modal"><span className="eyebrow gold">VOICE TUNING</span><h2>调整音色参数</h2><p>{voice.title}</p><label>语速 <strong>{rate.toFixed(2)}x</strong><input type="range" min=".5" max="2" step=".05" value={rate} onChange={e=>setRate(Number(e.target.value))}/></label><label>音量 <strong>{volume.toFixed(2)}</strong><input type="range" min=".1" max="2" step=".05" value={volume} onChange={e=>setVolume(Number(e.target.value))}/></label><label>音调 <strong>{pitch.toFixed(2)}</strong><input type="range" min=".1" max="2" step=".05" value={pitch} onChange={e=>setPitch(Number(e.target.value))}/></label>{err&&<div className="form-error">{err}</div>}<button className="primary" onClick={save} disabled={busy}>{busy?"保存中…":"保存参数"}<ArrowRight/></button><button className="ghost" onClick={close}>取消</button></div></div>}
function AudioTtsModal({voice,close}){
 const [text,setText]=useState(""); const [busy,setBusy]=useState(false); const [err,setErr]=useState(""); const [result,setResult]=useState(null);
 async function gen(){if(!text.trim())return setErr("请先填写文案");setBusy(true);setErr("");setResult(null);try{const r=await api.audioTts(voice.voice||voice.title,text.trim(),voice.title||"");setResult(r);}catch(e){setErr(e.message)}finally{setBusy(false)}}
 return <div className="modal-backdrop" onMouseDown={e=>e.target===e.currentTarget&&close()}><div className="success-modal"><span className="eyebrow gold">HIFLY AUDIO</span><h2>生成音频</h2><p>音色：{voice.title} · 消耗 Hifly 积分</p><label>文案<textarea rows={6} value={text} onChange={e=>setText(e.target.value)} placeholder="输入要合成的文案，最长 10000 字"/></label><div className="char-count">{text.length}/10000</div>{err&&<div className="form-error">{err}</div>}{result&&<div className="audio-result"><audio controls src={result.url} preload="none"/><a className="tool-button" href={result.url} download={result.filename}><DownloadSimple/>下载 MP3</a></div>}<button className="primary" onClick={gen} disabled={busy}>{busy?"生成中…":"开始生成"}<ArrowRight/></button><button className="ghost" onClick={close}>关闭</button></div></div>}
function CloneDrawer({type,close,onDone}){const voice=type==="声音资产";const [title,setTitle]=useState("");const [file,setFile]=useState(null);const [cloneType,setCloneType]=useState("video");const [busy,setBusy]=useState(false);const [err,setErr]=useState("");const fileRef=useRef(null);
 async function start(){if(!title.trim())return setErr("请填写名称");if(!file)return setErr("请先选择要上传的文件");setBusy(true);setErr("");try{let res;if(voice){await api.cloneVoice(file,title);res={type:"声音克隆",title};}else{const r=await api.cloneDigitalHuman(file,cloneType,title,2);res={type:cloneType==="video"?"视频克隆":"图片克隆",title,avatar:r.avatar||""};}onDone(res);close();}catch(e){setErr(e.message)}finally{setBusy(false)}}
 return <div className="drawer-backdrop" onMouseDown={e=>e.target===e.currentTarget&&close()}><aside className="drawer"><div className="drawer-head"><div><span className="eyebrow">HIFLY CLONE</span><h2>{voice?"克隆声音":"克隆数字人"}</h2></div><button onClick={close}><X/></button></div><label className="drawer-label">{voice?"声音名称":"数字人名称"}<input value={title} onChange={e=>setTitle(e.target.value)} placeholder={voice?"例如：品牌女声 01":"例如：林晓 Pro"}/></label>{!voice&&<div className="segmented wide"><button className={cloneType==="video"?"active":""} onClick={()=>setCloneType("video")}>视频克隆</button><button className={cloneType==="image"?"active":""} onClick={()=>setCloneType("image")}>图片克隆</button></div>}<div className="upload-zone" onClick={()=>fileRef.current?.click()}><input ref={fileRef} type="file" hidden accept={voice?".mp3,.m4a,.wav":cloneType==="video"?".mp4,.mov":".jpg,.jpeg,.png"} onChange={e=>setFile(e.target.files[0]||null)}/><CloudArrowUp size={32}/><strong>{file?file.name:"拖放文件到这里，或点击上传"}</strong><span>{voice?"MP3 / M4A / WAV · 5秒–3分钟 · 最大20MB":cloneType==="video"?"MP4 / MOV · 5秒–30分钟 · 最大500MB":"JPG / PNG · 清晰正面照 · 最大20MB"}</span></div><div className="drawer-note"><ShieldCheck/><span>上传素材仅用于本次克隆任务。清晰正面、光线均匀的素材效果更好。</span></div>{err&&<div className="form-error">{err}</div>}<div className="drawer-footer"><button className="ghost" onClick={close}>取消</button><button className="primary" onClick={start} disabled={busy}>{busy?"正在克隆…":"开始克隆"} <ArrowRight/></button></div></aside></div>}

const settingNav=["大模型","素材服务","语音服务","数字人服务","抖音提取","一键发布","视频合成","缓存与存储","界面设置"];
export function SettingsPage(){
 const [section,setSection]=useState("大模型"); const [cfg,setCfg]=useState(null); const [notice,setNotice]=useState("");
 const load=useCallback(()=>{api.getSettings().then(setCfg).catch(e=>setNotice(e.message));},[]);
 useEffect(()=>{load();},[load]);
 return <div className="page-wrap"><Header title="系统设置" eyebrow="SYSTEM CONFIGURATION"/>{notice&&<div className="form-notice">{notice}</div>}<div className="settings-layout"><aside className="settings-nav">{settingNav.map((s,i)=><button key={s} className={section===s?"active":""} onClick={()=>setSection(s)}>{[<Sparkle/>,<ImageSquare/>,<Waveform/>,<Robot/>,<LinkSimple/>,<VideoCamera/>,<FilmSlate/>,<HardDrives/>,<Gear/>][i]}<span>{s}</span><i>{section===s?"当前":""}</i></button>)}</aside><main className="settings-main">{section==="大模型"&&<LlmSettings cfg={cfg} onSaved={load} setNotice={setNotice}/>} {section==="素材服务"&&<MaterialSettings cfg={cfg} onSaved={load} setNotice={setNotice}/>}{section==="语音服务"&&<VoiceSettings cfg={cfg} onSaved={load} setNotice={setNotice}/>}{section==="数字人服务"&&<HiflySettings cfg={cfg} onSaved={load} setNotice={setNotice}/>} {section==="抖音提取"&&<DouyinSettings cfg={cfg} onSaved={load} setNotice={setNotice}/>}{section==="一键发布"&&<PublishSettings cfg={cfg} onSaved={load} setNotice={setNotice}/>}{section==="视频合成"&&<VideoSettings cfg={cfg} onSaved={load} setNotice={setNotice}/>} {section==="缓存与存储"&&<CacheSettings/>}{section==="界面设置"&&<InterfaceSettings/>}</main></div></div>
}
function SettingsTitle({icon:Icon,title,desc,state="已配置"}){return <div className="settings-title"><div className="settings-icon"><Icon/></div><div><h2>{title}</h2><p>{desc}</p></div><span className="badge done"><Check/>{state}</span></div>}
function SaveBar({tested,test,testing,save,saving,showTest=true}){return <div className="save-bar"><div>{showTest?(tested?<><span className="dot success"/><strong>连接成功</strong></>:<span>修改配置后建议先测试连接</span>):<span>保存后立即生效</span>}</div>{showTest&&<button className="tool-button" onClick={test} disabled={testing}><ArrowClockwise/>{testing?"测试中…":"测试连接"}</button>}<button className="primary" onClick={save} disabled={saving}><Check/>{saving?"保存中…":"保存设置"}</button></div>}
function LlmSettings({cfg,onSaved,setNotice}){
 const app=cfg?.app||{};
 const [provider,setProvider]=useState("moonshot");
 const [providerTouched,setProviderTouched]=useState(false);
 // cfg 异步加载完成前 provider 只是占位；加载后对齐真实配置。
 // 用户手动切换过则不再被覆盖，避免保存时把真实 provider 覆盖回 moonshot。
 // provider 同步后，下方"切换服务商重置字段"的 effect 会顺带把字段对齐。
 useEffect(()=>{ if(!providerTouched && app.llm_provider) setProvider(app.llm_provider); },[app.llm_provider,providerTouched]);
 // 切换服务商时重置字段：避免把上一个 provider 的密钥/地址串写进新字段
 useEffect(()=>{
   const kf=provider==="openai"?"openai_api_key":provider==="gemini"?"gemini_api_key":provider==="deepseek"?"deepseek_api_key":provider==="qwen"?"qwen_api_key":provider==="azure"?"azure_api_key":provider==="grok"?"grok_api_key":"moonshot_api_key";
   setApiKey(app[kf]||"");
   setBaseUrl(app[kf.replace("_key","_base_url")]||"");
   setModel(app[kf.replace("_key","_model_name")]||"");
   setTested(false);
   setErr("");
   // eslint-disable-next-line react-hooks/exhaustive-deps
 },[provider]);
 const keyField=provider==="openai"?"openai_api_key":provider==="gemini"?"gemini_api_key":provider==="deepseek"?"deepseek_api_key":provider==="qwen"?"qwen_api_key":provider==="azure"?"azure_api_key":provider==="grok"?"grok_api_key":"moonshot_api_key";
 const masked=app[keyField]||"";
 const [apiKey,setApiKey]=useState(masked);
 const [baseUrl,setBaseUrl]=useState(app[keyField.replace("_key","_base_url")]||"");
 const [model,setModel]=useState(app[keyField.replace("_key","_model_name")]||"");
 const [testing,setTesting]=useState(false); const [tested,setTested]=useState(false); const [err,setErr]=useState(""); const [showKey,setShowKey]=useState(false);
 async function save(){setErr("");try{const body={llm_provider:provider};if(apiKey&&apiKey!==masked)body[keyField]=apiKey;const bf=keyField.replace("_key","_base_url");if(baseUrl&&baseUrl!==(app[bf]||""))body[bf]=baseUrl;const mf=keyField.replace("_key","_model_name");if(model&&model!==(app[mf]||""))body[mf]=model;await api.updateSettings({app:body});setNotice("配置已保存");onSaved();return true;}catch(e){setErr(e.message);return false}}
 async function test(){setTesting(true);setErr("");try{if(!await save())return;const r=await api.testLlm({provider});setTested(r.ok);if(!r.ok)setErr(r.error||"连接失败");}catch(e){setErr(e.message)}finally{setTesting(false)}}
 return <><SettingsTitle icon={Sparkle} title="大模型服务" desc="用于生成视频文案、搜索关键词和社交媒体元数据。" state={masked?"已配置":"未配置"}/><div className="settings-section"><h3>服务配置</h3><div className="settings-grid"><CustomSelect label="服务提供商" value={provider} onChange={v=>{setProviderTouched(true);setProvider(v);}} options={[{value:"moonshot",label:"Moonshot / Kimi"},{value:"openai",label:"OpenAI"},{value:"gemini",label:"Google Gemini"},{value:"deepseek",label:"DeepSeek"},{value:"qwen",label:"通义千问"},{value:"grok",label:"Grok"}]}/><label>模型名称<input value={model} onChange={e=>setModel(e.target.value)} placeholder="例如 kimi-k3"/></label><label className="span-2">API Key<div className="key-input"><input type={showKey?"text":"password"} value={apiKey} onChange={e=>setApiKey(e.target.value)} placeholder={masked?"已配置，留空保持不变":"输入 API Key"}/><button onClick={()=>setShowKey(!showKey)}><Eye/></button></div></label><details className="span-2"><summary>高级连接设置</summary><label>Base URL<input value={baseUrl} onChange={e=>setBaseUrl(e.target.value)} placeholder="默认官方地址"/></label></details></div>{err&&<div className="form-error">{err}</div>}</div><SaveBar tested={tested} test={test} testing={testing} save={save} saving={false}/></>}
function MaterialSettings({cfg,onSaved,setNotice}){
 const app=cfg?.app||{};
 const mpx=(app.pexels_api_keys||[])[0]||""; const mpi=(app.pixabay_api_keys||[])[0]||""; const mcv=(app.coverr_api_keys||[])[0]||"";
 const [pexels,setPexels]=useState(mpx); const [pixabay,setPixabay]=useState(mpi); const [coverr,setCoverr]=useState(mcv);
 const [err,setErr]=useState("");
 async function save(){setErr("");try{const body={};if(pexels&&pexels!==mpx)body.pexels_api_keys=[pexels];if(pixabay&&pixabay!==mpi)body.pixabay_api_keys=[pixabay];if(coverr&&coverr!==mcv)body.coverr_api_keys=[coverr];await api.updateSettings({app:body});setNotice("素材配置已保存");onSaved();}catch(e){setErr(e.message)}}
 return <><SettingsTitle icon={ImageSquare} title="素材服务" desc="配置在线视频素材搜索和下载来源。" state={mpx?"已配置":"未配置"}/><div className="provider-cards">{[["Pexels","pexels",pexels,setPexels,mpx],["Pixabay","pixabay",pixabay,setPixabay,mpi],["Coverr","coverr",coverr,setCoverr,mcv]].map(([name,,val,setVal,masked],i)=><article className={i===0?"provider-card active":"provider-card"} key={name}><div><ImageSquare/><strong>{name}</strong></div><span className={masked?"badge done":"badge muted"}>{masked?"已配置":"未配置"}</span><label>API Key<input type="password" value={val} onChange={e=>setVal(e.target.value)} placeholder={masked?"已配置，留空保持不变":"输入 API Key"}/></label></article>)}</div>{err&&<div className="form-error">{err}</div>}<SaveBar showTest={false} save={save} saving={false}/></>}
function VoiceSettings({cfg,onSaved,setNotice}){
 const app=cfg?.app||{};
 const providers=[
  {id:"edge",name:"Edge TTS",desc:"微软免费音色，无需配置即可使用",ok:true,note:""},
  {id:"azure",name:"Azure Speech V2",desc:"Azure 语音服务，需 Speech Key 和区域",ok:Boolean(app.azure_speech_key),note:app.azure_speech_key?`区域：${app.azure_speech_region||"未设置"}`:"填写 Speech Key 后可用",section:"azure",fields:[["speech_key","Speech Key"],["speech_region","区域 (如 eastasia)"]]},
  {id:"gemini",name:"Google Gemini TTS",desc:"使用 Gemini API Key",ok:Boolean(app.gemini_api_key),note:app.gemini_api_key?"已配置":"在设置-大模型中填写 gemini_api_key",section:"app",fields:[["gemini_api_key","Gemini API Key"]]},
  {id:"mimo",name:"Xiaomi MiMo TTS",desc:"小米 MiMo 语音合成",ok:Boolean(app.mimo_api_key),note:app.mimo_api_key?"已配置":"填写 mimo_api_key 后可用",section:"app",fields:[["mimo_api_key","MiMo API Key"]]},
  {id:"elevenlabs",name:"ElevenLabs",desc:"AI 语音与音色库",ok:Boolean(app.elevenlabs_api_key),note:app.elevenlabs_api_key?"已配置":"填写 API Key 后可用",section:"elevenlabs",fields:[["api_key","API Key"]]},
  {id:"chatterbox",name:"Chatterbox 本地服务",desc:"本地部署的 TTS 服务",ok:Boolean(app.chatterbox_api_key||app.chatterbox_base_url),note:app.chatterbox_base_url?`地址：${app.chatterbox_base_url}`:"未配置",section:"chatterbox",fields:[["base_url","Base URL"],["api_key","API Key"]]},
 ];
 const [editing,setEditing]=useState(null);
 const [vals,setVals]=useState({});
 const [err,setErr]=useState("");
 async function save(){
  setErr("");
  try{
   const p=providers.find(x=>x.id===editing); if(!p)return;
   const body={};
   const upd={};
   p.fields.forEach(([k])=>{const v=(vals[k]??"").trim();if(v)upd[k]=v;});
   body[p.section]=upd;
   await api.updateSettings(body);
   setEditing(null);setVals({});setNotice("语音配置已保存");onSaved();
  }catch(e){setErr(e.message)}
 }
 return <><SettingsTitle icon={Waveform} title="语音服务" desc="配置自动配音、音色试听与生成服务。" state={providers.filter(p=>p.ok).length+" 个可用"}/><div className="service-list">{providers.map(p=><div className="service-config-row" key={p.id}><span className={`dot ${p.ok?"success":"warning"}`}/><div><strong>{p.name}</strong><small>{p.note||p.desc}</small></div><span className={p.ok?"badge done":"badge muted"}>{p.ok?"可用":"待配置"}</span><button className="tool-button" onClick={()=>{setEditing(p.id);setVals({});setErr("");}}>{p.ok?"修改":"配置"}</button></div>)}</div>{editing&&(()=>{const p=providers.find(x=>x.id===editing);return <div className="settings-section"><h3>配置 {p.name}</h3><div className="settings-grid">{p.fields.map(([k,label])=><label key={k} className="span-2">{label}<input value={vals[k]??""} onChange={e=>setVals({...vals,[k]:e.target.value})} placeholder={label}/></label>)}</div><div className="save-bar"><div><span className="dot warning"/>留空表示不修改</div><button className="tool-button" onClick={()=>setEditing(null)}>取消</button><button className="primary" onClick={save}><Check/>保存</button></div>{err&&<div className="form-error">{err}</div>}</div>})()}</>}
function VideoSettings({cfg,onSaved,setNotice}){
 const app=cfg?.app||{};
 const [codec,setCodec]=useState(app.video_codec||"libx264");
 const [err,setErr]=useState("");
 const codecOptions=[
  {value:"libx264",label:"libx264 (软件编码，兼容性最好)"},
  {value:"h264_nvenc",label:"NVIDIA NVENC (N卡硬件加速)"},
  {value:"h264_amf",label:"AMD AMF (AMD显卡硬件加速)"},
  {value:"h264_qsv",label:"Intel QSV (核显硬件加速)"},
  {value:"h264_mf",label:"Windows MediaFoundation"},
  {value:"h264_videotoolbox",label:"VideoToolbox (Apple Silicon)"},
 ];
 async function save(){setErr("");try{await api.updateSettings({app:{video_codec:codec}});setNotice("配置已保存");onSaved();}catch(e){setErr(e.message)}}
 return <><SettingsTitle icon={FilmSlate} title="视频合成" desc="调整视频编码器与输出质量设置。" state="正常"/><div className="settings-section"><h3>编码器</h3><div className="settings-grid"><CustomSelect label="视频编码器" value={codec} onChange={setCodec} options={codecOptions}/></div><div className="settings-note">💡 硬件加速编码器需要对应显卡或系统支持，不可用时会自动回退到 libx264。</div></div>{err&&<div className="form-error">{err}</div>}<SaveBar showTest={false} save={save} saving={false}/></>}
function CacheSettings(){
 const [bgmCount,setBgmCount]=useState(null);
 const [matCount,setMatCount]=useState(null);
 useEffect(()=>{api.getMusics?api.getMusics().then(d=>setBgmCount((d.files||[]).length)).catch(()=>{}):null;},[]);
 useEffect(()=>{api.getMaterials?api.getMaterials().then(d=>setMatCount((d.files||[]).length)).catch(()=>{}):null;},[]);
 return <><SettingsTitle icon={HardDrives} title="缓存与存储" desc="本地素材、背景音乐与任务产物存放位置。" state="正常"/><div className="settings-section"><h3>存储目录</h3><div className="settings-grid"><label className="span-2">任务与产物目录<input value="storage/tasks/" readOnly/></label><label className="span-2">本地素材库<input value="storage/local_videos/ (mp4/mov/jpg/png)" readOnly/></label><label className="span-2">背景音乐库<input value="storage/bgm/ + resource/songs/" readOnly/></label></div></div><div className="settings-section"><h3>当前占用</h3><div className="settings-grid"><label>本地素材<b style={{float:"right",color:"#d2cfc8"}}>{matCount===null?"…":matCount+" 个文件"}</b><input value="" hidden readOnly/></label><label>背景音乐<b style={{float:"right",color:"#d2cfc8"}}>{bgmCount===null?"…":bgmCount+" 个文件"}</b><input value="" hidden readOnly/></label></div><div className="settings-note">💡 素材与音乐存放在 storage 目录，删除任务不会影响已上传素材；直接在文件管理器中清理文件即可释放空间。</div></div></>}
function InterfaceSettings(){return <><SettingsTitle icon={Gear} title="界面设置" desc="当前版本信息与界面说明。" state="v1.3.3"/><div className="settings-section"><h3>关于</h3><div className="settings-grid"><label>界面语言<b style={{float:"right",color:"#d2cfc8"}}>简体中文</b><input value="" hidden readOnly/></label><label>版本<b style={{float:"right",color:"#d2cfc8"}}>v1.3.3</b><input value="" hidden readOnly/></label><label>运行模式<b style={{float:"right",color:"#d2cfc8"}}>本地服务</b><input value="" hidden readOnly/></label></div><div className="settings-note">💡 多语言界面将在后续版本提供；当前默认简体中文。</div></div></>}
function HiflySettings({cfg,onSaved,setNotice}){
 const app=cfg?.app||{};
 const masked=app.hifly_api_key||"";
 const [token,setToken]=useState(masked);
 const [testing,setTesting]=useState(false); const [tested,setTested]=useState(false); const [credits,setCredits]=useState(null); const [err,setErr]=useState(""); const [showToken,setShowToken]=useState(false);
 async function test(){setTesting(true);setErr("");try{if(!await save())return;const r=await api.testHifly();setTested(r.ok);setCredits(r.credits);if(!r.ok)setErr(r.error||"连接失败");}catch(e){setErr(e.message)}finally{setTesting(false)}}
 async function save(){setErr("");try{const body={};if(token&&token!==masked)body.hifly_api_key=token;await api.updateSettings({app:body});setNotice("Hifly 配置已保存");onSaved();return true;}catch(e){setErr(e.message);return false}}
 return <><SettingsTitle icon={Robot} title="Hifly 数字人" desc="管理数字人生成、声音克隆与形象克隆服务。" state={masked?"已配置":"未配置"}/><div className="credit-banner"><Robot/><div><span>当前账户余额</span><strong>{credits===null?(masked?"点击检测余额":"未配置 Token"):credits.toLocaleString()+" 积分"}</strong></div><button className="tool-button" onClick={test} disabled={testing}><ArrowClockwise/>{testing?"检测中…":"检测余额"}</button></div><div className="settings-section"><div className="settings-grid"><label className="span-2">Hifly API Token<div className="key-input"><input type={showToken?"text":"password"} value={token} onChange={e=>setToken(e.target.value)} placeholder={masked?"已配置，留空保持不变":"输入 Hifly Token"}/><button onClick={()=>setShowToken(!showToken)}><Eye/></button></div><span className="settings-hint">该 Token 仅用于你自己的账号，不会共享给其他用户；未配置时无法生成数字人视频。</span></label><details className="span-2"><summary>高级连接设置</summary><label>服务地址<input value="https://hfw-api.hifly.cc" readOnly/></label><label>任务最大等待时间<input value="1800 秒" readOnly/></label></details></div>{err&&<div className="form-error">{err}</div>}</div><SaveBar tested={tested} test={test} testing={testing} save={save} saving={false}/></>}

function DouyinSettings({cfg,onSaved,setNotice}){
 const douyin=cfg?.douyin||{};
 const masked=douyin.apikey||"";
 const [token,setToken]=useState(masked);
 const [err,setErr]=useState(""); const [showToken,setShowToken]=useState(false);
 async function save(){setErr("");try{const body={};if(token&&token!==masked)body.apikey=token;await api.updateSettings({douyin:body});setNotice("抖音配置已保存");onSaved();return true;}catch(e){setErr(e.message);return false}}
 return <><SettingsTitle icon={LinkSimple} title="抖音文案提取" desc="配置 rockmoons APIKey，用于从抖音链接提取视频文案并 AI 改写。" state={masked?"已配置":"未配置"}/><div className="settings-section"><div className="settings-grid"><label className="span-2">抖音 APIKey<div className="key-input"><input type={showToken?"text":"password"} value={token} onChange={e=>setToken(e.target.value)} placeholder={masked?"已配置，留空保持不变":"输入 rockmoons APIKey"}/><button onClick={()=>setShowToken(!showToken)}><Eye/></button></div></label><div className="span-2 settings-hint">在 <a href="https://www.rockmoons.com" target="_blank" rel="noreferrer">www.rockmoons.com</a> 注册获取；配置后在「创建视频 → 文案 → 抖音链接」中即可一键提取文案。</div></div>{err&&<div className="form-error">{err}</div>}</div><SaveBar showTest={false} save={save} saving={false}/></>}

function PublishSettings({cfg,onSaved,setNotice}){
 const publish=cfg?.publish||{};
 const [chromePath,setChromePath]=useState(publish.chrome_path||"");
 const [headless,setHeadless]=useState(publish.headless!==false);
 const [concurrency,setConcurrency]=useState(Number(publish.concurrency)||2);
 const [interval,setInterval]=useState(Number(publish.platform_interval_seconds)||10);
 const [err,setErr]=useState("");
 async function save(){setErr("");try{const body={};if(chromePath&&chromePath!==(publish.chrome_path||""))body.chrome_path=chromePath;if(headless!==publish.headless)body.headless=headless;if(concurrency!==Number(publish.concurrency))body.concurrency=concurrency;if(interval!==Number(publish.platform_interval_seconds))body.platform_interval_seconds=interval;if(!Object.keys(body).length){setNotice("没有需要保存的修改");return;}await api.updateSettings({publish:body});setNotice("发布设置已保存");onSaved();}catch(e){setErr(e.message)}}
 return <><SettingsTitle icon={VideoCamera} title="一键发布" desc="短视频平台自动发布引擎（social-auto-upload）的运行参数。" state="已启用"/><div className="settings-section"><h3>发布引擎</h3><div className="settings-grid"><label className="span-2">Chrome 浏览器路径<input value={chromePath} onChange={e=>setChromePath(e.target.value)} placeholder="留空使用引擎内置 Chromium"/></label><label>无头模式（后台运行）<div className="switch-row"><span className={headless?"on":""} onClick={()=>setHeadless(!headless)}>{headless?"开启":"关闭"}</span><input type="checkbox" checked={headless} onChange={e=>setHeadless(e.target.checked)} hidden/></div></label><label>并发发布数（1-5）<input type="number" min="1" max="5" value={concurrency} onChange={e=>setConcurrency(Math.max(1,Math.min(5,Number(e.target.value)||1)))}/></label><label>多平台发布间隔（秒）<input type="number" min="0" max="3600" value={interval} onChange={e=>setInterval(Math.max(0,Number(e.target.value)||0))}/></label></div><div className="settings-note">💡 浏览器路径仅对小红书/视频号生效（抖音固定使用内置 Chromium）；无头模式关闭后可观察浏览器自动操作过程。发布间隔用于降低多平台同时发布的风控风险。</div></div>{err&&<div className="form-error">{err}</div>}<SaveBar showTest={false} save={save} saving={false}/></>}

export function AdminPage(){
 const [tab,setTab]=useState("用户管理");
 const [users,setUsers]=useState([]); const [tasks,setTasks]=useState([]); const [stats,setStats]=useState(null);
 const [openReg,setOpenReg]=useState(true); const [createOpen,setCreateOpen]=useState(false);
 const [error,setError]=useState(""); const [notice,setNotice]=useState("");
 useEffect(()=>{if(!notice)return;const t=setTimeout(()=>setNotice(""),3500);return()=>clearTimeout(t);},[notice]);
 const load=useCallback(()=>{setError("");Promise.all([api.adminUsers(),api.adminTasks(1,50),api.adminStats()]).then(([u,t,s])=>{setUsers(u.users||[]);setTasks(t.tasks||[]);setStats(s);}).catch(e=>setError(e.message));api.adminSettings().then(s=>setOpenReg(s.open_registration)).catch(()=>{});},[]);
 useEffect(()=>{load();},[load]);
 const uname=Object.fromEntries(users.map(u=>[u.id,u.username]));
 return <div className="page-wrap"><Header title="管理后台" eyebrow="PLATFORM ADMIN"/>{error&&<div className="form-error">加载失败：{error}</div>}{notice&&<div className="form-notice">{notice}</div>}<div className="admin-metrics"><div><Users/><span>用户总数<strong>{stats?stats.total_users:"—"}</strong></span></div><div><FilmSlate/><span>任务总数<strong>{stats?stats.total_tasks:"—"}</strong></span></div><div><Check/><span>整体成功率<strong>{stats?stats.success_rate+"%":"—"}</strong></span></div><div><Warning/><span>失败任务<strong>{stats?stats.failed:"—"}</strong></span></div></div><div className="page-command"><Tabs items={["用户管理","平台任务","运行统计","平台设置"]} value={tab} setValue={setTab}/>{tab==="用户管理"&&<button className="primary" onClick={()=>setCreateOpen(true)}><Plus/>创建用户</button>}</div>{tab==="用户管理"&&<UserTable users={users} onChanged={load} onCreate={()=>setCreateOpen(true)} showNotice={setNotice} showError={setError}/>}{tab==="平台任务"&&<TaskTable tasks={tasks} uname={uname}/>}{tab==="运行统计"&&<StatsPanel stats={stats} tasks={tasks}/>}{tab==="平台设置"&&<PlatformSettings openReg={openReg} setOpenReg={setOpenReg} onSave={()=>api.adminUpdateSettings({open_registration:openReg}).then(load).catch(e=>setError(e.message))}/>}{createOpen&&<CreateUserModal close={()=>setCreateOpen(false)} onDone={()=>{setCreateOpen(false);load();setNotice("用户已创建")}}/>}</div>
}
function CreateUserModal({close,onDone}){const [username,setUsername]=useState("");const [password,setPassword]=useState("");const [role,setRole]=useState("user");const [busy,setBusy]=useState(false);const [err,setErr]=useState("");
 async function submit(){setBusy(true);setErr("");try{await api.adminCreateUser({username,password,role});onDone();}catch(e){setErr(e.message)}finally{setBusy(false)}}
 return <div className="modal-backdrop" onMouseDown={e=>e.target===e.currentTarget&&close()}><div className="success-modal"><span className="eyebrow gold">NEW USER</span><h2>创建用户</h2><label>用户名<input value={username} onChange={e=>setUsername(e.target.value)} placeholder="登录用户名"/></label><label>密码<input type="password" value={password} onChange={e=>setPassword(e.target.value)} placeholder="初始密码"/></label><CustomSelect label="角色" value={role} onChange={setRole} options={[{value:"user",label:"普通用户"},{value:"admin",label:"管理员"}]}/>{err&&<div className="form-error">{err}</div>}<button className="primary" onClick={submit} disabled={busy}>{busy?"正在创建…":"创建账号"}<ArrowRight/></button><button className="ghost" onClick={close}>取消</button></div></div>}
function UserTable({users,onChanged,onCreate,showNotice,showError}){
 const [search,setSearch]=useState("");
 const [delTarget,setDelTarget]=useState(null); const [delBusy,setDelBusy]=useState(false);
 const [pwTarget,setPwTarget]=useState(null); const [pw,setPw]=useState(""); const [pwBusy,setPwBusy]=useState(false);
 const filtered=search?users.filter(u=>u.username.toLowerCase().includes(search.toLowerCase())):users;
 async function toggle(u){try{await api.adminUpdateUser(u.id,{is_active:!u.is_active});onChanged();showNotice(u.is_active?`用户 ${u.username} 已禁用`:`用户 ${u.username} 已启用`);}catch(e){showError(e.message)}}
 async function confirmDel(){if(!delTarget)return;setDelBusy(true);try{await api.adminDeleteUser(delTarget.id);setDelTarget(null);onChanged();showNotice(`用户 ${delTarget.username} 已删除`);}catch(e){showError(e.message)}finally{setDelBusy(false)}}
 async function confirmPw(){if(!pwTarget)return;if(!pw.trim()){showError("密码不能为空");return;}setPwBusy(true);try{await api.adminResetPassword(pwTarget.id,pw);setPwTarget(null);setPw("");onChanged();showNotice(`用户 ${pwTarget.username} 的密码已重置`);}catch(e){showError(e.message)}finally{setPwBusy(false)}}
 return <><Toolbar placeholder="搜索用户名" value={search} onChange={setSearch}/><div className="data-table"><div className="table-head users"><span>用户</span><span>角色</span><span>状态</span><span>最近登录</span><span>操作</span></div>{filtered.length?filtered.map(u=><div className="table-row users" key={u.id}><strong><UserCircle/>{u.username}</strong><span>{u.role==="admin"?"管理员":"普通用户"}</span><span className={`badge ${u.is_active?"done":"muted"}`}>{u.is_active?"启用":"已禁用"}</span><span>{u.last_login_at?new Date(u.last_login_at*1000).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"}):"—"}</span><span className="row-ops"><button className="tool-button" onClick={()=>toggle(u)}>{u.is_active?"禁用":"启用"}</button><button className="tool-button" onClick={()=>{setPwTarget(u);setPw("");}}>重置密码</button><button className="tool-button danger-text" onClick={()=>setDelTarget(u)}>删除</button></span></div>):<div className="table-row users"><span>没有匹配的用户</span></div>}</div><button className="tool-button" style={{marginTop:10}} onClick={onCreate}><Plus/>创建用户</button>{delTarget&&<div className="modal-backdrop" onMouseDown={e=>e.target===e.currentTarget&&!delBusy&&setDelTarget(null)}><div className="success-modal del-modal"><div className="del-icon"><Trash/></div><span className="eyebrow gold">DELETE USER</span><h2>确认删除用户？</h2><p className="del-title">{delTarget.username}</p><p>删除后该用户将无法登录，其历史任务转为平台任务。<strong style={{color:"#e35d6a"}}>该操作不可恢复</strong>。</p><div className="del-actions"><button className="primary danger-btn" onClick={confirmDel} disabled={delBusy}>{delBusy?"正在删除…":"确认删除"}</button><button className="ghost" onClick={()=>setDelTarget(null)} disabled={delBusy}>取消</button></div></div></div>}{pwTarget&&<div className="modal-backdrop" onMouseDown={e=>e.target===e.currentTarget&&!pwBusy&&setPwTarget(null)}><div className="success-modal"><span className="eyebrow gold">RESET PASSWORD</span><h2>重置密码</h2><p style={{margin:"4px 0 0"}}>为用户 <strong style={{color:"var(--gold)"}}>{pwTarget.username}</strong> 设置新密码</p><label>新密码<input type="password" value={pw} onChange={e=>setPw(e.target.value)} placeholder="输入新密码" autoFocus/></label><div className="del-actions"><button className="primary" onClick={confirmPw} disabled={pwBusy}>{pwBusy?"正在重置…":"确认重置"}</button><button className="ghost" onClick={()=>setPwTarget(null)} disabled={pwBusy}>取消</button></div></div></div>}</>}
function TaskTable({tasks,uname}){
 const [search,setSearch]=useState("");
 const statusOf=t=>t.state===-1?"失败":t.progress>=100?"已完成":"生成中";
 const filtered=search?tasks.filter(t=>(t.params?.video_subject||"").toLowerCase().includes(search.toLowerCase())||t.task_id.toLowerCase().includes(search.toLowerCase())):tasks;
 return <><Toolbar placeholder="搜索任务或用户" value={search} onChange={setSearch}/><div className="data-table"><div className="table-head tasks"><span>任务</span><span>用户</span><span>类型</span><span>状态</span><span>进度</span></div>{filtered.length?filtered.map(t=>{const st=statusOf(t);return <div className="table-row tasks" key={t.task_id}><strong>{t.task_id.slice(0,8)} · {t.params?.video_subject||"未命名"}</strong><span>{t.user_id!=null?(uname[t.user_id]||`#${t.user_id}`):"平台"}</span><span>{t.params?.video_source==="hifly"?"数字人口播":"视频生成"}</span><span className={`badge ${st==="已完成"?"done":st==="失败"?"failed":"processing"}`}>{st}</span><span>{t.progress||0}%</span></div>}):<div className="table-row tasks"><span>暂无任务</span></div>}</div></>}
function StatsPanel({stats,tasks}){
 const dist=tasks.length?{done:0,failed:0,processing:0}:null;
 if(dist)tasks.forEach(t=>{if(t.state===-1)dist.failed++;else if(t.state===1||t.progress>=100)dist.done++;else dist.processing++;});
 const total=dist?(dist.done+dist.failed+dist.processing):0;
 const pct=k=>total?Math.round(dist[k]/total*100):0;
 return <div className="stats-layout"><div className="chart-card"><h3>任务状态分布</h3><div className="distribution">{dist?<><div><span style={{width:`${pct("done")}%`}}/>已完成 <strong>{pct("done")}%</strong></div><div><span style={{width:`${pct("failed")}%`,background:"#e35d6a"}}/>失败 <strong>{pct("failed")}%</strong></div><div><span style={{width:`${pct("processing")}%`,background:"#27b9c9"}}/>进行中 <strong>{pct("processing")}%</strong></div></>:<div>暂无数据</div>}</div></div><div className="chart-card"><h3>平台概览</h3><div className="distribution">{stats?<><div><span style={{width:"100%"}}/>用户总数 <strong>{stats.total_users}</strong></div><div><span style={{width:"100%"}}/>任务总数 <strong>{stats.total_tasks}</strong></div><div><span style={{width:"100%"}}/>成功率 <strong>{stats.success_rate}%</strong></div><div><span style={{width:"100%"}}/>失败任务 <strong>{stats.failed}</strong></div></>:<div>暂无数据</div>}</div></div></div>}
function PlatformSettings({openReg,setOpenReg,onSave}){return <div className="settings-section toggles platform"><label><span><strong>开放用户注册</strong><small>关闭后新用户无法自助创建账号</small></span><input type="checkbox" checked={openReg} onChange={e=>setOpenReg(e.target.checked)}/></label><button className="primary" onClick={onSave}><Check/>保存平台设置</button></div>}
