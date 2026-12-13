import { useEffect, useState } from 'react'
import { motion } from 'motion/react'
import {
  Clock3,
  Globe,
  GraduationCap,
  MapPin,
  RefreshCw,
  Save,
  Server,
  Settings,
  ShieldCheck,
} from 'lucide-react'
import api, {
  fetchCandidateProfile,
  fetchCollectionStatus,
  fetchNotificationStatus,
  updateCandidateProfile,
} from './services/api'
import type { CandidateProfile } from './types'

interface HealthResponse {
  status: string
  service: string
}

interface SchedulerResponse {
  scheduler_running: boolean
  timezone?: string
  company_monitor_scheduled: boolean
  next_run_time: string | null
  interval: string
  ats_collection_scheduled?: boolean
  ats_collection_next_run_time?: string | null
  ats_collection_interval?: string
  notification_delivery_scheduled?: boolean
  notification_next_run_time?: string | null
  notification_interval?: string
  notification_retry_scheduled?: boolean
  notification_retry_interval?: string
}

interface LocationGroup {
  city: string
  areas: string[]
}

interface LocationsResponse {
  locations: LocationGroup[]
}

export default function SettingsExplorer() {
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [scheduler, setScheduler] = useState<SchedulerResponse | null>(null)
  const [locations, setLocations] = useState<LocationGroup[]>([])
  const [profile, setProfile] = useState<CandidateProfile>({
    graduation_year: 2026,
    degree: 'B.E.',
    branch: 'Computer Science and Engineering',
    experience_years: 0,
    skills: [],
    preferred_locations: [],
  })
  const [skillsText, setSkillsText] = useState('')
  const [locationsText, setLocationsText] = useState('')
  const [savingProfile, setSavingProfile] = useState(false)
  const [profileBanner, setProfileBanner] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [reloadTick, setReloadTick] = useState(0)
  const [notifStatus, setNotifStatus] = useState<any>(null)
  const [collectionStatus, setCollectionStatus] = useState<any>(null)

  useEffect(() => {
    let cancelled = false
    async function run() {
      setLoading(true)
      setError('')

      try {
        const [healthRes, schedulerRes, locationsRes, profileRes, notifRes, colRes] = await Promise.all([
          api.get<HealthResponse>('/health'),
          api.get<SchedulerResponse>('/api/monitor/scheduler'),
          api.get<LocationsResponse>('/locations'),
          fetchCandidateProfile(),
          fetchNotificationStatus().catch(() => null),
          fetchCollectionStatus().catch(() => null),
        ])

        if (cancelled) return
        setHealth(healthRes.data)
        setScheduler(schedulerRes.data)
        setLocations(locationsRes.data.locations ?? [])
        setNotifStatus(notifRes)
        setCollectionStatus(colRes)
        if (profileRes?.profile) {
          setProfile(profileRes.profile)
          setSkillsText((profileRes.profile.skills || []).join(', '))
          setLocationsText((profileRes.profile.preferred_locations || []).join(', '))
        }
      } catch {
        if (!cancelled) {
          setError('Unable to load system status from the backend API.')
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

  async function handleSaveProfile(event: React.FormEvent) {
    event.preventDefault()
    setSavingProfile(true)
    setProfileBanner('')
    try {
      const payload: CandidateProfile = {
        ...profile,
        skills: skillsText.split(',').map(s => s.trim()).filter(Boolean),
        preferred_locations: locationsText.split(',').map(s => s.trim()).filter(Boolean),
      }
      const res = await updateCandidateProfile(payload)
      setProfile(res.profile)
      setSkillsText(res.profile.skills.join(', '))
      setLocationsText(res.profile.preferred_locations.join(', '))
      setProfileBanner(`Candidate profile saved. Recomputed eligibility across ${res.recomputed_jobs} stored jobs.`)
    } catch {
      setProfileBanner('Could not save candidate profile. Check backend connection.')
    } finally {
      setSavingProfile(false)
    }
  }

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
            <Settings size={14} /> WORKSPACE CONFIGURATION
          </span>
          <h2>Settings &amp; Candidate Profile</h2>
          <p>
            Configure your candidate profile for eligibility evaluation, inspect API connectivity, and review discovery locations.
          </p>
        </div>

        <button
          type="button"
          className="refresh-button"
          onClick={() => setReloadTick(t => t + 1)}
          disabled={loading}
        >
          <RefreshCw size={16} className={loading ? 'spin' : ''} />
          Refresh
        </button>
      </motion.div>

      {error && (
        <div className="error-message" style={{ marginBottom: 20 }}>
          {error}
          <button type="button" onClick={() => setReloadTick(t => t + 1)}>Retry</button>
        </div>
      )}

      {/* Configurable Candidate Profile */}
      <section className="panel settings-card" style={{ marginBottom: 22 }}>
        <div className="panel-heading">
          <div>
            <span className="section-kicker">ELIGIBILITY PROFILE</span>
            <h3>Candidate Profile</h3>
            <p>
              Eligibility is computed independently of job validity and never excludes jobs from storage or search.
            </p>
          </div>
          <GraduationCap size={22} className="quality-icon" />
        </div>

        {profileBanner && (
          <div className="explorer-banner" style={{ marginBottom: 14 }}>
            <span>{profileBanner}</span>
          </div>
        )}

        <form className="profile-form-grid" onSubmit={handleSaveProfile}>
          <label className="filter-field">
            <span>Graduation year</span>
            <input
              type="number"
              min={1990}
              max={2035}
              value={profile.graduation_year}
              onChange={e => setProfile({ ...profile, graduation_year: Number(e.target.value) || 2026 })}
            />
          </label>

          <label className="filter-field">
            <span>Degree</span>
            <input
              value={profile.degree}
              onChange={e => setProfile({ ...profile, degree: e.target.value })}
              placeholder="B.E., B.Tech, MBA, B.Com..."
            />
          </label>

          <label className="filter-field">
            <span>Branch / Specialization</span>
            <input
              value={profile.branch}
              onChange={e => setProfile({ ...profile, branch: e.target.value })}
              placeholder="Computer Science and Engineering"
            />
          </label>

          <label className="filter-field">
            <span>Experience (years)</span>
            <input
              type="number"
              min={0}
              max={50}
              step={0.5}
              value={profile.experience_years}
              onChange={e => setProfile({ ...profile, experience_years: Number(e.target.value) || 0 })}
            />
          </label>

          <label className="filter-field profile-field-wide">
            <span>Skills (comma separated)</span>
            <input
              value={skillsText}
              onChange={e => setSkillsText(e.target.value)}
              placeholder="Java, Python, React, SQL..."
            />
          </label>

          <label className="filter-field profile-field-wide">
            <span>Preferred locations (comma separated)</span>
            <input
              value={locationsText}
              onChange={e => setLocationsText(e.target.value)}
              placeholder="Chennai, Madurai, Bengaluru, Coimbatore"
            />
          </label>

          <div className="profile-form-actions">
            <button type="submit" className="primary-button" disabled={savingProfile}>
              <Save size={16} />
              {savingProfile ? 'Saving & Recomputing...' : 'Save Profile & Recompute Eligibility'}
            </button>
          </div>
        </form>
      </section>

      <section className="settings-grid">
        <div className="panel settings-card">
          <div className="panel-heading">
            <div>
              <span className="section-kicker">BACKEND CONNECTION</span>
              <h3>API Service</h3>
              <p>Active FastAPI server endpoint and health state.</p>
            </div>
            <Server size={21} className="quality-icon" />
          </div>

          <div className="settings-rows">
            <div className="settings-row">
              <span>API Base URL</span>
              <strong>{api.defaults.baseURL || 'Same origin'}</strong>
            </div>
            <div className="settings-row">
              <span>Service Name</span>
              <strong>{loading ? 'Checking...' : health?.service ?? 'Unavailable'}</strong>
            </div>
            <div className="settings-row">
              <span>Health Status</span>
              <span className={`settings-pill ${health?.status === 'healthy' ? 'ok' : ''}`}>
                <ShieldCheck size={14} />
                {loading ? 'Checking' : health?.status ?? 'Unknown'}
              </span>
            </div>
          </div>
        </div>

        <div className="panel settings-card">
          <div className="panel-heading">
            <div>
              <span className="section-kicker">AUTOMATION</span>
              <h3>Company Monitor Scheduler</h3>
              <p>Automated background scanning configuration.</p>
            </div>
            <Clock3 size={21} className="quality-icon" />
          </div>

          <div className="settings-rows">
            <div className="settings-row">
              <span>Scheduler State</span>
              <span className={`settings-pill ${scheduler?.scheduler_running ? 'ok' : ''}`}>
                {loading
                  ? 'Checking...'
                  : scheduler?.scheduler_running
                    ? 'Running'
                    : 'Stopped'}
              </span>
            </div>
            <div className="settings-row">
              <span>Company Monitor Interval</span>
              <strong>{scheduler?.interval ?? '—'}</strong>
            </div>
            <div className="settings-row">
              <span>Next Company Scan</span>
              <strong>
                {scheduler?.next_run_time
                  ? new Date(scheduler.next_run_time).toLocaleString()
                  : 'Not scheduled'}
              </strong>
            </div>
            <div className="settings-row">
              <span>ATS Collection Schedule</span>
              <strong>
                {scheduler?.ats_collection_scheduled
                  ? `${scheduler.ats_collection_interval} (Next: ${scheduler.ats_collection_next_run_time ? new Date(scheduler.ats_collection_next_run_time).toLocaleString() : 'Pending'})`
                  : 'Disabled'}
              </strong>
            </div>
            <div className="settings-row">
              <span>Outbound Gmail Notifications</span>
              <strong>
                {notifStatus?.gmail_oauth?.send_ready
                  ? `Ready (${notifStatus.recipient_masked}) · ${scheduler?.notification_interval || 'Scheduled'}`
                  : notifStatus?.gmail_oauth?.reauthorization_required
                    ? 'Needs Gmail re-authorization (gmail.send)'
                    : 'Missing NOTIFICATION_EMAIL or OAuth'}
              </strong>
            </div>
            <div className="settings-row">
              <span>Last ATS DB Save Count</span>
              <strong>
                {collectionStatus?.latest_scan
                  ? `${collectionStatus.latest_scan.records_saved} saved (${collectionStatus.latest_scan.status})`
                  : 'No ATS scan recorded yet'}
              </strong>
            </div>
          </div>
        </div>
      </section>

      <section className="panel settings-locations-panel">
        <div className="panel-heading">
          <div>
            <span className="section-kicker">DISCOVERY COVERAGE</span>
            <h3>Configured Target Locations</h3>
            <p>Cities and tech corridors monitored during company discovery.</p>
          </div>
          <Globe size={21} className="quality-icon" />
        </div>

        {loading && locations.length === 0 ? (
          <div className="explorer-state" style={{ minHeight: 140 }}>
            <RefreshCw className="spin" size={22} />
            <p>Loading configured locations...</p>
          </div>
        ) : locations.length === 0 ? (
          <div className="explorer-state" style={{ minHeight: 140 }}>
            <MapPin size={26} />
            <p>No discovery locations returned.</p>
          </div>
        ) : (
          <div className="settings-locations-grid">
            {locations.map(loc => (
              <div className="settings-location-card" key={loc.city}>
                <div className="settings-location-title">
                  <MapPin size={16} />
                  <strong>{loc.city}</strong>
                </div>
                <div className="job-skills">
                  {loc.areas.map(area => (
                    <span key={area}>{area}</span>
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
