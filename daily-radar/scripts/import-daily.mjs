import { readFile } from "node:fs/promises";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import path from "node:path";
import { fileURLToPath } from "node:url";
const exec=promisify(execFile);
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),"..");
const input=process.argv[2] ? await readFile(process.argv[2],"utf8") : await new Promise(resolve=>{let s="";process.stdin.setEncoding("utf8");process.stdin.on("data",c=>s+=c);process.stdin.on("end",()=>resolve(s));});
const report=JSON.parse(input);
const validUrl=s=>{try{const u=new URL(s);return u.protocol==="https:"&&!u.username&&!u.password;}catch{return false;}};
if(!/^\d{4}-\d{2}-\d{2}$/.test(report.date)||!Array.isArray(report.jobs)||report.jobs.length>250) throw Error("Invalid report");
const ids=new Set();
for(const j of report.jobs){
 if(!j.id||ids.has(j.id)||!j.title||!j.company||!j.location||!validUrl(j.url)||!["GREEN","YELLOW"].includes(j.classification)||!["Fresh","Recent","Potential"].includes(j.category)) throw Error("Invalid or duplicate job");
 if(j.email&&(!/^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$/.test(j.email)||!validUrl(j.emailEvidence)))throw Error("Missing email evidence");
 ids.add(j.id);
}
const quote=s=>"'"+s.replace(/'/g,"''")+"'";
const key=quote("day:"+report.date), value=quote(JSON.stringify(report)), date=quote(JSON.stringify(report.date));
const sql="INSERT INTO records (key,value) VALUES ("+key+","+value+") ON CONFLICT(key) DO UPDATE SET value=excluded.value;"+
 "INSERT INTO records (key,value) VALUES ('latest',"+date+") ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE json_extract(records.value,'$') <= json_extract(excluded.value,'$');";
const tmp=path.join(root,".sites-runtime","tmp");
await exec(process.execPath,[path.join(root,"node_modules","wrangler","bin","wrangler.js"),"d1","execute","DB","--local","--config","dist/server/wrangler.json","--persist-to",".wrangler/state","--command",sql],{
 cwd:root,env:{...process.env,TEMP:tmp,TMP:tmp,WRANGLER_LOG_PATH:path.join(root,".sites-runtime","wrangler-logs")},maxBuffer:8*1024*1024
});
console.log(JSON.stringify({date:report.date,jobs:report.jobs.length,saved:true}));

