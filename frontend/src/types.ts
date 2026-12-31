export interface DashboardStats {
  total_companies: number
  total_jobs: number
  active_jobs?: number
  expired_jobs?: number
  it_vs_non_it?: {
    it: number
    non_it: number
    unknown: number
  }
  opportunity_types: {
    employment: number
    internship: number
    training_program: number
    unknown: number
  }
  eligibility: {
    fresher: number
    experienced: number
    unknown: number
  }
  candidate_eligibility?: Record<string, number>
  experience_levels?: Record<string, number>
  industries?: Record<string, number>
  industry_coverage?: {
    supported_count: number
    populated_industries: string[]
    unpopulated_industries: string[]
  }
  verification: {
    manual_review: number
    pending_verification: number
    unverified_publications: number
  }
}

export interface CandidateProfile {
  graduation_year: number
  degree: string
  branch: string
  experience_years: number
  experience_months?: number
  skills: string[]
  preferred_locations: string[]
  preferred_industries?: string[]
}

export interface JobSource {
  source_url: string
  canonical_url?: string | null
  source_type: string | null
}

export interface Job {
  record_id: string
  company_id?: number | null
  company: string | null
  city?: string | null
  location?: string | null
  area?: string | null
  job_title: string
  normalized_title: string | null
  description: string | null
  opportunity_type: string
  employment_type?: string | null
  eligibility_status: string
  candidate_eligibility?: string | null
  eligibility_reason?: string | null
  publication_status: string
  review_status: string
  industry?: string | null
  industries?: string[]
  job_function?: string | null
  experience_min_months?: number | null
  experience_max_months?: number | null
  experience_level?: string | null
  original_experience_text?: string | null
  required_qualifications?: string[]
  graduation_years?: string[]
  salary_text?: string | null
  salary_min?: number | null
  salary_max?: number | null
  salary_currency?: string | null
  technologies: string[]
  experience_mentions: string[]
  experience?: string | null
  is_fresher_eligible?: boolean
  application_url?: string | null
  resolved_application_url?: string | null
  company_career_url?: string | null
  source_url?: string | null
  job_url?: string | null
  shortlist_bucket?: string | null
  is_shortlist_preview?: boolean
  verification_status?: string | null
  source_category?: string | null
  application_availability?: string | null
  has_valid_application_destination?: boolean
  verification_confidence?: number | null
  verification_evidence?: Array<{
    signal: string
    label: string
    points: number
    max_points: number
    met: boolean
    detail: string
  }>
  confidence_disclaimer?: string | null
  verification_reason?: string | null
  ats_platform?: string | null
  source_type?: string | null
  is_expired?: boolean
  reasons?: string[]
  graduation_eligibility?: {
    status?: string
    target_year?: number
    extracted_years?: number[]
    reason?: string
  } | null
  quality_issues: string[]
  is_duplicate: boolean
  duplicate_of: string | null
  sources: JobSource[]
  skills: string[]
  first_discovered_at?: string | null
  last_verified_at?: string | null
  created_at: string | null
  updated_at: string | null
}

export interface JobsResponse {
  total: number
  limit: number
  offset: number
  count: number
  has_next: boolean
  has_previous: boolean
  results: Job[]
}

export interface JobFilters {
  opportunity_types: string[]
  employment_types?: string[]
  eligibility_statuses: string[]
  candidate_eligibility_statuses?: string[]
  publication_statuses: string[]
  review_statuses: string[]
  cities?: string[]
  areas?: string[]
  skills?: string[]
  industries?: string[]
  present_industries?: string[]
  degrees?: string[]
  graduation_years?: string[]
  sources?: string[]
  experience_levels?: string[]
}

export interface FresherShortlistItem {
  record_id: string
  shortlist_bucket: 'READY_TO_APPLY' | 'INTERNSHIP' | 'ELIGIBILITY_REVIEW' | string
  is_shortlist_preview: boolean
  company_id?: number | null
  company: string | null
  city?: string | null
  job_title: string
  opportunity_type: string
  eligibility_status: string
  publication_status: string
  verification_status?: string | null
  experience?: string | null
  graduation_eligibility?: {
    status?: string
    target_year?: number
    extracted_years?: number[]
    reason?: string
  } | null
  skills: string[]
  technologies: string[]
  job_url?: string | null
  application_url?: string | null
  ats_platform?: string | null
  reasons?: string[]
}

export interface FresherShortlistResponse {
  database_modified: boolean
  candidate_profile?: {
    graduation_year?: number
    degree?: string
    branch?: string
    experience_years?: number
  }
  summary: {
    ready_to_apply: number
    internship: number
    eligibility_review: number
    total: number
  }
  results: FresherShortlistItem[]
}

export type ApplicationStatus =
  | 'SAVED'
  | 'APPLIED'
  | 'INTERVIEW'
  | 'OFFER'
  | 'REJECTED'
  | 'WITHDRAWN'

export interface ApplicationRecord {
  id: number
  application_key: string
  record_id?: string | null
  company_id?: number | null
  company_name?: string | null
  job_title: string
  city?: string | null
  opportunity_type?: string | null
  eligibility_status?: string | null
  job_url?: string | null
  application_url?: string | null
  status: ApplicationStatus | string
  notes?: string | null
  saved_at?: string | null
  applied_at?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface ApplicationsListResponse {
  table_ready: boolean
  migration_required?: string
  total: number
  results: ApplicationRecord[]
}

export interface ApplicationActionPayload {
  application_key?: string
  record_id?: string | null
  company_id?: number | null
  company_name?: string | null
  job_title: string
  city?: string | null
  opportunity_type?: string | null
  eligibility_status?: string | null
  job_url?: string | null
  application_url?: string | null
  notes?: string | null
}

export interface Company {
  id: number
  name: string
  job_count: number
  website?: string | null
  address?: string | null
  city?: string | null
  area?: string | null
  industry?: string | null
  category?: string | null
  business_status?: string | null
  career_url?: string | null
  has_career_url?: boolean
  ats_platform?: string | null
  verification_status?: string | null
  monitoring_enabled?: boolean
  career_monitoring_status?: string | null
  last_scanned_at?: string | null
  next_scan_at?: string | null
  last_scan_status?: string | null
}

export interface CompanyFilters {
  cities: string[]
  areas_by_city: Record<string, string[]>
  verification_statuses: string[]
  industries: string[]
  ats_platforms: string[]
}

export interface LocationOption {
  city: string
  areas: string[]
}

export interface LocationsResponse {
  locations: LocationOption[]
}

export interface CompaniesResponse {
  total: number
  limit: number
  offset: number
  count: number
  has_next: boolean
  has_previous: boolean
  results: Company[]
}

export interface CompanyJob {
  record_id: string
  job_title: string
  opportunity_type: string
  eligibility_status: string
  publication_status: string
  review_status: string
}

export interface CompanyDetails extends Company {
  jobs: CompanyJob[]
}

export interface LinkedInOpportunity {
  live_checked_at?: string | null
  id: number
  opportunity_uid: string
  collection_source: string
  gmail_message_id?: string | null
  source_url?: string | null
  raw_subject?: string | null
  company_name?: string | null
  matched_company_id?: number | null
  job_title: string
  normalized_title: string
  location?: string | null
  experience_requirement?: string | null
  graduation_year_eligibility?: string | null
  required_skills: string[]
  salary?: string | null
  application_url?: string | null
  career_page_url?: string | null
  recruiter_email?: string | null
  posted_date?: string | null
  deadline?: string | null
  classification: string
  eligibility_match_score: number
  eligibility_reason?: string | null
  employer_verified: boolean
  official_website_url?: string | null
  application_link_status: string
  verification_status: string
  source_category?: string | null
  application_availability?: string | null
  has_valid_application_destination?: boolean
  resolved_application_url?: string | null
  verification_confidence?: number | null
  verification_evidence?: Array<{
    signal: string
    label: string
    points: number
    max_points: number
    met: boolean
    detail: string
  }>
  confidence_disclaimer?: string | null
  verification_reason?: string | null
  is_expired: boolean
  is_duplicate_of_existing: boolean
  duplicate_job_record_id?: string | null
  suspicious_flags: string[]
  validation_notes: string[]
  user_status: 'NEW' | 'SAVED' | 'APPLIED' | 'DISMISSED' | string
  saved_at?: string | null
  applied_at?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface LinkedInOpportunitiesResponse {
  table_ready: boolean
  migration_required?: string
  total: number
  limit: number
  offset: number
  tab_counts: {
    all: number
    new: number
    fresher: number
    internship: number
    needs_verification: number
    expired: number
    saved: number
    applied: number
  }
  results: LinkedInOpportunity[]
}

export interface GmailOAuthStatus {
  oauth_client_configured: boolean
  refresh_token_configured: boolean
  ready: boolean
  scope: string
  token_path: string
}