import { latest } from "@/lib/feed";
import { state, saveProfile, startOAuth, finishOAuth, autoApply, statuses } from "@/lib/apply";
export const dynamic="force-dynamic";
const corsHeaders=(req?:Request)=>{
  const origin=req?.headers.get("origin")||"";
  const allow=/^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/i.test(origin)?origin:"http://127.0.0.1:5173";
  return {"Cache-Control":"no-store","Access-Control-Allow-Origin":allow};
};
const json=(data:unknown,status=200,req?:Request)=>Response.json(data,{status,headers:corsHeaders(req)});
export async function GET(req:Request) {
  const u=new URL(req.url);
  try {
    if (u.pathname==="/api/dashboard") {
      const report=await latest(); return json({report,...await state(),statuses:await statuses(report.jobs)},200,req);
    }
    if (u.pathname==="/api/oauth/start") {
      const {url,nonce}=await startOAuth(u.origin);
      return new Response(null,{status:302,headers:{Location:url,"Set-Cookie":"cr_oauth="+nonce+"; HttpOnly; Secure; SameSite=Lax; Path=/api/oauth; Max-Age=600"}});
    }
    if (u.pathname==="/api/oauth/callback") {
      const nonce=u.searchParams.get("state")||"";
      const cookie=(req.headers.get("cookie")||"").split("; ").find(x=>x.startsWith("cr_oauth="))?.slice(9);
      if (!nonce || nonce!==cookie) return json({error:"Invalid connection state"},400);
      await finishOAuth(u.origin,u.searchParams.get("code")||"",nonce);
      return new Response(null,{status:302,headers:{Location:"/?connected=1","Set-Cookie":"cr_oauth=; HttpOnly; Secure; SameSite=Lax; Path=/api/oauth; Max-Age=0"}});
    }
    return json({error:"Not found"},404);
  } catch(e) { return json({error:e instanceof Error?e.message:"Request failed"},400); }
}
export async function POST(req:Request) {
  const u=new URL(req.url);
  if (req.headers.get("origin")!==u.origin) return json({error:"Invalid origin"},403);
  try {
    if (u.pathname==="/api/profile") { await saveProfile(await req.json()); return json({ok:true}); }
    if (u.pathname==="/api/auto-apply") return json({results:await autoApply()});
    return json({error:"Not found"},404);
  } catch(e) { return json({error:e instanceof Error?e.message:"Request failed"},400); }
}

