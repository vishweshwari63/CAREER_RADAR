import { useEffect, useState } from 'react'
import api from './services/api'

type Draft = { id: number; company: string; title: string; job_url: string; recipient: string; contact_source: string; subject: string; body: string; status: string; follow_subject?: string; follow_body?: string; follow_sent_at?: string; sent_at?: string; error?: string }

function detail(error: unknown) {
  const e = error as { response?: { data?: { detail?: string } }; message?: string }
  return e.response?.data?.detail || e.message || 'Request failed'
}

function DraftCard({ draft, reload }: { draft: Draft; reload: () => Promise<void> }) {
  const follow = draft.status === 'SENT' && !!draft.follow_body && !draft.follow_sent_at
  const editable = draft.status === 'DRAFT' || follow
  const [subject, setSubject] = useState(follow ? draft.follow_subject || '' : draft.subject)
  const [body, setBody] = useState(follow ? draft.follow_body || '' : draft.body)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function save() {
    await api.put(`/api/company-outreach/${draft.id}`, { subject, body, followup: follow })
  }
  async function act(send: boolean) {
    if (send && !window.confirm(`Send ${follow ? 'follow-up' : 'application with your saved resume'} to ${draft.recipient}?`)) return
    setBusy(true); setError('')
    try {
      await save()
      if (send) await api.post(`/api/company-outreach/${draft.id}/send`, { confirmed: true, followup: follow }, { timeout: 60000 })
      await reload()
    } catch (e) { setError(detail(e)); await reload() }
    finally { setBusy(false) }
  }
  async function reportBounce() {
    if (!window.confirm(`Block ${draft.recipient} after a delivery failure?`)) return
    setBusy(true); setError('')
    try { await api.post(`/api/company-outreach/${draft.id}/bounce`, { confirmed: true }); await reload() }
    catch (e) { setError(detail(e)) }
    finally { setBusy(false) }
  }
  return <article className="pa-panel pa-form">
    <h3>{draft.title} · {draft.company}</h3>
    <p><strong>To</strong> {draft.recipient} · <strong>Status</strong> {draft.status.replaceAll('_', ' ')}</p>
    <p><a href={draft.job_url} target="_blank" rel="noreferrer">Job listing</a> · <a href={draft.contact_source} target="_blank" rel="noreferrer">Contact source</a></p>
    {draft.error && <p className="pa-error">{draft.error}</p>}
    {draft.follow_sent_at && <p>Follow-up sent.</p>}
    {follow && <p>Follow-up draft · Check the Gmail conversation before sending.</p>}
    {editable && <><label>Subject<input value={subject} onChange={e => setSubject(e.target.value)} /></label>
      <label>Message<textarea rows={9} value={body} onChange={e => setBody(e.target.value)} /></label>
      {!follow && <p className="pa-muted">Your saved PDF resume will be attached when you send.</p>}
      <div><button type="button" className="pa-button" disabled={busy || !subject.trim() || !body.trim()} onClick={() => void act(false)}>Save draft</button>{' '}
        <button type="button" className="pa-primary" disabled={busy || !subject.trim() || !body.trim()} onClick={() => void act(true)}>{follow ? 'Send follow-up' : 'Send application'}</button></div></>}
    {draft.status !== 'BOUNCED' && <button className="pa-button" disabled={busy} onClick={() => void reportBounce()}>Mark address as bounced</button>}
    {error && <p className="pa-error" role="alert">{error}</p>}
  </article>
}

export default function CompanyOutreach() {
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [auto, setAuto] = useState(false)
  async function reload() {
    const res = await api.get<{ results: Draft[]; auto_enabled: boolean }>('/api/company-outreach')
    setDrafts(res.data.results)
    setAuto(res.data.auto_enabled)
  }
  useEffect(() => { void reload().catch(e => setMessage(detail(e))) }, [])
  async function toggleAuto() {
    const enabled = !auto
    if (enabled && !window.confirm('Enable automatic sending of applications with your saved PDF resume to published hiring addresses and one follow-up after 7 days if there is no reply? Up to 5 emails per UTC day, including pending drafts.')) return
    setBusy(true); setMessage('')
    try {
      await api.put('/api/company-outreach/settings/auto-send', { enabled, confirmed: enabled })
      await reload()
      setMessage(enabled ? 'Automatic email sending enabled.' : 'Automatic email sending disabled.')
    } catch (e) { setMessage(detail(e)) }
    finally { setBusy(false) }
  }
  async function prepare() {
    setBusy(true); setMessage('')
    try {
      const res = await api.post('/api/company-outreach/prepare', {}, { timeout: 180000 })
      setMessage(res.data.reason || `Checked ${res.data.checked} jobs and prepared ${res.data.prepared} drafts.`)
      await reload()
    } catch (e) { setMessage(detail(e)) }
    finally { setBusy(false) }
  }
  return <><section className="pa-panel"><h3>Company email applications</h3>
    <p>CareerRadar searches public company pages for application contacts and prepares drafts every three hours while the backend runs. Follow-up drafts appear after seven days.</p>
    <p>Automatic email sending is {auto ? 'enabled' : 'disabled'}. When enabled, CareerRadar can send up to 5 emails per UTC day to published hiring addresses, including one follow-up if the conversation has no reply.</p>
    <button type="button" className="pa-button" disabled={busy} onClick={() => void toggleAuto()}>{auto ? 'Disable automatic sending' : 'Enable automatic sending'}</button>{' '}
    <button type="button" className="pa-primary" disabled={busy} onClick={() => void prepare()}>{busy ? 'Searching company pages…' : 'Find contacts and prepare drafts'}</button>
    {message && <p role="status">{message}</p>}</section>
    {!drafts.length && <p className="pa-muted">No email drafts yet. Some companies accept applications only through their website.</p>}
    {drafts.map(d => <DraftCard key={`${d.id}-${d.status}-${d.follow_body ? 'follow' : 'initial'}`} draft={d} reload={reload} />)}</>
}
