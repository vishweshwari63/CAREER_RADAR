import { useEffect, useState } from 'react'
import api from './services/api'

type Match = { job_id: string; title: string; company: string; location: string; score: number; url: string }
type Run = { at: string; status: string; checked?: number; new_jobs?: number; received?: number }
type Alert = { source: string; sender: string; enabled: number }
type Hint = { url: string; source: string; company: string; title: string; status: string }
type Overview = { new_companies_24h: number; new_jobs_24h: number; verified_in_24h: number; applications: Record<string, number>;
  best_matches: Match[]; source_runs: Record<string, Run | null>; alert_settings: Alert[]; review_hints: Hint[];
  local_candidates: { website: string; name: string; city: string; source: string }[]; followups_due: number;
  preferences: { roles: string[]; locations: string[] }; running: boolean }

function errorText(e: unknown) {
  const err = e as { response?: { data?: { detail?: string } }; message?: string }
  return err.response?.data?.detail || err.message || 'Request failed'
}

function MatchMessages({ id }: { id: string }) {
  const [drafts, setDrafts] = useState<{ connection: string; referral: string } | null>(null)
  const [message, setMessage] = useState('')
  async function load() {
    try { const r = await api.get(`/api/smart-search/messages/${encodeURIComponent(id)}`); setDrafts(r.data) }
    catch (e) { setMessage(errorText(e)) }
  }
  async function copy(text: string) {
    try { await navigator.clipboard.writeText(text); setMessage('Copied') } catch { setMessage('Select and copy the text below.') }
  }
  return <><button className="pa-button" onClick={() => void load()}>Prepare outreach messages</button>
    {drafts && <><label>Connection message<textarea rows={3} readOnly value={drafts.connection} /></label>
      <button className="pa-button" onClick={() => void copy(drafts.connection)}>Copy connection</button>
      <label>Referral request<textarea rows={4} readOnly value={drafts.referral} /></label>
      <button className="pa-button" onClick={() => void copy(drafts.referral)}>Copy referral</button></>}
    {message && <p role="status">{message}</p>}</>
}

function AlertForm({ source, current, refresh }: { source: string; current?: Alert; refresh: () => Promise<void> }) {
  const [sender, setSender] = useState(current?.sender || '')
  const [enabled, setEnabled] = useState(!!current?.enabled)
  const [message, setMessage] = useState('')
  async function save() {
    if (enabled && !window.confirm(`Allow CareerRadar to read Gmail alerts from ${sender} every 3 hours?`)) return
    try { await api.put(`/api/smart-search/alerts/${source}`, { sender, enabled, confirmed: enabled }); await refresh(); setMessage('Saved') }
    catch (e) { setMessage(errorText(e)) }
  }
  return <div className="pa-panel pa-form"><h4>{source} alerts</h4>
    <label>Exact Gmail sender<input type="email" value={sender} placeholder={`alerts@${source.toLowerCase()}.com`} onChange={e => setSender(e.target.value)} /></label>
    <label><input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} /> Read alerts from this sender</label>
    <button className="pa-button" onClick={() => void save()}>Save alert setting</button>{message && <p role="status">{message}</p>}</div>
}

export default function SmartSearch() {
  const [data, setData] = useState<Overview | null>(null)
  const [roles, setRoles] = useState(''); const [locations, setLocations] = useState('')
  const [company, setCompany] = useState(''); const [board, setBoard] = useState('')
  const [message, setMessage] = useState('')
  async function refresh() {
    const r = await api.get<Overview>('/api/smart-search', { timeout: 60000 })
    setData(r.data); setRoles(r.data.preferences.roles.join('\n')); setLocations(r.data.preferences.locations.join('\n'))
  }
  useEffect(() => { void refresh().catch(e => setMessage(errorText(e))) }, [])
  useEffect(() => {
    if (!data?.running) return
    const timer = window.setInterval(() => { void refresh().catch(e => setMessage(errorText(e))) }, 15000)
    return () => window.clearInterval(timer)
  }, [data?.running])
  async function action(fn: () => Promise<unknown>, success: string) {
    try { await fn(); setMessage(success); await refresh() } catch (e) { setMessage(errorText(e)) }
  }
  const lines = (s: string) => s.split('\n').map(v => v.trim()).filter(Boolean)
  return <><section className="pa-panel"><h3>Daily search dashboard</h3>
    <p>Public employer boards are checked in small batches every 15 minutes. Company discovery runs every 6 hours.</p>
    <button className="pa-primary" disabled={data?.running} onClick={() => void action(() => api.post('/api/smart-search/run'), 'Search started')}>{data?.running ? 'Search running' : 'Run search now'}</button>{' '}
    <button className="pa-button" onClick={() => void refresh().catch(e => setMessage(errorText(e)))}>Refresh</button>
    {message && <p role="status">{message}</p>}</section>
    {data && <><div className="pa-metrics"><div><small>Companies discovered in 24h</small><strong>{data.new_companies_24h}</strong></div>
      <div><small>Jobs discovered in 24h</small><strong>{data.new_jobs_24h}</strong></div><div><small>Verified in 24h</small><strong>{data.verified_in_24h}</strong></div></div>
      <section className="pa-panel"><h3>Application tracking</h3><div className="pa-score-grid">{Object.entries(data.applications).map(([status, count]) => <p key={status}>{status.replaceAll('_', ' ')} · {count}</p>)}</div></section>
      <p>Follow-ups due · {data.followups_due}</p>
      <section className="pa-panel"><h3>Best matches</h3>{!data.best_matches.length && <p>No matching verified roles recorded yet.</p>}
        {data.best_matches.map(j => <article className="pa-panel pa-form" key={j.job_id}><h4>{j.title} · {j.company}</h4><p>{j.location} · {j.score}/100</p>
          {j.url && <a href={j.url} target="_blank" rel="noreferrer">Open job</a>}<MatchMessages id={j.job_id} /></article>)}</section>
      <section className="pa-panel"><h3>Source activity</h3>{Object.entries(data.source_runs).map(([name, run]) => <div className="pa-line" key={name}>
        <span>{name.replaceAll('_', ' ')}</span><span>{run ? `${run.status} · ${new Date(run.at).toLocaleString()}` : 'No run recorded'}</span></div>)}
        <p className="pa-muted">Remotive can delay listings by 24 hours. LinkedIn uses the existing alert worker. Portal alerts require your permission below.</p>
        <p className="pa-muted">Local company discovery uses <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© OpenStreetMap contributors</a>.</p></section>
      <section className="pa-panel pa-form"><h3>Search preferences</h3><label>Job titles, one per line<textarea rows={8} value={roles} onChange={e => setRoles(e.target.value)} /></label>
        <label>Locations, one per line<textarea rows={6} value={locations} onChange={e => setLocations(e.target.value)} /></label>
        <button className="pa-primary" onClick={() => void action(() => api.put('/api/smart-search/preferences', { roles: lines(roles), locations: lines(locations) }), 'Preferences saved')}>Save preferences</button></section>
      <section className="pa-panel"><h3>Job portal alerts</h3><p>Enter the sender address from a job alert you receive. Only enabled senders are checked.</p>
        {['Wellfound', 'Naukri', 'Internshala'].map(s => <AlertForm key={`${s}-${data.alert_settings.find(a => a.source === s)?.enabled || 0}`} source={s} current={data.alert_settings.find(a => a.source === s)} refresh={refresh} />)}
        {data.review_hints.map(h => <p key={h.url}><a href={h.url} target="_blank" rel="noreferrer">{h.source} · {h.title}</a> · {h.status}</p>)}</section>
      <section className="pa-panel"><h3>Company websites needing review</h3>{!data.local_candidates.length && <p>No websites pending review.</p>}
        {data.local_candidates.map(c => <p key={c.website}><a href={c.website} target="_blank" rel="noreferrer">{c.name}</a> · {c.city} · <a href={c.source} target="_blank" rel="noreferrer">Map source</a></p>)}</section>
      <section className="pa-panel pa-form"><h3>Add an employer board</h3><label>Company name<input value={company} onChange={e => setCompany(e.target.value)} /></label>
        <label>Greenhouse, Lever or Workday board URL<input type="url" value={board} onChange={e => setBoard(e.target.value)} /></label>
        <button className="pa-button" onClick={() => void action(() => api.post('/api/smart-search/boards', { company, url: board }), 'Board registration checked')}>Add board</button></section></>}
  </>
}
