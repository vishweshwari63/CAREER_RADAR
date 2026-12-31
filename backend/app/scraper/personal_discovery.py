"""On-demand discovery preview. Alert hints remain unverified and are never published here."""
import os
from urllib.parse import urlsplit

from backend.app.matching.job_normalizer import normalize_text, normalize_url
from backend.app.scraper.personal_sources import LinkedInAdapter, NaukriAdapter, IndeedAdapter, FounditAdapter


def configured_portals():
    adapters = [NaukriAdapter(), IndeedAdapter(), FounditAdapter(), LinkedInAdapter()]
    query = os.getenv('PERSONAL_LINKEDIN_ALERT_QUERY', '').strip()
    if query and os.getenv('PERSONAL_JOB_ALERTS_ENABLED', 'false').lower() == 'true':
        async def load_linkedin(query):
            from backend.app.linkedin_intel.collector import fetch_gmail_job_alerts
            return await fetch_gmail_job_alerts(query=query)
        adapters[-1] = LinkedInAdapter(loader=load_linkedin, authorized_query=query)
    return adapters


def preview_duplicates(items):
    """Flag repeated listing URLs, or matching company/title/location, within a preview."""
    seen_urls, seen_roles = set(), set()
    results = []
    for item in items:
        url = item.get('application_url') or item.get('job_url') or item.get('application_url_hint') or item.get('post_url')
        parsed = urlsplit(url or '')
        canonical = normalize_url(url) if parsed.scheme in ('http', 'https') and parsed.hostname else None
        company = normalize_text(item.get('company') or item.get('company_hint'))
        title = normalize_text(item.get('job_title') or item.get('title_hint'))
        location = normalize_text(item.get('location') or item.get('location_hint'))
        role = (company, title, location) if company and title and location else None
        duplicate = bool((canonical and canonical in seen_urls) or (role and role in seen_roles))
        results.append({**item, 'possible_duplicate': duplicate, 'verification_status': 'UNVERIFIED'})
        if canonical:
            seen_urls.add(canonical)
        if role:
            seen_roles.add(role)
    return results
