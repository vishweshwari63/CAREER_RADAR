import React from 'react'

interface CareerRadarOrbitProps {
  size?: 'sm' | 'md' | 'hero'
  className?: string
  showPulse?: boolean
}

export const CareerRadarOrbit: React.FC<CareerRadarOrbitProps> = ({
  size = 'md',
  className = '',
  showPulse = true,
}) => {
  const dimensions =
    size === 'sm' ? 32 : size === 'hero' ? 280 : 48

  return (
    <div
      className={`cr-orbit cr-orbit--${size} ${className}`.trim()}
      style={{ width: dimensions, height: dimensions }}
      aria-hidden="true"
    >
      <svg
        viewBox="0 0 200 200"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className="cr-orbit__svg"
      >
        <circle
          cx="100"
          cy="100"
          r="86"
          stroke="currentColor"
          strokeOpacity="0.16"
          strokeWidth="1.5"
          strokeDasharray="4 6"
        />
        <circle
          cx="100"
          cy="100"
          r="62"
          stroke="currentColor"
          strokeOpacity="0.22"
          strokeWidth="1.5"
        />
        <circle
          cx="100"
          cy="100"
          r="38"
          stroke="currentColor"
          strokeOpacity="0.28"
          strokeWidth="1.5"
        />
        <g className="cr-orbit__sweep">
          <path
            d="M100 14 A86 86 0 0 1 174 57"
            stroke="#087F5B"
            strokeWidth="3"
            strokeLinecap="round"
          />
          <circle cx="174" cy="57" r="4.5" fill="#087F5B" />
        </g>
        <circle cx="100" cy="100" r="14" fill="#DDF3E9" fillOpacity="0.9" />
        <circle cx="100" cy="100" r="6" fill="#087F5B" />
      </svg>
      {showPulse && size === 'hero' && (
        <span className="cr-orbit__beacon" />
      )}
    </div>
  )
}
