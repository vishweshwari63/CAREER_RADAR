import { env } from "cloudflare:workers";
import { read, save, insert } from "./store";
import { latest } from "./feed";
import { validUrl, type Job } from "./jobs";
type Profile = {name:string; email:string; resume:string; note:string; consent:boolean};
type Token = {refresh:string; email:string};
const config = () => env as unknown as Record<string,string>;
export const configured = () => !!(config().GMAIL_CLIENT_ID && config().GMAIL_CLIENT_SECRET && config().GMAIL_TOKEN_KEY);
function bytes64(bytes: Uint8Array) {
  let s=""; for (const b of bytes) s+=String.fromCharCode(b);
  return btoa(s);
}
function un64(s:string) { return Uint8Array.from(atob(s),c=>c.charCodeAt(0)); }
async function key() {
  const secret=config().GMAIL_TOKEN_KEY;
  if (!secret) throw new Error("Gmail is not configured");
  const hash=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(secret));
  return crypto.subtle.importKey("raw",hash,"AES-GCM",false,["encrypt","decrypt"]);
}
async function encrypt(t:Token) {
  const iv=crypto.getRandomValues(new Uint8Array(12));
  const data=await crypto.subtle.encrypt({name:"AES-GCM",iv},await key(),new TextEncoder().encode(JSON.stringify(t)));
  return bytes64(iv)+"."+bytes64(new Uint8Array(data));
}
async function token():Promise<Token|null> {
  const stored=await read<string>("gmail-token"); if (!stored) return null;
  const [iv,data]=stored.split(".");
  const plain=await crypto.subtle.decrypt({name:"AES-GCM",iv:un64(iv)},await key(),un64(data));
  return JSON.parse(new TextDecoder().decode(plain));
}
export async function state() {
  const t=await token();
  return {configured:configured(), connected:!!t, gmailEmail:t?.email||"", profile:await read<Profile>("profile")};
}
export async function saveProfile(p:Profile) {
  if (!p || typeof p.name!=="string" || !p.name.trim() || p.name.length>120 ||
    typeof p.email!=="string" || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(p.email) || p.email.length>254 ||
    !validUrl(p.resume) || typeof p.note!=="string" || p.note.length>2000 || p.consent!==true) throw new Error("Enter a name, email, HTTPS resume link and consent.");
  await save("profile",p);
}
export async function startOAuth(origin:string) {
  if (!configured()) throw new Error("Gmail connection is not configured.");
  const nonce=bytes64(crypto.getRandomValues(new Uint8Array(24))).replace(/[^a-zA-Z0-9]/g,"");
  await save("oauth:"+nonce,{expires:Date.now()+600000});
  const u=new URL("https://accounts.google.com/o/oauth2/v2/auth");
  u.search=new URLSearchParams({client_id:config().GMAIL_CLIENT_ID,redirect_uri:origin+"/api/oauth/callback",
    response_type:"code",scope:"openid email https://www.googleapis.com/auth/gmail.send",access_type:"offline",prompt:"consent",state:nonce}).toString();
  return {url:u.toString(),nonce};
}
async function exchange(params:Record<string,string>) {
  const r=await fetch("https://oauth2.googleapis.com/token",{method:"POST",body:new URLSearchParams({
    client_id:config().GMAIL_CLIENT_ID,client_secret:config().GMAIL_CLIENT_SECRET,...params})});
  if (!r.ok) throw new Error("Google authorization failed");
  return await r.json() as {access_token:string;refresh_token?:string};
}
export async function finishOAuth(origin:string,code:string,nonce:string) {
  if (!configured() || !nonce || !code) throw new Error("Invalid connection request");
  const saved=await read<{expires:number}>("oauth:"+nonce);
  if (!saved || saved.expires<Date.now()) throw new Error("Connection request expired");
  const {db}=await import("./store");
  await db().prepare("DELETE FROM records WHERE key=?").bind("oauth:"+nonce).run();
  const t=await exchange({grant_type:"authorization_code",code,redirect_uri:origin+"/api/oauth/callback"});
  if (!t.refresh_token) throw new Error("Google did not return offline access. Reconnect and grant consent.");
  const res=await fetch("https://openidconnect.googleapis.com/v1/userinfo",{headers:{Authorization:"Bearer "+t.access_token}});
  if (!res.ok) throw new Error("Could not verify Gmail account");
  const user=await res.json() as {email:string;email_verified:boolean};
  if (!user.email_verified) throw new Error("Email could not be verified");
  await save("gmail-token",await encrypt({refresh:t.refresh_token,email:user.email}));
}
async function jobKey(j:Job) {
  const u=new URL(j.url); u.hash="";
  for (const k of [...u.searchParams.keys()]) if (/^utm_|^trk$|^ref$/i.test(k)) u.searchParams.delete(k);
  const hash=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(u.toString()));
  return "application:"+Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,"0")).join("");
}
export async function statuses(jobs:Job[]) {
  return Promise.all(jobs.map(async j=>({id:j.id,status:(await read<{status:string}>(await jobKey(j)))?.status||"Not applied"})));
}
export async function autoApply() {
  const p=await read<Profile>("profile"), t=await token();
  if (!p?.consent || !validUrl(p.resume) || !t) throw new Error("Connect Gmail and save your application profile first.");
  const access=await exchange({grant_type:"refresh_token",refresh_token:t.refresh});
  const report=await latest(); const results:{id:string;status:string}[]=[];
  for (const j of report.jobs) {
    if (j.classification!=="GREEN" || !j.email || !j.emailEvidence || !validUrl(j.emailEvidence) || !/^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$/.test(j.email)) {
      results.push({id:j.id,status:"Needs manual application"}); continue;
    }
    const k=await jobKey(j);
    if (!(await insert(k,{status:"Sending",at:new Date().toISOString()}))) {
      const old=await read<{status:string}>(k); results.push({id:j.id,status:old?.status||"Needs review"}); continue;
    }
    try {
      const clean=(s:string)=>s.replace(/[\r\n]/g," ").slice(0,180);
      const body="Hello "+clean(j.company)+" hiring team,\n\nI would like to apply for the "+clean(j.title)+" role.\n\n"+
        (p.note.trim()?p.note.trim()+"\n\n":"")+"Resume: "+p.resume+"\n\nThank you,\n"+p.name+"\n"+p.email;
      const encoded=bytes64(new TextEncoder().encode(body));
      const raw="To: "+j.email+"\r\nSubject: Application for "+clean(j.title)+"\r\nMIME-Version: 1.0\r\nContent-Type: text/plain; charset=UTF-8\r\nContent-Transfer-Encoding: base64\r\n\r\n"+encoded.match(/.{1,76}/g)?.join("\r\n");
      const message=bytes64(new TextEncoder().encode(raw)).replace(/\+/g,"-").replace(/\//g,"_").replace(/=+$/,"");
      const r=await fetch("https://gmail.googleapis.com/gmail/v1/users/me/messages/send",{method:"POST",headers:{Authorization:"Bearer "+access.access_token,"Content-Type":"application/json"},body:JSON.stringify({raw:message})});
      if (!r.ok) throw new Error("Send not confirmed");
      const sent=await r.json() as {id:string};
      if (!sent.id) throw new Error("Send not confirmed");
      await save(k,{status:"Sent by email",messageId:sent.id,at:new Date().toISOString()});
      results.push({id:j.id,status:"Sent by email"});
    } catch {
      await save(k,{status:"Needs review",at:new Date().toISOString()});
      results.push({id:j.id,status:"Needs review"});
    }
  }
  return results;
}

