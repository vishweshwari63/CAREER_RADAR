"use client";
import { useEffect, useMemo, useState } from "react";
import type { Job, Snapshot } from "@/lib/jobs";

const paths:Record<string,React.ReactNode>={
 radar:<><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><path d="M12 12l7-7"/></>,
 grid:<><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></>,
 brief:<><rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 12h18M10 12v3h4v-3"/></>,
 settings:<><path d="M12 3l2 3 3-.5 1.5 2.6 2.5 1.4-.5 3 1 2-2.5 2-1 3-3-.3-3 2-2-2-3 .3-1-3-2.5-2 1-2-.5-3L6 8l1.5-2.5 3 .5z"/><circle cx="12" cy="12" r="3"/></>,
 search:<><circle cx="10.5" cy="10.5" r="6.5"/><path d="M16 16l5 5"/></>,
 pin:<><path d="M20 10c0 5-8 11-8 11S4 15 4 10a8 8 0 1 1 16 0z"/><circle cx="12" cy="10" r="2.5"/></>,
 bolt:<path d="M13 2L4 14h7l-1 8 10-13h-7z"/>,
 check:<path d="M4 12l5 5L20 6"/>,
 clock:<><circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 3"/></>,
 external:<><path d="M13 4h7v7M20 4l-9 9"/><path d="M10 5H5v15h15v-6"/></>,
 layers:<><path d="M3 8l9-5 9 5-9 5zM3 12l9 5 9-5M3 16l9 5 9-5"/></>,
 send:<><path d="M3 4l18 8-18 8 4-8zM7 12h14"/></>,
 close:<path d="M5 5l14 14M19 5L5 19"/>
};
function Icon({name,size=20}:{name:string;size?:number}) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>;
}
type Profile={name:string;email:string;resume:string;note:string;consent:boolean};
type Data={report:Snapshot;configured:boolean;connected:boolean;gmailEmail:string;profile:Profile|null;statuses:{id:string;status:string}[]};
const empty:Profile={name:"",email:"",resume:"",note:"",consent:false};
const fmt=(s:string)=>new Date(s+"T12:00:00Z").toLocaleDateString("en-IN",{day:"numeric",month:"short",year:"numeric",timeZone:"Asia/Kolkata"});
export default function Dashboard() {
 const [data,setData]=useState<Data|null>(null),[error,setError]=useState(""),[notice,setNotice]=useState("");
 const [view,setView]=useState<"jobs"|"applications"|"settings">("jobs"),[tab,setTab]=useState("All"),[query,setQuery]=useState(""),[location,setLocation]=useState("All locations");
 const [modal,setModal]=useState(false),[profile,setProfile]=useState<Profile>(empty),[busy,setBusy]=useState(false),[limit,setLimit]=useState(10);
 const [embedded,setEmbedded]=useState(false);

 useEffect(()=>{
  const syncFromUrl=()=>{
   const params=new URLSearchParams(window.location.search);
   const inIframe=window.self!==window.top;
   const isEmbed=params.get("embed")==="true"||inIframe;
   setEmbedded(isEmbed);
   const initialView=params.get("view");
   if(initialView==="applications"||initialView==="jobs"){
    setView(initialView);
    setModal(false);
   }else if(initialView==="settings"){
    if(isEmbed){
     setView("settings");
     setModal(false);
    }else{
     setView("jobs");
     setModal(true);
    }
   }
  };
  void Promise.resolve().then(syncFromUrl);
  const onMsg=(ev:MessageEvent)=>{
   const d=ev.data as {type?:string;view?:string}|null;
   if(d?.type==="careerradar-set-view"&&(d.view==="jobs"||d.view==="applications"||d.view==="settings")){
    setView(d.view);
    setModal(false);
   }
  };
  window.addEventListener("message",onMsg);
  return ()=>window.removeEventListener("message",onMsg);
 },[]);

 useEffect(()=>{
  if(!embedded)return;
  document.body.classList.add("daily-radar-embedded");
  return ()=>document.body.classList.remove("daily-radar-embedded");
 },[embedded]);

 async function refresh() {
  try {const r=await fetch("/api/dashboard",{cache:"no-store"});const v=await r.json() as Data & {error?:string};if(!r.ok)throw new Error(v.error||"Unable to load dashboard");setData(v);setProfile(v.profile||empty);setError("");}
  catch(e){setError(e instanceof Error?e.message:"Unable to load dashboard");}
 }
 useEffect(()=>{void refresh();},[]);
 const jobs=data?.report.jobs||[];
 const stat=(id:string)=>data?.statuses.find(s=>s.id===id)?.status||"Not applied";
 const filtered=useMemo(()=>jobs.filter(j=>{
  const match=(j.title+" "+j.company+" "+j.location+" "+(j.technologies||"")).toLowerCase().includes(query.toLowerCase());
  const st=data?.statuses.find(s=>s.id===j.id)?.status||"Not applied";
  return match&&(tab==="All"||j.category===tab)&&(location==="All locations"||j.location===location)&&(view==="jobs"||st!=="Not applied");
 }),[jobs,query,tab,location,view,data]);
 const locs=[...new Set(jobs.map(j=>j.location))].sort();
 const sent=data?.statuses.filter(s=>s.status==="Sent by email").length||0;

 useEffect(()=>{
  if(!embedded||window.parent===window)return;
  const sendMeta=()=>{
   const root=document.querySelector(".shell");
   const height=root?Math.ceil(root.getBoundingClientRect().height):document.documentElement.scrollHeight;
   window.parent.postMessage({type:"careerradar-daily-radar-meta",height,appliedCount:sent,view},"*");
  };
  sendMeta();
  const root=document.querySelector(".shell");
  const ro=typeof ResizeObserver!=="undefined"&&root?new ResizeObserver(sendMeta):null;
  if(ro&&root)ro.observe(root);
  window.addEventListener("resize",sendMeta);
  const t=window.setTimeout(sendMeta,120);
  return ()=>{window.clearTimeout(t);window.removeEventListener("resize",sendMeta);ro?.disconnect();};
 },[embedded,sent,view,filtered.length,limit,data,modal,error,notice]);

 async function saveProfile(e:React.FormEvent) {
  e.preventDefault();setBusy(true);setError("");
  try {const r=await fetch("/api/profile",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(profile)});const v=await r.json() as {error?:string};if(!r.ok)throw new Error(v.error);await refresh();setModal(false);setNotice("Application profile saved.");}
  catch(e){setError(e instanceof Error?e.message:"Could not save profile");}finally{setBusy(false);}
 }
 async function applyAll() {
  if(!data?.connected||!data.profile?.consent){if(embedded){setView("settings");}else{setModal(true);}setNotice("Connect Gmail and save your application profile to enable email applications.");return;}
  setBusy(true);setError("");setNotice("");
  try {const r=await fetch("/api/auto-apply",{method:"POST"});const v=await r.json() as {error?:string;results:{status:string}[]};if(!r.ok)throw new Error(v.error);const n=v.results.filter(x=>x.status==="Sent by email").length;setNotice(n+" email applications confirmed. Other roles remain in the list for manual review.");await refresh();}
  catch(e){setError(e instanceof Error?e.message:"Application run failed");}finally{setBusy(false);}
 }
 function openView(v:"jobs"|"applications"|"settings"){setView(v);setModal(false);setTab("All");setQuery("");setLocation("All locations");setLimit(10);}

 const settingsCard=<div className={embedded?"settingsCardInline":"dialog"} role={embedded?"region":"dialog"} aria-modal={embedded?undefined:"true"} aria-labelledby="settingsTitle">
   <div className="dialogHead"><div><div className="sectionKicker">APPLICATIONS</div><h2 id="settingsTitle">Application settings</h2></div>{!embedded&&<button className="close" aria-label="Close settings" onClick={()=>setModal(false)}><Icon name="close"/></button>}</div>
   <p>Auto apply sends emails only to published application addresses for GREEN matches. Jobs requiring external forms remain for manual review.</p>
   <div className="connection"><div><strong>Gmail connection</strong><small>{data?.connected?data.gmailEmail:data?.configured?"Not connected":"Connection setup required"}</small></div>
    {data?.configured&&!data.connected?<a className="connect" href="/api/oauth/start">Connect Gmail</a>:<span className="pill">{data?.connected?"Connected":"Unavailable"}</span>}</div>
   {!data?.configured&&<p className="hint">Gmail needs a Google OAuth client configured for this site before email applications can be sent.</p>}
   <form onSubmit={saveProfile}>
    <label>Full name<input required maxLength={120} value={profile.name} onChange={e=>setProfile({...profile,name:e.target.value})}/></label>
    <label>Contact email<input type="email" required value={profile.email} onChange={e=>setProfile({...profile,email:e.target.value})}/></label>
    <label>Resume link<input type="url" required placeholder="https://..." value={profile.resume} onChange={e=>setProfile({...profile,resume:e.target.value})}/></label>
    <label>Application note (optional)<textarea maxLength={2000} value={profile.note} onChange={e=>setProfile({...profile,note:e.target.value})}/></label>
    <label className="consent"><input type="checkbox" required checked={profile.consent} onChange={e=>setProfile({...profile,consent:e.target.checked})}/> I authorize CareerRadar to email my profile and resume link to listed employers when I click Auto apply.</label>
    {error&&<div className="alert error">{error}</div>}
    <button className="applyButton" disabled={busy} type="submit">Save profile</button>
   </form>
  </div>;

 return <div className={embedded?"shell shell--embedded":"shell"}>
  {!embedded&&<aside className="rail">
   <div className="brand"><div className="brandIcon"><Icon name="radar" size={29}/></div><div>Career<span>Radar</span><small>CAREER WORKSPACE</small></div></div>
   <div className="railLabel">WORKSPACE</div>
   <nav>
    <button className={view==="jobs"?"nav active":"nav"} onClick={()=>openView("jobs")}><Icon name="grid"/> Job dashboard</button>
    <button className={view==="applications"?"nav active":"nav"} onClick={()=>openView("applications")}><Icon name="brief"/> Applications <span className="navCount">{sent}</span></button>
    <button className={view==="settings"?"nav active":"nav"} onClick={()=>setModal(true)}><Icon name="settings"/> Application settings</button>
   </nav>
   <div className="railFoot"><div className="railFootIcon"><Icon name="radar" size={21}/></div><div><strong>Daily radar</strong><small>India · 9:00 AM IST</small></div></div>
  </aside>}
  <main>
   {!embedded&&<header className="top"><div className="crumb">Workspace <span>/</span> <b>{view==="jobs"?"Job dashboard":view==="applications"?"Applications":"Application settings"}</b></div><button className="topButton" onClick={()=>setModal(true)}><Icon name="settings" size={17}/> Settings</button></header>}
   <div className="content">
    {embedded&&view==="settings"?<>
     {error&&<div className="alert error" role="alert">{error} <button onClick={()=>void refresh()}>Retry</button></div>}
     {notice&&<div className="alert" role="status">{notice}<button aria-label="Dismiss" onClick={()=>setNotice("")}><Icon name="close" size={16}/></button></div>}
     {settingsCard}
    </>:<>
    <section className="hero">
     <div className="heroCopy"><div className="eyebrow"><span className="pulse"/> DAILY JOB INTELLIGENCE</div><h1>{view==="jobs"?"Your job radar":"Application tracker"}</h1>
     <p>{view==="jobs"?"Explore developer opportunities matched to your fresher profile.":"Track confirmed email submissions and applications that need review."}</p>
     <div className="heroMeta"><Icon name="clock" size={16}/> Latest report {data?fmt(data.report.date):"loading"}</div></div>
     <div className="radarArt" aria-hidden="true"><svg viewBox="0 0 240 190"><defs><radialGradient id="glow"><stop stopColor="#42e8c7" stopOpacity=".32"/><stop offset="1" stopColor="#42e8c7" stopOpacity="0"/></radialGradient><linearGradient id="sweep"><stop stopColor="#48f5d0" stopOpacity=".04"/><stop offset="1" stopColor="#48f5d0" stopOpacity=".5"/></linearGradient></defs><circle cx="122" cy="96" r="91" fill="url(#glow)"/><g fill="none" stroke="#69d9c8" strokeOpacity=".42"><circle cx="122" cy="96" r="78"/><circle cx="122" cy="96" r="57"/><circle cx="122" cy="96" r="36"/><circle cx="122" cy="96" r="15"/><path d="M44 96h156M122 18v156" strokeDasharray="3 4"/></g><path d="M122 96L122 18A78 78 0 0 1 190 58Z" fill="url(#sweep)"/><path d="M122 96l68-38" stroke="#7fffe0" strokeWidth="2"/><g fill="#83ffdc"><circle cx="122" cy="96" r="4"/><circle cx="169" cy="83" r="4"/><circle cx="89" cy="126" r="3"/><circle cx="142" cy="42" r="3"/></g></svg></div>
    </section>
    <section className="stats" aria-label="Job summary">
     {[["layers","Total matches",jobs.length,"All opportunities","blue"],["bolt","Fresh 24h",jobs.filter(j=>j.category==="Fresh").length,"Verified posting time","teal"],["clock","Potential",jobs.filter(j=>j.category==="Potential").length,"Date not verified","amber"],["check","Applied",sent,"Email confirmed","violet"]].map(([icon,label,num,sub,color])=><div className="stat" key={label}><div className={"statIcon "+color}><Icon name={String(icon)}/></div><div className="statLabel">{label}</div><strong>{num}</strong><small>{sub}</small></div>)}
    </section>
    {error&&<div className="alert error" role="alert">{error} <button onClick={()=>void refresh()}>Retry</button></div>}
    {notice&&<div className="alert" role="status">{notice}<button aria-label="Dismiss" onClick={()=>setNotice("")}><Icon name="close" size={16}/></button></div>}
    <section className="listSection">
     <div className="sectionHead"><div><div className="sectionKicker">OPPORTUNITIES</div><h2>{view==="jobs"?"Daily job list":"Application activity"}</h2><p>{view==="jobs"?"Browse the latest report and review application routes.":"Only confirmed sends and items needing review appear here."}</p></div>
      <button className="applyButton" disabled={busy||!data||!jobs.length} onClick={()=>void applyAll()}><Icon name="send" size={18}/>{busy?"Working…":"Auto apply"}</button></div>
     <div className="filters"><div className="tabs">{["All","Fresh","Recent","Potential"].map(t=><button key={t} className={tab===t?"selected":""} onClick={()=>{setTab(t);setLimit(10)}}>{t}</button>)}</div>
      <div className="filterTools"><label className="searchBox"><Icon name="search" size={17}/><input placeholder="Search jobs or companies" value={query} onChange={e=>{setQuery(e.target.value);setLimit(10)}}/></label>
      <label className="locationBox"><Icon name="pin" size={17}/><select value={location} onChange={e=>{setLocation(e.target.value);setLimit(10)}}><option>All locations</option>{locs.map(l=><option key={l}>{l}</option>)}</select></label></div></div>
     <div className="resultsLine"><b>{filtered.length}</b> {filtered.length===1?"opportunity":"opportunities"} <span>·</span> {tab==="All"?"All categories":tab}</div>
     <div className="cards">{filtered.slice(0,limit).map(j=><JobCard key={j.id} job={j} status={stat(j.id)}/>)}
      {!filtered.length&&<div className="empty">{data?"No matching opportunities. Try a different filter.":"Loading your daily report…"}</div>}</div>
     {filtered.length>limit&&<button className="more" onClick={()=>setLimit(limit+10)}>Show more jobs</button>}
    </section>
    </>}
    <footer>CareerRadar <span>·</span> Listings are reviewed from public sources. Confirm eligibility on the employer’s page.</footer>
   </div>
  </main>
  {!embedded&&modal&&<div className="overlay" onMouseDown={e=>{if(e.target===e.currentTarget)setModal(false)}}>{settingsCard}</div>}
 </div>;
}
function JobCard({job:j,status}:{job:Job;status:string}) {
 return <article className="jobCard">
  <div className="companyIcon">{j.company.split(/\s+/).slice(0,2).map(x=>x[0]).join("").toUpperCase()}</div>
  <div className="jobBody"><div className="companyName">{j.company}</div><h3>{j.title}</h3>
   <div className="jobMeta"><span><Icon name="pin" size={15}/>{j.location}</span><span><Icon name="brief" size={15}/>{j.experience}</span></div>
   <div className="tags"><span className={"tag "+j.classification.toLowerCase()}>{j.classification==="GREEN"?"Fresher fit":"Eligibility unclear"}</span><span className="tag neutral">{j.category}</span>{status!=="Not applied"&&<span className="tag neutral">{status}</span>}</div>
  </div>
  <a className="jobLink" href={j.url} target="_blank" rel="noopener noreferrer">View listing <Icon name="external" size={15}/></a>
 </article>;
}

