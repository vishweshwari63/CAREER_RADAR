import { env } from "cloudflare:workers";
export const db = () => {
  if (!env.DB) throw new Error("Database unavailable");
  return env.DB;
};
export async function read<T>(key: string): Promise<T | null> {
  const row = await db().prepare("SELECT value FROM records WHERE key = ?").bind(key).first<{value:string}>();
  return row ? JSON.parse(row.value) as T : null;
}
export async function save(key: string, value: unknown) {
  await db().prepare("INSERT INTO records (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value").bind(key,JSON.stringify(value)).run();
}
export async function insert(key: string, value: unknown) {
  const r = await db().prepare("INSERT OR IGNORE INTO records (key,value) VALUES (?,?)").bind(key,JSON.stringify(value)).run();
  return r.meta.changes === 1;
}

