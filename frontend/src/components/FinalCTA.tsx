import React from 'react'
import { ArrowRight } from 'lucide-react'
import { CareerRadarOrbit } from './CareerRadarOrbit'

interface FinalCTAProps {
  onStartExploring: () => void
}

export const FinalCTA: React.FC<FinalCTAProps> = ({ onStartExploring }) => {
  return (
    <section className="cr-final-cta" aria-label="Start exploring CareerRadar">
      <div className="cr-final-cta__bg-orbit" aria-hidden="true">
        <CareerRadarOrbit size="hero" showPulse={false} />
      </div>

      <div className="cr-final-cta__content">
        <span className="cr-final-cta__kicker">CAREER INTELLIGENCE</span>
        <h2 className="cr-final-cta__title">
          Your career search deserves a smarter approach.
        </h2>
        <p className="cr-final-cta__copy">
          Filter verified openings by eligibility, inspect official company career
          pages, and manage every application with complete clarity.
        </p>
        <button
          type="button"
          className="cr-btn cr-btn--ivory"
          onClick={onStartExploring}
        >
          <span>Start Exploring</span>
          <ArrowRight size={16} aria-hidden="true" />
        </button>
      </div>
    </section>
  )
}
