import React from 'react'
import {
  Building2,
  CheckCircle2,
  Clock,
  Globe,
  Radar,
} from 'lucide-react'

interface MonitoringTimelineProps {
  companiesTracked: number
  companiesWithCareerUrl: number
  activeJobs: number
  verifiedJobs: number
  lastScanAt?: string | null
  schedulerRunning: boolean
  onViewActivity: () => void
  onViewSources: () => void
}

function formatScanTime(raw?: string | null): string {
  if (!raw) return 'Awaiting latest scan'
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return 'Recent scan recorded'
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export const MonitoringTimeline: React.FC<MonitoringTimelineProps> = ({
  companiesTracked,
  companiesWithCareerUrl,
  activeJobs,
  verifiedJobs,
  lastScanAt,
  schedulerRunning,
  onViewActivity,
  onViewSources,
}) => {
  const stages = [
    {
      step: '01',
      title: 'Company Registered',
      metric: `${companiesTracked.toLocaleString()} indexed`,
      detail: 'Verified company entities mapped to official domains',
      icon: <Building2 size={18} />,
      done: companiesTracked > 0,
    },
    {
      step: '02',
      title: 'Career Page Discovered',
      metric: `${companiesWithCareerUrl.toLocaleString()} portals`,
      detail: 'Direct ATS boards & career endpoints monitored',
      icon: <Globe size={18} />,
      done: companiesWithCareerUrl > 0,
    },
    {
      step: '03',
      title: 'Job Opportunity Found',
      metric: `${activeJobs.toLocaleString()} active`,
      detail: 'Structured extraction for role, skills & location',
      icon: <Radar size={18} />,
      done: activeJobs > 0,
    },
    {
      step: '04',
      title: 'Opportunity Verified',
      metric: `${verifiedJobs.toLocaleString()} verified`,
      detail: 'Checked for direct links, duplicates & active status',
      icon: <CheckCircle2 size={18} />,
      done: verifiedJobs > 0,
    },
  ]

  return (
    <section className="cr-section cr-surface-card" aria-label="Company monitoring pipeline">
      <div className="cr-section__head">
        <div>
          <span className="cr-kicker">COMPANY MONITORING</span>
          <h2 className="cr-section__title">
            Transparent four-stage discovery pipeline
          </h2>
          <p className="cr-section__subtitle">
            Every role is traced from verified employer registration through career
            portal scanning and link validation.
          </p>
        </div>

        <div className="cr-timeline-meta">
          <span className="cr-status-pill">
            <span
              className={`cr-pulse-dot ${schedulerRunning ? 'cr-pulse-dot--active' : 'cr-pulse-dot--idle'}`}
              aria-hidden="true"
            />
            {schedulerRunning ? 'Monitor Active' : 'Manual / Scheduled'}
          </span>
          <span className="cr-timestamp">
            <Clock size={13} aria-hidden="true" />
            Last scan: {formatScanTime(lastScanAt)}
          </span>
        </div>
      </div>

      <div className="cr-stepper" role="list">
        {stages.map((stage, idx) => (
          <div
            key={stage.step}
            className={`cr-step ${stage.done ? 'cr-step--active' : ''}`}
            role="listitem"
          >
            <div className="cr-step__header">
              <span className="cr-step__icon" aria-hidden="true">
                {stage.icon}
              </span>
              {idx < stages.length - 1 && (
                <span className="cr-step__connector" aria-hidden="true" />
              )}
            </div>
            <div className="cr-step__body">
              <span className="cr-step__num">Stage {stage.step}</span>
              <h3 className="cr-step__title">{stage.title}</h3>
              <span className="cr-step__metric">{stage.metric}</span>
              <p className="cr-step__detail">{stage.detail}</p>
            </div>
          </div>
        ))}
      </div>

      <div className="cr-section__foot">
        <button
          type="button"
          className="cr-btn cr-btn--secondary"
          onClick={onViewActivity}
        >
          View Scan Activity
        </button>
        <button
          type="button"
          className="cr-link-btn"
          onClick={onViewSources}
        >
          Inspect Data Sources
        </button>
      </div>
    </section>
  )
}
