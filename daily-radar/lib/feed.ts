import { read, save } from "./store";
import { validateSnapshot, type Snapshot } from "./jobs";
import { seed } from "./seed";
export async function latest() {
  const date = await read<string>("latest");
  return date ? (await read<Snapshot>("day:"+date)) || seed : seed;
}
export async function publish(data: unknown) {
  const s = validateSnapshot(data);
  await save("day:"+s.date,s);
  const prior = await read<string>("latest");
  if (!prior || s.date >= prior) await save("latest",s.date);
  return {date:s.date, count:s.jobs.length};
}

