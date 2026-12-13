import React, { useEffect, useState } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import { Sparkles } from 'lucide-react'

const QUOTES = [
  'Opportunities grow where clarity meets preparation.',
  'Stay informed. Stay ready.',
  'Track the signal, not the noise.',
  'Your next role begins with better visibility.',
  'Consistent preparation turns leads into offers.',
  'Discover real hiring before everyone else.',
]

export const MotivationalQuote: React.FC = () => {
  const [index, setIndex] = useState(0)
  const [reducedMotion, setReducedMotion] = useState(() =>
    typeof window !== 'undefined' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  )

  useEffect(() => {
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)')
    const onChange = () => setReducedMotion(mq.matches)
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])

  useEffect(() => {
    if (reducedMotion) return
    const timer = window.setInterval(() => {
      setIndex((prev) => (prev + 1) % QUOTES.length)
    }, 5200)
    return () => window.clearInterval(timer)
  }, [reducedMotion])

  return (
    <div className="cr-quote" aria-live="polite">
      <span className="cr-quote__icon" aria-hidden="true">
        <Sparkles size={14} />
      </span>
      <div className="cr-quote__viewport">
        {reducedMotion ? (
          <p className="cr-quote__text">{QUOTES[index]}</p>
        ) : (
          <AnimatePresence mode="wait">
            <motion.p
              key={QUOTES[index]}
              className="cr-quote__text"
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.45, ease: 'easeOut' }}
            >
              {QUOTES[index]}
            </motion.p>
          </AnimatePresence>
        )}
      </div>
    </div>
  )
}
