import { publish, latest } from "@/lib/feed";
export const dynamic = "force-dynamic";
const tools = [
  {name:"publish_daily_jobs",description:"Save a verified daily developer job report to CareerRadar. Use only real listing URLs and explicitly evidenced application email addresses.",inputSchema:{type:"object",properties:{date:{type:"string"},jobs:{type:"array",items:{type:"object"}},audit:{type:"string"}},required:["date","jobs"]}},
  {name:"read_daily_jobs",description:"Read the latest saved daily job report.",inputSchema:{type:"object",properties:{}}}
];
export async function POST(req: Request) {
  // Sites authenticates MCP callers and supplies the verified identity.
  if (!req.headers.get("oai-authenticated-user-id")) return new Response("Unauthorized",{status:401});
  let b: any; try { b = await req.json(); } catch { return Response.json({jsonrpc:"2.0",id:null,error:{code:-32700,message:"Invalid JSON"}}); }
  const ok = (result: unknown) => Response.json({jsonrpc:"2.0",id:b.id,result});
  if (b.method === "server/discover") return ok({supportedVersions:["2026-07-28"],capabilities:{tools:{}}});
  if (b.method === "initialize") return ok({protocolVersion:"2025-03-26",capabilities:{tools:{}},serverInfo:{name:"CareerRadar",version:"1.0"}});
  if (b.method === "tools/list") return ok({tools});
  if (b.method === "tools/call") {
    try {
      let value;
      if (b.params?.name === "publish_daily_jobs") value = await publish(b.params.arguments);
      else if (b.params?.name === "read_daily_jobs") value = await latest();
      else throw new Error("Unknown tool");
      return ok({content:[{type:"text",text:JSON.stringify(value)}]});
    } catch (e) { return ok({isError:true,content:[{type:"text",text:e instanceof Error?e.message:"Request failed"}]}); }
  }
  return Response.json({jsonrpc:"2.0",id:b.id,error:{code:-32601,message:"Method not found"}});
}

