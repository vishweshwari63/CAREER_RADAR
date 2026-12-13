import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse
import xml.etree.ElementTree as ET

import httpx
from bs4 import BeautifulSoup

from backend.app.core.database import SessionLocal
from backend.app.models.models import ScanHistory
from backend.app.scraper.spa_renderer import (
    SpaBrowserSession,
    needs_spa_fallback,
    render_spa_page,
)


CAREER_PATHS = [
    "/careers",
    "/career",
    "/jobs",
    "/join-us",
    "/work-with-us",
    "/company/careers",
]

MAX_CAREER_PROBES = 8

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "trk",
    "ref",
}

ATS_DOMAINS = {
    "greenhouse.io": "Greenhouse",
    "lever.co": "Lever",
    "myworkdayjobs.com": "Workday",
    "smartrecruiters.com": "SmartRecruiters",
    "ashbyhq.com": "Ashby",
    "recruitee.com": "Recruitee",
    "jobvite.com": "Jobvite",
    "icims.com": "iCIMS",
    "workable.com": "Workable",
    "bamboohr.com": "BambooHR",
    "successfactors.com": "SAP SuccessFactors",
    "successfactors.eu": "SAP SuccessFactors",
    "oraclecloud.com": "Oracle Recruiting",
    "zohorecruit.com": "Zoho Recruit",
    "zohorecruit.in": "Zoho Recruit",
    "darwinbox.in": "Darwinbox",
    "darwinbox.com": "Darwinbox",
    "keka.com": "Keka",
    "freshteam.com": "Freshteam",
}

CAREER_KEYWORDS = (
    "career",
    "careers",
    "jobs",
    "job",
    "openings",
    "opening",
    "vacancies",
    "vacancy",
    "recruitment",
    "join-us",
    "join us",
    "join our team",
    "hiring",
    "opportunities",
    "work-with-us",
    "work with us",
)

EXCLUDED_EXTERNAL_DOMAINS = {
    "linkedin.com",
    "facebook.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "youtu.be",
    "glassdoor.com",
    "glassdoor.co.in",
    "ambitionbox.com",
    "indeed.com",
    "naukri.com",
    "wa.me",
    "whatsapp.com",
    "t.me",
    "goo.gl",
    "maps.google.com",
}

LOGIN_PATH_TOKENS = (
    "/login",
    "/signin",
    "/sign-in",
    "/auth",
    "/sso",
    "/account/login",
)

SOFT_404_PHRASES = (
    "page not found",
    "404 not found",
    "error 404",
    "404 error",
    "this page doesn't exist",
    "this page does not exist",
    "page cannot be found",
    "the page you are looking for cannot be found",
    "no longer exists",
    "page you requested was not found",
)

WAF_INDICATORS = (
    "just a moment",
    "attention required",
    "cloudflare",
    "incapsula",
    "access denied",
    "verify you are human",
    "checking your browser",
)

SUSPICIOUS_CONTENT_TOKENS = (
    "online slots",
    "slot gacor",
    "casino",
    "judi online",
    "sportsbook",
    "domain for sale",
    "buy this domain",
    "parked domain",
)

NON_CAREER_PATH_HINTS = (
    "/blog",
    "/news",
    "/article",
    "/insights",
    "/perspectives",
    "/aem-i/",
    "/services",
    "/solutions",
    "/products",
    "/case-stud",
    "/privacy",
    "/terms",
    "/cookie",
    "/contact",
    "/login",
    "/signin",
    "/wp-json",
)

CAREER_TEXT_REGEX = re.compile(
    r"\b(?:careers?|jobs?|openings?|vacanc(?:y|ies)|recruitment|"
    r"join[- ]us|join\s+our\s+team|hiring|work[- ]with[- ]us)\b",
    re.IGNORECASE,
)

CAREER_PATH_REGEX = re.compile(
    r"(?:^|/)(?:careers?|jobs?|openings?|vacanc(?:y|ies)|"
    r"recruitment|join[-_]?us|work[-_]?with[-_]?us|hiring|opportunities)"
    r"(?:\.(?:html?|php|aspx?|jsp))?(?:/|$)",
    re.IGNORECASE,
)


def detect_ats(url: str | None) -> str | None:
    if not url:
        return None
    hostname = (urlparse(url).hostname or "").lower()

    for domain, platform in ATS_DOMAINS.items():
        if hostname == domain or hostname.endswith("." + domain):
            return platform

    return None


def get_root_domain(url_or_host: str | None) -> str:
    if not url_or_host:
        return ""
    host = (
        urlparse(url_or_host).hostname
        if "://" in url_or_host
        else url_or_host
    ) or ""
    host = host.lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    parts = host.split(".")
    if len(parts) >= 3 and parts[-1] in {"in", "uk", "au"} and parts[-2] in {"co", "org", "net", "ac"}:
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return host


def normalize_discovered_url(url: str | None) -> str | None:
    if not url:
        return None
    raw = url.strip()
    if not raw or raw.startswith(("mailto:", "tel:", "javascript:", "#")):
        return None
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None

    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in TRACKING_PARAMS
    ]
    clean_path = parsed.path or "/"
    return urlunparse((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        clean_path,
        "",
        urlencode(filtered_query),
        "",
    ))


def is_allowed_career_domain(candidate_url: str, website_url: str) -> bool:
    if detect_ats(candidate_url):
        return True

    cand_host = (urlparse(candidate_url).hostname or "").lower()
    if not cand_host:
        return False

    for excluded in EXCLUDED_EXTERNAL_DOMAINS:
        if cand_host == excluded or cand_host.endswith("." + excluded):
            return False

    cand_root = get_root_domain(cand_host)
    web_root = get_root_domain(website_url)
    return bool(cand_root and web_root and cand_root == web_root)


def detect_ats_in_html(html_text: str, page_url: str) -> str | None:
    if not html_text:
        return None

    direct_ats = detect_ats(page_url)
    if direct_ats:
        return direct_ats

    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup.find_all(["a", "iframe", "frame", "script"]):
        ref = tag.get("href") or tag.get("src")
        if not ref:
            continue
        abs_url = urljoin(page_url, ref)
        platform = detect_ats(abs_url)
        if platform:
            return platform

    return None


def _extract_visible_text(html_text: str) -> tuple[str, str, BeautifulSoup]:
    soup = BeautifulSoup(html_text or "", "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    body_soup = BeautifulSoup(html_text or "", "html.parser")
    for el in body_soup(["script", "style", "noscript"]):
        el.decompose()
    text = re.sub(r"\s+", " ", body_soup.get_text(" ", strip=True)).strip()
    return title, text, soup


def validate_career_response(
    candidate_url: str,
    status_code: int | None,
    final_url: str | None,
    html_text: str,
    website_url: str,
    homepage_html: str = "",
    from_homepage_link: bool = False,
) -> dict:
    """Validate whether a probed URL is a genuine career page or requires manual review."""
    resolved_url = normalize_discovered_url(final_url) or candidate_url
    ats_platform = detect_ats(resolved_url)

    if status_code in (403, 429):
        lower_html = (html_text or "").lower()
        is_waf = any(token in lower_html for token in WAF_INDICATORS)
        if is_waf or from_homepage_link or ats_platform:
            return {
                "status": "MANUAL_REVIEW",
                "career_url": resolved_url,
                "ats_platform": ats_platform,
                "http_status": status_code,
                "reason": (
                    f"HTTP {status_code} WAF/Cloudflare protection on career candidate; "
                    "requires manual verification"
                ),
            }
        return {
            "status": "REJECTED",
            "career_url": None,
            "ats_platform": None,
            "http_status": status_code,
            "reason": f"HTTP {status_code} forbidden on guessed path",
        }

    if status_code is None or status_code >= 400:
        return {
            "status": "REJECTED",
            "career_url": None,
            "ats_platform": None,
            "http_status": status_code,
            "reason": f"HTTP {status_code or 'error'}",
        }

    if not is_allowed_career_domain(resolved_url, website_url):
        return {
            "status": "REJECTED",
            "career_url": None,
            "ats_platform": None,
            "http_status": status_code,
            "reason": "Redirected to unrelated external domain",
        }

    title, visible_text, soup = _extract_visible_text(html_text)
    title_lower = title.lower()
    text_lower = visible_text.lower()
    path_lower = (urlparse(resolved_url).path or "").lower()

    # Check suspicious / parked / gambling domains
    if any(token in text_lower or token in resolved_url.lower() for token in SUSPICIOUS_CONTENT_TOKENS):
        return {
            "status": "MANUAL_REVIEW",
            "career_url": None,
            "ats_platform": None,
            "http_status": status_code,
            "reason": "Suspicious or non-company content detected",
        }

    # Check soft-404 pages
    if any(phrase in title_lower for phrase in SOFT_404_PHRASES) or (
        len(visible_text) < 1200 and any(phrase in text_lower for phrase in SOFT_404_PHRASES)
    ):
        return {
            "status": "REJECTED",
            "career_url": None,
            "ats_platform": None,
            "http_status": status_code,
            "reason": f"Soft 404 detected ({title or 'page not found'})",
        }

    # Check login/authentication gates
    has_password_input = bool(soup.find("input", {"type": "password"}))
    is_login_path = any(token in path_lower for token in LOGIN_PATH_TOKENS)
    has_login_title = any(
        token in title_lower for token in ("login", "log in", "sign in")
    )
    has_career_content = any(
        kw in text_lower
        for kw in (
            "career",
            "job opening",
            "open position",
            "current opening",
            "vacanc",
            "apply now",
            "join our team",
            "work with us",
            "recruitment",
            "internship",
        )
    )

    if is_login_path or has_login_title or (has_password_input and not has_career_content):
        return {
            "status": "REJECTED",
            "career_url": None,
            "ats_platform": None,
            "http_status": status_code,
            "reason": f"Login or authentication page detected ({resolved_url})",
        }

    # Detect empty SPA / JS-rendered shell (e.g., React/Vite root div with no visible text)
    if len(visible_text) < 60 and html_text:
        return {
            "status": "MANUAL_REVIEW",
            "career_url": None,
            "ats_platform": ats_platform,
            "http_status": status_code,
            "reason": "Empty JS/SPA shell without static career content",
        }

    # Reject if path redirected back to root homepage unless root itself has strong career signals
    home_norm = normalize_discovered_url(website_url)
    if resolved_url == home_norm and not ats_platform:
        if not any(kw in text_lower for kw in ("current openings", "open positions", "job openings", "join our team")):
            return {
                "status": "REJECTED",
                "career_url": None,
                "ats_platform": None,
                "http_status": status_code,
                "reason": "Redirected to homepage without career listing signals",
            }

    # Verify career relevance on the page
    embedded_ats = detect_ats_in_html(html_text, resolved_url)
    url_has_career = any(kw.replace(" ", "-") in resolved_url.lower() for kw in CAREER_KEYWORDS)
    title_has_career = any(
        kw in title_lower
        for kw in ("career", "jobs", "join us", "openings", "hiring", "work with us", "recruit")
    )

    if not (ats_platform or embedded_ats or has_career_content or title_has_career):
        if homepage_html and abs(len(html_text) - len(homepage_html)) < 150 and not url_has_career:
            return {
                "status": "REJECTED",
                "career_url": None,
                "ats_platform": None,
                "http_status": status_code,
                "reason": "Page duplicates homepage without career signals",
            }
        return {
            "status": "MANUAL_REVIEW",
            "career_url": resolved_url if from_homepage_link else None,
            "ats_platform": None,
            "http_status": status_code,
            "reason": "Accessible URL lacked clear career content indicators",
        }

    return {
        "status": "CAREER_PAGE_FOUND",
        "career_url": resolved_url,
        "ats_platform": ats_platform or embedded_ats,
        "http_status": status_code,
        "reason": "Verified career page",
    }


def extract_homepage_career_candidates(website_url: str, html_text: str) -> list[dict]:
    """Discover and rank career candidate URLs from homepage HTML, subdomains, and paths."""
    candidates: dict[str, dict] = {}
    soup = BeautifulSoup(html_text or "", "html.parser")

    def add_candidate(raw_url: str, label: str, source: str, bonus: int = 0):
        abs_url = urljoin(website_url, raw_url)
        norm_url = normalize_discovered_url(abs_url)
        if not norm_url:
            return
        if not is_allowed_career_domain(norm_url, website_url):
            return

        lower_url = norm_url.lower()
        parsed = urlparse(norm_url)
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").lower()

        ats = detect_ats(norm_url)
        has_kw_label = bool(CAREER_TEXT_REGEX.search(label or ""))
        has_kw_url = bool(CAREER_PATH_REGEX.search(path))

        if any(hint in path for hint in NON_CAREER_PATH_HINTS) and not has_kw_url:
            return

        if source.startswith("html_") and not (ats or has_kw_label or has_kw_url):
            return

        score = bonus
        if ats:
            score += 60
        if host.startswith(("careers.", "jobs.")):
            score += 45
        clean_segment = re.sub(
            r"\.(?:html?|php|aspx?|jsp)$",
            "",
            path.rstrip("/"),
            flags=re.IGNORECASE,
        )
        if any(
            clean_segment.endswith(p)
            for p in ("/careers", "/career", "/jobs", "/join-us", "/work-with-us", "/openings", "/vacancies")
        ):
            score += 35
        elif has_kw_url:
            score += 20
        if has_kw_label:
            score += 20
        if any(hint in path for hint in NON_CAREER_PATH_HINTS):
            score -= 35
        if lower_url.endswith((".pdf", ".jpg", ".jpeg", ".png", ".svg")):
            score -= 50

        existing = candidates.get(norm_url)
        if existing is None or score > existing["score"]:
            candidates[norm_url] = {
                "url": norm_url,
                "label": (label or "").strip()[:120],
                "source": source,
                "score": score,
                "from_homepage_link": source.startswith("html_"),
            }

    # 1. Inspect <nav>, <header>, and <footer> links with higher priority
    for container in soup.find_all(["nav", "header", "footer"]):
        for anchor in container.find_all("a", href=True):
            label = anchor.get_text(" ", strip=True) or anchor.get("aria-label", "") or anchor.get("title", "")
            add_candidate(anchor["href"], label, "html_nav_footer", bonus=40)

    # 2. Inspect all page anchors and career-related buttons/attributes
    for anchor in soup.find_all("a", href=True):
        label = anchor.get_text(" ", strip=True) or anchor.get("aria-label", "") or anchor.get("title", "")
        add_candidate(anchor["href"], label, "html_link", bonus=25)

    for el in soup.find_all(["button", "div", "span", "a"]):
        for attr in ("data-href", "data-url", "data-link"):
            val = el.get(attr)
            if isinstance(val, str) and val.strip():
                label = el.get_text(" ", strip=True) or el.get("aria-label", "")
                add_candidate(val, label, "html_button_attr", bonus=35)
        onclick = el.get("onclick")
        if isinstance(onclick, str) and ("http" in onclick or "/" in onclick):
            match = re.search(r"['\"]((?:https?://|/)[^'\"]+)['\"]", onclick)
            if match:
                label = el.get_text(" ", strip=True)
                add_candidate(match.group(1), label, "html_button_onclick", bonus=32)

    # 3. Inspect iframes for embedded career/ATS widgets
    for frame in soup.find_all(["iframe", "frame"], src=True):
        src = frame["src"]
        if any(skip in src.lower() for skip in ("googletagmanager", "doubleclick", "recaptcha", "facebook", "youtube")):
            continue
        add_candidate(src, "iframe", "html_iframe", bonus=30)

    # 4. Add standard fallback career paths & career subdomains if not already discovered
    base_url = website_url.rstrip("/") + "/"
    for path in CAREER_PATHS:
        add_candidate(urljoin(base_url, path.lstrip("/")), path, "fallback_path", bonus=5)

    root_domain = get_root_domain(website_url)
    if root_domain:
        for sub in ("careers", "jobs"):
            add_candidate(f"https://{sub}.{root_domain}/", f"{sub} subdomain", "fallback_subdomain", bonus=-15)

    ranked = sorted(candidates.values(), key=lambda item: item["score"], reverse=True)
    return ranked[:MAX_CAREER_PROBES]


async def check_website(
    client,
    website: str,
    browser_session: SpaBrowserSession | None = None,
    allow_spa_fallback: bool = False,
) -> dict:
    try:
        response = await client.get(
            website,
            follow_redirects=True,
            timeout=18,
        )
        final_url = str(response.url)
        html_text = response.text or ""
        lower_text = html_text.lower()
        used_playwright = False

        if response.status_code in (403, 429) and any(tok in lower_text for tok in WAF_INDICATORS):
            return {
                "accessible": True,
                "status_code": response.status_code,
                "final_url": final_url,
                "html": html_text,
                "waf_blocked": True,
                "used_playwright": False,
                "error": None,
            }

        if allow_spa_fallback and response.status_code < 400 and needs_spa_fallback(html_text):
            spa_res = await render_spa_page(final_url, browser_session=browser_session)
            if spa_res["ok"] and spa_res["html"]:
                final_url = spa_res["final_url"] or final_url
                html_text = spa_res["html"]
                used_playwright = True

        return {
            "accessible": response.status_code < 400,
            "status_code": response.status_code,
            "final_url": final_url,
            "html": html_text,
            "waf_blocked": False,
            "used_playwright": used_playwright,
            "error": None,
        }

    except httpx.HTTPError as error:
        return {
            "accessible": False,
            "status_code": None,
            "final_url": None,
            "html": "",
            "waf_blocked": False,
            "used_playwright": False,
            "error": f"{type(error).__name__}: {str(error)}",
        }


def parse_sitemap_xml(xml_text: str) -> tuple[str, list[str]]:
    """Parse sitemap XML and return ('sitemapindex'|'urlset'|'unknown', locs)."""
    if not xml_text or not xml_text.strip():
        return "unknown", []
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return "unknown", []

    root_tag = root.tag.split("}")[-1].lower()
    locs: list[str] = []
    for elem in root.iter():
        if elem.tag.split("}")[-1].lower() == "loc" and elem.text:
            val = elem.text.strip()
            if val:
                locs.append(val)

    if root_tag == "sitemapindex":
        return "sitemapindex", locs
    if root_tag == "urlset":
        return "urlset", locs
    return "unknown", locs


def _is_relevant_sitemap_career_url(url: str, website_url: str) -> bool:
    norm = normalize_discovered_url(url)
    if not norm or not is_allowed_career_domain(norm, website_url):
        return False
    path = (urlparse(norm).path or "").lower()
    if any(hint in path for hint in NON_CAREER_PATH_HINTS) and not CAREER_PATH_REGEX.search(path):
        return False
    return bool(
        CAREER_PATH_REGEX.search(path)
        or any(tok in path for tok in ("/careers", "/career", "/jobs", "/hiring", "/openings"))
    )


async def discover_sitemap_career_urls(
    client: httpx.AsyncClient,
    website_url: str,
    *,
    max_sitemaps: int = 5,
    max_urls: int = 10,
) -> list[str]:
    """Inspect sitemap.xml (following sitemapindex entries) for career/job URLs."""
    parsed_site = urlparse(website_url)
    if not parsed_site.scheme or not parsed_site.netloc:
        return []
    sitemap_url = f"{parsed_site.scheme}://{parsed_site.netloc}/sitemap.xml"

    queue: list[str] = [sitemap_url]
    visited_sitemaps: set[str] = set()
    career_urls: list[str] = []
    seen_career: set[str] = set()

    while queue and len(visited_sitemaps) < max_sitemaps:
        sm_url = queue.pop(0)
        if sm_url in visited_sitemaps:
            continue
        visited_sitemaps.add(sm_url)

        try:
            resp = await client.get(sm_url, follow_redirects=True, timeout=12)
        except httpx.HTTPError:
            continue
        if resp.status_code >= 400 or not resp.text:
            continue

        kind, locs = parse_sitemap_xml(resp.text)
        if kind == "sitemapindex":
            # Prioritize general/all sitemaps ahead of blog/news sitemaps
            prioritized = sorted(
                locs,
                key=lambda u: 1 if any(b in u.lower() for b in ("blog", "news", "post", "tag")) else 0,
            )
            for child in prioritized:
                if child not in visited_sitemaps and child not in queue:
                    queue.append(child)
        elif kind == "urlset":
            for loc in locs:
                if _is_relevant_sitemap_career_url(loc, website_url):
                    norm = normalize_discovered_url(loc)
                    if norm and norm not in seen_career:
                        seen_career.add(norm)
                        career_urls.append(norm)
                        if len(career_urls) >= max_urls:
                            return career_urls

    return career_urls


async def find_career_page(
    client,
    website: str,
    homepage_html: str = "",
    browser_session: SpaBrowserSession | None = None,
) -> dict:
    """Discover and validate a company's career page using homepage links, sitemap, subdomains, and conditional SPA rendering."""
    owns_browser = browser_session is None
    active_browser = browser_session
    playwright_fallbacks = 0

    try:
        if not homepage_html:
            home_check = await check_website(client, website)
            if home_check["accessible"] and home_check["final_url"]:
                website = home_check["final_url"]
                homepage_html = home_check["html"]

        homepage_is_spa = needs_spa_fallback(homepage_html)
        if homepage_is_spa:
            if active_browser is None:
                active_browser = SpaBrowserSession()
            spa_home = await active_browser.render_page(website)
            playwright_fallbacks += 1
            if spa_home["ok"] and spa_home["html"]:
                website = spa_home["final_url"] or website
                homepage_html = spa_home["html"]

        # Check if the homepage itself already looks suspicious/non-company
        _, home_visible_text, _ = _extract_visible_text(homepage_html)
        if any(tok in home_visible_text.lower() or tok in website.lower() for tok in SUSPICIOUS_CONTENT_TOKENS):
            return {
                "career_page_found": False,
                "career_url": None,
                "career_urls": [],
                "ats_platform": None,
                "verification_status": "MANUAL_REVIEW",
                "reason": "Website flagged for suspicious/non-company content",
                "discovered_links": [],
                "http_status": 200,
                "final_url": website,
                "playwright_fallbacks": playwright_fallbacks,
            }

        candidates = extract_homepage_career_candidates(website, homepage_html)
        has_html_career_links = any(c["from_homepage_link"] for c in candidates)

        sitemap_urls: list[str] = []
        if homepage_is_spa or not has_html_career_links:
            sitemap_urls = await discover_sitemap_career_urls(client, website)

        if sitemap_urls:
            by_url = {c["url"]: c for c in candidates}
            for sm_url in sitemap_urls:
                norm_sm = normalize_discovered_url(sm_url)
                if not norm_sm:
                    continue
                is_hiring_sub = any(tok in urlparse(norm_sm).path.lower() for tok in ("/hiring", "/openings", "/jobs"))
                sm_score = 92 if is_hiring_sub else 85
                if norm_sm not in by_url or sm_score > by_url[norm_sm]["score"]:
                    by_url[norm_sm] = {
                        "url": norm_sm,
                        "label": "sitemap",
                        "source": "sitemap",
                        "score": sm_score,
                        "from_homepage_link": True,
                    }
            candidates = sorted(by_url.values(), key=lambda item: item["score"], reverse=True)[:MAX_CAREER_PROBES]

        discovered_links = list(dict.fromkeys(
            item["url"] for item in candidates if item["from_homepage_link"]
        ))

        best_manual_review = None
        last_rejection = None
        verified_career_pages: list[dict] = []

        for candidate in candidates:
            cand_url = candidate["url"]
            if (
                verified_career_pages
                and candidate.get("source") in ("fallback_path", "fallback_subdomain")
            ):
                continue

            try:
                response = await client.get(
                    cand_url,
                    follow_redirects=True,
                    timeout=18,
                )
                resp_html = response.text or ""
                resp_final_url = str(response.url)
                resp_status = response.status_code

                validation = validate_career_response(
                    candidate_url=cand_url,
                    status_code=resp_status,
                    final_url=resp_final_url,
                    html_text=resp_html,
                    website_url=website,
                    homepage_html=homepage_html,
                    from_homepage_link=candidate["from_homepage_link"],
                )

                # Conditional Playwright fallback only when candidate returns an empty JS/SPA shell
                if (
                    resp_status < 400
                    and validation["status"] == "MANUAL_REVIEW"
                    and "SPA shell" in (validation.get("reason") or "")
                ):
                    if active_browser is None:
                        active_browser = SpaBrowserSession()
                    spa_cand = await active_browser.render_page(resp_final_url)
                    playwright_fallbacks += 1
                    if spa_cand["ok"] and spa_cand["html"]:
                        resp_html = spa_cand["html"]
                        resp_final_url = spa_cand["final_url"] or resp_final_url
                        resp_status = spa_cand["status_code"] or resp_status
                        validation = validate_career_response(
                            candidate_url=cand_url,
                            status_code=resp_status,
                            final_url=resp_final_url,
                            html_text=resp_html,
                            website_url=website,
                            homepage_html=homepage_html,
                            from_homepage_link=candidate["from_homepage_link"],
                        )

                if validation["status"] == "CAREER_PAGE_FOUND":
                    verified_career_pages.append({
                        **validation,
                        "html": resp_html,
                        "source": candidate["source"],
                    })
                    # If this is a static non-SPA site, return immediately as before for speed.
                    # For SPA/sitemap discoveries, check if a dedicated hiring/openings page is also in candidates.
                    if not homepage_is_spa and not sitemap_urls:
                        return {
                            "career_page_found": True,
                            "career_url": validation["career_url"],
                            "career_urls": [validation["career_url"]],
                            "ats_platform": validation["ats_platform"],
                            "verification_status": "CAREER_PAGE_FOUND",
                            "reason": validation["reason"],
                            "discovered_links": discovered_links,
                            "http_status": validation["http_status"],
                            "final_url": validation["career_url"],
                            "playwright_fallbacks": playwright_fallbacks,
                        }
                    continue

                if validation["status"] == "MANUAL_REVIEW" and best_manual_review is None:
                    best_manual_review = validation
                elif validation["status"] == "REJECTED":
                    last_rejection = validation

            except httpx.HTTPError as error:
                last_rejection = {
                    "status": "REJECTED",
                    "http_status": None,
                    "career_url": None,
                    "reason": f"{type(error).__name__}: {str(error)}",
                }
                continue

        if verified_career_pages:
            # Prefer a live hiring/openings subpage over a generic /careers overview when both verify
            preferred = max(
                verified_career_pages,
                key=lambda item: (
                    bool(item.get("ats_platform")),
                    any(
                        tok in urlparse(item["career_url"]).path.lower()
                        for tok in ("/hiring", "/openings", "/jobs", "/open-roles")
                    ),
                    item.get("source") == "sitemap",
                ),
            )
            verified_urls = list(dict.fromkeys(v["career_url"] for v in verified_career_pages))
            return {
                "career_page_found": True,
                "career_url": preferred["career_url"],
                "career_urls": verified_urls,
                "ats_platform": preferred["ats_platform"],
                "verification_status": "CAREER_PAGE_FOUND",
                "reason": preferred["reason"],
                "discovered_links": discovered_links,
                "http_status": preferred["http_status"],
                "final_url": preferred["career_url"],
                "playwright_fallbacks": playwright_fallbacks,
            }

        if best_manual_review:
            return {
                "career_page_found": False,
                "career_url": best_manual_review["career_url"],
                "career_urls": [],
                "ats_platform": best_manual_review["ats_platform"],
                "verification_status": "MANUAL_REVIEW",
                "reason": best_manual_review["reason"],
                "discovered_links": discovered_links,
                "http_status": best_manual_review["http_status"],
                "final_url": best_manual_review["career_url"],
                "playwright_fallbacks": playwright_fallbacks,
            }

        return {
            "career_page_found": False,
            "career_url": None,
            "career_urls": [],
            "ats_platform": None,
            "verification_status": "NO_CAREER_PAGE_FOUND",
            "reason": (
                last_rejection["reason"]
                if last_rejection
                else "No valid career links or pages discovered"
            ),
            "discovered_links": discovered_links,
            "http_status": last_rejection["http_status"] if last_rejection else None,
            "final_url": None,
            "playwright_fallbacks": playwright_fallbacks,
        }
    finally:
        if owns_browser and active_browser is not None:
            await active_browser.close()


async def process_company(
    client,
    semaphore,
    company,
    browser_session: SpaBrowserSession | None = None,
):
    async with semaphore:
        website = company.get("website")

        result = {
            **company,
            "website_accessible": False,
            "website_status_code": None,
            "career_page_found": False,
            "career_url": None,
            "ats_platform": None,
            "website_error": None,
            "verification_status": "NEEDS_RESEARCH",
            "playwright_fallbacks": 0,
        }

        if not website:
            return result

        if not website.startswith(("http://", "https://")):
            website = "https://" + website

        website_result = await check_website(client, website)

        result["website_accessible"] = website_result["accessible"]
        result["website_status_code"] = website_result["status_code"]
        result["website_error"] = website_result.get("error")
        final_url = website_result["final_url"]

        if not website_result["accessible"] or not final_url:
            result["verification_status"] = "WEBSITE_UNAVAILABLE"
            return result

        result["website"] = final_url

        career_result = await find_career_page(
            client,
            final_url,
            homepage_html=website_result.get("html", ""),
            browser_session=browser_session,
        )

        result["career_page_found"] = career_result["career_page_found"]
        result["career_url"] = career_result["career_url"]
        result["ats_platform"] = career_result["ats_platform"]
        result["verification_status"] = career_result["verification_status"]
        result["discovery_reason"] = career_result.get("reason")
        result["playwright_fallbacks"] = career_result.get("playwright_fallbacks", 0)
        return result


async def main():
    input_file = Path("data/discovered_companies.json")
    output_file = Path("data/verified_companies.json")

    with open(input_file, "r", encoding="utf-8") as file:
        companies = json.load(file)

    session = SessionLocal()

    scan = ScanHistory(
        scan_type="CAREER_PAGE_DISCOVERY",
        status="RUNNING",
        records_discovered=len(companies),
        records_saved=0,
        records_failed=0,
        started_at=datetime.now(timezone.utc),
    )

    session.add(scan)
    session.commit()

    scan_id = scan.id

    try:
        semaphore = asyncio.Semaphore(3)

        async with httpx.AsyncClient(
            headers={"User-Agent": "CareerRadar/1.0 (career-page discovery)"},
            timeout=18,
        ) as client, SpaBrowserSession() as browser_session:
            tasks = [
                process_company(client, semaphore, company, browser_session=browser_session)
                for company in companies
            ]
            results = await asyncio.gather(*tasks)

        output_file.parent.mkdir(exist_ok=True)

        with open(output_file, "w", encoding="utf-8") as file:
            json.dump(results, file, indent=4, ensure_ascii=False)

        accessible = sum(
            company["website_accessible"] for company in results
        )
        career_pages = sum(
            company["career_page_found"] for company in results
        )
        manual_review = sum(
            company["verification_status"] == "MANUAL_REVIEW" for company in results
        )
        no_website = sum(
            not company.get("website") for company in results
        )
        failed = sum(
            company["verification_status"] == "WEBSITE_UNAVAILABLE"
            for company in results
        )

        scan = session.get(ScanHistory, scan_id)
        scan.records_saved = career_pages
        scan.records_failed = failed
        scan.status = "COMPLETED_WITH_ERRORS" if failed else "SUCCESS"
        scan.completed_at = datetime.now(timezone.utc)

        session.commit()

        print("\n========== CAREERRADAR VERIFICATION ==========")
        print("Total companies:", len(results))
        print("Accessible websites:", accessible)
        print("Career pages found:", career_pages)
        print("Flagged for manual review:", manual_review)
        print("Companies without websites:", no_website)
        print("Saved to:", output_file)

    except Exception:
        session.rollback()

        scan = session.get(ScanHistory, scan_id)
        if scan:
            scan.status = "FAILED"
            scan.records_saved = 0
            scan.records_failed = len(companies)
            scan.completed_at = datetime.now(timezone.utc)
            session.commit()

        raise

    finally:
        session.close()


if __name__ == "__main__":
    asyncio.run(main())
