import React, { useEffect, useRef, useState } from 'react'
import { Briefcase, Building2, CheckCircle2, Sparkles } from 'lucide-react'

interface StatMetric {
  id: string
  label: string
  value: number
  helper: string
  icon: React.ReactNode
}

interface DashboardStatsProps {
  totalCompanies: number
  totalOpportunities: number
  newOpportunities: number
  verifiedOpportunities: number
  loading: boolean
}

function useCountUp(target: number, enabled: boolean) {
  const [display, setDisplay] = useState(0)
  const hasAnimatedRef = useRef(false)

  useEffect(() => {
    if (!enabled) return
    const reduced =
      typeof window !== 'undefined' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches

    if (reduced || hasAnimatedRef.current) {
      setDisplay(target)
      return
    }

    const duration = 700
    const start = performance.now()
    let rafId = 0

    const tick = (now: number) => {
      const elapsed = now - start
      const progress = Math.min(1, elapsed / duration)
      const eased = 1 - Math.pow(1 - progress, 3)
      setDisplay(Math.round(target * eased))
      if (progress < 1) {
        rafId = window.requestAnimationFrame(tick)
      } else {
        hasAnimatedRef.current = true
      }
    }

    rafId = window.requestAnimationFrame(tick)
    return () => window.cancelAnimationFrame(rafId)
  }, [target, enabled])

  return display
}

const MetricCard: React.FC<{
  metric: StatMetric
  loading: boolean
}> = ({ metric, loading }) => {
  const animated = useCountUp(metric.value, !loading)

  if (loading) {
    return (
      <div className="cr-stat-card cr-stat-card--loading" aria-hidden="true">
        <div className="cr-stat-card__top">
          <div className="cr-skeleton cr-skeleton--icon" />
          <div className="cr-skeleton cr-skeleton--line-sm" />
        </div>
        <div className="cr-skeleton cr-skeleton--metric" />
        <div className="cr-skeleton cr-skeleton--line-md" />
      </div>
    )
  }

  return (
    <article className="cr-stat-card">
      <div className="cr-stat-card__top">
        <span className="cr-stat-card__icon" aria-hidden="true">
          {metric.icon}
        </span>
        <span className="cr-stat-card__label">{metric.label}</span>
      </div>
      <div className="cr-stat-card__value">
        {animated.toLocaleString()}
      </div>
      <p className="cr-stat-card__helper">{metric.helper}</p>
    </article>
  )
}

export const DashboardStats: React.FC<DashboardStatsProps> = ({
  totalCompanies,
  totalOpportunities,
  newOpportunities,
  verifiedOpportunities,
  loading,
}) => {
  const metrics: StatMetric[] = [
    {
      id: 'companies',
      label: 'Total Companies',
      value: totalCompanies,
      helper: 'Official websites & career sources indexed',
      icon: <Building2 size={18} />,
    },
    {
      id: 'total-jobs',
      label: 'Total Opportunities',
      value: totalOpportunities,
      helper: 'Tracked openings across active company portals',
      icon: <Briefcase size={18} />,
    },
    {
      id: 'new-jobs',
      label: 'Active Openings',
      value: newOpportunities,
      helper: 'Currently open listings passing expiry checks',
      icon: <Sparkles size={18} />,
    },
    {
      id: 'verified-jobs',
      label: 'Verified Opportunities',
      value: verifiedOpportunities,
      helper: 'Confirmed employer links & eligibility metadata',
      icon: <CheckCircle2 size={18} />,
    },
  ]

  return (
    <section
      className="cr-stats-grid"
      aria-label="Platform intelligence summary metrics"
    >
      {metrics.map((metric) => (
        <MetricCard key={metric.id} metric={metric} loading={loading} />
      ))}
    </section>
  )
}
