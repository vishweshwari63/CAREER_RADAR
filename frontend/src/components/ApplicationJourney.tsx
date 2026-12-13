import React from 'react'
import {
  ArrowRight,
  Award,
  Bookmark,
  CheckCircle2,
  ClipboardCheck,
  Send,
} from 'lucide-react'
import type { ApplicationRecord } from '../types'

interface ApplicationJourneyProps {
  applications: ApplicationRecord[]
  loading: boolean
  onManageApplications: () => void
}

export const ApplicationJourney: React.FC<ApplicationJourneyProps> = ({
  applications,
  loading,
  onManageApplications,
}) => {
  const counts = {
    SAVED: applications.filter((a) => a.status === 'SAVED').length,
    APPLIED: applications.filter((a) => a.status === 'APPLIED').length,
    ASSESSMENT: 0,
    INTERVIEW: applications.filter((a) => a.status === 'INTERVIEW').length,
    OFFER: applications.filter((a) => a.status === 'OFFER').length,
  }

  const stages = [
    {
      key: 'SAVED',
      label: 'Saved',
      count: counts.SAVED,
      description: 'Shortlisted roles queued for review',
      icon: <Bookmark size={17} />,
    },
    {
      key: 'APPLIED',
      label: 'Applied',
      count: counts.APPLIED,
      description: 'Submitted applications recorded',
      icon: <Send size={17} />,
    },
    {
      key: 'ASSESSMENT',
      label: 'Assessment',
      count: counts.ASSESSMENT,
      description: 'Coding & technical screenings',
      icon: <ClipboardCheck size={17} />,
    },
    {
      key: 'INTERVIEW',
      label: 'Interview',
      count: counts.INTERVIEW,
      description: 'Active hiring rounds in progress',
      icon: <CheckCircle2 size={17} />,
    },
    {
      key: 'OFFER',
      label: 'Offer',
      count: counts.OFFER,
      description: 'Final offers received',
      icon: <Award size={17} />,
    },
  ]

  const totalTracked = applications.length

  return (
    <section className="cr-section cr-surface-card" aria-label="Application Journey Tracker">
      <div className="cr-section__head">
        <div>
          <span className="cr-kicker">APPLICATION JOURNEY</span>
          <h2 className="cr-section__title">
            Track every step from bookmark to offer
          </h2>
          <p className="cr-section__subtitle">
            Keep your saved leads, submitted applications, and interview milestones
            organized in one place.
          </p>
        </div>

        <button
          type="button"
          className="cr-btn cr-btn--secondary"
          onClick={onManageApplications}
        >
          <span>Manage Applications</span>
          <ArrowRight size={15} aria-hidden="true" />
        </button>
      </div>

      {loading ? (
        <div className="cr-journey-grid" aria-hidden="true">
          {stages.map((s) => (
            <div key={s.key} className="cr-journey-stage cr-skeleton-card">
              <div className="cr-skeleton cr-skeleton--icon" />
              <div className="cr-skeleton cr-skeleton--metric" />
              <div className="cr-skeleton cr-skeleton--line-md" />
            </div>
          ))}
        </div>
      ) : (
        <>
          <div className="cr-journey-grid" role="list">
            {stages.map((stage, idx) => (
              <div
                key={stage.key}
                className={`cr-journey-stage ${stage.count > 0 ? 'cr-journey-stage--populated' : ''}`}
                role="listitem"
              >
                <div className="cr-journey-stage__top">
                  <span className="cr-journey-stage__icon" aria-hidden="true">
                    {stage.icon}
                  </span>
                  {idx < stages.length - 1 && (
                    <span className="cr-journey-stage__arrow" aria-hidden="true">
                      →
                    </span>
                  )}
                </div>
                <div className="cr-journey-stage__count">{stage.count}</div>
                <div className="cr-journey-stage__label">{stage.label}</div>
                <p className="cr-journey-stage__desc">{stage.description}</p>
              </div>
            ))}
          </div>

          {totalTracked === 0 && (
            <div className="cr-inline-notice">
              <span>
                No applications tracked yet. Use <strong>Save Job</strong> or{' '}
                <strong>Apply Now</strong> inside Discover Jobs to start tracking your progress.
              </span>
            </div>
          )}
        </>
      )}
    </section>
  )
}
