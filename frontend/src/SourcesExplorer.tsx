import { useEffect, useState } from 'react'
import { motion } from 'motion/react'
import {
  Database, RefreshCw, Search, CheckCircle2,
  AlertCircle, Clock3, ShieldCheck, Globe
} from 'lucide-react'
import api from './services/api'

interface Source {
  name: string
  category: string
  integration: string
  status: string
  adapter_available: boolean
  readiness_status: string
}

interface SourcesTransparency {
  inaccessible_or_pending_sources: Array<{
    name: string
    category: string
    status: string
    reason: string
  }>
  ats_without_dedicated_api_adapter: Array<{
    platform: string
    companies_detected_in_db: number
    collection_method: string
  }>
  company_audit_failures: {
    websites_unavailable: number
    no_career_page_found: number
    manual_review_companies: number
  }
  unsupported_or_unpopulated_industries: string[]
}

interface SourcesResponse {
  total_sources: number
  ats_count: number
  job_board_count: number
  results: Source[]
  transparency?: SourcesTransparency
}

function SourcesExplorer() {
  const [data, setData] = useState<SourcesResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [filter, setFilter] = useState('ALL')
  const [search, setSearch] = useState('')

  const [reloadTick, setReloadTick] = useState(0)

  useEffect(() => {
    let cancelled = false
    async function run() {
      setLoading(true)
      setError('')
      try {
        const response = await api.get<SourcesResponse>('/api/sources')
        if (!cancelled) {
          setData(response.data)
        }
      } catch {
        if (!cancelled) {
          setError('Unable to load sources. Check the backend connection.')
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }
    run()
    return () => {
      cancelled = true
    }
  }, [reloadTick])

  const sources = (data?.results ?? []).filter(source => {
    const matchesFilter = filter === 'ALL' || source.category === filter
    const matchesSearch = source.name.toLowerCase().includes(search.toLowerCase())
    return matchesFilter && matchesSearch
  })

  function statusClass(status: string) {
    if (status === 'ACTIVE') return 'source-status active'
    if (status === 'RATE_LIMITED') return 'source-status limited'
    return 'source-status disconnected'
  }

  function readinessClass(status: string) {
    if (status === 'READY') return 'readiness ready'
    if (status === 'AUTHORIZATION_REQUIRED') return 'readiness authorization'
    if (status === 'NOT_CHECKED') return 'readiness unchecked'
    return 'readiness unavailable'
  }

  return (
    <div className="sources-page">
      <div className="sources-heading">
        <div>
          <span className="section-kicker">INTEGRATION CENTRE</span>
          <h2>Job Sources</h2>
          <p>Manage and monitor platforms connected to CareerRadar.</p>
        </div>
        <button className="sources-refresh" onClick={() => setReloadTick(t => t + 1)} disabled={loading}>
          <RefreshCw size={16} className={loading ? 'spin' : ''} />
          Refresh
        </button>
      </div>

      <div className="sources-stats">
        <div className="source-stat-card">
          <div className="source-stat-icon lavender"><Database size={21} /></div>
          <span>Total sources</span>
          <strong>{data?.total_sources ?? 0}</strong>
        </div>
        <div className="source-stat-card">
          <div className="source-stat-icon peach"><Globe size={21} /></div>
          <span>ATS platforms</span>
          <strong>{data?.ats_count ?? 0}</strong>
        </div>
        <div className="source-stat-card">
          <div className="source-stat-icon mint"><BriefcaseIcon /></div>
          <span>Job boards</span>
          <strong>{data?.job_board_count ?? 0}</strong>
        </div>
        <div className="source-stat-card">
          <div className="source-stat-icon blue"><ShieldCheck size={21} /></div>
          <span>Adapters available</span>
          <strong>{data?.results.filter(s => s.adapter_available).length ?? 0}</strong>
        </div>
      </div>

      <div className="sources-toolbar">
        <div className="sources-search">
          <Search size={17} />
          <input
            value={search}
            onChange={e => setSearch(e.target.value)}
            placeholder="Search platforms..."
          />
        </div>
        <div className="source-filters">
          {['ALL', 'ATS', 'JOB_BOARD'].map(item => (
            <button
              key={item}
              className={filter === item ? 'selected' : ''}
              onClick={() => setFilter(item)}
            >
              {item === 'JOB_BOARD' ? 'Job Boards' : item === 'ALL' ? 'All Sources' : 'ATS'}
            </button>
          ))}
        </div>
      </div>

      {error && <div className="error-message">{error} <button onClick={() => setReloadTick(t => t + 1)}>Retry</button></div>}

      {loading && !data ? (
        <div className="sources-empty">Loading integrations...</div>
      ) : (
        <div className="sources-grid">
          {sources.map((source, index) => (
            <motion.div
              key={source.name}
              className="source-card"
              initial={{ opacity: 0, y: 15 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: index * 0.035 }}
              whileHover={{ y: -4 }}
            >
              <div className="source-card-top">
                <div className="source-platform-icon">
                  {source.name.slice(0, 2).toUpperCase()}
                </div>
                <span className="source-category">
                  {source.category === 'JOB_BOARD' ? 'JOB BOARD' : 'ATS'}
                </span>
              </div>

              <h3>{source.name}</h3>
              <p className="source-integration">{source.integration.replaceAll('_', ' ')}</p>

              <div className="source-detail">
                <span>Connection</span>
                <span className={statusClass(source.status)}>
                  {source.status.replaceAll('_', ' ')}
                </span>
              </div>

              <div className="source-detail">
                <span>Adapter</span>
                <span className={source.adapter_available ? 'source-status active' : 'source-status disconnected'}>
                  {source.adapter_available ? 'Available' : 'Not available'}
                </span>
              </div>

              <div className="source-readiness">
                {source.readiness_status === 'READY' ? (
                  <CheckCircle2 size={15} />
                ) : source.readiness_status === 'AUTHORIZATION_REQUIRED' ? (
                  <ShieldCheck size={15} />
                ) : (
                  <Clock3 size={15} />
                )}
                <span className={readinessClass(source.readiness_status)}>
                  {source.readiness_status.replaceAll('_', ' ')}
                </span>
              </div>
            </motion.div>
          ))}
        </div>
      )}

      {!loading && sources.length === 0 && (
        <div className="sources-empty">
          <AlertCircle size={24} />
          No matching sources found.
        </div>
      )}

      {data?.transparency && (
        <div className="panel" style={{ marginTop: 22, padding: 20 }}>
          <div className="panel-heading">
            <div>
              <span className="section-kicker">TRANSPARENCY REPORT</span>
              <h3>Inaccessible Sources &amp; Industry Coverage Gaps</h3>
              <p>Honest reporting of disconnected boards, blocked career pages, and industries with zero active listings yet.</p>
            </div>
            <AlertCircle size={20} className="quality-icon" />
          </div>
          <div className="transparency-grid">
            <div>
              <strong>Company site coverage gaps</strong>
              <p>
                Websites unavailable: {data.transparency.company_audit_failures.websites_unavailable} ·
                No career page found: {data.transparency.company_audit_failures.no_career_page_found} ·
                Manual review / WAF: {data.transparency.company_audit_failures.manual_review_companies}
              </p>
            </div>
            <div>
              <strong>Industries with 0 collected jobs so far</strong>
              <div className="job-skills" style={{ marginTop: 8 }}>
                {data.transparency.unsupported_or_unpopulated_industries.length > 0
                  ? data.transparency.unsupported_or_unpopulated_industries.map(ind => (
                      <span key={ind}>{ind}</span>
                    ))
                  : <span>All 20 industry groups populated</span>}
              </div>
            </div>
          </div>
        </div>
      )}

      <div className="sources-note">
        <ShieldCheck size={18} />
        <div>
          <p>Only authorized integrations will collect job data. Registered sources are not necessarily connected or actively collecting vacancies.</p>
          <p>Workflows remain separated: Company Monitoring, ATS Collection (Greenhouse/Lever/Workday), Job Boards, Gmail LinkedIn Alert Ingestion (readonly), and Outbound Gmail Notifications (gmail.send).</p>
        </div>
      </div>
    </div>
  )
}

function BriefcaseIcon() {
  return <Database size={21} />
}

export default SourcesExplorer
