import { useCallback, useEffect, useState } from 'react'
import { motion } from 'motion/react'
import {
  AlertCircle,
  AlertTriangle,
  Bookmark,
  BookmarkCheck,
  BriefcaseBusiness,
  Building2,
  CheckCircle2,
  Clock3,
  ExternalLink,
  Link2,
  Mail,
  MapPin,
  PlusCircle,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-react'

import {
  applyLinkedInOpportunity,
  fetchGmailOAuthStatus,
  fetchLinkedInLiveStatus,
  refreshLinkedInLive,
  type LinkedInLiveStatus,
  fetchLinkedInOpportunities,
  parseJobAlertEmail,
  saveLinkedInOpportunity,
  submitLinkedInPost,
  syncGmailAlerts,
} from './services/api'
import { VerificationBadge } from './components/VerificationBadge'
import type { GmailOAuthStatus, LinkedInOpportunity } from './types'

type TabId =
  | 'new'
  | 'fresher'
  | 'internship'
  | 'needs_verification'
  | 'expired'
  | 'saved'
  | 'applied'
  | 'all'

type IngestMode = 'post' | 'email'

function formatLabel(value?: string | null) {
  if (!value) return 'Unknown'
  return value
    .toLowerCase()
    .replaceAll('_', ' ')
    .replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function getValidUrl(url?: string | null): string | null {
  if (!url) return null
  const trimmed = url.trim()
  if (!trimmed || !/^https?:\/\//i.test(trimmed)) return null
  return trimmed
}

export default function LinkedInOpportunitiesExplorer() {
  const [liveStatus, setLiveStatus] = useState<LinkedInLiveStatus | null>(null)
  const [liveError, setLiveError] = useState('')
  const [items, setItems] = useState<LinkedInOpportunity[]>([])
  const [tableReady, setTableReady] = useState(true)
  const [migrationHint, setMigrationHint] = useState('')
  const [tabCounts, setTabCounts] = useState({
    all: 0,
    new: 0,
    fresher: 0,
    internship: 0,
    needs_verification: 0,
    expired: 0,
    saved: 0,
    applied: 0,
  })
  const [activeTab, setActiveTab] = useState<TabId>('new')
  const [search, setSearch] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [banner, setBanner] = useState('')

  const [gmailStatus, setGmailStatus] = useState<GmailOAuthStatus | null>(null)
  const [syncingGmail, setSyncingGmail] = useState(false)

  const [showCollector, setShowCollector] = useState(false)
  const [ingestMode, setIngestMode] = useState<IngestMode>('post')
  const [postUrl, setPostUrl] = useState('')
  const [postText, setPostText] = useState('')
  const [careerPageUrl, setCareerPageUrl] = useState('')
  const [emailSubject, setEmailSubject] = useState('')
  const [emailBody, setEmailBody] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const loadData = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [oppRes, gmailRes] = await Promise.all([
        fetchLinkedInOpportunities({
          tab: activeTab,
          live_only: true,
          search: search.trim() || undefined,
          limit: 50,
          offset: 0,
        }),
        fetchGmailOAuthStatus().catch(() => null),
      ])
      setTableReady(oppRes.table_ready)
      setMigrationHint(oppRes.migration_required || '')
      setTabCounts(oppRes.tab_counts)
      setItems(oppRes.results)
      if (gmailRes) {
        setGmailStatus(gmailRes)
      }
    } catch {
      setError('Unable to load LinkedIn intelligence opportunities.')
    } finally {
      setLoading(false)
    }
  }, [activeTab, search])

  const refreshLive = useCallback(async (force = false) => {
    try {
      const status = await refreshLinkedInLive(force)
      setLiveError('')
      setLiveStatus(status)
    } catch {
      setLiveStatus(null)
      setLiveError('Live verification is unavailable. No unverified listings are shown.')
    }
  }, [])

  useEffect(() => {
    const initial = setTimeout(() => void refreshLive(), 0)
    const timer = setInterval(() => void refreshLive(), 300000)
    return () => { clearTimeout(initial); clearInterval(timer) }
  }, [refreshLive])

  useEffect(() => {
    if (!liveStatus?.refreshing) return
    const timer = setInterval(() => {
      fetchLinkedInLiveStatus().then(setLiveStatus).catch(() => {
        setLiveStatus(null)
        setLiveError('Live verification status could not be retrieved.')
      })
    }, 3000)
    return () => clearInterval(timer)
  }, [liveStatus?.refreshing])

  useEffect(() => {
    const timer = setTimeout(() => void loadData(), 200)
    return () => clearTimeout(timer)
  }, [loadData, liveStatus?.checked_at, liveStatus?.fresh])

  const handleSubmitPost = async (event: React.FormEvent) => {
    event.preventDefault()
    setSubmitting(true)
    setError('')
    try {
      const res = await submitLinkedInPost({
        post_url: postUrl.trim() || undefined,
        post_text: postText.trim() || undefined,
        career_page_url: careerPageUrl.trim() || undefined,
      })
      setBanner(
        res.duplicate_detected
          ? `Already tracked: "${res.opportunity.job_title}".`
          : `Collected & classified "${res.opportunity.job_title}" (${formatLabel(res.opportunity.classification)}).`,
      )
      setPostUrl('')
      setPostText('')
      setCareerPageUrl('')
      setShowCollector(false)
      await loadData()
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        'Could not process LinkedIn post submission.'
      setError(msg)
    } finally {
      setSubmitting(false)
    }
  }

  const handleParseEmail = async (event: React.FormEvent) => {
    event.preventDefault()
    setSubmitting(true)
    setError('')
    try {
      const isHtml = emailBody.includes('<a ') || emailBody.includes('<html')
      const res = await parseJobAlertEmail({
        subject: emailSubject.trim() || undefined,
        plain_text: isHtml ? undefined : emailBody,
        html_body: isHtml ? emailBody : undefined,
      })
      setBanner(
        `Parsed ${res.parsed_candidates} email alert candidate(s): ${res.created_count} added, ${res.duplicate_count} duplicate(s).`,
      )
      setEmailSubject('')
      setEmailBody('')
      setShowCollector(false)
      await loadData()
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        'Could not parse email notification.'
      setError(msg)
    } finally {
      setSubmitting(false)
    }
  }

  const handleGmailSync = async () => {
    setSyncingGmail(true)
    setError('')
    try {
      const res = await syncGmailAlerts({ max_results: 15 })
      setBanner(
        `Gmail sync complete: ${res.fetched_candidates} alert item(s) inspected, ${res.created_count} added.`,
      )
      await loadData()
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        'Gmail API OAuth sync failed.'
      setError(msg)
    } finally {
      setSyncingGmail(false)
    }
  }

  const handleSave = async (opp: LinkedInOpportunity) => {
    try {
      const res = await saveLinkedInOpportunity(opp.id)
      setItems((prev) => prev.map((item) => (item.id === opp.id ? res.opportunity : item)))
      setBanner(
        res.opportunity.user_status === 'SAVED'
          ? `Saved "${opp.job_title}".`
          : `Removed "${opp.job_title}" from Saved.`,
      )
      await loadData()
    } catch {
      setError('Could not update saved state.')
    }
  }

  const handleApply = async (opp: LinkedInOpportunity) => {
    const targetUrl = getValidUrl(opp.application_url) || getValidUrl(opp.source_url)
    if (targetUrl) {
      window.open(targetUrl, '_blank', 'noopener,noreferrer')
    }
    try {
      const res = await applyLinkedInOpportunity(opp.id)
      setItems((prev) => prev.map((item) => (item.id === opp.id ? res.opportunity : item)))
      setBanner(`Marked "${opp.job_title}" as Applied.`)
      await loadData()
    } catch {
      setError('Could not record applied status.')
    }
  }

  const tabs: Array<{ id: TabId; label: string; count: number }> = [
    { id: 'new', label: 'New opportunities', count: tabCounts.new },
    { id: 'fresher', label: 'Fresher jobs', count: tabCounts.fresher },
    { id: 'internship', label: 'Internships', count: tabCounts.internship },
    { id: 'saved', label: 'Saved', count: tabCounts.saved },
    { id: 'applied', label: 'Applied', count: tabCounts.applied },
    { id: 'all', label: 'All', count: tabCounts.all },
  ]

  return (
    <div className="explorer-page">
      <motion.div
        className="explorer-heading"
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.3 }}
      >
        <div>
          <span className="section-kicker">
            <Sparkles size={14} /> AUTHORIZED JOB INTELLIGENCE
          </span>
          <h2>LinkedIn Opportunities</h2>
          <p>
            Ingest authorized Gmail job alerts, public post URLs, or pasted hiring posts — evaluated for 2026 B.E. CSE eligibility and employer verification.
          </p>
        </div>

        <div className="linkedin-header-actions">
          <button
            type="button"
            className="refresh-button"
            onClick={handleGmailSync}
            disabled={syncingGmail}
            title={
              gmailStatus?.ready
                ? 'Sync LinkedIn alerts via authorized Gmail API'
                : 'Configure Gmail OAuth credentials to enable sync'
            }
          >
            <Mail size={15} />
            {syncingGmail ? 'Syncing Gmail...' : 'Sync Gmail Alerts'}
          </button>

          <button
            type="button"
            className="primary-button"
            onClick={() => setShowCollector((v) => !v)}
          >
            <PlusCircle size={15} />
            {showCollector ? 'Close Intake' : 'Add Post / Email'}
          </button>
        </div>
      </motion.div>

      <div className="explorer-banner" role="status">
        <span>{liveError || (liveStatus?.refreshing ? 'Checking current employer listings…' :
          liveStatus?.error ? 'Live checks failed. No unverified listings are shown.' :
          liveStatus?.fresh && liveStatus.checked_at ? `Live employer checks completed ${new Date(liveStatus.checked_at).toLocaleString()}. Duplicates hidden.` :
          'Waiting for live employer verification. Unverified listings are hidden.')}</span>
        <button type="button" disabled={!!liveStatus?.refreshing} onClick={() => void refreshLive(true)}>Refresh live</button>
      </div>

      {!tableReady && (
        <div className="explorer-error">
          <AlertCircle size={18} />
          <span>
            Database table <code>linkedin_opportunities</code> is not initialized yet. Run{' '}
            <code>{migrationHint || 'python migrate_linkedin_opportunities.py'}</code> to enable persistence.
          </span>
        </div>
      )}

      {banner && (
        <div className="explorer-banner">
          <span>{banner}</span>
          <button type="button" onClick={() => setBanner('')} aria-label="Dismiss banner">
            <X size={15} />
          </button>
        </div>
      )}

      {error && (
        <div className="explorer-error">
          <AlertCircle size={18} />
          <span>{error}</span>
          <button type="button" onClick={() => setError('')}>Dismiss</button>
        </div>
      )}

      {showCollector && (
        <section className="explorer-filter-panel linkedin-intake-panel">
          <div className="filter-heading">
            <div className="quick-track-bar" style={{ marginBottom: 0 }}>
              <button
                type="button"
                className={`quick-track-pill ${ingestMode === 'post' ? 'active' : ''}`}
                onClick={() => setIngestMode('post')}
              >
                Post URL / Text / Career Link
              </button>
              <button
                type="button"
                className={`quick-track-pill ${ingestMode === 'email' ? 'active' : ''}`}
                onClick={() => setIngestMode('email')}
              >
                Job-Alert Email Parser
              </button>
            </div>
            <span className="settings-pill">
              Gmail OAuth: {gmailStatus?.ready ? 'Configured' : 'Not connected'}
            </span>
          </div>

          {ingestMode === 'post' ? (
            <form onSubmit={handleSubmitPost} className="linkedin-intake-form">
              <div className="filter-grid">
                <label className="filter-field">
                  <span>LinkedIn Post URL (optional)</span>
                  <input
                    className="filter-input"
                    value={postUrl}
                    onChange={(e) => setPostUrl(e.target.value)}
                    placeholder="https://www.linkedin.com/posts/..."
                  />
                </label>

                <label className="filter-field">
                  <span>Company Career / Application URL (optional)</span>
                  <input
                    className="filter-input"
                    value={careerPageUrl}
                    onChange={(e) => setCareerPageUrl(e.target.value)}
                    placeholder="https://company.com/careers/..."
                  />
                </label>
              </div>

              <label className="filter-field" style={{ marginTop: 12 }}>
                <span>Paste LinkedIn Post Text</span>
                <textarea
                  className="linkedin-textarea"
                  rows={5}
                  value={postText}
                  onChange={(e) => setPostText(e.target.value)}
                  placeholder="Paste the hiring post text here (company, role, location, batch eligibility, skills, apply link)..."
                />
              </label>

              <div className="linkedin-form-footer">
                <button type="submit" className="primary-button" disabled={submitting}>
                  {submitting ? 'Extracting & Validating...' : 'Extract & Validate Opportunity'}
                </button>
              </div>
            </form>
          ) : (
            <form onSubmit={handleParseEmail} className="linkedin-intake-form">
              <label className="filter-field">
                <span>Email Subject</span>
                <input
                  className="filter-input"
                  value={emailSubject}
                  onChange={(e) => setEmailSubject(e.target.value)}
                  placeholder="3 new jobs matching 'Software Engineer Fresher' in Chennai"
                />
              </label>

              <label className="filter-field" style={{ marginTop: 12 }}>
                <span>Email Notification Body (Plain Text or HTML)</span>
                <textarea
                  className="linkedin-textarea"
                  rows={6}
                  value={emailBody}
                  onChange={(e) => setEmailBody(e.target.value)}
                  placeholder="Paste the LinkedIn job alert email body here..."
                />
              </label>

              <div className="linkedin-form-footer">
                <button type="submit" className="primary-button" disabled={submitting}>
                  {submitting ? 'Parsing Email...' : 'Parse & Classify Alerts'}
                </button>
              </div>
            </form>
          )}
        </section>
      )}

      {/* Phase 5 category tabs */}
      <div className="quick-track-bar" role="tablist" aria-label="LinkedIn opportunity categories">
        {tabs.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={activeTab === tab.id}
            className={`quick-track-pill ${activeTab === tab.id ? 'active' : ''}`}
            onClick={() => setActiveTab(tab.id)}
          >
            {tab.label} ({tab.count})
          </button>
        ))}
      </div>

      {/* Search bar */}
      <section className="explorer-search-panel">
        <div className="explorer-search">
          <Search size={19} />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search role, company, location, or post text..."
          />
          {search && (
            <button type="button" onClick={() => setSearch('')} aria-label="Clear search">
              <X size={16} />
            </button>
          )}
        </div>
      </section>

      {loading ? (
        <div className="explorer-state">
          <RefreshCw className="spin" size={24} />
          <p>Loading LinkedIn opportunities...</p>
        </div>
      ) : !liveStatus?.fresh || liveError || items.length === 0 ? (
        <div className="explorer-state">
          <BriefcaseBusiness size={34} />
          <h3>No LinkedIn opportunities in this view</h3>
          <p>Only listings with a recent successful employer-page check appear here. Add an authorized alert or post, then refresh live.</p>
        </div>
      ) : (
        <div className="job-card-list">
          {items.map((opp) => {
            const postHref = getValidUrl(opp.source_url)
            const applyHref = getValidUrl(opp.resolved_application_url || opp.application_url) || getValidUrl(opp.career_page_url)
            const canApply =
              Boolean(applyHref) &&
              !opp.is_expired &&
              opp.has_valid_application_destination !== false &&
              !['EXPIRED', 'CLOSED', 'INVALID_URL', 'ACCESS_RESTRICTED'].includes(
                (opp.verification_status || '').toUpperCase(),
              )

            return (
              <article key={opp.id} className="explorer-job-card">
                <div className="job-card-top">
                  <div className="job-company-icon">
                    <BriefcaseBusiness size={20} />
                  </div>

                  <div className="job-main-info">
                    <h3>{opp.job_title}</h3>
                    <div className="job-company-name">
                      <Building2 size={14} />
                      {opp.company_name || 'Company not specified'}
                      {opp.location && (
                        <span className="job-city-tag">
                          <MapPin size={12} /> {opp.location}
                        </span>
                      )}
                    </div>
                  </div>

                  <span className="job-record-id">
                    {formatLabel(opp.collection_source)}
                  </span>
                </div>

                <div className="job-card-badges">
                  <span className="type-badge">{formatLabel(opp.classification)}</span>
                  <VerificationBadge status={opp.verification_status} size="sm" />
                  {opp.source_category && (
                    <span className="review-badge">
                      {formatLabel(opp.source_category)}
                    </span>
                  )}
                  {opp.application_availability && (
                    <span className="review-badge">
                      {formatLabel(opp.application_availability)}
                    </span>
                  )}
                  {typeof opp.verification_confidence === 'number' && (
                    <span className="shortlist-badge">
                      Confidence: {opp.verification_confidence}%
                    </span>
                  )}
                  {opp.experience_requirement && (
                    <span className="review-badge">Exp: {opp.experience_requirement}</span>
                  )}
                  {opp.graduation_year_eligibility && (
                    <span className="review-badge">Batch: {opp.graduation_year_eligibility}</span>
                  )}
                  {opp.salary && <span className="shortlist-badge">{opp.salary}</span>}
                  {opp.is_duplicate_of_existing && (
                    <span className="company-badge status-neutral">
                      Duplicate of {opp.duplicate_job_record_id}
                    </span>
                  )}
                </div>

                {opp.eligibility_reason && (
                  <p className="job-description">
                    <strong>Eligibility ({opp.eligibility_match_score}% match):</strong>{' '}
                    {opp.eligibility_reason}
                  </p>
                )}

                {opp.suspicious_flags?.length > 0 && (
                  <div className="company-missing-career-note">
                    <AlertTriangle size={15} />
                    <span>Suspicious indicators: {opp.suspicious_flags.join(' · ')}</span>
                  </div>
                )}

                {opp.required_skills?.length > 0 && (
                  <div className="job-skills">
                    {opp.required_skills.slice(0, 8).map((skill) => (
                      <span key={skill}>{skill}</span>
                    ))}
                  </div>
                )}

                <div className="linkedin-links-bar">
                  {postHref ? (
                    <a
                      href={postHref}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="company-external-link"
                    >
                      <Link2 size={13} /> Original LinkedIn Post <ExternalLink size={12} />
                    </a>
                  ) : (
                    <span className="company-link-missing">No post URL provided</span>
                  )}

                  {applyHref ? (
                    <a
                      href={applyHref}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="company-external-link"
                    >
                      <ExternalLink size={13} /> Application Link ({formatLabel(opp.application_link_status)})
                    </a>
                  ) : (
                    <span className="company-career-missing">No external application URL</span>
                  )}
                </div>

                <div className="job-card-footer">
                  <div className="job-source-status">
                    {opp.employer_verified ? (
                      <>
                        <ShieldCheck size={15} /> Verified employer match
                      </>
                    ) : (
                      <>
                        <Clock3 size={15} /> Employer unverified
                      </>
                    )}
                    {opp.live_checked_at && ` · Checked ${new Date(opp.live_checked_at).toLocaleTimeString()}`}
                    {opp.deadline ? ` · Deadline: ${opp.deadline}` : ''}
                  </div>

                  <div className="job-card-actions">
                    <button
                      type="button"
                      className={`action-save-button ${opp.user_status === 'SAVED' ? 'is-saved' : ''}`}
                      onClick={() => handleSave(opp)}
                    >
                      {opp.user_status === 'SAVED' ? (
                        <>
                          <BookmarkCheck size={14} /> Saved
                        </>
                      ) : (
                        <>
                          <Bookmark size={14} /> Save
                        </>
                      )}
                    </button>

                    {canApply ? (
                      <button
                        type="button"
                        className={`action-apply-button ${opp.user_status === 'APPLIED' ? 'is-applied' : ''}`}
                        onClick={() => handleApply(opp)}
                      >
                        {opp.user_status === 'APPLIED' ? (
                          <>
                            <CheckCircle2 size={14} /> Applied
                          </>
                        ) : (
                          <>
                            <Send size={14} /> Apply
                          </>
                        )}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="action-apply-disabled"
                        disabled
                        title="No valid direct application destination available"
                      >
                        Apply Unavailable
                      </button>
                    )}
                  </div>
                </div>
              </article>
            )
          })}
        </div>
      )}
    </div>
  )
}
