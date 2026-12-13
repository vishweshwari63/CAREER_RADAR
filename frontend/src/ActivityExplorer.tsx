import { useEffect, useState } from 'react'
import { motion } from 'motion/react'
import { Activity, Bell, Clock3, RefreshCw, Database, CheckCircle2, Play, RotateCw } from 'lucide-react'
import api, {
  fetchCollectionStatus,
  fetchNotificationOutbox,
  fetchNotificationStatus,
  triggerCollectionRun,
  triggerProcessNotifications,
  triggerRetryFailedNotifications,
} from './services/api'

interface Scan {
  id: number
  scan_type: string
  status: string
  records_discovered: number
  records_saved: number
  records_failed: number
  started_at: string
  completed_at: string | null
}

interface ActivityResponse {
  total: number
  limit: number
  offset: number
  count: number
  results: Scan[]
}

function ActivityExplorer() {
  const [scans, setScans] = useState<Scan[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [reloadTick, setReloadTick] = useState(0)
  const [collectionStatus, setCollectionStatus] = useState<any>(null)
  const [notifStatus, setNotifStatus] = useState<any>(null)
  const [outboxItems, setOutboxItems] = useState<any[]>([])
  const [runningAction, setRunningAction] = useState('')
  const [actionMsg, setActionMsg] = useState('')

  useEffect(() => {
    let cancelled = false
    async function run() {
      setLoading(true)
      setError('')

      try {
        const [activityRes, colRes, notRes, outRes] = await Promise.allSettled([
          api.get<ActivityResponse>('/api/activity'),
          fetchCollectionStatus(),
          fetchNotificationStatus(),
          fetchNotificationOutbox({ limit: 10, offset: 0 }),
        ])
        if (cancelled) return
        if (activityRes.status === 'fulfilled') {
          setScans(activityRes.value.data.results ?? [])
        } else {
          setError('Unable to load activity. Please check the backend connection.')
        }
        if (colRes.status === 'fulfilled') setCollectionStatus(colRes.value)
        if (notRes.status === 'fulfilled') setNotifStatus(notRes.value)
        if (outRes.status === 'fulfilled') setOutboxItems(outRes.value.results ?? [])
      } catch {
        if (!cancelled) {
          setError('Unable to load activity. Please check the backend connection.')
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

  async function handleRunCollection() {
    setRunningAction('collect')
    setActionMsg('')
    try {
      const res = await triggerCollectionRun()
      const saved = res?.persistence?.new_jobs_saved ?? 0
      const dups = res?.persistence?.duplicates_skipped ?? 0
      const queued = res?.persistence?.notifications_queued ?? 0
      setActionMsg(
        res?.skipped_concurrent
          ? 'Collection is already running.'
          : `ATS collection finished: ${res?.total_jobs_collected ?? 0} collected, ${saved} new DB jobs, ${dups} duplicates skipped, ${queued} notifications queued.`,
      )
      setReloadTick(t => t + 1)
    } catch {
      setActionMsg('Unable to trigger ATS collection.')
    } finally {
      setRunningAction('')
    }
  }

  async function handleProcessOrRetry(mode: 'process' | 'retry') {
    setRunningAction(mode)
    setActionMsg('')
    try {
      const res =
        mode === 'process'
          ? await triggerProcessNotifications(20)
          : await triggerRetryFailedNotifications(20)
      setActionMsg(
        `Notifications ${mode}: ${res.sent ?? 0} sent, ${res.failed ?? 0} failed, ${res.skipped ?? 0} skipped.`,
      )
      setReloadTick(t => t + 1)
    } catch {
      setActionMsg('Notification processing failed.')
    } finally {
      setRunningAction('')
    }
  }

  return (
    <div className="dashboard-content">
      <motion.section
        className="page-heading"
        initial={{ opacity: 0, y: 15 }}
        animate={{ opacity: 1, y: 0 }}
      >
        <div>
          <span className="section-kicker">WORKSPACE MONITOR</span>
          <h2>Activity & Scan History</h2>
          <p>Track company discovery and job collection activity.</p>
        </div>

        <button className="refresh-button" onClick={() => setReloadTick(t => t + 1)}>
          <RefreshCw size={16} /> Refresh
        </button>
      </motion.section>

      <section className="stats-grid activity-stats">
        <div className="stat-card lavender">
          <div className="stat-icon"><Activity size={21} /></div>
          <p className="stat-title">Total scans</p>
          <h3>{scans.length}</h3>
          <p className="stat-description">Recorded scan activities</p>
        </div>

        <div className="stat-card mint">
          <div className="stat-icon"><Database size={21} /></div>
          <p className="stat-title">Records discovered</p>
          <h3>{scans.reduce((sum, scan) => sum + scan.records_discovered, 0)}</h3>
          <p className="stat-description">Across recorded scans</p>
        </div>

        <div className="stat-card blue">
          <div className="stat-icon"><CheckCircle2 size={21} /></div>
          <p className="stat-title">Records saved</p>
          <h3>{scans.reduce((sum, scan) => sum + scan.records_saved, 0)}</h3>
          <p className="stat-description">Successfully saved records</p>
        </div>

        <div className="stat-card peach">
          <div className="stat-icon"><Clock3 size={21} /></div>
          <p className="stat-title">Failed records</p>
          <h3>{scans.reduce((sum, scan) => sum + scan.records_failed, 0)}</h3>
          <p className="stat-description">Reported scan failures</p>
        </div>
      </section>

      {actionMsg && (
        <div className="cr-inline-notice" style={{ marginBottom: 16 }}>
          {actionMsg}
        </div>
      )}

      <section className="settings-grid" style={{ marginBottom: 22 }}>
        <div className="panel settings-card">
          <div className="panel-heading">
            <div>
              <span className="section-kicker">ATS COLLECTION PIPELINE</span>
              <h3>Greenhouse, Lever &amp; Workday</h3>
              <p>Persists verified openings directly into PostgreSQL.</p>
            </div>
            <button
              type="button"
              className="cr-btn cr-btn--secondary cr-btn--sm"
              disabled={runningAction === 'collect'}
              onClick={handleRunCollection}
            >
              <Play size={13} />
              <span>{runningAction === 'collect' ? 'Collecting...' : 'Run ATS Collection'}</span>
            </button>
          </div>
          <div className="settings-rows">
            <div className="settings-row">
              <span>Last ATS Scan Status</span>
              <strong>{collectionStatus?.latest_scan?.status ?? 'Not run yet'}</strong>
            </div>
            <div className="settings-row">
              <span>Jobs Collected / Saved (Last Run)</span>
              <strong>
                {collectionStatus?.latest_report?.total_jobs_collected ?? collectionStatus?.latest_scan?.records_discovered ?? 0} collected ·{' '}
                {collectionStatus?.latest_report?.persistence?.new_jobs_saved ?? collectionStatus?.latest_scan?.records_saved ?? 0} new saved
              </strong>
            </div>
            <div className="settings-row">
              <span>Duplicates Skipped / Collection Failures</span>
              <strong>
                {collectionStatus?.latest_report?.persistence?.duplicates_skipped ?? 0} duplicates ·{' '}
                {collectionStatus?.latest_report?.persistence?.collection_failures ?? collectionStatus?.latest_scan?.records_failed ?? 0} failed
              </strong>
            </div>
          </div>
        </div>

        <div className="panel settings-card">
          <div className="panel-heading">
            <div>
              <span className="section-kicker">OUTBOUND GMAIL NOTIFICATIONS</span>
              <h3>Notification Outbox</h3>
              <p>Idempotent queue separated from inbound Gmail LinkedIn alerts.</p>
            </div>
            <div style={{ display: 'flex', gap: 8 }}>
              <button
                type="button"
                className="cr-btn cr-btn--secondary cr-btn--sm"
                disabled={Boolean(runningAction)}
                onClick={() => handleProcessOrRetry('process')}
              >
                <Bell size={13} />
                <span>{runningAction === 'process' ? 'Sending...' : 'Send Pending'}</span>
              </button>
              <button
                type="button"
                className="cr-btn cr-btn--secondary cr-btn--sm"
                disabled={Boolean(runningAction)}
                onClick={() => handleProcessOrRetry('retry')}
              >
                <RotateCw size={13} />
                <span>Retry Failed</span>
              </button>
            </div>
          </div>
          <div className="settings-rows">
            <div className="settings-row">
              <span>Gmail Send Readiness</span>
              <strong>
                {notifStatus?.gmail_oauth?.send_ready
                  ? `Connected (${notifStatus.recipient_masked || 'Configured'})`
                  : notifStatus?.gmail_oauth?.reauthorization_required
                    ? 'Re-authorization required (gmail.send)'
                    : 'Not configured'}
              </strong>
            </div>
            <div className="settings-row">
              <span>Outbox Counts</span>
              <strong>
                Pending: {notifStatus?.counts?.pending ?? 0} · Sent: {notifStatus?.counts?.sent ?? 0} · Failed: {notifStatus?.counts?.failed ?? 0}
              </strong>
            </div>
            <div className="settings-row">
              <span>Recent Queued Items</span>
              <strong>{outboxItems.length} shown</strong>
            </div>
          </div>
        </div>
      </section>

      <section className="panel activity-panel">
        <div className="panel-heading">
          <div>
            <span className="section-kicker">SCAN LOG</span>
            <h3>Recent activity</h3>
            <p>History of recorded discovery operations.</p>
          </div>
        </div>

        {loading ? (
          <div className="activity-empty">Loading activity...</div>
        ) : error ? (
          <div className="activity-empty">{error}</div>
        ) : scans.length === 0 ? (
          <div className="activity-empty">
            <div className="activity-empty-icon">
              <Activity size={30} />
            </div>
            <h3>No activity recorded yet</h3>
            <p>
              Your discovery scans will appear here once scan-history
              logging is connected to the collection pipeline.
            </p>
          </div>
        ) : (
          <div className="activity-list">
            {scans.map(scan => (
              <div className="activity-row" key={scan.id}>
                <div className="activity-row-icon">
                  <Database size={19} />
                </div>

                <div className="activity-row-content">
                  <strong>{scan.scan_type.replaceAll('_', ' ')}</strong>
                  <span>{new Date(scan.started_at).toLocaleString()}</span>
                </div>

                <div className="activity-row-counts">
                  <span>Discovered: {scan.records_discovered}</span>
                  <span>Saved: {scan.records_saved}</span>
                  <span>Failed: {scan.records_failed}</span>
                </div>

                <span className={`activity-status ${scan.status.toLowerCase()}`}>
                  {scan.status}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}

export default ActivityExplorer