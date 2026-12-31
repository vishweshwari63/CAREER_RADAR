export type Job = {
  id: string; title: string; company: string; location: string; experience: string;
  classification: "GREEN" | "YELLOW"; category: "Fresh" | "Recent" | "Potential";
  url: string; posted?: string; email?: string; emailEvidence?: string;
  technologies?: string; notes?: string;
};
export type Snapshot = { date: string; jobs: Job[]; audit?: string };
export function validUrl(s: unknown): s is string {
  if (typeof s !== "string") return false;
  try { const u = new URL(s); return u.protocol === "https:" && !u.username && !u.password; } catch { return false; }
}
export function validateSnapshot(input: unknown): Snapshot {
  const s = input as Snapshot;
  if (!s || !/^\d{4}-\d{2}-\d{2}$/.test(s.date) || !Array.isArray(s.jobs) || s.jobs.length > 250) throw new Error("Invalid daily report");
  const seen = new Set<string>();
  for (const j of s.jobs) {
    if (!j || !j.id || !j.title || !j.company || !j.location || !validUrl(j.url) ||
      !["GREEN","YELLOW"].includes(j.classification) || !["Fresh","Recent","Potential"].includes(j.category) ||
      typeof j.id !== "string" || j.id.length > 150 || seen.has(j.id)) throw new Error("Invalid or duplicate job");
    if (j.email && (!/^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$/.test(j.email) || !validUrl(j.emailEvidence))) throw new Error("Application email needs evidence");
    seen.add(j.id);
  }
  return s;
}

