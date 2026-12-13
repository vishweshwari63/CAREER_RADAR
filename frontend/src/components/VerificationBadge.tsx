import React from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Info,
  Lock,
  XCircle,
} from 'lucide-react'

export type VerificationVariant =
  | 'verified'
  | 'needs_review'
  | 'expired'
  | 'restricted'
  | 'pending'
  | 'info'

interface VerificationBadgeProps {
  status?: string | null
  variant?: VerificationVariant
  label?: string
  size?: 'sm' | 'md'
}

function resolveVerificationVariant(
  status?: string | null
): { variant: VerificationVariant; text: string } {
  const raw = (status || '').trim()
  const norm = raw.toLowerCase()

  if (
    norm === 'verified' ||
    norm === 'verified_active' ||
    norm === 'eligible' ||
    norm === 'active' ||
    norm === 'found' ||
    norm === 'official'
  ) {
    return {
      variant: 'verified',
      text: norm === 'verified_active' ? 'Verified' : raw || 'Verified',
    }
  }
  if (
    norm === 'access_restricted' ||
    norm === 'access restricted' ||
    norm === 'waf_or_auth_blocked'
  ) {
    return {
      variant: 'restricted',
      text: raw ? raw.replace(/_/g, ' ') : 'Access Restricted',
    }
  }
  if (
    norm === 'needs_verification' ||
    norm === 'needs verification' ||
    norm === 'needs_review' ||
    norm === 'needs review' ||
    norm === 'manual_review' ||
    norm === 'manual review' ||
    norm === 'check_eligibility' ||
    norm === 'needs_research'
  ) {
    return {
      variant: 'needs_review',
      text: raw ? raw.replace(/_/g, ' ') : 'Needs Verification',
    }
  }
  if (
    norm === 'expired' ||
    norm === 'closed' ||
    norm === 'expired_or_closed' ||
    norm === 'invalid_url' ||
    norm === 'not_eligible' ||
    norm === 'unavailable' ||
    norm === 'website_unavailable' ||
    norm === 'invalid' ||
    norm === 'rejected'
  ) {
    return {
      variant: 'expired',
      text: raw ? raw.replace(/_/g, ' ') : 'Expired',
    }
  }
  if (norm === 'info' || norm === 'information' || norm === 'discovered') {
    return {
      variant: 'info',
      text: raw ? raw.replace(/_/g, ' ') : 'Information',
    }
  }
  return {
    variant: 'pending',
    text: raw ? raw.replace(/_/g, ' ') : 'Unverified',
  }
}

export const VerificationBadge: React.FC<VerificationBadgeProps> = ({
  status,
  variant,
  label,
  size = 'sm',
}) => {
  const resolved = resolveVerificationVariant(status)
  const finalVariant = variant ?? resolved.variant
  const finalLabel = label ?? resolved.text

  const Icon =
    finalVariant === 'verified'
      ? CheckCircle2
      : finalVariant === 'needs_review'
        ? AlertTriangle
        : finalVariant === 'expired'
          ? XCircle
          : finalVariant === 'restricted'
            ? Lock
            : finalVariant === 'info'
              ? Info
              : Clock

  return (
    <span
      className={`cr-vbadge cr-vbadge--${finalVariant} cr-vbadge--${size}`}
    >
      <Icon size={size === 'sm' ? 12 : 14} aria-hidden="true" />
      <span>{finalLabel}</span>
    </span>
  )
}
