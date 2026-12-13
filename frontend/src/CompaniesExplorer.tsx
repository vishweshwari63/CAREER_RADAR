import { useEffect, useMemo, useState } from 'react'
import { motion } from 'motion/react'
import {
  Search,
  Building2,
  BriefcaseBusiness,
  ArrowUpDown,
  ExternalLink,
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  X,
  ShieldCheck,
  Clock3,
  AlertCircle,
  GraduationCap,
  MapPin,
  SlidersHorizontal,
  Radar,
  Globe,
  Link2Off,
  CalendarClock,
} from 'lucide-react'

import api from './services/api'

import type {
  Company,
  CompaniesResponse,
  CompanyDetails,
  CompanyFilters,
  LocationsResponse,
} from './types'

const CANONICAL_STATUSES = [
  'CAREER_PAGE_FOUND',
  'NO_CAREER_PAGE_FOUND',
  'MANUAL_REVIEW',
  'WEBSITE_UNAVAILABLE',
  'NEEDS_RESEARCH',
]

const emptyCompanyFilters: CompanyFilters = {
  cities: [],
  areas_by_city: {},
  verification_statuses: CANONICAL_STATUSES,
  industries: [],
  ats_platforms: [],
}

function formatLabel(value?: string | null) {
  if (!value) return 'Unknown'

  return value
    .toLowerCase()
    .replaceAll('_', ' ')
    .replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function getValidHttpUrl(url?: string | null): string | null {
  if (!url) return null
  const trimmed = url.trim()
  if (!trimmed) return null
  if (/^https?:\/\//i.test(trimmed)) return trimmed
  return null
}

function formatDateTime(value?: string | null, emptyFallback = 'Not available') {
  if (!value) return emptyFallback
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  return parsed.toLocaleString(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  })
}

const PAGE_SIZE = 9

function getVisiblePageNumbers(currentPage: number, totalPages: number): Array<number | 'ellipsis'> {
  if (totalPages <= 7) {
    return Array.from({ length: totalPages }, (_, index) => index)
  }
  const pages = new Set<number>([0, totalPages - 1, currentPage])
  if (currentPage - 1 > 0) pages.add(currentPage - 1)
  if (currentPage + 1 < totalPages - 1) pages.add(currentPage + 1)
  const sorted = Array.from(pages).sort((a, b) => a - b)
  const result: Array<number | 'ellipsis'> = []
  for (let i = 0; i < sorted.length; i += 1) {
    if (i > 0 && sorted[i] - sorted[i - 1] > 1) {
      result.push('ellipsis')
    }
    result.push(sorted[i])
  }
  return result
}

export default function CompaniesExplorer() {
  const [companies, setCompanies] = useState<Company[]>([])
  const [filterOptions, setFilterOptions] = useState<CompanyFilters>(emptyCompanyFilters)
  const [locationsAreas, setLocationsAreas] = useState<Record<string, string[]>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [search, setSearch] = useState('')
  const [selectedCity, setSelectedCity] = useState('')
  const [selectedArea, setSelectedArea] = useState('')
  const [selectedVerification, setSelectedVerification] = useState('')
  const [selectedHasCareerUrl, setSelectedHasCareerUrl] = useState<'' | 'true' | 'false'>('')
  const [selectedIndustry, setSelectedIndustry] = useState('')
  const [selectedAts, setSelectedAts] = useState('')
  const [sortBy, setSortBy] = useState('jobs_desc')
  const [page, setPage] = useState(0)
  const [total, setTotal] = useState(0)

  const [selectedCompany, setSelectedCompany] =
    useState<CompanyDetails | null>(null)

  const [detailLoading, setDetailLoading] = useState(false)

  useEffect(() => {
    let cancelled = false

    Promise.all([
      api.get<CompanyFilters>('/api/companies/filters'),
      api.get<LocationsResponse>('/locations').catch(() => ({ data: { locations: [] } })),
    ])
      .then(([filtersRes, locationsRes]) => {
        if (cancelled) return

        const mergedStatuses = Array.from(
          new Set([...CANONICAL_STATUSES, ...(filtersRes.data.verification_statuses || [])]),
        )

        setFilterOptions({
          ...filtersRes.data,
          verification_statuses: mergedStatuses,
        })

        const locMap: Record<string, string[]> = {}
        for (const item of locationsRes.data.locations || []) {
          if (item.city) {
            locMap[item.city] = item.areas || []
          }
        }
        setLocationsAreas(locMap)
      })
      .catch(() => {
        if (!cancelled) {
          console.error('Could not load company filter options')
        }
      })

    return () => {
      cancelled = true
    }
  }, [])

  const availableCities = useMemo(() => {
    const merged = new Set<string>([
      ...filterOptions.cities,
      ...Object.keys(locationsAreas),
    ])
    return Array.from(merged).sort((a, b) => a.localeCompare(b))
  }, [filterOptions.cities, locationsAreas])

  const availableAreas = useMemo(() => {
    if (!selectedCity) return []
    const backendAreas = filterOptions.areas_by_city[selectedCity] || []
    const configuredAreas = locationsAreas[selectedCity] || []
    const merged = new Set<string>([...configuredAreas, ...backendAreas])
    return Array.from(merged)
  }, [selectedCity, filterOptions.areas_by_city, locationsAreas])

  const hasActiveFilters = Boolean(
    search.trim() ||
      selectedCity ||
      selectedArea ||
      selectedVerification ||
      selectedHasCareerUrl ||
      selectedIndustry ||
      selectedAts
  )

  useEffect(() => {
    let cancelled = false

    const timer = setTimeout(async () => {
      try {
        setLoading(true)
        setError('')

        const response = await api.get<CompaniesResponse>(
          '/api/companies',
          {
            params: {
              search: search.trim() || undefined,
              city: selectedCity || undefined,
              area: selectedArea || undefined,
              verification_status: selectedVerification || undefined,
              has_career_url:
                selectedHasCareerUrl === ''
                  ? undefined
                  : selectedHasCareerUrl === 'true',
              industry: selectedIndustry || undefined,
              ats_platform: selectedAts || undefined,
              sort_by: sortBy,
              limit: PAGE_SIZE,
              offset: page * PAGE_SIZE,
            },
          }
        )

        if (!cancelled) {
          setCompanies(response.data.results)
          setTotal(response.data.total)
        }
      } catch {
        if (!cancelled) {
          setError('Unable to load companies. Check your backend connection.')
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }, 300)

    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [
    search,
    selectedCity,
    selectedArea,
    selectedVerification,
    selectedHasCareerUrl,
    selectedIndustry,
    selectedAts,
    sortBy,
    page,
  ])

  const handleCityChange = (nextCity: string) => {
    setSelectedCity(nextCity)
    setSelectedArea('')
    setPage(0)
  }

  const clearFilters = () => {
    setSearch('')
    setSelectedCity('')
    setSelectedArea('')
    setSelectedVerification('')
    setSelectedHasCareerUrl('')
    setSelectedIndustry('')
    setSelectedAts('')
    setPage(0)
  }

  const openCompany = async (companyId: number) => {
    try {
      setDetailLoading(true)
      setSelectedCompany(null)

      const response = await api.get<CompanyDetails>(
        `/api/companies/${companyId}`
      )

      setSelectedCompany(response.data)
    } catch {
      setError('Unable to load company details.')
    } finally {
      setDetailLoading(false)
    }
  }

  const totalPages = Math.ceil(total / PAGE_SIZE)
  const visiblePageNumbers = useMemo(
    () => getVisiblePageNumbers(page, totalPages),
    [page, totalPages],
  )

  const getStatusClass = (status?: string | null) => {
    const value = (status || '').toLowerCase()

    if (
      (value.includes('verified') && !value.includes('unverified')) ||
      value === 'career_page_found'
    ) {
      return 'status-success'
    }

    if (value.includes('manual') || value.includes('unavailable')) {
      return 'status-warning'
    }

    if (
      value.includes('pending') ||
      value.includes('unverified') ||
      value === 'needs_research'
    ) {
      return 'status-pending'
    }

    return 'status-neutral'
  }

  const modalWebsiteUrl = getValidHttpUrl(selectedCompany?.website)
  const modalCareerUrl = getValidHttpUrl(selectedCompany?.career_url)

  return (
    <div className="companies-page">

      <div className="companies-heading">
        <div>
          <span className="section-eyebrow">COMPANY INTELLIGENCE</span>
          <h1>Companies Explorer</h1>
          <p>Discover companies by location, industry, career page URL, and ATS readiness.</p>
        </div>

        <div className="companies-total">
          <Building2 size={20} />
          <div>
            <strong>{total.toLocaleString()}</strong>
            <span>{hasActiveFilters ? 'Filtered companies' : 'Companies tracked'}</span>
          </div>
        </div>
      </div>

      {/* Quick career-page status pills */}
      <div className="quick-track-bar" role="group" aria-label="Career page status filters">
        {(
          [
            ['', 'All Companies'],
            ['CAREER_PAGE_FOUND', 'Career Page Found'],
            ['NO_CAREER_PAGE_FOUND', 'No Career Page Found'],
            ['MANUAL_REVIEW', 'Manual Review'],
            ['WEBSITE_UNAVAILABLE', 'Website Unavailable'],
            ['NEEDS_RESEARCH', 'Needs Research'],
          ] as Array<[string, string]>
        ).map(([statusValue, label]) => (
          <button
            key={statusValue || 'all-statuses'}
            type="button"
            className={`quick-track-pill ${selectedVerification === statusValue ? 'active' : ''}`}
            onClick={() => {
              setSelectedVerification(statusValue)
              setPage(0)
            }}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="companies-toolbar">

        <div className="companies-search">
          <Search size={19} />
          <input
            type="text"
            placeholder="Search companies..."
            value={search}
            onChange={(event) => {
              setSearch(event.target.value)
              setPage(0)
            }}
          />

          {search && (
            <button
              type="button"
              onClick={() => {
                setSearch('')
                setPage(0)
              }}
              aria-label="Clear search"
            >
              <X size={17} />
            </button>
          )}
        </div>

        <div className="companies-sort">
          <ArrowUpDown size={17} />
          <select
            aria-label="Sort companies"
            value={sortBy}
            onChange={(event) => {
              setSortBy(event.target.value)
              setPage(0)
            }}
          >
            <option value="jobs_desc">Most opportunities</option>
            <option value="jobs_asc">Least opportunities</option>
            <option value="name_asc">Name: A to Z</option>
            <option value="name_desc">Name: Z to A</option>
          </select>
        </div>

      </div>

      <section className="explorer-filter-panel companies-filter-panel">
        <div className="filter-heading">
          <div>
            <SlidersHorizontal size={17} />
            <strong>Location &amp; Career-Page Filters</strong>
          </div>

          <button
            type="button"
            onClick={clearFilters}
            disabled={!hasActiveFilters}
          >
            Clear filters
          </button>
        </div>

        <div className="companies-filter-grid">

          <label className="filter-field">
            <span>City</span>
            <select
              aria-label="Filter by city"
              value={selectedCity}
              onChange={(event) => handleCityChange(event.target.value)}
            >
              <option value="">All cities</option>
              {availableCities.map((cityName) => (
                <option key={cityName} value={cityName}>
                  {cityName}
                </option>
              ))}
            </select>
          </label>

          <label className="filter-field">
            <span>Area</span>
            <select
              aria-label="Filter by area"
              value={selectedArea}
              disabled={!selectedCity || availableAreas.length === 0}
              onChange={(event) => {
                setSelectedArea(event.target.value)
                setPage(0)
              }}
            >
              <option value="">
                {!selectedCity
                  ? 'Select a city first'
                  : availableAreas.length === 0
                    ? 'No specific areas listed'
                    : 'All areas'}
              </option>
              {availableAreas.map((areaName) => (
                <option key={areaName} value={areaName}>
                  {areaName}
                </option>
              ))}
            </select>
          </label>

          <label className="filter-field">
            <span>Career-Page Verification</span>
            <select
              aria-label="Filter by verification status"
              value={selectedVerification}
              onChange={(event) => {
                setSelectedVerification(event.target.value)
                setPage(0)
              }}
            >
              <option value="">All statuses</option>
              {filterOptions.verification_statuses.map((status) => (
                <option key={status} value={status}>
                  {formatLabel(status)}
                </option>
              ))}
            </select>
          </label>

          <label className="filter-field">
            <span>Career Link Availability</span>
            <select
              aria-label="Filter by career page URL availability"
              value={selectedHasCareerUrl}
              onChange={(event) => {
                setSelectedHasCareerUrl(event.target.value as '' | 'true' | 'false')
                setPage(0)
              }}
            >
              <option value="">All companies</option>
              <option value="true">Has career URL</option>
              <option value="false">Missing career URL</option>
            </select>
          </label>

          {filterOptions.industries.length > 0 && (
            <label className="filter-field">
              <span>Industry</span>
              <select
                aria-label="Filter by industry"
                value={selectedIndustry}
                onChange={(event) => {
                  setSelectedIndustry(event.target.value)
                  setPage(0)
                }}
              >
                <option value="">All industries</option>
                {filterOptions.industries.map((ind) => (
                  <option key={ind} value={ind}>
                    {ind}
                  </option>
                ))}
              </select>
            </label>
          )}

          <label className="filter-field">
            <span>ATS Platform</span>
            <select
              aria-label="Filter by ATS platform"
              value={selectedAts}
              onChange={(event) => {
                setSelectedAts(event.target.value)
                setPage(0)
              }}
            >
              <option value="">All ATS platforms</option>
              {filterOptions.ats_platforms.map((ats) => (
                <option key={ats} value={ats}>
                  {ats}
                </option>
              ))}
            </select>
          </label>

        </div>
      </section>

      {error && (
        <div className="companies-error">
          <AlertCircle size={18} />
          <span>{error}</span>
          <button
            type="button"
            onClick={() => {
              setError('')
              setPage((current) => current)
            }}
          >
            Dismiss
          </button>
        </div>
      )}

      {loading ? (
        <div className="companies-loading">
          <RefreshCw className="spin-icon" size={25} />
          <p>Loading companies...</p>
        </div>
      ) : companies.length === 0 ? (
        <div className="companies-empty">
          <Building2 size={36} />
          <h3>No companies found</h3>
          <p>Try adjusting or clearing your location or career-page filters.</p>
          {hasActiveFilters && (
            <button type="button" className="companies-empty-reset" onClick={clearFilters}>
              Clear filters
            </button>
          )}
        </div>
      ) : (

        <motion.div
          className="companies-grid"
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.3 }}
        >

          {companies.map((company, index) => {
            const websiteUrl = getValidHttpUrl(company.website)
            const careerUrl = getValidHttpUrl(company.career_url)

            return (
              <motion.article
                key={company.id}
                className="company-card"
                role="button"
                tabIndex={0}
                onClick={() => openCompany(company.id)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault()
                    openCompany(company.id)
                  }
                }}
                initial={{ opacity: 0, y: 15 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: index * 0.04 }}
                whileHover={{ y: -4 }}
              >

                <div className="company-card-top">
                  <div className="company-icon">
                    <Building2 size={23} />
                  </div>

                  <button
                    type="button"
                    className="company-open-btn"
                    onClick={(event) => {
                      event.stopPropagation()
                      openCompany(company.id)
                    }}
                    aria-label={`Open details for ${company.name}`}
                  >
                    <ExternalLink size={16} />
                  </button>
                </div>

                <h3>{company.name}</h3>

                {(company.city || company.area) && (
                  <div className="company-location">
                    <MapPin size={14} />
                    <span>
                      {company.city || ''}
                      {company.city && company.area ? ' · ' : ''}
                      {company.area || ''}
                    </span>
                  </div>
                )}

                <div className="company-card-badges">
                  <span className={`company-badge ${getStatusClass(company.verification_status)}`}>
                    {formatLabel(company.verification_status || 'NEEDS_RESEARCH')}
                  </span>

                  {company.industry && (
                    <span className="company-badge company-badge-industry">
                      {company.industry}
                    </span>
                  )}

                  {company.ats_platform && (
                    <span className="company-badge company-badge-ats">
                      {company.ats_platform}
                    </span>
                  )}

                  <span
                    className={`company-badge ${
                      company.monitoring_enabled === false
                        ? 'company-badge-paused'
                        : 'company-badge-monitor'
                    }`}
                  >
                    <Radar size={11} />
                    {company.monitoring_enabled === false ? 'Monitoring paused' : 'Monitoring on'}
                  </span>

                  {company.career_monitoring_status && (
                    <span className="company-badge company-badge-ats">
                      {formatLabel(company.career_monitoring_status)}
                    </span>
                  )}
                </div>

                <div className="company-card-links">
                  <div className="company-link-row">
                    <span className="company-link-label">
                      <Globe size={13} /> Website:
                    </span>
                    {websiteUrl ? (
                      <a
                        className="company-external-link"
                        href={websiteUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        onClick={(event) => event.stopPropagation()}
                      >
                        {websiteUrl}
                        <ExternalLink size={12} />
                      </a>
                    ) : (
                      <span className="company-link-missing">Website not available</span>
                    )}
                  </div>

                  <div className="company-link-row">
                    <span className="company-link-label">
                      <BriefcaseBusiness size={13} /> Careers:
                    </span>
                    {careerUrl ? (
                      <a
                        className="company-external-link"
                        href={careerUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        onClick={(event) => event.stopPropagation()}
                      >
                        {careerUrl}
                        <ExternalLink size={12} />
                      </a>
                    ) : (
                      <span className="company-career-missing">
                        <Link2Off size={12} /> Career page not found
                      </span>
                    )}
                  </div>
                </div>

                <div className="company-card-actions">
                  {careerUrl ? (
                    <a
                      className="visit-careers-button"
                      href={careerUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      onClick={(event) => event.stopPropagation()}
                    >
                      Visit Careers Page <ExternalLink size={14} />
                    </a>
                  ) : (
                    <span className="career-unavailable-pill">
                      Career page not found
                    </span>
                  )}
                </div>

                <div className="company-card-bottom">
                  <div className="company-job-count">
                    <BriefcaseBusiness size={17} />
                    <strong>{company.job_count}</strong>
                    <span>
                      {company.job_count === 1 ? 'job' : 'jobs'}
                    </span>
                  </div>

                  <button
                    type="button"
                    className="company-view"
                    onClick={(event) => {
                      event.stopPropagation()
                      openCompany(company.id)
                    }}
                  >
                    View details <ChevronRight size={16} />
                  </button>
                </div>

              </motion.article>
            )
          })}

        </motion.div>
      )}

      {!loading && totalPages > 1 && (
        <div className="companies-pagination">

          <span>
            Showing {page * PAGE_SIZE + 1}–
            {Math.min((page + 1) * PAGE_SIZE, total)} of {total}
          </span>

          <div className="companies-pagination-controls">
            <button
              type="button"
              disabled={page === 0}
              onClick={() => setPage((current) => Math.max(0, current - 1))}
              aria-label="Previous page"
            >
              <ChevronLeft size={18} />
            </button>

            <div className="companies-page-numbers">
              {visiblePageNumbers.map((item, idx) =>
                item === 'ellipsis' ? (
                  <span key={`ellipsis-${idx}`} className="page-ellipsis">
                    …
                  </span>
                ) : (
                  <button
                    key={item}
                    type="button"
                    className={`page-number-btn ${page === item ? 'active' : ''}`}
                    aria-label={`Page ${item + 1}`}
                    aria-current={page === item ? 'page' : undefined}
                    onClick={() => setPage(item)}
                  >
                    {item + 1}
                  </button>
                ),
              )}
            </div>

            <button
              type="button"
              disabled={(page + 1) * PAGE_SIZE >= total}
              onClick={() => setPage((current) => current + 1)}
              aria-label="Next page"
            >
              <ChevronRight size={18} />
            </button>
          </div>

        </div>
      )}

      {(detailLoading || selectedCompany) && (
        <div
          className="company-modal-overlay"
          onClick={() => {
            setSelectedCompany(null)
            setDetailLoading(false)
          }}
        >

          <motion.div
            className="company-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="company-modal-title"
            initial={{ opacity: 0, y: 20, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            onClick={(event) => event.stopPropagation()}
          >

            {detailLoading ? (
              <div className="companies-loading">
                <RefreshCw className="spin-icon" size={25} />
                <p>Loading company profile...</p>
              </div>
            ) : selectedCompany && (
              <>
                <div className="company-modal-header">

                  <div className="company-modal-icon">
                    <Building2 size={26} />
                  </div>

                  <button
                    type="button"
                    className="company-modal-close"
                    onClick={() => setSelectedCompany(null)}
                    aria-label="Close company profile"
                  >
                    <X size={20} />
                  </button>

                  <span className="section-eyebrow">COMPANY PROFILE</span>
                  <h2 id="company-modal-title">{selectedCompany.name}</h2>
                  <p>
                    {selectedCompany.job_count} collected job records
                    {selectedCompany.city ? ` · ${selectedCompany.city}` : ''}
                    {selectedCompany.area ? ` (${selectedCompany.area})` : ''}
                    {selectedCompany.industry ? ` · ${selectedCompany.industry}` : ''}
                  </p>

                  <div className="company-card-badges company-modal-badges">
                    <span className={`company-badge ${getStatusClass(selectedCompany.verification_status)}`}>
                      {formatLabel(selectedCompany.verification_status || 'NEEDS_RESEARCH')}
                    </span>
                    {selectedCompany.ats_platform && (
                      <span className="company-badge company-badge-ats">
                        {selectedCompany.ats_platform}
                      </span>
                    )}
                    <span
                      className={`company-badge ${
                        selectedCompany.monitoring_enabled === false
                          ? 'company-badge-paused'
                          : 'company-badge-monitor'
                      }`}
                    >
                      {selectedCompany.monitoring_enabled === false
                        ? 'Monitoring paused'
                        : 'Monitoring enabled'}
                    </span>
                  </div>

                  {modalCareerUrl && (
                    <div className="company-modal-cta-row">
                      <a
                        className="visit-careers-button"
                        href={modalCareerUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        Visit Careers Page <ExternalLink size={15} />
                      </a>
                    </div>
                  )}

                </div>

                {/* Structured company metadata */}
                <div className="company-modal-metadata">
                  <div className="company-meta-item">
                    <span>Website</span>
                    {modalWebsiteUrl ? (
                      <a
                        href={modalWebsiteUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="company-external-link"
                      >
                        {modalWebsiteUrl} <ExternalLink size={13} />
                      </a>
                    ) : (
                      <strong>Not available</strong>
                    )}
                  </div>

                  <div className="company-meta-item">
                    <span>Career Page URL</span>
                    {modalCareerUrl ? (
                      <a
                        href={modalCareerUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="company-external-link"
                      >
                        {modalCareerUrl} <ExternalLink size={13} />
                      </a>
                    ) : (
                      <strong className="company-career-missing-text">Career page not found</strong>
                    )}
                  </div>

                  <div className="company-meta-item">
                    <span>ATS Platform</span>
                    <strong>{selectedCompany.ats_platform || 'Not detected / Custom'}</strong>
                  </div>

                  <div className="company-meta-item">
                    <span>City &amp; Area</span>
                    <strong>
                      {[selectedCompany.city, selectedCompany.area].filter(Boolean).join(' · ') || 'Not specified'}
                    </strong>
                  </div>

                  <div className="company-meta-item">
                    <span>Industry</span>
                    <strong>{selectedCompany.industry || 'Not specified'}</strong>
                  </div>

                  <div className="company-meta-item">
                    <span>Verification Status</span>
                    <strong>{formatLabel(selectedCompany.verification_status || 'NEEDS_RESEARCH')}</strong>
                  </div>

                  <div className="company-meta-item">
                    <span>Last Scanned Date</span>
                    <strong>
                      <CalendarClock size={13} /> {formatDateTime(selectedCompany.last_scanned_at, 'Never scanned')}
                    </strong>
                  </div>

                  <div className="company-meta-item">
                    <span>Next Scan Date</span>
                    <strong>
                      <Clock3 size={13} /> {formatDateTime(selectedCompany.next_scan_at, 'Pending schedule')}
                    </strong>
                  </div>

                  <div className="company-meta-item">
                    <span>Monitoring Status</span>
                    <strong>
                      {selectedCompany.monitoring_enabled === false
                        ? 'Paused'
                        : 'Enabled (scheduled rescans active)'}
                      {selectedCompany.last_scan_status
                        ? ` · Last scan: ${formatLabel(selectedCompany.last_scan_status)}`
                        : ''}
                    </strong>
                  </div>
                </div>

                {!modalCareerUrl && (
                  <div className="company-missing-career-note">
                    <Link2Off size={16} />
                    <span>
                      Career page not found yet ({formatLabel(selectedCompany.verification_status || 'NEEDS_RESEARCH')}).
                      {selectedCompany.monitoring_enabled === false
                        ? ' Monitoring is currently paused.'
                        : ' Monitoring remains enabled so future scheduled scans can detect newly published career pages.'}
                    </span>
                  </div>
                )}

                <div className="company-modal-stats">
                  <div>
                    <BriefcaseBusiness size={19} />
                    <strong>{selectedCompany.job_count}</strong>
                    <span>Total records</span>
                  </div>

                  <div>
                    <ShieldCheck size={19} />
                    <strong>
                      {selectedCompany.jobs.filter(
                        (job) =>
                          job.publication_status === 'VERIFIED' ||
                          job.publication_status === 'VERIFIED_ACTIVE',
                      ).length}
                    </strong>
                    <span>Verified</span>
                  </div>

                  <div>
                    <Clock3 size={19} />
                    <strong>
                      {selectedCompany.jobs.filter(
                        (job) =>
                          job.publication_status !== 'VERIFIED' &&
                          job.publication_status !== 'VERIFIED_ACTIVE',
                      ).length}
                    </strong>
                    <span>Unverified</span>
                  </div>
                </div>

                <div className="company-jobs-section">
                  <h3>Collected opportunities</h3>

                  {selectedCompany.jobs.length === 0 ? (
                    <p className="company-no-jobs">
                      No job records available.
                    </p>
                  ) : (
                    selectedCompany.jobs.map((job) => (
                      <div className="company-job-row" key={job.record_id}>

                        <div className="company-job-icon">
                          <GraduationCap size={19} />
                        </div>

                        <div className="company-job-info">
                          <strong>{job.job_title}</strong>
                          <span>
                            {job.opportunity_type.replaceAll('_', ' ')}
                            {' · '}
                            {job.eligibility_status.replaceAll('_', ' ')}
                          </span>
                          <div className="company-job-badges">
                            <span className={getStatusClass(job.publication_status)}>
                              {job.publication_status.replaceAll('_', ' ')}
                            </span>

                            <span className={getStatusClass(job.review_status)}>
                              {job.review_status.replaceAll('_', ' ')}
                            </span>
                          </div>
                        </div>

                      </div>
                    ))
                  )}
                </div>
              </>
            )}

          </motion.div>
        </div>
      )}

    </div>
  )
}
