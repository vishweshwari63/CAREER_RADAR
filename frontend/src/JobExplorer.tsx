import { useEffect, useMemo, useState } from 'react'
import { motion } from 'motion/react'
import {
  AlertCircle,
  Bookmark,
  BookmarkCheck,
  BriefcaseBusiness,
  Building2,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock3,
  ExternalLink,
  GraduationCap,
  MapPin,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  X,
} from 'lucide-react'

import api, {
  applyToJob,
  deleteApplication,
  fetchApplications,
  fetchFresherShortlist,
  saveJobApplication,
  updateApplicationStatus,
} from './services/api'
import JobDetailModal from './components/JobDetailModal'
import { VerificationBadge } from './components/VerificationBadge'
import type {
  ApplicationRecord,
  ApplicationStatus,
  FresherShortlistItem,
  Job,
  JobFilters,
  JobsResponse,
} from './types'

const PAGE_SIZE = 12
const LOCAL_APPS_KEY = 'careerradar_applications_v1'

type CategoryView =
  | 'all'
  | 'fresher'
  | 'it'
  | 'non_it'
  | 'engineering'
  | 'finance_banking'
  | 'sales_marketing'
  | 'operations_management'
  | 'healthcare'
  | 'government'
  | 'internships'
  | 'experienced'
  | 'tracked'

const CATEGORY_TABS: Array<{ id: CategoryView; label: string }> = [
  { id: 'all', label: 'All Jobs' },
  { id: 'fresher', label: 'Fresher Jobs' },
  { id: 'it', label: 'IT Jobs' },
  { id: 'non_it', label: 'Non-IT Jobs' },
  { id: 'engineering', label: 'Engineering Jobs' },
  { id: 'finance_banking', label: 'Finance and Banking' },
  { id: 'sales_marketing', label: 'Sales and Marketing' },
  { id: 'operations_management', label: 'Operations and Management' },
  { id: 'healthcare', label: 'Healthcare' },
  { id: 'government', label: 'Government Jobs' },
  { id: 'internships', label: 'Internships' },
  { id: 'experienced', label: 'Experienced Jobs' },
]

const EXPERIENCE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'FRESHER', label: 'Fresher' },
  { value: '0_YEARS', label: '0 years' },
  { value: '0_1_YEARS', label: '0–1 years' },
  { value: '0_2_YEARS', label: '0–2 years' },
  { value: '1_3_YEARS', label: '1–3 years' },
  { value: '3_5_YEARS', label: '3–5 years' },
  { value: '5_8_YEARS', label: '5–8 years' },
  { value: '8_PLUS_YEARS', label: '8+ years' },
  { value: 'INTERNSHIP', label: 'Internship' },
  { value: 'NOT_SPECIFIED', label: 'Not specified' },
]

const emptyFilters: JobFilters = {
  opportunity_types: [],
  employment_types: [],
  eligibility_statuses: [],
  candidate_eligibility_statuses: ['ELIGIBLE', 'POTENTIALLY_ELIGIBLE', 'NEEDS_REVIEW', 'NOT_ELIGIBLE', 'UNKNOWN'],
  publication_statuses: [],
  review_statuses: [],
  cities: [],
  areas: [],
  skills: [],
  industries: [],
  degrees: [],
  graduation_years: [],
  sources: [],
  experience_levels: [],
}

function formatLabel(value?: string | null) {
  if (!value) return 'Unknown'
  return value
    .toLowerCase()
    .replaceAll('_', ' ')
    .replace(/\b\w/g, letter => letter.toUpperCase())
}

function getJobApplicationUrl(job: Job): string | null {
  if (job.resolved_application_url) return job.resolved_application_url
  if (job.application_url) return job.application_url
  if (job.job_url) return job.job_url
  if (job.company_career_url) return job.company_career_url
  return null
}

function getApplicationKey(job: Job): string {
  if (!job.is_shortlist_preview && !job.record_id.startsWith('SHORTLIST-')) {
    return `job:${job.record_id}`
  }
  const url = (getJobApplicationUrl(job) || '').trim().toLowerCase().replace(/\/+$/, '')
  if (url) {
    return `url:${url}`
  }
  return `role:${(job.company || 'company').toLowerCase()}-${job.job_title.toLowerCase()}`
}

function mapShortlistToJob(item: FresherShortlistItem): Job {
  const url = item.application_url || item.job_url || ''
  return {
    record_id: item.record_id,
    company_id: item.company_id ?? null,
    company: item.company,
    city: item.city ?? null,
    location: item.city ?? null,
    job_title: item.job_title,
    normalized_title: item.job_title.toLowerCase(),
    description: item.reasons?.join(' • ') || `${item.job_title} at ${item.company}`,
    opportunity_type: item.opportunity_type,
    employment_type: item.opportunity_type === 'INTERNSHIP' ? 'INTERNSHIP' : 'FULL_TIME',
    eligibility_status: item.eligibility_status,
    candidate_eligibility: item.shortlist_bucket === 'READY_TO_APPLY' ? 'ELIGIBLE' : 'NEEDS_REVIEW',
    publication_status: item.publication_status,
    review_status: item.verification_status || 'SHORTLIST_PREVIEW',
    industry: 'IT and Software',
    industries: ['IT and Software'],
    experience_level: item.opportunity_type === 'INTERNSHIP' ? 'INTERNSHIP' : 'FRESHER',
    technologies: item.technologies || item.skills || [],
    experience_mentions: item.experience ? [item.experience] : [],
    experience: item.experience ?? null,
    is_fresher_eligible: item.shortlist_bucket === 'READY_TO_APPLY',
    application_url: item.application_url ?? null,
    job_url: item.job_url ?? null,
    shortlist_bucket: item.shortlist_bucket,
    is_shortlist_preview: item.is_shortlist_preview,
    verification_status: item.verification_status ?? null,
    ats_platform: item.ats_platform ?? null,
    reasons: item.reasons || [],
    graduation_eligibility: item.graduation_eligibility ?? null,
    quality_issues: [],
    is_duplicate: false,
    duplicate_of: null,
    sources: url
      ? [{ source_url: url, canonical_url: url, source_type: item.ats_platform || 'Career page' }]
      : [],
    skills: item.skills || [],
    created_at: null,
    updated_at: null,
  }
}

function loadLocalApplications(): Record<string, ApplicationRecord> {
  try {
    const raw = window.localStorage.getItem(LOCAL_APPS_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? parsed : {}
  } catch {
    return {}
  }
}

function persistLocalApplications(map: Record<string, ApplicationRecord>) {
  try {
    window.localStorage.setItem(LOCAL_APPS_KEY, JSON.stringify(map))
  } catch {
    // Ignore storage quota errors
  }
}

interface JobExplorerProps {
  initialCategoryView?: string
  initialSearch?: string
  initialCity?: string
  searchTriggerKey?: number
}

function JobExplorer({
  initialCategoryView = 'all',
  initialSearch = '',
  initialCity = '',
}: JobExplorerProps) {
  const [jobs, setJobs] = useState<Job[]>([])
  const [shortlistJobs, setShortlistJobs] = useState<Job[]>([])
  const [filters, setFilters] = useState<JobFilters>(emptyFilters)
  const [applicationsMap, setApplicationsMap] = useState<Record<string, ApplicationRecord>>(
    () => loadLocalApplications(),
  )
  const [trackerTableReady, setTrackerTableReady] = useState<boolean>(true)
  const [actionBanner, setActionBanner] = useState<string>('')

  const [categoryView, setCategoryView] = useState<CategoryView>(
    (initialCategoryView as CategoryView) || 'all',
  )
  const [includeShortlist, setIncludeShortlist] = useState<boolean>(false)
  const [includeExpired, setIncludeExpired] = useState<boolean>(false)

  const [search, setSearch] = useState(initialSearch)
  const [company, setCompany] = useState('')
  const [city, setCity] = useState(initialCity)
  const [area, setArea] = useState('')
  const [industry, setIndustry] = useState('')
  const [experience, setExperience] = useState('')
  const [employmentType, setEmploymentType] = useState('')
  const [skill, setSkill] = useState('')
  const [degree, setDegree] = useState('')
  const [graduationYear, setGraduationYear] = useState('')
  const [salaryFilter, setSalaryFilter] = useState<'all' | 'disclosed'>('all')
  const [candidateEligibility, setCandidateEligibility] = useState('')
  const [publication, setPublication] = useState('')
  const [source, setSource] = useState('')
  const [discoveredFrom, setDiscoveredFrom] = useState('')
  const [sortBy, setSortBy] = useState('newest')

  const [page, setPage] = useState(0)
  const [total, setTotal] = useState(0)
  const [reloadKey, setReloadKey] = useState(0)

  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [selectedJob, setSelectedJob] = useState<Job | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)

  useEffect(() => {
    api.get<JobFilters>('/api/jobs/filters')
      .then(response => setFilters(prev => ({ ...prev, ...response.data })))
      .catch(() => {
        console.error('Could not load job filter options')
      })

    fetchFresherShortlist()
      .then(data => {
        setShortlistJobs((data.results || []).map(mapShortlistToJob))
      })
      .catch(() => {
        setShortlistJobs([])
      })

    fetchApplications()
      .then(data => {
        setTrackerTableReady(data.table_ready)
        if (data.table_ready && data.results.length > 0) {
          const merged: Record<string, ApplicationRecord> = { ...loadLocalApplications() }
          for (const rec of data.results) {
            merged[rec.application_key] = rec
          }
          setApplicationsMap(merged)
          persistLocalApplications(merged)
        }
      })
      .catch(() => {
        setTrackerTableReady(false)
      })
  }, [])

  useEffect(() => {
    let cancelled = false

    const timer = setTimeout(async () => {
      setLoading(true)
      setError('')

      try {
        const response = await api.get<JobsResponse>('/api/jobs', {
          params: {
            category_view: categoryView !== 'all' && categoryView !== 'tracked' ? categoryView : undefined,
            search: search.trim() || undefined,
            company: company.trim() || undefined,
            city: city.trim() || undefined,
            area: area.trim() || undefined,
            industry: industry || undefined,
            experience_level: experience || undefined,
            employment_type: employmentType || undefined,
            skill: skill.trim() || undefined,
            degree: degree || undefined,
            graduation_year: graduationYear || undefined,
            has_salary: salaryFilter === 'disclosed' ? true : undefined,
            candidate_eligibility: candidateEligibility || undefined,
            publication_status: publication || undefined,
            source: source || undefined,
            discovered_from: discoveredFrom || undefined,
            include_expired: includeExpired || publication === 'EXPIRED',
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
          setError('Unable to load job records. Check your backend connection.')
          setJobs([])
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    }, 200)

    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [
    categoryView, search, company, city, area, industry, experience, employmentType,
    skill, degree, graduationYear, salaryFilter, candidateEligibility, publication,
    source, discoveredFrom, includeExpired, sortBy, page, reloadKey,
  ])

  const trackedKeys = useMemo(
    () => new Set(Object.keys(applicationsMap)),
    [applicationsMap],
  )

  const filteredShortlist = useMemo(() => {
    if (!includeShortlist && categoryView !== 'tracked') return []
    const dbIds = new Set(jobs.map(j => j.record_id))
    return shortlistJobs.filter(j => {
      if (dbIds.has(j.record_id)) return false
      if (categoryView === 'tracked') return trackedKeys.has(getApplicationKey(j))
      if (search.trim()) {
        const q = search.trim().toLowerCase()
        if (!`${j.job_title} ${j.company || ''} ${j.description || ''}`.toLowerCase().includes(q)) {
          return false
        }
      }
      return true
    })
  }, [includeShortlist, categoryView, jobs, shortlistJobs, trackedKeys, search])

  const displayedJobs = useMemo(() => {
    if (categoryView === 'tracked') {
      const baseDbJobs = jobs.filter(j => trackedKeys.has(getApplicationKey(j)))
      const presentKeys = new Set([...filteredShortlist, ...baseDbJobs].map(j => getApplicationKey(j)))
      const orphanTracked: Job[] = Object.values(applicationsMap)
        .filter(app => !presentKeys.has(app.application_key))
        .map(app => ({
          record_id: app.record_id || app.application_key,
          company_id: app.company_id ?? null,
          company: app.company_name ?? null,
          city: app.city ?? null,
          job_title: app.job_title,
          normalized_title: app.job_title.toLowerCase(),
          description: app.notes || null,
          opportunity_type: app.opportunity_type || 'EMPLOYMENT',
          eligibility_status: app.eligibility_status || 'UNKNOWN',
          publication_status: 'VERIFIED_ACTIVE',
          review_status: 'TRACKED',
          technologies: [],
          experience_mentions: [],
          application_url: app.application_url ?? null,
          job_url: app.job_url ?? null,
          is_shortlist_preview: !app.record_id,
          quality_issues: [],
          is_duplicate: false,
          duplicate_of: null,
          sources: app.application_url
            ? [{ source_url: app.application_url, source_type: 'Tracked Application' }]
            : [],
          skills: [],
          created_at: app.saved_at ?? null,
          updated_at: app.updated_at ?? null,
        }))
      return [...filteredShortlist, ...baseDbJobs, ...orphanTracked]
    }
    if (page === 0 && includeShortlist) {
      return [...filteredShortlist, ...jobs]
    }
    return jobs
  }, [categoryView, jobs, trackedKeys, applicationsMap, filteredShortlist, page, includeShortlist])

  const displayedTotal =
    categoryView === 'tracked'
      ? displayedJobs.length
      : total + (includeShortlist ? filteredShortlist.length : 0)

  const updateLocalTracker = (
    key: string,
    job: Job,
    status: ApplicationStatus,
  ): ApplicationRecord => {
    const now = new Date().toISOString()
    const existing = applicationsMap[key]
    const nextRecord: ApplicationRecord = {
      id: existing?.id ?? Date.now(),
      application_key: key,
      record_id: job.is_shortlist_preview ? null : job.record_id,
      company_id: job.company_id ?? null,
      company_name: job.company,
      job_title: job.job_title,
      city: job.city ?? null,
      opportunity_type: job.opportunity_type,
      eligibility_status: job.eligibility_status,
      job_url: job.job_url ?? getJobApplicationUrl(job),
      application_url: getJobApplicationUrl(job),
      status,
      saved_at: existing?.saved_at ?? now,
      applied_at: status === 'APPLIED' ? existing?.applied_at ?? now : existing?.applied_at ?? null,
      updated_at: now,
    }
    const nextMap = { ...applicationsMap, [key]: nextRecord }
    setApplicationsMap(nextMap)
    persistLocalApplications(nextMap)
    return nextRecord
  }

  const handleSaveJob = async (job: Job) => {
    const key = getApplicationKey(job)
    const existing = applicationsMap[key]

    if (existing && existing.status === 'SAVED') {
      const nextMap = { ...applicationsMap }
      delete nextMap[key]
      setApplicationsMap(nextMap)
      persistLocalApplications(nextMap)

      if (trackerTableReady && existing.id && existing.id < 1_000_000_000) {
        try {
          await deleteApplication(existing.id)
        } catch {
          // Local state already updated cleanly
        }
      }
      setActionBanner(`Removed "${job.job_title}" from saved jobs.`)
      return
    }

    if (trackerTableReady) {
      try {
        const res = await saveJobApplication({
          application_key: key,
          record_id: job.is_shortlist_preview ? null : job.record_id,
          company_id: job.company_id ?? null,
          company_name: job.company,
          job_title: job.job_title,
          city: job.city ?? null,
          opportunity_type: job.opportunity_type,
          eligibility_status: job.eligibility_status,
          job_url: job.job_url ?? getJobApplicationUrl(job),
          application_url: getJobApplicationUrl(job),
        })
        const nextMap = { ...applicationsMap, [key]: res.application }
        setApplicationsMap(nextMap)
        persistLocalApplications(nextMap)
        setActionBanner(`Saved "${job.job_title}" to application tracker.`)
        return
      } catch {
        setTrackerTableReady(false)
      }
    }

    updateLocalTracker(key, job, 'SAVED')
    setActionBanner(`Saved "${job.job_title}" in browser tracker.`)
  }

  const handleApplyJob = async (job: Job) => {
    const targetUrl = getJobApplicationUrl(job)
    if (targetUrl) {
      window.open(targetUrl, '_blank', 'noopener,noreferrer')
    }

    const key = getApplicationKey(job)
    if (trackerTableReady) {
      try {
        const res = await applyToJob({
          application_key: key,
          record_id: job.is_shortlist_preview ? null : job.record_id,
          company_id: job.company_id ?? null,
          company_name: job.company,
          job_title: job.job_title,
          city: job.city ?? null,
          opportunity_type: job.opportunity_type,
          eligibility_status: job.eligibility_status,
          job_url: job.job_url ?? targetUrl,
          application_url: targetUrl,
        })
        const nextMap = { ...applicationsMap, [key]: res.application }
        setApplicationsMap(nextMap)
        persistLocalApplications(nextMap)
        setActionBanner(`Recorded application for "${job.job_title}".`)
        return
      } catch {
        setTrackerTableReady(false)
      }
    }

    updateLocalTracker(key, job, 'APPLIED')
    setActionBanner(`Marked "${job.job_title}" as Applied in browser tracker.`)
  }

  const handleApplicationStatusChange = async (job: Job, nextStatus: ApplicationStatus) => {
    const key = getApplicationKey(job)
    const existing = applicationsMap[key]

    if (trackerTableReady && existing?.id && existing.id < 1_000_000_000) {
      try {
        const res = await updateApplicationStatus(existing.id, nextStatus)
        const nextMap = { ...applicationsMap, [key]: res.application }
        setApplicationsMap(nextMap)
        persistLocalApplications(nextMap)
        setActionBanner(`Updated "${job.job_title}" status to ${formatLabel(nextStatus)}.`)
        return
      } catch {
        setTrackerTableReady(false)
      }
    }

    updateLocalTracker(key, job, nextStatus)
    setActionBanner(`Updated "${job.job_title}" status to ${formatLabel(nextStatus)}.`)
  }

  const openJobDetails = async (job: Job) => {
    if (job.is_shortlist_preview || job.record_id.startsWith('SHORTLIST-')) {
      setSelectedJob(job)
      setDetailLoading(false)
      return
    }

    setDetailLoading(true)
    setSelectedJob(null)

    try {
      const response = await api.get<Job>(`/api/jobs/${job.record_id}`)
      setSelectedJob(response.data)
    } catch {
      setError('Could not load job details.')
    } finally {
      setDetailLoading(false)
    }
  }

  const closeJobDetails = () => {
    setSelectedJob(null)
    setDetailLoading(false)
  }

  const resetFilters = () => {
    setCategoryView('all')
    setIncludeShortlist(false)
    setIncludeExpired(false)
    setSearch('')
    setCompany('')
    setCity('')
    setArea('')
    setIndustry('')
    setExperience('')
    setEmploymentType('')
    setSkill('')
    setDegree('')
    setGraduationYear('')
    setSalaryFilter('all')
    setCandidateEligibility('')
    setPublication('')
    setSource('')
    setDiscoveredFrom('')
    setSortBy('newest')
    setPage(0)
  }

  const totalPages = Math.ceil(total / PAGE_SIZE)

  const hasActiveFilters = Boolean(
    categoryView !== 'all' || search || company || city || area || industry ||
    experience || employmentType || skill || degree || graduationYear ||
    salaryFilter !== 'all' || candidateEligibility || publication || source ||
    discoveredFrom || includeExpired,
  )

  return (
    <div className="explorer-page">
      <motion.div
        className="explorer-heading"
        initial={{ opacity: 0, y: 18 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.45 }}
      >
        <div>
          <span className="section-kicker">
            <Sparkles size={14} /> COMPLETE JOB EXPLORER
          </span>

          <h2>All Vacancies &amp; Industry Explorer</h2>

          <p>
            Search all genuine IT and non-IT vacancies across every experience level —
            from fresher and graduate trainee roles to senior, management, and specialist positions.
          </p>
        </div>

        <div className="explorer-total">
          <BriefcaseBusiness size={19} />
          <div>
            <strong>{displayedTotal.toLocaleString()}</strong>
            <span>Matching vacancies</span>
          </div>
        </div>
      </motion.div>

      {/* Industry & Experience Category Tabs */}
      <div className="quick-track-bar" role="tablist" aria-label="Job categories">
        {CATEGORY_TABS.map(tab => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={categoryView === tab.id}
            className={`quick-track-pill ${categoryView === tab.id ? 'active' : ''}`}
            onClick={() => {
              setCategoryView(tab.id)
              setPage(0)
            }}
          >
            {tab.id === 'fresher' && <GraduationCap size={14} />}
            {tab.label}
          </button>
        ))}

        <button
          type="button"
          className={`quick-track-pill ${categoryView === 'tracked' ? 'active' : ''}`}
          onClick={() => {
            setCategoryView('tracked')
            setPage(0)
          }}
        >
          Saved &amp; Applied ({trackedKeys.size})
        </button>
      </div>

      {actionBanner && (
        <div className="explorer-banner">
          <span>{actionBanner}</span>
          <button type="button" onClick={() => setActionBanner('')} aria-label="Dismiss message">
            <X size={15} />
          </button>
        </div>
      )}

      {/* Search */}
      <section className="explorer-search-panel">
        <div className="explorer-search">
          <Search size={20} />

          <input
            aria-label="Search jobs"
            value={search}
            onChange={event => {
              setSearch(event.target.value)
              setPage(0)
            }}
            placeholder="Search job titles, companies, industries, locations, or skills..."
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
              <X size={17} />
            </button>
          )}
        </div>
      </section>

      {/* Multi-Criteria Filters */}
      <section className="explorer-filter-panel">
        <div className="filter-heading">
          <div>
            <SlidersHorizontal size={17} />
            <strong>Combinable Filters</strong>
          </div>

          <button type="button" onClick={resetFilters}>
            Reset all
          </button>
        </div>

        <div className="filter-grid">
          <label className="filter-field">
            <span>Industry</span>
            <select
              value={industry}
              onChange={event => {
                setIndustry(event.target.value)
                setPage(0)
              }}
            >
              <option value="">All industries</option>
              {(filters.industries || []).map(value => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </label>

          <label className="filter-field">
            <span>Experience</span>
            <select
              value={experience}
              onChange={event => {
                setExperience(event.target.value)
                setPage(0)
              }}
            >
              <option value="">All experience levels</option>
              {EXPERIENCE_OPTIONS.map(opt => (
                <option key={opt.value} value={opt.value}>{opt.label}</option>
              ))}
            </select>
          </label>

          <label className="filter-field">
            <span>Location / City</span>
            <select
              value={city}
              onChange={event => {
                setCity(event.target.value)
                setPage(0)
              }}
            >
              <option value="">All locations</option>
              {(filters.cities || []).map(value => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </label>

          <label className="filter-field">
            <span>Area / Corridor</span>
            <select
              value={area}
              onChange={event => {
                setArea(event.target.value)
                setPage(0)
              }}
            >
              <option value="">All areas</option>
              {(filters.areas || []).map(value => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </label>

          <label className="filter-field">
            <span>Company</span>
            <div className="filter-input">
              <Building2 size={16} />
              <input
                value={company}
                onChange={event => {
                  setCompany(event.target.value)
                  setPage(0)
                }}
                placeholder="Company name"
              />
            </div>
          </label>

          <label className="filter-field">
            <span>Employment type</span>
            <select
              value={employmentType}
              onChange={event => {
                setEmploymentType(event.target.value)
                setPage(0)
              }}
            >
              <option value="">All employment types</option>
              {(filters.employment_types || []).map(value => (
                <option key={value} value={value}>{formatLabel(value)}</option>
              ))}
            </select>
          </label>

          <label className="filter-field">
            <span>Skills</span>
            <div className="filter-input">
              <Sparkles size={16} />
              <input
                list="explorer-skills-list"
                value={skill}
                onChange={event => {
                  setSkill(event.target.value)
                  setPage(0)
                }}
                placeholder="Java, Python, Tally, SEO..."
              />
              <datalist id="explorer-skills-list">
                {(filters.skills || []).slice(0, 60).map(item => (
                  <option key={item} value={item} />
                ))}
              </datalist>
            </div>
          </label>

          <label className="filter-field">
            <span>Education / Degree</span>
            <select
              value={degree}
              onChange={event => {
                setDegree(event.target.value)
                setPage(0)
              }}
            >
              <option value="">All degrees</option>
              {(filters.degrees || []).map(value => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </label>

          <label className="filter-field">
            <span>Graduation year</span>
            <select
              value={graduationYear}
              onChange={event => {
                setGraduationYear(event.target.value)
                setPage(0)
              }}
            >
              <option value="">All graduation batches</option>
              {(filters.graduation_years || []).map(value => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </label>

          <label className="filter-field">
            <span>Salary</span>
            <select
              value={salaryFilter}
              onChange={event => {
                setSalaryFilter(event.target.value as 'all' | 'disclosed')
                setPage(0)
              }}
            >
              <option value="all">All (disclosed &amp; undisclosed)</option>
              <option value="disclosed">Salary disclosed only</option>
            </select>
          </label>

          <label className="filter-field">
            <span>Candidate eligibility</span>
            <select
              value={candidateEligibility}
              onChange={event => {
                setCandidateEligibility(event.target.value)
                setPage(0)
              }}
            >
              <option value="">All eligibility statuses</option>
              {(filters.candidate_eligibility_statuses || []).map(value => (
                <option key={value} value={value}>{formatLabel(value)}</option>
              ))}
            </select>
          </label>

          <label className="filter-field">
            <span>Publication status</span>
            <select
              value={publication}
              onChange={event => {
                setPublication(event.target.value)
                setPage(0)
              }}
            >
              <option value="">Active &amp; unverified (non-expired)</option>
              <option value="ACTIVE">Verified Active only</option>
              <option value="UNVERIFIED">Unverified</option>
              <option value="EXPIRED">Expired / Closed</option>
            </select>
          </label>

          <label className="filter-field">
            <span>Source</span>
            <select
              value={source}
              onChange={event => {
                setSource(event.target.value)
                setPage(0)
              }}
            >
              <option value="">All sources</option>
              {(filters.sources || []).map(value => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </label>

          <label className="filter-field">
            <span>Discovered after</span>
            <input
              type="date"
              value={discoveredFrom}
              onChange={event => {
                setDiscoveredFrom(event.target.value)
                setPage(0)
              }}
            />
          </label>
        </div>

        <div className="filter-bottom">
          <div className="filter-toggles-row">
            <span>
              {hasActiveFilters
                ? 'Filtered across stored vacancies'
                : 'Showing all non-expired stored vacancies across IT, non-IT, and all experience levels'}
            </span>
            <label className="shortlist-toggle-label">
              <input
                type="checkbox"
                checked={includeShortlist}
                onChange={event => {
                  setIncludeShortlist(event.target.checked)
                  setPage(0)
                }}
              />
              Include 2026 shortlist preview ({shortlistJobs.length})
            </label>
            <label className="shortlist-toggle-label">
              <input
                type="checkbox"
                checked={includeExpired}
                onChange={event => {
                  setIncludeExpired(event.target.checked)
                  setPage(0)
                }}
              />
              Include expired listings
            </label>
          </div>

          <label className="sort-control">
            Sort by
            <select
              value={sortBy}
              onChange={event => {
                setSortBy(event.target.value)
                setPage(0)
              }}
            >
              <option value="newest">Newest discovered</option>
              <option value="fresher_first">Fresher-First priority</option>
              <option value="experience_asc">Experience: Low to High</option>
              <option value="experience_desc">Experience: High to Low</option>
              <option value="oldest">Oldest first</option>
              <option value="company">Company name</option>
              <option value="title">Job title</option>
            </select>
          </label>
        </div>
      </section>

      {/* Results */}
      <section className="explorer-results">
        <div className="results-heading">
          <div>
            <h3>{CATEGORY_TABS.find(t => t.id === categoryView)?.label ?? 'Saved & Applied'}</h3>
            <p>
              {displayedTotal === 0
                ? 'No matching records'
                : `Showing ${displayedJobs.length} of ${displayedTotal} records`}
            </p>
          </div>
        </div>

        {error && (
          <div className="explorer-error">
            <AlertCircle size={18} />
            {error}
            <button type="button" onClick={() => setReloadKey(current => current + 1)}>
              Retry
            </button>
          </div>
        )}

        {loading ? (
          <div className="explorer-state">
            <RefreshCw className="spin" size={25} />
            <p>Searching job records...</p>
          </div>
        ) : displayedJobs.length === 0 ? (
          <div className="explorer-state">
            <BriefcaseBusiness size={35} />
            <h3>No matching records found</h3>
            <p>Try changing your search or removing some filters.</p>
            <button type="button" className="reset-button" onClick={resetFilters}>
              Clear filters
            </button>
          </div>
        ) : (
          <div className="job-card-list">
            {displayedJobs.map((job, index) => {
              const appRecord = applicationsMap[getApplicationKey(job)]
              const appStatus = appRecord?.status || null

              return (
                <motion.article
                  key={`${job.record_id}-${job.company_id || index}`}
                  className={`explorer-job-card ${job.is_shortlist_preview ? 'shortlist-preview-card' : ''}`}
                  initial={{ opacity: 0, y: 16 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: Math.min(index, 8) * 0.03 }}
                  whileHover={{ y: -3 }}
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
                        {(job.location || job.city) && (
                          <span className="job-city-tag">
                            <MapPin size={12} /> {job.location || job.city}{job.area && job.area !== job.location ? ` (${job.area})` : ''}
                          </span>
                        )}
                      </div>
                    </div>

                    <span className="job-record-id">
                      {job.is_shortlist_preview ? '2026 Shortlist' : job.record_id}
                    </span>
                  </div>

                  <div className="job-card-badges">
                    {job.industry && (
                      <span className="type-badge">{job.industry}</span>
                    )}

                    {job.job_function && (
                      <span className="review-badge">{job.job_function}</span>
                    )}

                    <span className="type-badge">
                      {formatLabel(job.employment_type || job.opportunity_type)}
                    </span>

                    <span className="review-badge">
                      Exp: {job.experience || formatLabel(job.experience_level || 'NOT_SPECIFIED')}
                    </span>

                    <span className="eligibility-badge">
                      {formatLabel(job.candidate_eligibility || job.eligibility_status)}
                    </span>

                    <VerificationBadge
                      status={job.verification_status || job.publication_status}
                      size="sm"
                    />

                    {job.source_category && (
                      <span className="review-badge">
                        {formatLabel(job.source_category)}
                      </span>
                    )}

                    {job.application_availability && (
                      <span className="review-badge">
                        {formatLabel(job.application_availability)}
                      </span>
                    )}

                    {typeof job.verification_confidence === 'number' && (
                      <span className="shortlist-badge">
                        Confidence: {job.verification_confidence}%
                      </span>
                    )}

                    {job.salary_text && (
                      <span className="shortlist-badge">
                        {job.salary_text}
                      </span>
                    )}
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
                    ).slice(0, 6).map((item, skillIndex) => (
                      <span key={`${item}-${skillIndex}`}>{item}</span>
                    ))}

                    {!job.skills?.length && !job.technologies?.length && (
                      <span>Skills not specified</span>
                    )}
                  </div>

                  <div className="job-card-footer">
                    <div className="job-source-status">
                      {job.verification_status === 'VERIFIED' ||
                      job.publication_status === 'VERIFIED' ||
                      job.publication_status === 'VERIFIED_ACTIVE' ? (
                        <ShieldCheck size={15} />
                      ) : (
                        <Clock3 size={15} />
                      )}

                      {formatLabel(job.verification_status || job.publication_status)}
                      {job.ats_platform ? ` · ${job.ats_platform}` : ''}
                      {job.last_verified_at
                        ? ` · Verified ${new Date(job.last_verified_at).toLocaleDateString()}`
                        : ''}
                    </div>

                    <div className="job-card-actions">
                      <button
                        type="button"
                        className={`action-save-button ${appStatus === 'SAVED' ? 'is-saved' : ''}`}
                        onClick={() => handleSaveJob(job)}
                      >
                        {appStatus === 'SAVED' ? (
                          <><BookmarkCheck size={14} /> Saved</>
                        ) : (
                          <><Bookmark size={14} /> Save Job</>
                        )}
                      </button>

                      {job.has_valid_application_destination === false ||
                      job.is_expired ||
                      !getJobApplicationUrl(job) ? (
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
                          className={`action-apply-button ${appStatus === 'APPLIED' ? 'is-applied' : ''}`}
                          onClick={() => handleApplyJob(job)}
                        >
                          {appStatus === 'APPLIED' ? (
                            <><CheckCircle2 size={14} /> Applied</>
                          ) : (
                            <><Send size={14} /> Apply Now</>
                          )}
                        </button>
                      )}

                      {appStatus && (
                        <select
                          aria-label={`Application status for ${job.job_title}`}
                          className="application-status-select"
                          value={appStatus}
                          onChange={event =>
                            handleApplicationStatusChange(
                              job,
                              event.target.value as ApplicationStatus,
                            )
                          }
                        >
                          <option value="SAVED">Saved</option>
                          <option value="APPLIED">Applied</option>
                          <option value="INTERVIEW">Interview</option>
                          <option value="OFFER">Offer</option>
                          <option value="REJECTED">Rejected</option>
                          <option value="WITHDRAWN">Withdrawn</option>
                        </select>
                      )}

                      <button
                        type="button"
                        className="details-button"
                        onClick={() => openJobDetails(job)}
                      >
                        Details <ExternalLink size={14} />
                      </button>
                    </div>
                  </div>
                </motion.article>
              )
            })}
          </div>
        )}

        {!loading && categoryView !== 'tracked' && totalPages > 1 && (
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
        applicationStatus={
          selectedJob ? applicationsMap[getApplicationKey(selectedJob)]?.status || null : null
        }
        onSaveJob={handleSaveJob}
        onApplyJob={handleApplyJob}
        onJobVerified={(updated) => {
          setSelectedJob(updated)
          setJobs(curr => curr.map(j => (j.record_id === updated.record_id ? updated : j)))
        }}
      />
    </div>
  )
}

export default JobExplorer
