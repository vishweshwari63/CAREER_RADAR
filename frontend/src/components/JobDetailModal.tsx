import { useEffect, useState } from 'react'
import { motion } from 'motion/react'
import {
  Bookmark,
  BookmarkCheck,
  Building2,
  CheckCircle2,
  Clock,
  ExternalLink,
  MapPin,
  RefreshCw,
  Send,
  ShieldCheck,
  X,
} from 'lucide-react'
import type { Job } from '../types'
import api, { verifyJobRecord } from '../services/api'
import { VerificationBadge } from './VerificationBadge'

interface JobDetailModalProps {
  job: Job | null
  loading: boolean
  onClose: () => void
  formatLabel: (value?: string | null) => string
  applicationStatus?: string | null
  onSaveJob?: (job: Job) => void
  onApplyJob?: (job: Job) => void
  onJobVerified?: (updated: Job) => void
}

export default function JobDetailModal({
  job,
  loading,
  onClose,
  formatLabel,
  applicationStatus,
  onSaveJob,
  onApplyJob,
  onJobVerified,
}: JobDetailModalProps) {
  const isOpen = Boolean(job || loading)
  const [verifying, setVerifying] = useState(false)
  const [match, setMatch] = useState<{ total: number; category: string; points: Record<string, number>; weights: Record<string, number>; notes: string[] } | null>(null)
  const [scoreError, setScoreError] = useState('')
  const recordId = job?.record_id
  useEffect(() => {
    let active = true
    setMatch(null); setScoreError('')
    if (recordId) api.post(`/api/personal-agent/jobs/${encodeURIComponent(recordId)}/score`, {})
      .then(r => { if (active) setMatch(r.data) })
      .catch(() => { if (active) setScoreError('Match score unavailable') })
    return () => { active = false }
  }, [recordId])

  useEffect(() => {
    if (!isOpen) return

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose()
      }
    }

    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    window.addEventListener('keydown', handleKeyDown)

    return () => {
      document.body.style.overflow = previousOverflow
      window.removeEventListener('keydown', handleKeyDown)
    }
  }, [isOpen, onClose])

  if (!isOpen) return null

  const combinedSkills = job
    ? [...new Set([...(job.skills || []), ...(job.technologies || [])])]
    : []

  return (
    <div
      className="job-modal-backdrop"
      onClick={onClose}
      role="presentation"
    >
      <motion.div
        className="job-detail-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="job-detail-modal-title"
        initial={{ opacity: 0, y: 16, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.2, ease: 'easeOut' }}
        onClick={event => event.stopPropagation()}
      >
        <button
          type="button"
          className="modal-close"
          onClick={onClose}
          aria-label="Close details"
        >
          <X size={20} />
        </button>

        {loading ? (
          <div className="explorer-state">
            <RefreshCw className="spin" size={25} />
            <p>Loading details...</p>
          </div>
        ) : job && (
          <>
            <span className="section-kicker">JOB RECORD DETAILS</span>

            <h2 id="job-detail-modal-title">{job.job_title}</h2>

            <p className="modal-company">
              <Building2 size={16} />
              {job.company || 'Company unavailable'}
              {job.city && (
                <span className="modal-city">
                  <MapPin size={14} /> {job.city}
                </span>
              )}
            </p>

            {match && <section className="pa-panel"><h3>Resume match · {match.total}/100</h3>
              <p>{match.category}</p><div className="pa-score-grid">{Object.entries(match.points).map(([key, value]) =>
                <span key={key}>{key} {value}/{match.weights[key]}</span>)}</div>
              {match.notes.map(note => <p className="pa-muted" key={note}>{note}</p>)}</section>}
            {scoreError && <p className="pa-muted">{scoreError}</p>}
            <div className="modal-badges">
              <VerificationBadge
                status={job.verification_status || job.publication_status}
                size="md"
              />
              {job.source_category && (
                <span className="review-badge">
                  Source: {formatLabel(job.source_category)}
                </span>
              )}
              {job.application_availability && (
                <span className="review-badge">
                  {formatLabel(job.application_availability)}
                </span>
              )}
              <span className="type-badge">
                {formatLabel(job.employment_type || job.opportunity_type)}
              </span>
              {job.industry && job.industry !== 'Unknown' && (
                <span className="type-badge">
                  {job.industry}
                </span>
              )}
              {job.job_function && (
                <span className="review-badge">
                  {job.job_function}
                </span>
              )}
              <span className="eligibility-badge">
                {formatLabel(job.candidate_eligibility || job.eligibility_status)}
              </span>
              <span className="publication-badge">
                {formatLabel(job.publication_status)}
              </span>
              {(job.experience || job.experience_level) && (
                <span className="review-badge">
                  Exp: {job.experience || formatLabel(job.experience_level)}
                </span>
              )}
              {job.salary_text && (
                <span className="shortlist-badge">
                  Salary: {job.salary_text}
                </span>
              )}
              {job.shortlist_bucket && (
                <span className="shortlist-badge">
                  {formatLabel(job.shortlist_bucket)}
                </span>
              )}
            </div>

            <div className="detail-section">
              <h3>Classification &amp; metadata</h3>
              <ul>
                <li><strong>Industry groups:</strong> {(job.industries && job.industries.length > 0) ? job.industries.join(', ') : (job.industry || 'Unknown')}</li>
                <li><strong>Experience level:</strong> {formatLabel(job.experience_level || 'NOT_SPECIFIED')}{job.original_experience_text ? ` (Original: "${job.original_experience_text}")` : ''}</li>
                <li><strong>Employment type:</strong> {formatLabel(job.employment_type || 'UNKNOWN')}</li>
                <li><strong>Location:</strong> {job.location || job.city || 'Not specified'}{job.area ? ` — ${job.area}` : ''}</li>
                <li><strong>Required qualification:</strong> {(job.required_qualifications && job.required_qualifications.length > 0) ? job.required_qualifications.join(', ') : 'Not specified'}</li>
                <li><strong>Graduation batch:</strong> {(job.graduation_years && job.graduation_years.length > 0) ? job.graduation_years.join(', ') : 'Not specified'}</li>
                <li><strong>Salary:</strong> {job.salary_text || 'Not disclosed'}</li>
                <li><strong>Candidate eligibility:</strong> {formatLabel(job.candidate_eligibility || 'UNKNOWN')}{job.eligibility_reason ? ` — ${job.eligibility_reason}` : ''}</li>
                {job.first_discovered_at && (
                  <li><strong>First discovered:</strong> {new Date(job.first_discovered_at).toLocaleDateString()}</li>
                )}
                {job.last_verified_at && (
                  <li><strong>Last verified:</strong> {new Date(job.last_verified_at).toLocaleDateString()}</li>
                )}
              </ul>
            </div>

            <div className="detail-section">
              <h3>Job description</h3>
              <p>{job.description || 'No description available.'}</p>
            </div>

            <div className="detail-section">
              <h3>Skills and technologies</h3>
              {combinedSkills.length > 0 ? (
                <div className="job-skills">
                  {combinedSkills.map(item => (
                    <span key={item}>{item}</span>
                  ))}
                </div>
              ) : (
                <p>No skills extracted for this record.</p>
              )}
            </div>

            {job.experience_mentions?.length > 0 && (
              <div className="detail-section">
                <h3>Experience mentions</h3>
                <ul>
                  {job.experience_mentions.map((item, index) => (
                    <li key={`${item}-${index}`}>{item}</li>
                  ))}
                </ul>
              </div>
            )}

            {job.graduation_eligibility?.reason && (
              <div className="detail-section">
                <h3>2026 graduate eligibility</h3>
                <p>{job.graduation_eligibility.reason}</p>
              </div>
            )}

            {job.reasons && job.reasons.length > 0 && (
              <div className="detail-section">
                <h3>Verification notes</h3>
                <ul>
                  {job.reasons.map((item, index) => (
                    <li key={`${item}-${index}`}>{item}</li>
                  ))}
                </ul>
              </div>
            )}

            <div className="detail-section">
              <h3>Source & application links</h3>

              {job.company_career_url && (
                <a
                  className="detail-source-link"
                  href={job.company_career_url}
                  target="_blank"
                  rel="noreferrer"
                >
                  <span className="detail-source-meta">
                    <strong>Company Career Page</strong>
                    <span className="detail-source-url">{job.company_career_url}</span>
                  </span>
                  <ExternalLink size={15} />
                </a>
              )}

              {job.sources?.length ? (
                job.sources.map((source, index) => (
                  <a
                    key={`${source.source_url}-${index}`}
                    className="detail-source-link"
                    href={source.source_url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    <span className="detail-source-meta">
                      <strong>{source.source_type || 'Career page'}</strong>
                      <span className="detail-source-url">{source.source_url}</span>
                    </span>
                    <ExternalLink size={15} />
                  </a>
                ))
              ) : (job.resolved_application_url || job.application_url || job.job_url) ? (
                <a
                  className="detail-source-link"
                  href={job.resolved_application_url || job.application_url || job.job_url || '#'}
                  target="_blank"
                  rel="noreferrer"
                >
                  <span className="detail-source-meta">
                    <strong>{job.ats_platform || 'Direct Employer Link'}</strong>
                    <span className="detail-source-url">{job.resolved_application_url || job.application_url || job.job_url}</span>
                  </span>
                  <ExternalLink size={15} />
                </a>
              ) : (
                <p>No valid direct application link available.</p>
              )}

              <div className="cr-verif-panel">
                <div className="cr-verif-panel__head">
                  <div>
                    <strong>
                      Verification &amp; Source Evidence
                      {typeof job.verification_confidence === 'number'
                        ? ` · ${job.verification_confidence}% heuristic confidence`
                        : ''}
                    </strong>
                    {job.verification_reason && (
                      <p className="cr-verif-disclaimer">{job.verification_reason}</p>
                    )}
                  </div>
                  {!job.is_shortlist_preview && (
                    <button
                      type="button"
                      className="cr-btn cr-btn--secondary cr-btn--sm"
                      disabled={verifying}
                      onClick={async () => {
                        if (!job) return
                        setVerifying(true)
                        try {
                          const res = await verifyJobRecord(job.record_id, {
                            live_check: true,
                            persist: false,
                          })
                          if (onJobVerified) {
                            onJobVerified({
                              ...job,
                              verification_status: res.verification_status,
                              source_category: res.source_category,
                              application_availability: res.application_availability,
                              has_valid_application_destination: res.has_valid_application_destination,
                              resolved_application_url: res.resolved_application_url,
                              verification_confidence: res.confidence?.score,
                              verification_evidence: res.confidence?.evidence,
                              confidence_disclaimer: res.confidence?.disclaimer,
                              verification_reason: res.reason,
                              last_verified_at: new Date().toISOString(),
                            })
                          }
                        } finally {
                          setVerifying(false)
                        }
                      }}
                    >
                      <ShieldCheck size={14} />
                      <span>{verifying ? 'Verifying...' : 'Re-verify Link'}</span>
                    </button>
                  )}
                </div>

                {job.verification_evidence && job.verification_evidence.length > 0 && (
                  <ul className="cr-verif-evidence-list">
                    {job.verification_evidence.map((ev) => (
                      <li
                        key={ev.signal}
                        className={`cr-verif-evidence-item ${ev.met ? '' : 'cr-verif-evidence-item--unmet'}`}
                      >
                        {ev.met ? (
                          <CheckCircle2 size={13} className="cr-emerald-icon" />
                        ) : (
                          <Clock size={13} />
                        )}
                        <span>
                          <strong>{ev.label}:</strong> {ev.detail} ({ev.points}/{ev.max_points})
                        </span>
                      </li>
                    ))}
                  </ul>
                )}

                {job.confidence_disclaimer && (
                  <p className="cr-verif-disclaimer">{job.confidence_disclaimer}</p>
                )}
              </div>
            </div>

            {job.quality_issues?.length > 0 && (
              <div className="detail-section quality-warning">
                <h3>Data quality notes</h3>
                <ul>
                  {job.quality_issues.map((item, index) => (
                    <li key={`${item}-${index}`}>{item}</li>
                  ))}
                </ul>
              </div>
            )}

            <div className="modal-record-footer modal-actions-footer">
              <span>Record ID: {job.record_id}</span>
              {(onSaveJob || onApplyJob) && (
                <div className="job-card-actions">
                  {onSaveJob && (
                    <button
                      type="button"
                      className={`action-save-button ${applicationStatus === 'SAVED' ? 'is-saved' : ''}`}
                      onClick={() => onSaveJob(job)}
                    >
                      {applicationStatus === 'SAVED' ? (
                        <><BookmarkCheck size={15} /> Saved</>
                      ) : (
                        <><Bookmark size={15} /> Save Job</>
                      )}
                    </button>
                  )}
                  {onApplyJob && (
                    job.has_valid_application_destination === false ||
                    job.is_expired ||
                    (!job.resolved_application_url && !job.application_url && !job.job_url && !job.company_career_url) ? (
                      <button
                        type="button"
                        className="action-apply-disabled"
                        disabled
                        title="No valid direct application destination available"
                      >
                        Apply Unavailable
                      </button>
                    ) : (
                      <button
                        type="button"
                        className={`action-apply-button ${applicationStatus === 'APPLIED' ? 'is-applied' : ''}`}
                        onClick={() => onApplyJob(job)}
                      >
                        {applicationStatus === 'APPLIED' ? (
                          <><CheckCircle2 size={15} /> Applied</>
                        ) : (
                          <><Send size={15} /> Apply Now</>
                        )}
                      </button>
                    )
                  )}
                </div>
              )}
            </div>
          </>
        )}
      </motion.div>
    </div>
  )
}
