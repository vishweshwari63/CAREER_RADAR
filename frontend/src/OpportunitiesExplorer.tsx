import { useEffect, useState } from 'react'
import { motion } from 'motion/react'
import {
  AlertCircle,
  BriefcaseBusiness,
  Building2,
  ChevronLeft,
  ChevronRight,
  Clock3,
  ExternalLink,
  GraduationCap,
  Layers,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-react'

import api from './services/api'
import JobDetailModal from './components/JobDetailModal'
import type { DashboardStats, Job, JobsResponse } from './types'

const PAGE_SIZE = 10

type OpportunityTab = '' | 'EMPLOYMENT' | 'INTERNSHIP' | 'TRAINING_PROGRAM'

function formatLabel(value?: string | null) {
  if (!value) return 'Unknown'

  return value
    .toLowerCase()
    .replaceAll('_', ' ')
    .replace(/\b\w/g, letter => letter.toUpperCase())
}

export default function OpportunitiesExplorer() {
  const [stats, setStats] = useState<DashboardStats | null>(null)
  const [jobs, setJobs] = useState<Job[]>([])
  const [total, setTotal] = useState(0)

  const [opportunityType, setOpportunityType] = useState<OpportunityTab>('')
  const [eligibility, setEligibility] = useState('')
  const [search, setSearch] = useState('')
  const [sortBy, setSortBy] = useState('newest')
  const [page, setPage] = useState(0)
  const [reloadKey, setReloadKey] = useState(0)
  useEffect(() => {
    const refresh = () => setReloadKey(k => k + 1)
    window.addEventListener('careerradar-live-jobs-updated', refresh)
    return () => window.removeEventListener('careerradar-live-jobs-updated', refresh)
  }, [])

  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [selectedJob, setSelectedJob] = useState<Job | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)

  useEffect(() => {
    let cancelled = false

    api
      .get<DashboardStats>('/api/dashboard/stats', { params: { live_only: true } })
      .then(response => {
        if (!cancelled) {
          setStats(response.data)
        }
      })
      .catch(() => {
        // Summary counts fall back gracefully if stats endpoint fails
      })

    return () => {
      cancelled = true
    }
  }, [reloadKey])

  useEffect(() => {
    let cancelled = false

    const timer = setTimeout(async () => {
      setLoading(true)
      setError('')

      try {
        const response = await api.get<JobsResponse>('/api/jobs', {
          params: {
            live_only: true,
            opportunity_type: opportunityType || undefined,
            eligibility_status: eligibility || undefined,
            search: search.trim() || undefined,
            sort_by: sortBy,
            limit: PAGE_SIZE,
            offset: page * PAGE_SIZE,
          },
        })

        if (!cancelled) {
          setJobs(response.data.results)
          setTotal(response.data.total)
        }
      } catch {
        if (!cancelled) {
          setError('Unable to load opportunities. Check your backend connection.')
          setJobs([])
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }, 250)

    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [opportunityType, eligibility, search, sortBy, page, reloadKey])

  const openJobDetails = async (recordId: string) => {
    setDetailLoading(true)
    setSelectedJob(null)

    try {
      const response = await api.get<Job>(`/api/jobs/${recordId}`, { params: { live_only: true } })
      setSelectedJob(response.data)
    } catch {
      setError('Could not load opportunity details.')
    } finally {
      setDetailLoading(false)
    }
  }

  const closeJobDetails = () => {
    setSelectedJob(null)
    setDetailLoading(false)
  }

  const resetFilters = () => {
    setOpportunityType('')
    setEligibility('')
    setSearch('')
    setSortBy('newest')
    setPage(0)
  }

  const tabs: Array<{
    value: OpportunityTab
    label: string
    description: string
    count: number | null
    icon: typeof Layers
  }> = [
    {
      value: '',
      label: 'All Opportunities',
      description: 'Every discovered role & programme',
      count: stats ? stats.total_jobs : null,
      icon: Layers,
    },
    {
      value: 'EMPLOYMENT',
      label: 'Employment',
      description: 'Full-time & professional roles',
      count: stats ? stats.opportunity_types.employment : null,
      icon: BriefcaseBusiness,
    },
    {
      value: 'INTERNSHIP',
      label: 'Internships',
      description: 'Student & early-career internships',
      count: stats ? stats.opportunity_types.internship : null,
      icon: GraduationCap,
    },
    {
      value: 'TRAINING_PROGRAM',
      label: 'Training Programmes',
      description: 'Structured training & live project tracks',
      count: stats ? stats.opportunity_types.training_program : null,
      icon: Sparkles,
    },
  ]

  const totalPages = Math.ceil(total / PAGE_SIZE)

  return (
    <div className="explorer-page">
      <motion.div
        className="explorer-heading"
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.35 }}
      >
        <div>
          <span className="section-kicker">
            <GraduationCap size={14} /> OPPORTUNITY TRACKS
          </span>

          <h2>Opportunities</h2>

          <p>
            Browse employment roles, internships, and training programmes collected from verified company career pages.
          </p>
        </div>

        <div className="explorer-total">
          <GraduationCap size={19} />
          <div>
            <strong>{total.toLocaleString()}</strong>
            <span>Matching opportunities</span>
          </div>
        </div>
      </motion.div>

      <section className="opportunities-tabs" aria-label="Filter by opportunity type">
        {tabs.map(tab => {
          const Icon = tab.icon
          const isActive = opportunityType === tab.value

          return (
            <button
              key={tab.label}
              type="button"
              className={`opportunity-tab ${isActive ? 'active' : ''}`}
              onClick={() => {
                setOpportunityType(tab.value)
                setPage(0)
              }}
            >
              <div className="opportunity-tab-top">
                <span className="opportunity-tab-icon">
                  <Icon size={18} />
                </span>
                <strong className="opportunity-tab-count">
                  {tab.count !== null ? tab.count.toLocaleString() : '—'}
                </strong>
              </div>
              <span className="opportunity-tab-title">{tab.label}</span>
              <span className="opportunity-tab-desc">{tab.description}</span>
            </button>
          )
        })}
      </section>

      <section className="opportunities-toolbar">
        <div className="explorer-search opportunities-search">
          <Search size={18} />
          <input
            aria-label="Search opportunities"
            value={search}
            onChange={event => {
              setSearch(event.target.value)
              setPage(0)
            }}
            placeholder="Search role titles, companies, or skills..."
          />
          {search && (
            <button
              type="button"
              onClick={() => {
                setSearch('')
                setPage(0)
              }}
              aria-label="Clear search"
            >
              <X size={16} />
            </button>
          )}
        </div>

        <div className="opportunities-controls">
          <label className="sort-control">
            Eligibility
            <select
              value={eligibility}
              onChange={event => {
                setEligibility(event.target.value)
                setPage(0)
              }}
            >
              <option value="">All levels</option>
              <option value="FRESHER">Fresher</option>
              <option value="EXPERIENCED">Experienced</option>
              <option value="UNKNOWN">Unknown</option>
            </select>
          </label>

          <label className="sort-control">
            Sort by
            <select
              value={sortBy}
              onChange={event => {
                setSortBy(event.target.value)
                setPage(0)
              }}
            >
              <option value="newest">Newest first</option>
              <option value="oldest">Oldest first</option>
              <option value="company">Company name</option>
              <option value="title">Job title</option>
            </select>
          </label>

          {(opportunityType || eligibility || search || sortBy !== 'newest') && (
            <button
              type="button"
              className="opportunities-reset"
              onClick={resetFilters}
            >
              Reset
            </button>
          )}
        </div>
      </section>

      <section className="explorer-results">
        <div className="results-heading">
          <div>
            <h3>
              {opportunityType
                ? formatLabel(opportunityType)
                : 'All available opportunities'}
            </h3>
            <p>
              {total === 0
                ? 'No matching opportunities'
                : `Showing ${page * PAGE_SIZE + 1}–${Math.min(
                    (page + 1) * PAGE_SIZE,
                    total
                  )} of ${total} opportunities`}
            </p>
          </div>
        </div>

        {error && (
          <div className="explorer-error">
            <AlertCircle size={18} />
            <span>{error}</span>
            <button type="button" onClick={() => setReloadKey(k => k + 1)}>
              Retry
            </button>
          </div>
        )}

        {loading ? (
          <div className="explorer-state">
            <RefreshCw className="spin" size={25} />
            <p>Loading opportunities...</p>
          </div>
        ) : jobs.length === 0 ? (
          <div className="explorer-state">
            <GraduationCap size={35} />
            <h3>No opportunities found</h3>
            <p>Try switching the opportunity category or clearing your filters.</p>
            <button type="button" className="reset-button" onClick={resetFilters}>
              Show all opportunities
            </button>
          </div>
        ) : (
          <div className="job-card-list">
            {jobs.map((job, index) => {
              const primarySourceUrl = job.sources?.[0]?.source_url

              return (
                <motion.article
                  key={job.record_id}
                  className="explorer-job-card"
                  initial={{ opacity: 0, y: 12 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: Math.min(index * 0.03, 0.25) }}
                  whileHover={{ y: -2 }}
                >
                  <div className="job-card-top">
                    <div className="job-company-icon">
                      <BriefcaseBusiness size={21} />
                    </div>

                    <div className="job-main-info">
                      <h3>{job.job_title}</h3>

                      <div className="job-company-name">
                        <Building2 size={14} />
                        {job.company || 'Company unavailable'}
                      </div>
                    </div>

                    <span className="job-record-id">{job.record_id}</span>
                  </div>

                  <div className="job-card-badges">
                    <span className="type-badge">
                      {formatLabel(job.opportunity_type)}
                    </span>
                    <span className="eligibility-badge">
                      {formatLabel(job.eligibility_status)}
                    </span>
                    <span className="publication-badge">
                      {formatLabel(job.publication_status)}
                    </span>
                  </div>

                  {job.description && (
                    <p className="job-description">
                      {job.description.slice(0, 240)}
                      {job.description.length > 240 ? '...' : ''}
                    </p>
                  )}

                  <div className="job-skills">
                    {(job.skills?.length
                      ? job.skills
                      : job.technologies || []
                    )
                      .slice(0, 6)
                      .map((item, idx) => (
                        <span key={`${item}-${idx}`}>{item}</span>
                      ))}

                    {!job.skills?.length && !job.technologies?.length && (
                      <span>Skills not extracted</span>
                    )}
                  </div>

                  <div className="job-card-footer">
                    <div className="job-source-status">
                      {job.publication_status === 'VERIFIED' ? (
                        <ShieldCheck size={15} />
                      ) : (
                        <Clock3 size={15} />
                      )}
                      {formatLabel(job.publication_status)}
                    </div>

                    <div className="job-card-actions">
                      {primarySourceUrl && (
                        <a
                          className="apply-link-button"
                          href={primarySourceUrl}
                          target="_blank"
                          rel="noreferrer"
                        >
                          Original link <ExternalLink size={14} />
                        </a>
                      )}
                      <button
                        type="button"
                        className="details-button"
                        onClick={() => openJobDetails(job.record_id)}
                      >
                        View details <ExternalLink size={15} />
                      </button>
                    </div>
                  </div>
                </motion.article>
              )
            })}
          </div>
        )}

        {!loading && totalPages > 1 && (
          <div className="explorer-pagination">
            <button
              type="button"
              disabled={page === 0}
              onClick={() => setPage(current => current - 1)}
            >
              <ChevronLeft size={17} /> Previous
            </button>

            <span>
              Page <strong>{page + 1}</strong> of {totalPages}
            </span>

            <button
              type="button"
              disabled={page + 1 >= totalPages}
              onClick={() => setPage(current => current + 1)}
            >
              Next <ChevronRight size={17} />
            </button>
          </div>
        )}
      </section>

      <JobDetailModal
        job={selectedJob}
        loading={detailLoading}
        onClose={closeJobDetails}
        formatLabel={formatLabel}
      />
    </div>
  )
}
