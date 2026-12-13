from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse


ATS_DOMAINS = {
    "greenhouse.io": "Greenhouse",
    "lever.co": "Lever",
    "myworkdayjobs.com": "Workday",
    "smartrecruiters.com": "SmartRecruiters",
    "ashbyhq.com": "Ashby",
    "recruitee.com": "Recruitee",
}


def detect_ats(url):
    hostname = (urlparse(url).hostname or "").lower()

    for domain, platform in ATS_DOMAINS.items():
        if hostname == domain or hostname.endswith("." + domain):
            return platform

    return None


class ATSLinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)

        if tag == "a":
            url = attributes.get("href")
        elif tag == "iframe":
            url = attributes.get("src")
        else:
            return

        if url:
            self.links.append(url)


def discover_ats_links(html, page_url):
    parser = ATSLinkParser()
    parser.feed(html)

    discovered = {}

    for link in parser.links:
        absolute_url = urljoin(page_url, link)
        platform = detect_ats(absolute_url)

        if platform:
            discovered[absolute_url] = platform

    return [
        {
            "ats_platform": platform,
            "board_url": url,
            "evidence_type": "CAREER_PAGE_LINK",
            "verification_status": "DETECTED_NOT_YET_API_VERIFIED",
        }
        for url, platform in discovered.items()
    ]
