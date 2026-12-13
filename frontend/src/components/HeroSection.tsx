import React, { useState } from 'react'
import {
  ArrowRight,
  Building2,
  MapPin,
  Radar,
  Search,
  ShieldCheck,
} from 'lucide-react'
import type { Job } from '../types'
import { CareerRadarOrbit } from './CareerRadarOrbit'
import { MotivationalQuote } from './MotivationalQuote'
import { VerificationBadge } from './VerificationBadge'

interface HeroSectionProps {
  featuredJobs: Job[]
  loadingJobs: boolean
  companiesTracked: number
  schedulerActive: boolean
  onExploreOpportunities: () => void
  onBrowseCompanies: () => void
  onSearchSubmit: (query: string, location: string) => void
  onSelectJob: (job: Job) => void
}

export const HeroSection: React.FC<HeroSectionProps> = ({
  featuredJobs,
  loadingJobs,
  companiesTracked,
  schedulerActive,
  onExploreOpportunities,
  onBrowseCompanies,
  onSearchSubmit,
  onSelectJob,
}) => {
  const [query, setQuery] = useState('')
  const [location, setLocation] = useState('')

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    onSearchSubmit(query.trim(), location.trim())
  }

  const previewCards = featuredJobs.slice(0, 2)

  return (
    <section className="cr-hero" aria-label="CareerRadar Platform Overview">
      <div className="cr-hero__content">
        <span className="cr-pill-badge">
          <Radar size={13} aria-hidden="true" />
          CAREER INTELLIGENCE PLATFORM
        </span>

        <h1 className="cr-hero__title">
          Your next opportunity starts here.
        </h1>

        <p className="cr-hero__subtitle">
          Monitor verified company career pages, discover genuine early-career
          and experienced openings, and track every application with real-time
          source transparency.
        </p>

        <div className="cr-hero__actions">
          <button
            type="button"
            className="cr-btn cr-btn--primary"
            onClick={onExploreOpportunities}
          >
            <span>Explore Opportunities</span>
            <ArrowRight size={16} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="cr-btn cr-btn--secondary"
            onClick={onBrowseCompanies}
          >
            <Building2 size={16} aria-hidden="true" />
            <span>Browse Companies</span>
          </button>
        </div>

        <form
          className="cr-searchbar"
          onSubmit={handleSubmit}
          role="search"
          aria-label="Search opportunities"
        >
          <div className="cr-searchbar__field">
            <Search size={16} className="cr-searchbar__icon" aria-hidden="true" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Job title, company, or skills..."
              aria-label="Job title, company, or skills"
            />
          </div>

          <div className="cr-searchbar__divider" aria-hidden="true" />

          <div className="cr-searchbar__field cr-searchbar__field--location">
            <MapPin size={16} className="cr-searchbar__icon" aria-hidden="true" />
            <input
              type="text"
              value={location}
              onChange={(e) => setLocation(e.target.value)}
              placeholder="City or region (e.g. Bengaluru)"
              aria-label="Location"
            />
          </div>

          <button type="submit" className="cr-searchbar__submit">
            Search
          </button>
        </form>

        <MotivationalQuote />
      </div>

      <div className="cr-hero__visual">
        <div className="cr-hero__visual-stage">
          <div className="cr-hero__status-pill">
            <span
              className={`cr-pulse-dot ${schedulerActive ? 'cr-pulse-dot--active' : 'cr-pulse-dot--idle'}`}
              aria-hidden="true"
            />
            <span>
              {schedulerActive
                ? `Active Monitoring · ${companiesTracked.toLocaleString()} companies`
                : `${companiesTracked.toLocaleString()} companies indexed`}
            </span>
          </div>

          <div className="cr-hero__orbit-wrap">
            <CareerRadarOrbit size="hero" />
          </div>

          <div className="cr-hero__cards">
            {loadingJobs ? (
              <>
                <div className="cr-float-card cr-skeleton-card" aria-hidden="true">
                  <div className="cr-skeleton cr-skeleton--line-sm" />
                  <div className="cr-skeleton cr-skeleton--line-lg" />
                  <div className="cr-skeleton cr-skeleton--line-md" />
                </div>
                <div className="cr-float-card cr-skeleton-card" aria-hidden="true">
                  <div className="cr-skeleton cr-skeleton--line-sm" />
                  <div className="cr-skeleton cr-skeleton--line-lg" />
                  <div className="cr-skeleton cr-skeleton--line-md" />
                </div>
              </>
            ) : previewCards.length > 0 ? (
              previewCards.map((job, idx) => {
                const statusLabel =
                  job.verification_status ||
                  job.publication_status ||
                  (job.is_expired ? 'Expired' : 'Verified')
                return (
                  <button
                    key={job.record_id || `${job.job_title}-${idx}`}
                    type="button"
                    className={`cr-float-card ${idx === 1 ? 'cr-float-card--offset' : ''}`}
                    onClick={() => onSelectJob(job)}
                  >
                    <div className="cr-float-card__top">
                      <span className="cr-float-card__company">
                        {job.company || 'Verified Employer'}
                      </span>
                      <VerificationBadge status={statusLabel} size="sm" />
                    </div>
                    <strong className="cr-float-card__title">
                      {job.job_title}
                    </strong>
                    <div className="cr-float-card__meta">
                      <span>
                        <MapPin size={12} aria-hidden="true" />
                        {job.city || 'Location specified in listing'}
                      </span>
                      <span className="cr-float-card__tag">
                        {(job.employment_type || job.opportunity_type || 'Role')
                          .replace(/_/g, ' ')}
                      </span>
                    </div>
                  </button>
                )
              })
            ) : (
              <div className="cr-float-card cr-float-card--empty">
                <div className="cr-float-card__top">
                  <span className="cr-float-card__company">Live Index</span>
                  <ShieldCheck size={16} className="cr-emerald-icon" aria-hidden="true" />
                </div>
                <strong className="cr-float-card__title">
                  Career page monitoring ready
                </strong>
                <p className="cr-float-card__empty-copy">
                  Explore tracked companies and incoming opportunities across all sources.
                </p>
              </div>
            )}
          </div>
        </div>
      </div>
    </section>
  )
}
