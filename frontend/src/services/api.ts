import axios from 'axios'
import type {
  ApplicationActionPayload,
  ApplicationRecord,
  ApplicationStatus,
  ApplicationsListResponse,
  CandidateProfile,
  FresherShortlistResponse,
  GmailOAuthStatus,
  LinkedInOpportunitiesResponse,
  LinkedInOpportunity,
} from '../types'

const apiBaseUrl =
  import.meta.env.VITE_API_BASE_URL?.trim() || 'http://127.0.0.1:8000'

const api = axios.create({
  baseURL: apiBaseUrl,
  timeout: 15000,
})

export async function fetchFresherShortlist(): Promise<FresherShortlistResponse> {
  const response = await api.get<FresherShortlistResponse>('/api/jobs/fresher-shortlist')
  return response.data
}

export async function fetchCandidateProfile(): Promise<{ profile: CandidateProfile }> {
  const response = await api.get<{ profile: CandidateProfile }>('/api/profile')
  return response.data
}

export async function updateCandidateProfile(
  payload: CandidateProfile,
): Promise<{ profile: CandidateProfile; recomputed_jobs: number }> {
  const response = await api.put<{ profile: CandidateProfile; recomputed_jobs: number }>(
    '/api/profile',
    payload,
  )
  return response.data
}

export async function fetchApplications(): Promise<ApplicationsListResponse> {
  const response = await api.get<ApplicationsListResponse>('/api/applications')
  return response.data
}

export async function saveJobApplication(
  payload: ApplicationActionPayload,
): Promise<{ saved: boolean; application: ApplicationRecord }> {
  const response = await api.post<{ saved: boolean; application: ApplicationRecord }>(
    '/api/applications/save',
    payload,
  )
  return response.data
}

export async function applyToJob(
  payload: ApplicationActionPayload,
): Promise<{ applied: boolean; application: ApplicationRecord }> {
  const response = await api.post<{ applied: boolean; application: ApplicationRecord }>(
    '/api/applications/apply',
    payload,
  )
  return response.data
}

export async function updateApplicationStatus(
  id: number,
  status: ApplicationStatus,
  notes?: string | null,
): Promise<{ application: ApplicationRecord }> {
  const response = await api.patch<{ application: ApplicationRecord }>(
    `/api/applications/${id}`,
    { status, notes: notes ?? undefined },
  )
  return response.data
}

export async function deleteApplication(id: number): Promise<{ deleted: boolean; id: number }> {
  const response = await api.delete<{ deleted: boolean; id: number }>(
    `/api/applications/${id}`,
  )
  return response.data
}

export async function fetchLinkedInOpportunities(params: {
  tab?: string
  live_only?: boolean
  search?: string
  limit?: number
  offset?: number
}): Promise<LinkedInOpportunitiesResponse> {
  const response = await api.get<LinkedInOpportunitiesResponse>('/api/linkedin-opportunities', {
    params,
  })
  return response.data
}

export interface LinkedInLiveStatus {
  fresh: boolean
  refreshing: boolean
  checked_at: string | null
  error: boolean
}

export async function refreshLinkedInLive(force = false): Promise<LinkedInLiveStatus> {
  const response = await api.post<LinkedInLiveStatus>('/api/linkedin-opportunities/live-refresh', null, { params: { force } })
  return response.data
}

export async function fetchLinkedInLiveStatus(): Promise<LinkedInLiveStatus> {
  const response = await api.get<LinkedInLiveStatus>('/api/linkedin-opportunities/live-status')
  return response.data
}

export async function fetchGmailOAuthStatus(): Promise<GmailOAuthStatus> {
  const response = await api.get<GmailOAuthStatus>('/api/linkedin-opportunities/gmail/status')
  return response.data
}

export async function submitLinkedInPost(payload: {
  post_url?: string
  post_text?: string
  career_page_url?: string
  fetch_public_metadata?: boolean
}): Promise<{ created: boolean; duplicate_detected: boolean; opportunity: LinkedInOpportunity }> {
  const response = await api.post('/api/linkedin-opportunities/submit-post', payload)
  return response.data
}

export async function parseJobAlertEmail(payload: {
  subject?: string
  plain_text?: string
  html_body?: string
}): Promise<{
  parsed_candidates: number
  created_count: number
  duplicate_count: number
  created: LinkedInOpportunity[]
}> {
  const response = await api.post('/api/linkedin-opportunities/parse-email', payload)
  return response.data
}

export async function syncGmailAlerts(payload?: {
  max_results?: number
  verify_live_links?: boolean
}): Promise<{
  fetched_candidates: number
  created_count: number
  duplicate_count: number
  created: LinkedInOpportunity[]
}> {
  const response = await api.post('/api/linkedin-opportunities/sync-gmail', payload || {})
  return response.data
}

export async function saveLinkedInOpportunity(
  id: number,
): Promise<{ opportunity: LinkedInOpportunity }> {
  const response = await api.post<{ opportunity: LinkedInOpportunity }>(
    `/api/linkedin-opportunities/${id}/save`,
  )
  return response.data
}

export async function applyLinkedInOpportunity(
  id: number,
): Promise<{ opportunity: LinkedInOpportunity }> {
  const response = await api.post<{ opportunity: LinkedInOpportunity }>(
    `/api/linkedin-opportunities/${id}/apply`,
  )
  return response.data
}

export async function verifyJobRecord(
  recordId: string,
  options?: { live_check?: boolean; persist?: boolean },
) {
  const response = await api.post(`/api/verification/jobs/${recordId}/verify`, {
    live_check: options?.live_check ?? true,
    persist: options?.persist ?? false,
  })
  return response.data
}

export async function verifyLinkedInRecord(
  oppId: number,
  options?: { live_check?: boolean; persist?: boolean },
) {
  const response = await api.post(`/api/verification/linkedin/${oppId}/verify`, {
    live_check: options?.live_check ?? true,
    persist: options?.persist ?? false,
  })
  return response.data
}

export async function fetchCollectionStatus() {
  const response = await api.get('/api/collection/status')
  return response.data
}

export async function triggerCollectionRun() {
  const response = await api.post('/api/collection/run', {
    verify_live_urls: false,
    notify_on_updates: false,
    write_json_artifacts: true,
  })
  return response.data
}

export async function fetchNotificationStatus() {
  const response = await api.get('/api/notifications/status')
  return response.data
}

export async function fetchNotificationOutbox(params?: {
  delivery_status?: string
  limit?: number
  offset?: number
}) {
  const response = await api.get('/api/notifications', { params })
  return response.data
}

export async function triggerProcessNotifications(limit = 20) {
  const response = await api.post('/api/notifications/process', { limit })
  return response.data
}

export async function triggerRetryFailedNotifications(limit = 20) {
  const response = await api.post('/api/notifications/retry', { limit })
  return response.data
}

export default api
