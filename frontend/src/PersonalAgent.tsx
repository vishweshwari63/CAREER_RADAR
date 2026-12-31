import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import axios from 'axios'
import { Activity, BriefcaseBusiness, Download, FileText, RefreshCw, Send, Settings, UserRound } from 'lucide-react'
import api from './services/api'
import './PersonalAgent.css'
import CompanyOutreach from './CompanyOutreach'
import SmartSearch from './SmartSearch'

type Tab = 'Overview' | 'Profile' | 'Recommendations' | 'Review' | 'Tracker' | 'Reports' | 'Delivery' | 'Outreach' | 'Smart Search' | 'Settings'
const tabs: Tab[] = ['Overview', 'Profile', 'Recommendations', 'Review', 'Tracker', 'Reports', 'Delivery', 'Outreach', 'Smart Search', 'Settings']
type Score = { total: number; category: string; points: Record<string, number>; weights: Record<string, number>; matched_skills: string[]; missing_skills: string[]; flags: string[]; notes: string[]; application_url?: string }
type Recommendation = { job_id: string; title: string; company: string; location?: string; source?: string; score: Score }
type Preparation = { id: number; job_id: string; job_title?: string; company?: string; location?: string; status: string; score: Score; resume_draft?: string; cover_letter?: string; answers: Record<string, string | number>; missing: string[]; prepared_at: string; approved_at?: string }
type Report = { id: number; period: string; filename: string; generated_at: string; download_url: string }
type Delivery = { id: number; report_id: number; recipient?: string; status: string; attempts: number; error?: string; next_retry_at?: string; updated_at: string }
type Health = { running: boolean; state: string; last_seen_at?: string }
type SettingsData = { auto_apply_enabled: boolean; daily_target: number; discovery_interval_hours: number; report_recipient: string | null; weights: Record<string, number>; timezone: string; application_mode: string }
type Profile = Record<string, string | number | null | string[] | { name: string; proficiency: string; evidence?: string | null }[]>
type Tracker = { id: number; job_title: string; company_name?: string; city?: string; status: string; applied_at?: string; notes?: string }
type Results<T> = { results: T[] }
type Action = (message: string, fn: () => Promise<unknown>) => Promise<void>
const base = '/api/personal-agent'

function errorText(error: unknown) {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail
    return typeof detail === 'string' ? detail : error.message
  }
  return error instanceof Error ? error.message : 'Request failed'
}
function dateText(value?: string) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short' })
}
function useResource<T>(path: string, revision: number) {
  const key = `${path}:${revision}`
  const [result, setResult] = useState<{ key: string; data: T | null; error: string }>({ key: '', data: null, error: '' })
  useEffect(() => {
    let active = true
    api.get<T>(path, { timeout: 120000 }).then(r => { if (active) setResult({ key, data: r.data, error: '' }) })
      .catch(e => { if (active) setResult({ key, data: null, error: errorText(e) }) })
    return () => { active = false }
  }, [path, key])
  return { data: result.key === key ? result.data : null, error: result.key === key ? result.error : '', loading: result.key !== key }
}
function ResourceState({ loading, error }: { loading: boolean; error: string }) {
  return <>{loading && <p className="pa-muted">Loading…</p>}{error && <p className="pa-error" role="alert">{error}</p>}</>
}
function Empty({ children }: { children: ReactNode }) { return <div className="pa-empty">{children}</div> }
function Pill({ children }: { children: ReactNode }) { return <span className="pa-pill">{children}</span> }
function Button({ children, onClick, disabled = false }: { children: ReactNode; onClick: () => void; disabled?: boolean }) {
  return <button type="button" className="pa-button" onClick={onClick} disabled={disabled}>{children}</button>
}
function downloadText(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }))
  const a = document.createElement('a'); a.href = url; a.download = name; a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
function ScoreCard({ score }: { score: Score }) {
  return <div className="pa-score"><div className="pa-score-head"><strong>{score.total}/100</strong><Pill>{score.category}</Pill></div>
    <div className="pa-bar"><span style={{ width: `${score.total}%` }} /></div>
    <div className="pa-score-grid">{Object.entries(score.points).map(([key, val]) => <span key={key}>{key} {val}/{score.weights[key]}</span>)}</div>
    {score.matched_skills.length > 0 && <p>Matched skills · {score.matched_skills.join(', ')}</p>}
    {[...score.flags, ...score.notes].map(flag => <p className="pa-muted" key={flag}>{flag}</p>)}
  </div>
}
function Overview({ revision, navigate }: { revision: number; navigate: (tab: Tab) => void }) {
  const health = useResource<Health>(`${base}/worker/health`, revision)
  const reports = useResource<Results<Report>>(`${base}/reports`, revision)
  const preps = useResource<Results<Preparation>>(`${base}/preparations`, revision)
  const settings = useResource<SettingsData>(`${base}/settings`, revision)
  const deliveries = useResource<Results<Delivery>>(`${base}/deliveries`, revision)
  const rows = preps.data?.results || []
  const [today, setToday] = useState(() => new Date().toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata' }))
  useEffect(() => {
    const timer = window.setInterval(() => setToday(new Date().toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata' })), 60000)
    return () => window.clearInterval(timer)
  }, [])
  const preparedToday = rows.filter(r => new Date(r.prepared_at).toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata' }) === today).length
  const lastReport = (period: string) => reports.data?.results.find(r => r.period === period)
  const reportStatus = (period: string) => {
    const report = lastReport(period)
    if (!report) return 'No report yet'
    const delivery = deliveries.data?.results.find(d => d.report_id === report.id)
    return `${dateText(report.generated_at)} · ${delivery?.status || 'Not sent'}`
  }
  return <><div className="pa-metrics">
    <button onClick={() => navigate('Review')}><small>Prepared today</small><strong>{preparedToday} / {settings.data?.daily_target ?? 10}</strong></button>
    <button onClick={() => navigate('Review')}><small>Awaiting review</small><strong>{rows.filter(r => r.status === 'READY_FOR_REVIEW').length}</strong></button>
    <button onClick={() => navigate('Settings')}><small>Worker</small><strong>{health.data?.state || 'Loading'}</strong></button>
  </div><div className="pa-panel"><h3>Report schedule</h3><div className="pa-score-grid"><p>Morning · 8:00 AM IST<br /><span className="pa-muted">{reportStatus('Morning')}</span></p>
    <p>Evening · 7:00 PM IST<br /><span className="pa-muted">{reportStatus('Evening')}</span></p></div>
    <p className="pa-muted">Last worker heartbeat · {dateText(health.data?.last_seen_at)}</p>
    {[health.error, reports.error, preps.error, settings.error, deliveries.error].filter(Boolean).map((e, i) => <p className="pa-error" key={i}>{e}</p>)}
  </div><div className="pa-panel"><h3>Review workflow</h3><p>Find suitable roles, prepare drafts and review them before applying on the employer’s site.</p>
    <Button onClick={() => navigate('Recommendations')}>Explore recommendations</Button> <Button onClick={() => navigate('Review')}>Open drafts</Button></div></>
}

function Recommendations({ revision, action, busy }: { revision: number; action: Action; busy: boolean }) {
  const resource = useResource<Results<Recommendation> & { scanned: number }>(`${base}/recommendations?limit=100&live_only=true`, revision)
  const [query, setQuery] = useState(''); const [location, setLocation] = useState(''); const [source, setSource] = useState('')
  const [selected, setSelected] = useState<string | null>(null)
  const rows = resource.data?.results || []
  const filtered = rows.filter(r => `${r.title} ${r.company}`.toLowerCase().includes(query.toLowerCase()) &&
    (r.location || '').toLowerCase().includes(location.toLowerCase()) && (r.source || '').toLowerCase().includes(source.toLowerCase()))
  return <><div className="pa-filters"><input aria-label="Search roles" placeholder="Search role or company" value={query} onChange={e => setQuery(e.target.value)} />
    <input aria-label="Filter location" placeholder="Location" value={location} onChange={e => setLocation(e.target.value)} />
    <input aria-label="Filter source" placeholder="Source" value={source} onChange={e => setSource(e.target.value)} /></div>
    <ResourceState {...resource} />{!resource.loading && !filtered.length && <Empty>No verified recommendations match these filters.</Empty>}
    <div className="pa-cards">{filtered.map(r => <article className="pa-panel" key={r.job_id}>
      <div className="pa-card-title"><div><h3>{r.title}</h3><p className="pa-muted">{r.company} · {r.location || 'Location unknown'} · {r.source || 'Unknown source'}</p></div><Pill>{r.score.total}/100</Pill></div>
      <ScoreCard score={r.score} /><div className="pa-actions"><Button onClick={() => setSelected(selected === r.job_id ? null : r.job_id)}>Job details</Button>
        <Button disabled={busy} onClick={() => void action('Draft prepared', () => api.post(`${base}/jobs/${encodeURIComponent(r.job_id)}/prepare`, {}))}>Prepare draft</Button></div>
      {selected === r.job_id && <JobDetails id={r.job_id} revision={revision} />}
    </article>)}</div></>
}
function JobDetails({ id, revision }: { id: string; revision: number }) {
  const r = useResource<{ description?: string; application_url?: string; experience?: number; title: string }>(`${base}/jobs/${encodeURIComponent(id)}/details`, revision)
  const url = r.data?.application_url
  return <div className="pa-detail"><ResourceState {...r} /><h4>Job description</h4><p className="pa-prewrap">{r.data?.description || 'No description recorded.'}</p>
    {url && /^https?:\/\//i.test(url) && <a className="pa-link" href={url} target="_blank" rel="noreferrer">Open employer application ↗</a>}</div>
}

function Review({ revision, action, busy }: { revision: number; action: Action; busy: boolean }) {
  const r = useResource<Results<Preparation>>(`${base}/preparations`, revision)
  const [selected, setSelected] = useState<number | null>(null)
  const [draft, setDraft] = useState(''); const [letter, setLetter] = useState(''); const [answers, setAnswers] = useState('')
  const open = (p: Preparation) => { setSelected(p.id); setDraft(p.resume_draft || ''); setLetter(p.cover_letter || ''); setAnswers(JSON.stringify(p.answers, null, 2)) }
  const save = (id: number) => void action('Draft saved', async () => {
    const parsed: unknown = JSON.parse(answers)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('Answers must be a JSON object')
    const strings = Object.fromEntries(Object.entries(parsed).map(([k, v]) => [k, String(v)]))
    await api.patch(`${base}/preparations/${id}`, { resume_draft: draft, cover_letter: letter, answers: strings })
  })
  return <><ResourceState {...r} />{!r.loading && !r.data?.results.length && <Empty>No application drafts yet. Prepare one from Recommendations.</Empty>}
    {r.data?.results.map(p => <article className="pa-panel" key={p.id}><div className="pa-card-title"><div><h3>{p.job_title || p.job_id}</h3><p className="pa-muted">{p.company} · Draft #{p.id} · {dateText(p.prepared_at)}</p></div><Pill>{p.status.replaceAll('_', ' ')}</Pill></div>
      {p.missing.length > 0 && <p className="pa-error">Missing · {p.missing.join(', ')}</p>}
      <div className="pa-actions"><Button onClick={() => selected === p.id ? setSelected(null) : open(p)}>View draft</Button>
        {p.status !== 'APPROVED' && <Button disabled={busy} onClick={() => void action('Draft refreshed', () => api.post(`${base}/preparations/${p.id}/refresh`))}>Refresh draft</Button>}</div>
      {selected === p.id && <div className="pa-detail"><ScoreCard score={p.score} />
        {p.resume_draft && <Button onClick={() => downloadText(`Resume_Draft_${p.id}.txt`, draft)}><Download size={16} /> Download resume version</Button>}
        <label>Resume text draft<textarea value={draft} readOnly={p.status !== 'READY_FOR_REVIEW'} onChange={e => setDraft(e.target.value)} rows={12} /></label>
        <label>Cover letter<textarea value={letter} readOnly={p.status !== 'READY_FOR_REVIEW'} onChange={e => setLetter(e.target.value)} rows={7} /></label>
        <label>Application answers (JSON)<textarea value={answers} readOnly={p.status !== 'READY_FOR_REVIEW'} onChange={e => setAnswers(e.target.value)} rows={6} /></label>
        {p.status === 'READY_FOR_REVIEW' && <div className="pa-actions"><Button disabled={busy} onClick={() => save(p.id)}>Save edits</Button>
          <Button disabled={busy} onClick={() => { if (window.confirm('Approve the saved draft for review? No application will be submitted.')) void action('Draft approved', () => api.post(`${base}/preparations/${p.id}/approve`)) }}>Approve saved draft</Button></div>}
        {p.score.application_url && /^https?:\/\//i.test(p.score.application_url) && <a className="pa-link" href={p.score.application_url} target="_blank" rel="noreferrer">Open employer page ↗</a>}
      </div>}
    </article>)}</>
}

const detailFields = [
  ['full_name', 'Full name'], ['email', 'Email'], ['phone', 'Phone'], ['college', 'College'], ['cgpa', 'CGPA / 10'],
  ['internship_company', 'Internship company'], ['internship_designation', 'Internship designation'],
  ['internship_start', 'Internship start'], ['internship_end', 'Internship end'], ['expected_salary', 'Expected salary'],
  ['joining_availability', 'Joining availability'], ['work_mode', 'Work mode'], ['relocation_preference', 'Relocation'],
  ['shift_preference', 'Shift preference'], ['internship_preference', 'Internship preference'], ['notice_period', 'Notice period'],
  ['github_url', 'GitHub URL'], ['linkedin_url', 'LinkedIn URL'], ['portfolio_url', 'Portfolio URL'],
] as const
const splitList = (s: string) => s.split(/[,\n]/).map(v => v.trim()).filter(Boolean)
function ProfilePage({ revision, action, busy }: { revision: number; action: Action; busy: boolean }) {
  const r = useResource<{ profile: Profile }>(`/api/profile`, revision)
  return <><ResourceState {...r} />{r.data && <ProfileForm key={JSON.stringify(r.data.profile)} profile={r.data.profile} action={action} busy={busy} />}</>
}
function ProfileForm({ profile, action, busy }: { profile: Profile; action: Action; busy: boolean }) {
  const [fields, setFields] = useState<Record<string, string>>(() => Object.fromEntries(
    [...detailFields.map(([key]) => key), 'degree', 'branch', 'graduation_year', 'experience_months', 'skills',
      'preferred_locations', 'preferred_industries', 'projects', 'resume_paths'].map(key => {
      const value = profile[key]; return [key, Array.isArray(value) ? value.join(key === 'resume_paths' ? '\n' : ', ') : String(value ?? '')]
    })))
  type Skill = { name: string; proficiency: string; evidence?: string | null }
  const [skills, setSkills] = useState<Skill[]>(() => (Array.isArray(profile.skill_details) ? profile.skill_details : []) as Skill[])
  const change = (key: string, value: string) => setFields(f => ({ ...f, [key]: value }))
  const submit = (e: FormEvent) => {
    e.preventDefault()
    void action('Profile saved', async () => {
      const months = Number(fields.experience_months || 0)
      await api.put('/api/profile', { graduation_year: Number(fields.graduation_year), degree: fields.degree, branch: fields.branch,
        experience_months: months, experience_years: months / 12, skills: splitList(fields.skills),
        preferred_locations: splitList(fields.preferred_locations), preferred_industries: splitList(fields.preferred_industries) }, { timeout: 120000 })
      const details: Record<string, unknown> = Object.fromEntries(detailFields.map(([key]) => [key, fields[key] || null]))
      details.cgpa = fields.cgpa ? Number(fields.cgpa) : null
      details.projects = splitList(fields.projects); details.resume_paths = splitList(fields.resume_paths)
      details.skill_details = skills.filter(s => s.name.trim())
      await api.patch(`${base}/profile-details`, details)
    })
  }
  return <form className="pa-panel pa-form" onSubmit={submit}><h3>Candidate profile</h3><p className="pa-muted">Changes are used for matching and draft preparation.</p>
    <div className="pa-fields">{[['degree', 'Degree'], ['branch', 'Branch'], ['graduation_year', 'Graduation year'],
      ['experience_months', 'Experience in months'], ...detailFields].map(([key, label]) => <label key={key}>{label}
      <input value={fields[key] || ''} onChange={e => change(key, e.target.value)} type={['cgpa', 'graduation_year', 'experience_months'].includes(key) ? 'number' : 'text'} step={key === 'cgpa' ? '0.01' : undefined} /></label>)}</div>
    {['skills', 'preferred_locations', 'preferred_industries', 'projects', 'resume_paths'].map(key => <label key={key}>{key.replaceAll('_', ' ')}
      <textarea rows={key === 'resume_paths' ? 3 : 2} value={fields[key] || ''} onChange={e => change(key, e.target.value)} /></label>)}
    <h4>Skill proficiency</h4>{skills.map((skill, index) => <div className="pa-filters" key={index}>
      <input aria-label="Skill name" placeholder="Skill" value={skill.name} onChange={e => setSkills(s => s.map((v, i) => i === index ? { ...v, name: e.target.value } : v))} />
      <select aria-label="Proficiency" value={skill.proficiency} onChange={e => setSkills(s => s.map((v, i) => i === index ? { ...v, proficiency: e.target.value } : v))}>
        {['unknown', 'beginner', 'intermediate', 'advanced'].map(x => <option key={x}>{x}</option>)}</select>
      <input aria-label="Skill evidence" placeholder="Evidence (optional)" value={skill.evidence || ''} onChange={e => setSkills(s => s.map((v, i) => i === index ? { ...v, evidence: e.target.value } : v))} />
      <Button onClick={() => setSkills(s => s.filter((_, i) => i !== index))}>Remove</Button></div>)}
    <Button onClick={() => setSkills(s => [...s, { name: '', proficiency: 'unknown' }])}>Add skill level</Button>
    <div className="pa-actions"><button className="pa-primary" disabled={busy} type="submit">Save profile</button></div></form>
}

function Reports({ revision, action, busy }: { revision: number; action: Action; busy: boolean }) {
  const r = useResource<Results<Report>>(`${base}/reports`, revision)
  const d = useResource<Results<Delivery>>(`${base}/deliveries`, revision)
  const download = (report: Report) => void action('Download started', async () => {
    const response = await api.get<Blob>(report.download_url, { responseType: 'blob', timeout: 120000 })
    const url = URL.createObjectURL(response.data); const a = document.createElement('a')
    a.href = url; a.download = report.filename; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000)
  })
  return <><div className="pa-actions"><Button disabled={busy} onClick={() => void action('Report generated', () => api.post(`${base}/reports`, { period: 'Manual' }, { timeout: 120000 }))}><FileText size={16} /> Generate report now</Button></div>
    <ResourceState {...r} />{!r.loading && !r.data?.results.length && <Empty>No reports generated yet.</Empty>}
    {r.data?.results.map(report => <article className="pa-panel pa-card-title" key={report.id}><div><h3>{report.period} report</h3>
      <p className="pa-muted">{dateText(report.generated_at)} · {d.data?.results.find(x => x.report_id === report.id)?.status || 'Not sent'}</p><p>{report.filename}</p></div>
      <div className="pa-actions"><Button disabled={busy} onClick={() => download(report)}><Download size={16} /> Download</Button>
        <Button disabled={busy} onClick={() => { if (window.confirm('Send this report to the configured report recipient?')) void action('Delivery processed', () => api.post(`${base}/reports/${report.id}/deliver`, {}, { timeout: 120000 })) }}><Send size={16} /> Send report</Button></div></article>)}</>
}
function DeliveryPage({ revision }: { revision: number }) {
  const r = useResource<Results<Delivery>>(`${base}/deliveries`, revision)
  return <><ResourceState {...r} />{!r.loading && !r.data?.results.length && <Empty>No report deliveries recorded.</Empty>}
    {r.data?.results.map(d => <article className="pa-panel pa-card-title" key={d.id}><div><h3>Report #{d.report_id}</h3>
      <p className="pa-muted">{d.recipient || 'Recipient not configured'} · {dateText(d.updated_at)} · {d.attempts} attempts</p>
      {d.error && <p className="pa-error">{d.error}</p>}{d.next_retry_at && <p>Next retry · {dateText(d.next_retry_at)}</p>}</div><Pill>{d.status}</Pill></article>)}</>
}
function TrackerPage({ revision }: { revision: number }) {
  const apps = useResource<Results<Tracker>>('/api/applications', revision)
  const drafts = useResource<Results<Preparation>>(`${base}/preparations`, revision)
  return <><ResourceState {...apps} /><ResourceState {...drafts} /><h3>Application records</h3>
    {!apps.loading && !apps.data?.results.length && <Empty>No tracked applications yet.</Empty>}
    {apps.data?.results.map(a => <article className="pa-panel pa-card-title" key={a.id}><div><h3>{a.job_title}</h3><p className="pa-muted">{a.company_name} · {a.city}</p><p>{a.notes}</p></div><Pill>{a.status === 'APPLIED' ? 'Applied · user recorded' : a.status}</Pill></article>)}
    <h3>Preparation history</h3>{drafts.data?.results.map(p => <article className="pa-panel pa-card-title" key={p.id}><div><h3>{p.job_title || p.job_id}</h3><p className="pa-muted">{p.company} · {dateText(p.prepared_at)}</p></div><Pill>{p.status.replaceAll('_', ' ')}</Pill></article>)}</>
}
function SettingsPage({ revision, action, busy }: { revision: number; action: Action; busy: boolean }) {
  const r = useResource<SettingsData>(`${base}/settings`, revision)
  const sources = useResource<{ sources: { name: string; status: string }[] }>(`${base}/sources`, revision)
  const executions = useResource<Results<{ slot_key: string; task: string; status: string; started_at: string }>>(`${base}/worker/executions?limit=10`, revision)
  return <><ResourceState {...r} />{r.data && <SettingsForm key={JSON.stringify(r.data)} data={r.data} action={action} busy={busy} />}
    <div className="pa-panel"><h3>Source availability</h3><ResourceState {...sources} />{sources.data?.sources.map(s => <div className="pa-line" key={s.name}><span>{s.name}</span><Pill>{s.status.replaceAll('_', ' ')}</Pill></div>)}</div>
    <div className="pa-panel"><h3>Recent worker runs</h3><ResourceState {...executions} />{!executions.loading && !executions.data?.results.length && <p className="pa-muted">No runs recorded.</p>}
      {executions.data?.results.map(x => <div className="pa-line" key={x.slot_key}><span>{x.task} · {dateText(x.started_at)}</span><Pill>{x.status}</Pill></div>)}</div></>
}
function SettingsForm({ data, action, busy }: { data: SettingsData; action: Action; busy: boolean }) {
  const [form, setForm] = useState(data)
  const weightTotal = Object.values(form.weights).reduce((a, b) => a + b, 0)
  const submit = (e: FormEvent) => { e.preventDefault(); void action('Agent settings saved', () => api.put(`${base}/settings`, {
    auto_apply_enabled: form.auto_apply_enabled, daily_target: form.daily_target, discovery_interval_hours: form.discovery_interval_hours, report_recipient: form.report_recipient, weights: form.weights })) }
  return <form className="pa-panel pa-form" onSubmit={submit}><h3>Agent settings</h3><p className="pa-muted">Asia/Kolkata · Reports at 8 AM and 7 PM</p>
    <label className="pa-auto-option"><input type="checkbox" checked={form.auto_apply_enabled} onChange={e => setForm({ ...form, auto_apply_enabled: e.target.checked })} />
      <span>Enable automatic Greenhouse applications</span></label>
    <p className="pa-muted">Every 15 minutes, send your saved resume, name, email and phone to verified eligible Greenhouse forms. Unknown questions and unsupported forms are held for review. Save settings to apply changes.</p>
    <div className="pa-fields"><label>Daily preparation target<input type="number" min="1" max="100" value={form.daily_target} onChange={e => setForm({ ...form, daily_target: Number(e.target.value) })} /></label>
      <label>Discovery interval (hours)<input type="number" min="1" max="24" value={form.discovery_interval_hours} onChange={e => setForm({ ...form, discovery_interval_hours: Number(e.target.value) })} /></label>
      <label>Report recipient<input type="email" placeholder="Defaults to profile email" value={form.report_recipient || ''} onChange={e => setForm({ ...form, report_recipient: e.target.value || null })} /></label></div>
    <h4>Scoring weights · {weightTotal}/100</h4><div className="pa-fields">{Object.entries(form.weights).map(([key, value]) => <label key={key}>{key}<input type="number" min="0" max="100" value={value}
      onChange={e => setForm({ ...form, weights: { ...form.weights, [key]: Number(e.target.value) } })} /></label>)}</div>
    <button className="pa-primary" disabled={busy || weightTotal !== 100} type="submit">Save settings</button></form>
}

export default function PersonalAgent() {
  const [tab, setTab] = useState<Tab>('Overview'); const [revision, setRevision] = useState(0)
  const [busy, setBusy] = useState(false); const [message, setMessage] = useState(''); const [failed, setFailed] = useState(false)
  const action: Action = async (label, fn) => {
    setBusy(true); setMessage(''); setFailed(false)
    try { await fn(); setMessage(label); setRevision(v => v + 1) }
    catch (e) { setFailed(true); setMessage(errorText(e)) }
    finally { setBusy(false) }
  }
  const icons = [Activity, UserRound, BriefcaseBusiness, FileText, Activity, Download, Send, Send, Activity, Settings]
  return <div className="pa-root"><header className="pa-header"><div><span className="pa-eyebrow">CAREERRADAR WORKSPACE</span><h1>Personal Job Agent</h1>
    <p>Manage opportunities, review drafts and track your daily reports.</p></div><Button disabled={busy} onClick={() => setRevision(v => v + 1)}><RefreshCw size={16} /> Refresh</Button></header>
    <nav className="pa-tabs" aria-label="Personal agent sections">{tabs.map((t, i) => { const Icon = icons[i]; return <button key={t} type="button" aria-current={tab === t ? 'page' : undefined} onClick={() => { setTab(t); setMessage('') }}><Icon size={16} />{t}</button> })}</nav>
    {message && <p role="status" className={failed ? 'pa-error' : 'pa-notice'}>{message}</p>}
    {tab === 'Overview' && <Overview revision={revision} navigate={setTab} />}
    {tab === 'Profile' && <ProfilePage revision={revision} action={action} busy={busy} />}
    {tab === 'Recommendations' && <Recommendations revision={revision} action={action} busy={busy} />}
    {tab === 'Review' && <Review revision={revision} action={action} busy={busy} />}
    {tab === 'Tracker' && <TrackerPage revision={revision} />}
    {tab === 'Reports' && <Reports revision={revision} action={action} busy={busy} />}
    {tab === 'Delivery' && <DeliveryPage revision={revision} />}
    {tab === 'Outreach' && <CompanyOutreach />}
    {tab === 'Smart Search' && <SmartSearch />}
    {tab === 'Settings' && <SettingsPage revision={revision} action={action} busy={busy} />}
  </div>
}
