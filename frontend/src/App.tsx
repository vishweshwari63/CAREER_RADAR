import { useCallback, useEffect, useState } from 'react'
import { AnimatePresence, MotionConfig, motion } from 'motion/react'
import {
  Activity,
  AlertCircle,
  ArrowRight,
  Bell,
  BriefcaseBusiness,
  Building2,
  ChevronDown,
  Compass,
  ExternalLink,
  Globe,
  GraduationCap,
  LayoutDashboard,
  LayoutGrid,
  Link2Off,
  Mail,
  MapPin,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Radar,
  RefreshCw,
  Settings,
  X,
} from 'lucide-react'
import OpportunitiesExplorer from './OpportunitiesExplorer'
import JobExplorer from './JobExplorer'
import CompaniesExplorer from './CompaniesExplorer'
import SourcesExplorer from './SourcesExplorer'
import ActivityExplorer from './ActivityExplorer'
import SettingsExplorer from './SettingsExplorer'
import PersonalAgent from './PersonalAgent'
import LinkedInOpportunitiesExplorer from './LinkedInOpportunitiesExplorer'
import JobDetailModal from './components/JobDetailModal'
import { CareerRadarOrbit } from './components/CareerRadarOrbit'
import { HeroSection } from './components/HeroSection'
import { DashboardStats } from './components/DashboardStats'
import { MonitoringTimeline } from './components/MonitoringTimeline'
import { ApplicationJourney } from './components/ApplicationJourney'
import { FinalCTA } from './components/FinalCTA'
import { VerificationBadge } from './components/VerificationBadge'
import api, {
  applyToJob,
  fetchApplications,
  saveJobApplication,
} from './services/api'
import type {
  ApplicationRecord,
  CompaniesResponse,
  Company,
  DashboardStats as DashboardStatsType,
  Job,
  JobsResponse,
} from './types'

type PageId =
  | 'daily-radar'
  | 'personal-agent'
  | 'overview'
  | 'opportunities'
  | 'jobs'
  | 'linkedin'
  | 'companies'
  | 'sources'
  | 'activity'
  | 'settings'

type DailyRadarView = 'jobs' | 'applications' | 'settings'

interface SchedulerSummary {
  scheduler_running: boolean
  company_monitor_scheduled: boolean
  next_run_time: string | null
  interval: string
}

interface ActivitySummary {
  results: Array<{
    id: number
    started_at: string
    completed_at: string | null
    status: string
  }>
}

const LOCAL_APPS_KEY = 'careerradar_applications_v1'

function loadLocalApplicationsList(): ApplicationRecord[] {
  try {
    const raw = window.localStorage.getItem(LOCAL_APPS_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw) as Record<string, ApplicationRecord>
    return Object.values(parsed)
  } catch {
    return []
  }
}

function formatLabel(value?: string | null): string {
  if (!value) return 'Unknown'
  return value
    .toLowerCase()
    .replaceAll('_', ' ')
    .replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function isRecentDiscovery(job: Job): boolean {
  const stamp = job.first_discovered_at || job.created_at
  if (!stamp) return false
  const ts = new Date(stamp).getTime()
  if (Number.isNaN(ts)) return false
  return Date.now() - ts < 72 * 60 * 60 * 1000
}

function getValidHttpUrl(url?: string | null): string | null {
  if (!url) return null
  const trimmed = url.trim()
  if (!trimmed) return null
  if (/^https?:\/\//i.test(trimmed)) return trimmed
  return null
}

const WORKSPACE_NAV: Array<{
  id: PageId
  label: string
  icon: typeof LayoutDashboard
}> = [
  { id: 'overview', label: 'Overview', icon: LayoutDashboard },
  { id: 'daily-radar', label: 'Daily Job Radar', icon: Radar },
  { id: 'personal-agent', label: 'Personal Job Agent', icon: Radar },
  { id: 'jobs', label: 'Discover Jobs', icon: BriefcaseBusiness },
  { id: 'opportunities', label: 'Opportunities', icon: Compass },
  { id: 'companies', label: 'Companies', icon: Building2 },
  { id: 'linkedin', label: 'LinkedIn Intel', icon: Mail },
]

const OPERATIONS_NAV: Array<{
  id: PageId
  label: string
  icon: typeof Activity
}> = [
  { id: 'activity', label: 'Activity', icon: Activity },
  { id: 'sources', label: 'Sources', icon: Globe },
  { id: 'settings', label: 'Settings', icon: Settings },
]

const QUICK_TRACK_FILTERS = [
  { key: 'all', label: 'All Roles' },
  { key: 'fresher', label: 'Fresher Friendly' },
  { key: 'internships', label: 'Internships' },
  { key: 'it', label: 'IT & Software' },
  { key: 'engineering', label: 'Engineering' },
  { key: 'finance_banking', label: 'Finance & Banking' },
  { key: 'non_it', label: 'Non-IT' },
  { key: 'experienced', label: 'Experienced' },
]

function App() {
  const [activePage, setActivePage] = useState<PageId>('overview')
  const [dailyRadarExpanded, setDailyRadarExpanded] = useState<boolean>(false)
  const [dailyRadarView, setDailyRadarView] = useState<DailyRadarView>('jobs')
  const [dailyRadarAppliedCount, setDailyRadarAppliedCount] = useState<number>(0)
  const [dailyRadarFrameHeight, setDailyRadarFrameHeight] = useState<number>(980)
  const [sidebarMinimized, setSidebarMinimized] = useState(false)
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false)

  const [feedMode, setFeedMode] = useState<'fresher_first' | 'all'>('fresher_first')
  const [explorerInitialView, setExplorerInitialView] = useState<string>('all')
  const [explorerInitialSearch, setExplorerInitialSearch] = useState<string>('')
  const [explorerInitialCity, setExplorerInitialCity] = useState<string>('')
  const [searchTriggerKey, setSearchTriggerKey] = useState<number>(0)

  const [stats, setStats] = useState<DashboardStatsType | null>(null)
  const [jobs, setJobs] = useState<Job[]>([])
  const [companies, setCompanies] = useState<Company[]>([])
  const [companiesWithCareerCount, setCompaniesWithCareerCount] = useState<number>(0)
  const [applications, setApplications] = useState<ApplicationRecord[]>(() =>
    loadLocalApplicationsList(),
  )
  const [scheduler, setScheduler] = useState<SchedulerSummary | null>(null)
  const [lastScanAt, setLastScanAt] = useState<string | null>(null)

  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [reloadTick, setReloadTick] = useState(0)
  const [jobLiveReady, setJobLiveReady] = useState(false)

  useEffect(() => {
    let active = true
    fetch('http://127.0.0.1:8787/api/dashboard', { cache: 'no-store' })
      .then((res) => (res.ok ? res.json() : null))
      .then((payload: { statuses?: Array<{ status: string }> } | null) => {
        if (!active || !payload?.statuses) return
        const sent = payload.statuses.filter((s) => s.status === 'Sent by email').length
        setDailyRadarAppliedCount(sent)
      })
      .catch(() => {
        // Daily Job Radar service may be stopped until launched
      })

    const onMessage = (event: MessageEvent) => {
      if (event.origin !== 'http://127.0.0.1:8787' && event.origin !== 'http://localhost:8787') {
        return
      }
      const msg = event.data as {
        type?: string
        height?: number
        appliedCount?: number
        view?: DailyRadarView
      } | null
      if (!msg || msg.type !== 'careerradar-daily-radar-meta') return
      if (typeof msg.height === 'number' && msg.height > 200) {
        setDailyRadarFrameHeight(Math.ceil(msg.height))
      }
      if (typeof msg.appliedCount === 'number') {
        setDailyRadarAppliedCount(msg.appliedCount)
      }
      if (msg.view === 'jobs' || msg.view === 'applications' || msg.view === 'settings') {
        setDailyRadarView(msg.view)
      }
    }
    window.addEventListener('message', onMessage)
    return () => {
      active = false
      window.removeEventListener('message', onMessage)
    }
  }, [])

  useEffect(() => {
    let active = true
    let lastChecked = ''
    let pending = false
    const update = async (force = false) => {
      if (pending) return
      pending = true
      try {
        const { data } = await api.post<{ fresh: boolean; checked_at: string | null }>('/api/jobs/live-refresh', null, { params: { force } })
        if (active) setJobLiveReady(data.fresh)
        if (active && data.fresh && data.checked_at && data.checked_at !== lastChecked) {
          lastChecked = data.checked_at
          setReloadTick(t => t + 1)
          window.dispatchEvent(new Event('careerradar-live-jobs-updated'))
        }
      } catch { if (active) setJobLiveReady(false) }
      finally { pending = false }
    }
    void update()
    const timer = setInterval(() => void update(), 5000)
    return () => { active = false; clearInterval(timer) }
  }, [])

  const [selectedJob, setSelectedJob] = useState<Job | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)

  useEffect(() => {
    let cancelled = false

    async function fetchOverviewData() {
      setLoading(true)
      setError('')

      const jobParams: Record<string, string | number | boolean> = {
        limit: 6,
        sort_by: 'newest',
        include_expired: false,
        live_only: true,
      }
      if (feedMode === 'fresher_first') {
        jobParams.category_view = 'fresher'
      }

      try {
        const [
          statsRes,
          jobsRes,
          companiesRes,
          careerCountRes,
          schedulerRes,
          activityRes,
          appsRes,
        ] = await Promise.allSettled([
          api.get<DashboardStatsType>('/api/dashboard/stats', { params: { live_only: true } }),
          api.get<JobsResponse>('/api/jobs', { params: jobParams }),
          api.get<CompaniesResponse>('/api/companies', {
            params: { limit: 4, offset: 0, sort_by: 'jobs_desc' },
          }),
          api.get<CompaniesResponse>('/api/companies', {
            params: { limit: 1, offset: 0, has_career_url: true },
          }),
          api.get<SchedulerSummary>('/api/monitor/scheduler'),
          api.get<ActivitySummary>('/api/activity', { params: { limit: 3 } }),
          fetchApplications(),
        ])

        if (cancelled) return

        if (statsRes.status === 'fulfilled') {
          setStats(statsRes.value.data)
        } else {
          setError(
            'Unable to reach the CareerRadar API. Ensure the backend service is running.',
          )
        }

        if (jobsRes.status === 'fulfilled') {
          setJobs(jobsRes.value.data.results || [])
        } else {
          setJobs([])
        }

        if (companiesRes.status === 'fulfilled') {
          setCompanies(companiesRes.value.data.results || [])
        } else {
          setCompanies([])
        }

        if (careerCountRes.status === 'fulfilled') {
          setCompaniesWithCareerCount(careerCountRes.value.data.total || 0)
        }

        if (schedulerRes.status === 'fulfilled') {
          setScheduler(schedulerRes.value.data)
        }

        if (activityRes.status === 'fulfilled') {
          const latest = activityRes.value.data.results?.[0]
          setLastScanAt(latest?.completed_at || latest?.started_at || null)
        }

        if (appsRes.status === 'fulfilled' && appsRes.value.table_ready) {
          setApplications(appsRes.value.results || [])
        } else {
          setApplications(loadLocalApplicationsList())
        }
      } catch {
        if (!cancelled) {
          setError('Unable to load dashboard intelligence.')
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    fetchOverviewData()
    return () => {
      cancelled = true
    }
  }, [feedMode, reloadTick])

  const handleNavigate = useCallback((page: PageId) => {
    setActivePage(page)
    if (page === 'daily-radar') {
      setDailyRadarExpanded(true)
    }
    setMobileSidebarOpen(false)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }, [])

  const openDailyRadarView = useCallback((view: DailyRadarView) => {
    setDailyRadarView(view)
    setDailyRadarExpanded(true)
    setActivePage('daily-radar')
    setMobileSidebarOpen(false)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }, [])

  const toggleDailyRadarAccordion = useCallback(() => {
    if (sidebarMinimized) {
      setSidebarMinimized(false)
      setDailyRadarExpanded(true)
      setActivePage('daily-radar')
      return
    }
    if (activePage !== 'daily-radar') {
      setDailyRadarExpanded(true)
      setActivePage('daily-radar')
      setMobileSidebarOpen(false)
      return
    }
    setDailyRadarExpanded((prev) => !prev)
  }, [activePage, sidebarMinimized])

  const openJobsWithCategory = useCallback(
    (category: string, query = '', city = '') => {
      setExplorerInitialView(category)
      setExplorerInitialSearch(query)
      setExplorerInitialCity(city)
      setSearchTriggerKey((prev) => prev + 1)
      handleNavigate('jobs')
    },
    [handleNavigate],
  )

  const handleHeroSearch = useCallback(
    (query: string, location: string) => {
      openJobsWithCategory('all', query, location)
    },
    [openJobsWithCategory],
  )

  const handleSelectJob = useCallback(async (job: Job) => {
    setSelectedJob(job)
    if (!job.record_id || job.is_shortlist_preview) return
    setDetailLoading(true)
    try {
      const response = await api.get<Job>(`/api/jobs/${job.record_id}`, { params: { live_only: true } })
      setSelectedJob(response.data)
    } catch {
      // Fall back cleanly to the card payload if detail endpoint fails
    } finally {
      setDetailLoading(false)
    }
  }, [])

  const handleSaveJob = useCallback(async (job: Job) => {
    const key = `job:${job.record_id}`
    try {
      const res = await saveJobApplication({
        application_key: key,
        record_id: job.record_id,
        company_id: job.company_id ?? null,
        company_name: job.company ?? null,
        job_title: job.job_title,
        city: job.city ?? null,
        opportunity_type: job.opportunity_type,
        eligibility_status: job.eligibility_status,
        job_url: job.job_url ?? null,
        application_url: job.application_url ?? null,
      })
      setApplications((prev) => {
        const filtered = prev.filter((item) => item.application_key !== key)
        return [res.application, ...filtered]
      })
    } catch {
      // Local fallback remains unaffected
    }
  }, [])

  const handleApplyJob = useCallback(async (job: Job) => {
    const key = `job:${job.record_id}`
    try {
      const res = await applyToJob({
        application_key: key,
        record_id: job.record_id,
        company_id: job.company_id ?? null,
        company_name: job.company ?? null,
        job_title: job.job_title,
        city: job.city ?? null,
        opportunity_type: job.opportunity_type,
        eligibility_status: job.eligibility_status,
        job_url: job.job_url ?? null,
        application_url: job.application_url ?? null,
      })
      setApplications((prev) => {
        const filtered = prev.filter((item) => item.application_key !== key)
        return [res.application, ...filtered]
      })
    } catch {
      // Keep UI interactive even if DB table migration is pending
    }
    const targetUrl = getValidHttpUrl(job.application_url || job.job_url)
    if (targetUrl) {
      window.open(targetUrl, '_blank', 'noopener,noreferrer')
    }
  }, [])

  const activeJobsCount = stats?.active_jobs ?? stats?.total_jobs ?? 0
  const unverifiedCount = stats?.verification?.unverified_publications ?? 0
  const verifiedOpportunitiesCount = Math.max(0, activeJobsCount - unverifiedCount)
  const selectedAppStatus = selectedJob
    ? applications.find(
        (app) =>
          app.record_id === selectedJob.record_id ||
          app.application_key === `job:${selectedJob.record_id}`,
      )?.status || null
    : null

  return (
    <MotionConfig reducedMotion="user">
      <div
        className={`cr-app ${sidebarMinimized ? 'cr-app--collapsed' : ''}`}
      >
        {mobileSidebarOpen && (
          <div
            className="cr-drawer-backdrop"
            onClick={() => setMobileSidebarOpen(false)}
            aria-hidden="true"
          />
        )}

        <aside
          className={`cr-sidebar ${mobileSidebarOpen ? 'cr-sidebar--open' : ''}`}
          aria-label="Primary navigation"
        >
          <div className="cr-sidebar__brand">
            <button
              type="button"
              className="cr-brand-btn"
              onClick={() => handleNavigate('overview')}
              title={sidebarMinimized ? 'CareerRadar Overview' : undefined}
            >
              <span className="cr-brand-btn__logo">
                <CareerRadarOrbit size="sm" />
              </span>
              {!sidebarMinimized && (
                <span className="cr-brand-btn__text">
                  <strong>CareerRadar</strong>
                  <small>Career Intelligence</small>
                </span>
              )}
            </button>

            <button
              type="button"
              className="cr-sidebar__collapse-btn"
              onClick={() => setSidebarMinimized((prev) => !prev)}
              aria-label={
                sidebarMinimized ? 'Expand sidebar' : 'Collapse sidebar'
              }
              title={sidebarMinimized ? 'Expand sidebar' : 'Collapse sidebar'}
            >
              {sidebarMinimized ? (
                <PanelLeftOpen size={17} />
              ) : (
                <PanelLeftClose size={17} />
              )}
            </button>

            <button
              type="button"
              className="cr-sidebar__mobile-close"
              onClick={() => setMobileSidebarOpen(false)}
              aria-label="Close navigation menu"
            >
              <X size={18} />
            </button>
          </div>

          <div className="cr-sidebar__scroll">
            <div className="cr-nav-group">
              {!sidebarMinimized && (
                <span className="cr-nav-group__label">Workspace</span>
              )}
              <nav aria-label="Workspace sections" className="cr-nav-list">
                {WORKSPACE_NAV.map((item) => {
                  const Icon = item.icon
                  const isActive = activePage === item.id

                  if (item.id === 'daily-radar') {
                    const isSubOpen = dailyRadarExpanded && !sidebarMinimized
                    return (
                      <div key={item.id} className="cr-nav-accordion">
                        <button
                          type="button"
                          className={`cr-nav-item cr-nav-accordion__trigger ${
                            isActive ? 'cr-nav-item--parent-active' : ''
                          }`}
                          onClick={toggleDailyRadarAccordion}
                          aria-expanded={isSubOpen}
                          aria-controls="daily-radar-submenu"
                          title={sidebarMinimized ? item.label : undefined}
                        >
                          <Icon size={18} className="cr-nav-item__icon" aria-hidden="true" />
                          {!sidebarMinimized && (
                            <>
                              <span className="cr-nav-item__label">{item.label}</span>
                              <ChevronDown
                                size={15}
                                className={`cr-nav-chevron ${isSubOpen ? 'cr-nav-chevron--open' : ''}`}
                                aria-hidden="true"
                              />
                            </>
                          )}
                        </button>

                        <AnimatePresence initial={false}>
                          {isSubOpen && (
                            <motion.div
                              id="daily-radar-submenu"
                              className="cr-nav-submenu"
                              initial={{ height: 0, opacity: 0 }}
                              animate={{ height: 'auto', opacity: 1 }}
                              exit={{ height: 0, opacity: 0 }}
                              transition={{ duration: 0.2, ease: 'easeOut' }}
                            >
                              <button
                                type="button"
                                className={`cr-nav-subitem ${
                                  isActive && dailyRadarView === 'jobs' ? 'cr-nav-subitem--active' : ''
                                }`}
                                onClick={() => openDailyRadarView('jobs')}
                                aria-current={isActive && dailyRadarView === 'jobs' ? 'page' : undefined}
                              >
                                <LayoutGrid size={15} className="cr-nav-subitem__icon" aria-hidden="true" />
                                <span className="cr-nav-subitem__label">Job dashboard</span>
                              </button>

                              <button
                                type="button"
                                className={`cr-nav-subitem ${
                                  isActive && dailyRadarView === 'applications' ? 'cr-nav-subitem--active' : ''
                                }`}
                                onClick={() => openDailyRadarView('applications')}
                                aria-current={isActive && dailyRadarView === 'applications' ? 'page' : undefined}
                              >
                                <BriefcaseBusiness size={15} className="cr-nav-subitem__icon" aria-hidden="true" />
                                <span className="cr-nav-subitem__label">Applications</span>
                                <span className="cr-nav-subitem__badge">{dailyRadarAppliedCount}</span>
                              </button>

                              <button
                                type="button"
                                className={`cr-nav-subitem ${
                                  isActive && dailyRadarView === 'settings' ? 'cr-nav-subitem--active' : ''
                                }`}
                                onClick={() => openDailyRadarView('settings')}
                                aria-current={isActive && dailyRadarView === 'settings' ? 'page' : undefined}
                              >
                                <Settings size={15} className="cr-nav-subitem__icon" aria-hidden="true" />
                                <span className="cr-nav-subitem__label">Application settings</span>
                              </button>
                            </motion.div>
                          )}
                        </AnimatePresence>
                      </div>
                    )
                  }

                  return (
                    <button
                      key={item.id}
                      type="button"
                      className={`cr-nav-item ${isActive ? 'cr-nav-item--active' : ''}`}
                      onClick={() => handleNavigate(item.id)}
                      aria-current={isActive ? 'page' : undefined}
                      title={sidebarMinimized ? item.label : undefined}
                    >
                      <Icon size={18} className="cr-nav-item__icon" aria-hidden="true" />
                      {!sidebarMinimized && (
                        <span className="cr-nav-item__label">{item.label}</span>
                      )}
                    </button>
                  )
                })}
              </nav>
            </div>

            <div className="cr-nav-group">
              {!sidebarMinimized && (
                <span className="cr-nav-group__label">Monitoring & Setup</span>
              )}
              <nav aria-label="Monitoring and settings" className="cr-nav-list">
                {OPERATIONS_NAV.map((item) => {
                  const Icon = item.icon
                  const isActive = activePage === item.id
                  return (
                    <button
                      key={item.id}
                      type="button"
                      className={`cr-nav-item ${isActive ? 'cr-nav-item--active' : ''}`}
                      onClick={() => handleNavigate(item.id)}
                      aria-current={isActive ? 'page' : undefined}
                      title={sidebarMinimized ? item.label : undefined}
                    >
                      <Icon size={18} className="cr-nav-item__icon" aria-hidden="true" />
                      {!sidebarMinimized && (
                        <span className="cr-nav-item__label">{item.label}</span>
                      )}
                    </button>
                  )
                })}
              </nav>
            </div>
          </div>

          <div className="cr-sidebar__footer">
            <div
              className="cr-profile-chip"
              title={
                sidebarMinimized
                  ? 'Candidate Profile & System Settings'
                  : undefined
              }
            >
              <span className="cr-profile-chip__avatar" aria-hidden="true">
                CR
              </span>
              {!sidebarMinimized && (
                <div className="cr-profile-chip__meta">
                  <strong>Candidate Workspace</strong>
                  <span>2026 Graduate Track</span>
                </div>
              )}
              {!sidebarMinimized && (
                <button
                  type="button"
                  className="cr-profile-chip__action"
                  onClick={() => handleNavigate('settings')}
                  aria-label="Open Settings"
                  title="Settings"
                >
                  <Settings size={15} />
                </button>
              )}
            </div>
          </div>
        </aside>

        <div className="cr-workspace">
          <header className="cr-mobile-topbar">
            <button
              type="button"
              className="cr-mobile-menu-btn"
              onClick={() => setMobileSidebarOpen(true)}
              aria-label="Open navigation menu"
            >
              <Menu size={20} />
            </button>
            <div className="cr-mobile-topbar__brand">
              <Radar size={18} className="cr-emerald-icon" aria-hidden="true" />
              <span>CareerRadar</span>
            </div>
            <button
              type="button"
              className="cr-mobile-topbar__cta"
              onClick={() => handleNavigate('jobs')}
            >
              Jobs
            </button>
          </header>

          <main className="cr-main">
            {!jobLiveReady && ['overview', 'jobs', 'opportunities', 'personal-agent'].includes(activePage) ? (
              <div className="explorer-state" role="status"><h2>Live job verification</h2>
                <p>Waiting for the backend to finish checking current employer listings. Ensure the updated CareerRadar backend is running.</p></div>
            ) : activePage === 'overview' ? (
              <div className="cr-overview">
                {error && (
                  <div className="cr-error-banner" role="alert">
                    <div className="cr-error-banner__msg">
                      <AlertCircle size={18} aria-hidden="true" />
                      <span>{error}</span>
                    </div>
                    <button
                      type="button"
                      className="cr-btn cr-btn--secondary"
                      onClick={() => setReloadTick((prev) => prev + 1)}
                    >
                      <RefreshCw size={14} aria-hidden="true" />
                      <span>Retry</span>
                    </button>
                  </div>
                )}

                <HeroSection
                  featuredJobs={jobs}
                  loadingJobs={loading}
                  companiesTracked={stats?.total_companies ?? 0}
                  schedulerActive={Boolean(scheduler?.scheduler_running)}
                  onExploreOpportunities={() => handleNavigate('jobs')}
                  onBrowseCompanies={() => handleNavigate('companies')}
                  onSearchSubmit={handleHeroSearch}
                  onSelectJob={handleSelectJob}
                />

                <DashboardStats
                  totalCompanies={stats?.total_companies ?? 0}
                  totalOpportunities={stats?.total_jobs ?? 0}
                  newOpportunities={activeJobsCount}
                  verifiedOpportunities={verifiedOpportunitiesCount}
                  loading={loading}
                />

                <section
                  className="cr-section cr-surface-card"
                  aria-label="Discover opportunities preview"
                >
                  <div className="cr-section__head">
                    <div>
                      <span className="cr-kicker">DISCOVER OPPORTUNITIES</span>
                      <h2 className="cr-section__title">
                        Verified active roles matched to your career stage
                      </h2>
                      <p className="cr-section__subtitle">
                        {feedMode === 'fresher_first'
                          ? 'Prioritizing entry-level, internship, and 2026 fresher-eligible vacancies first.'
                          : 'Displaying the newest verified openings across all experience levels.'}
                      </p>
                    </div>

                    <div className="cr-feed-controls">
                      <div
                        className="cr-segmented"
                        role="group"
                        aria-label="Opportunity feed priority"
                      >
                        <button
                          type="button"
                          className={`cr-segmented__btn ${feedMode === 'fresher_first' ? 'cr-segmented__btn--active' : ''}`}
                          onClick={() => setFeedMode('fresher_first')}
                        >
                          Fresher First
                        </button>
                        <button
                          type="button"
                          className={`cr-segmented__btn ${feedMode === 'all' ? 'cr-segmented__btn--active' : ''}`}
                          onClick={() => setFeedMode('all')}
                        >
                          All Stored
                        </button>
                      </div>

                      <button
                        type="button"
                        className="cr-btn cr-btn--primary"
                        onClick={() => handleNavigate('jobs')}
                      >
                        <span>View All Jobs</span>
                        <ArrowRight size={15} aria-hidden="true" />
                      </button>
                    </div>
                  </div>

                  <div className="cr-track-strip" aria-label="Quick career filters">
                    {QUICK_TRACK_FILTERS.map((track) => (
                      <button
                        key={track.key}
                        type="button"
                        className="cr-filter-chip"
                        onClick={() => openJobsWithCategory(track.key)}
                      >
                        {track.label}
                      </button>
                    ))}
                  </div>

                  {loading ? (
                    <div className="cr-job-preview-grid" aria-hidden="true">
                      {[0, 1, 2].map((item) => (
                        <div key={item} className="cr-opp-card cr-skeleton-card">
                          <div className="cr-skeleton cr-skeleton--line-sm" />
                          <div className="cr-skeleton cr-skeleton--line-lg" />
                          <div className="cr-skeleton cr-skeleton--line-md" />
                        </div>
                      ))}
                    </div>
                  ) : jobs.length === 0 ? (
                    <div className="cr-empty-box">
                      <BriefcaseBusiness size={26} aria-hidden="true" />
                      <h3>No active preview jobs returned right now</h3>
                      <p>
                        Open Discover Jobs to inspect all stored listings or run a scan
                        from Activity.
                      </p>
                    </div>
                  ) : (
                    <div className="cr-job-preview-grid">
                      {jobs.map((job) => {
                        const statusLabel =
                          job.verification_status ||
                          job.candidate_eligibility ||
                          job.publication_status
                        const recent = isRecentDiscovery(job)
                        const directUrl = getValidHttpUrl(
                          job.application_url || job.job_url,
                        )
                        return (
                          <article key={job.record_id} className="cr-opp-card">
                            <div className="cr-opp-card__top">
                              <span className="cr-opp-card__company">
                                {recent && (
                                  <span
                                    className="cr-pulse-dot cr-pulse-dot--active"
                                    title="Recently discovered"
                                  />
                                )}
                                {job.company || 'Employer Listing'}
                              </span>
                              <VerificationBadge status={statusLabel} size="sm" />
                            </div>

                            <h3 className="cr-opp-card__title">
                              <button
                                type="button"
                                className="cr-opp-card__title-btn"
                                onClick={() => handleSelectJob(job)}
                              >
                                {job.job_title}
                              </button>
                            </h3>

                            <div className="cr-opp-card__meta">
                              <span>
                                <MapPin size={13} aria-hidden="true" />
                                {job.city || job.location || 'Location in listing'}
                              </span>
                              <span>
                                {formatLabel(
                                  job.employment_type || job.opportunity_type,
                                )}
                              </span>
                            </div>

                            <div className="cr-opp-card__tags">
                              {(job.skills || job.technologies || [])
                                .slice(0, 3)
                                .map((skill) => (
                                  <span key={skill} className="cr-skill-tag">
                                    {skill}
                                  </span>
                                ))}
                            </div>

                            <div className="cr-opp-card__actions">
                              <button
                                type="button"
                                className="cr-btn cr-btn--secondary cr-btn--sm"
                                onClick={() => handleSelectJob(job)}
                              >
                                Inspect Role
                              </button>
                              {directUrl && (
                                <button
                                  type="button"
                                  className="cr-btn cr-btn--ghost cr-btn--sm"
                                  onClick={() => handleApplyJob(job)}
                                >
                                  <span>Apply</span>
                                  <ExternalLink size={13} aria-hidden="true" />
                                </button>
                              )}
                            </div>
                          </article>
                        )
                      })}
                    </div>
                  )}
                </section>

                <section
                  className="cr-mint-cta"
                  aria-label="Fresher and early-career opportunities"
                >
                  <div className="cr-mint-cta__body">
                    <span className="cr-kicker">EARLY-CAREER FOCUS</span>
                    <h2 className="cr-mint-cta__title">Starting your career?</h2>
                    <p className="cr-mint-cta__copy">
                      Explore verified fresher roles, graduate trainee cohorts, and
                      internships evaluated specifically against entry-level eligibility.
                    </p>
                  </div>
                  <div className="cr-mint-cta__actions">
                    <button
                      type="button"
                      className="cr-btn cr-btn--primary"
                      onClick={() => openJobsWithCategory('fresher')}
                    >
                      <GraduationCap size={16} aria-hidden="true" />
                      <span>Explore Fresher Roles</span>
                    </button>
                    <button
                      type="button"
                      className="cr-btn cr-btn--secondary"
                      onClick={() => openJobsWithCategory('internships')}
                    >
                      <span>View Internships</span>
                    </button>
                  </div>
                </section>

                <section
                  className="cr-section cr-surface-card"
                  aria-label="Company hiring directory preview"
                >
                  <div className="cr-section__head">
                    <div>
                      <span className="cr-kicker">COMPANY DIRECTORY</span>
                      <h2 className="cr-section__title">
                        Know where companies are hiring.
                      </h2>
                      <p className="cr-section__subtitle">
                        Inspect official employer websites, verified career pages, and
                        live open role counts across{' '}
                        {(stats?.total_companies ?? 0).toLocaleString()} indexed
                        companies.
                      </p>
                    </div>
                    <button
                      type="button"
                      className="cr-btn cr-btn--secondary"
                      onClick={() => handleNavigate('companies')}
                    >
                      <span>Explore All Companies</span>
                      <ArrowRight size={15} aria-hidden="true" />
                    </button>
                  </div>

                  {loading ? (
                    <div className="cr-company-preview-grid" aria-hidden="true">
                      {[0, 1, 2, 3].map((item) => (
                        <div key={item} className="cr-company-card cr-skeleton-card">
                          <div className="cr-skeleton cr-skeleton--line-lg" />
                          <div className="cr-skeleton cr-skeleton--line-md" />
                        </div>
                      ))}
                    </div>
                  ) : companies.length === 0 ? (
                    <div className="cr-empty-box">
                      <Building2 size={26} aria-hidden="true" />
                      <h3>Company directory unavailable</h3>
                      <p>Open the Companies section to retry loading records.</p>
                    </div>
                  ) : (
                    <div className="cr-company-preview-grid">
                      {companies.map((company) => {
                        const careerUrl = getValidHttpUrl(company.career_url)
                        const websiteUrl = getValidHttpUrl(company.website)
                        const statusLabel = careerUrl
                          ? company.verification_status === 'CAREER_PAGE_FOUND'
                            ? 'Verified'
                            : 'Information'
                          : company.verification_status || 'Pending'

                        return (
                          <article key={company.id} className="cr-company-card">
                            <div className="cr-company-card__top">
                              <strong className="cr-company-card__name">
                                {company.name}
                              </strong>
                              <VerificationBadge
                                status={statusLabel}
                                label={
                                  careerUrl
                                    ? company.verification_status ===
                                      'CAREER_PAGE_FOUND'
                                      ? 'Career Page Verified'
                                      : 'Career Page Discovered'
                                    : 'Career Page Unavailable'
                                }
                                size="sm"
                              />
                            </div>

                            <div className="cr-company-card__meta">
                              <span>
                                <MapPin size={13} aria-hidden="true" />
                                {company.city || 'Location unlisted'}
                              </span>
                              <span className="cr-company-card__jobs">
                                {company.job_count} open{' '}
                                {company.job_count === 1 ? 'role' : 'roles'}
                              </span>
                            </div>

                            <div className="cr-company-card__links">
                              {websiteUrl && (
                                <a
                                  href={websiteUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="cr-link-inline"
                                >
                                  <Globe size={13} aria-hidden="true" />
                                  <span>Website</span>
                                </a>
                              )}
                              {careerUrl ? (
                                <a
                                  href={careerUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="cr-btn cr-btn--secondary cr-btn--sm"
                                >
                                  <span>Visit Careers</span>
                                  <ExternalLink size={13} aria-hidden="true" />
                                </a>
                              ) : (
                                <span className="cr-muted-tag">
                                  <Link2Off size={12} aria-hidden="true" />
                                  <span>No career page URL</span>
                                </span>
                              )}
                            </div>
                          </article>
                        )
                      })}
                    </div>
                  )}
                </section>

                <MonitoringTimeline
                  companiesTracked={stats?.total_companies ?? 0}
                  companiesWithCareerUrl={companiesWithCareerCount}
                  activeJobs={activeJobsCount}
                  verifiedJobs={verifiedOpportunitiesCount}
                  lastScanAt={lastScanAt}
                  schedulerRunning={Boolean(scheduler?.scheduler_running)}
                  onViewActivity={() => handleNavigate('activity')}
                  onViewSources={() => handleNavigate('sources')}
                />

                <section
                  className="cr-alert-cta cr-surface-card"
                  aria-label="Job Alert subscriptions"
                >
                  <div className="cr-alert-cta__content">
                    <span className="cr-alert-cta__icon" aria-hidden="true">
                      <Bell size={20} />
                    </span>
                    <div>
                      <div className="cr-alert-cta__title-row">
                        <h2 className="cr-section__title">
                          Don&apos;t miss your next opportunity.
                        </h2>
                        <VerificationBadge
                          variant="info"
                          label="Coming Soon"
                          size="sm"
                        />
                      </div>
                      <p className="cr-section__subtitle">
                        Custom instant job-alert subscriptions are in development.
                        Meanwhile, review LinkedIn & Gmail job-alert notifications or
                        check live company scans.
                      </p>
                    </div>
                  </div>
                  <div className="cr-alert-cta__actions">
                    <button
                      type="button"
                      className="cr-btn cr-btn--disabled"
                      disabled
                      aria-disabled="true"
                      title="Job alert subscriptions are coming soon"
                    >
                      <Bell size={15} aria-hidden="true" />
                      <span>Create Job Alert (Coming Soon)</span>
                    </button>
                    <button
                      type="button"
                      className="cr-btn cr-btn--secondary"
                      onClick={() => handleNavigate('linkedin')}
                    >
                      <Mail size={15} aria-hidden="true" />
                      <span>Open LinkedIn & Gmail Intel</span>
                    </button>
                  </div>
                </section>

                <ApplicationJourney
                  applications={applications}
                  loading={loading}
                  onManageApplications={() => handleNavigate('jobs')}
                />

                <FinalCTA onStartExploring={() => handleNavigate('jobs')} />
              </div>
            ) : activePage === 'daily-radar' ? (
              <section className="cr-daily-radar-section">
                <header className="cr-daily-radar-header">
                  <div>
                    <span className="cr-kicker">AUTOMATED DAILY FEED</span>
                    <h1>Daily Job Radar</h1>
                  </div>
                  <a
                    className="cr-btn cr-btn--secondary cr-btn--sm"
                    href={`http://127.0.0.1:8787/?view=${dailyRadarView}`}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    <span>Open separately</span>
                    <ExternalLink size={15} aria-hidden="true" />
                  </a>
                </header>
                <iframe
                  title="Daily Job Radar"
                  className="cr-daily-radar-frame"
                  src={`http://127.0.0.1:8787/?embed=true&view=${dailyRadarView}`}
                  scrolling="no"
                  style={{ height: `${dailyRadarFrameHeight}px` }}
                />
              </section>
            ) : activePage === 'personal-agent' ? (
              <PersonalAgent />
            ) : activePage === 'opportunities' ? (
              <OpportunitiesExplorer />
            ) : activePage === 'jobs' ? (
              <JobExplorer
                key={`${explorerInitialView}-${explorerInitialSearch}-${explorerInitialCity}-${searchTriggerKey}`}
                initialCategoryView={explorerInitialView}
                initialSearch={explorerInitialSearch}
                initialCity={explorerInitialCity}
              />
            ) : activePage === 'linkedin' ? (
              <LinkedInOpportunitiesExplorer />
            ) : activePage === 'companies' ? (
              <CompaniesExplorer />
            ) : activePage === 'sources' ? (
              <SourcesExplorer />
            ) : activePage === 'activity' ? (
              <ActivityExplorer />
            ) : (
              <SettingsExplorer />
            )}
          </main>
        </div>

        <JobDetailModal
          job={selectedJob}
          loading={detailLoading}
          onClose={() => setSelectedJob(null)}
          formatLabel={formatLabel}
          applicationStatus={selectedAppStatus}
          onSaveJob={handleSaveJob}
          onApplyJob={handleApplyJob}
        />
      </div>
    </MotionConfig>
  )
}

export default App
