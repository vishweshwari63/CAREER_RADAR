import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.app.discovery.registry_audit import (
    _is_expired_listing,
    classify_company_result,
)
from backend.app.scraper.career_finder import (
    discover_sitemap_career_urls,
    find_career_page,
    parse_sitemap_xml,
)
from backend.app.scraper.spa_renderer import needs_spa_fallback


class SpaDetectorTests(unittest.TestCase):
    def test_static_html_does_not_trigger_spa_fallback(self):
        static_html = (
            "<html><head><title>Static Corp</title></head>"
            "<body><nav><a href='/about'>About</a><a href='/careers'>Careers</a>"
            "<a href='/contact'>Contact</a></nav>"
            "<main><p>Welcome to Static Corp. We build enterprise software solutions "
            "for manufacturing and finance customers across India.</p></main></body></html>"
        )
        self.assertFalse(needs_spa_fallback(static_html))

    def test_empty_vite_spa_shell_triggers_fallback(self):
        spa_shell = (
            "<!doctype html><html><head><script type='module' src='/assets/index.js'></script>"
            "</head><body><div id='root'></div></body></html>"
        )
        self.assertTrue(needs_spa_fallback(spa_shell))


class SitemapParsingTests(unittest.TestCase):
    def test_parses_sitemapindex_and_urlset(self):
        index_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
            <sitemap><loc>https://example.com/sitemap-all.xml</loc></sitemap>
            <sitemap><loc>https://example.com/sitemap-blog.xml</loc></sitemap>
        </sitemapindex>"""
        kind, locs = parse_sitemap_xml(index_xml)
        self.assertEqual(kind, "sitemapindex")
        self.assertEqual(
            locs,
            ["https://example.com/sitemap-all.xml", "https://example.com/sitemap-blog.xml"],
        )

        urlset_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
            <url><loc>https://example.com/about</loc></url>
            <url><loc>https://example.com/careers</loc></url>
            <url><loc>https://example.com/careers/hiring</loc></url>
            <url><loc>https://example.com/blog/careers-tips</loc></url>
        </urlset>"""
        kind2, locs2 = parse_sitemap_xml(urlset_xml)
        self.assertEqual(kind2, "urlset")
        self.assertEqual(len(locs2), 4)

    def test_discover_sitemap_career_urls_follows_sitemapindex(self):
        index_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
            <sitemap><loc>https://example.com/sitemap-blog.xml</loc></sitemap>
            <sitemap><loc>https://example.com/sitemap-all.xml</loc></sitemap>
        </sitemapindex>"""
        all_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
            <url><loc>https://example.com/</loc></url>
            <url><loc>https://example.com/careers</loc></url>
            <url><loc>https://example.com/careers/hiring</loc></url>
            <url><loc>https://example.com/contact</loc></url>
        </urlset>"""

        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if u == "https://example.com/sitemap.xml":
                return httpx.Response(200, text=index_xml)
            if u == "https://example.com/sitemap-all.xml":
                return httpx.Response(200, text=all_xml)
            return httpx.Response(404)

        async def run():
            transport = httpx.MockTransport(handler)
            async with httpx.AsyncClient(transport=transport) as client:
                return await discover_sitemap_career_urls(client, "https://example.com/")

        urls = asyncio.run(run())
        self.assertEqual(
            urls,
            ["https://example.com/careers", "https://example.com/careers/hiring"],
        )


class ConditionalCareerFinderTests(unittest.TestCase):
    def test_static_site_skips_playwright(self):
        home_html = (
            "<html><head><title>Static Tech</title></head><body>"
            "<nav><a href='/careers'>Careers</a><a href='/about'>About</a></nav>"
            "<p>Static Tech is a software engineering company serving global clients.</p>"
            "</body></html>"
        )
        careers_html = (
            "<html><head><title>Careers at Static Tech</title></head><body>"
            "<h1>Join Our Team</h1><p>Current openings for software engineers in Chennai.</p>"
            "</body></html>"
        )

        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if u in ("https://static.example.com/", "https://static.example.com"):
                return httpx.Response(200, text=home_html)
            if u == "https://static.example.com/careers":
                return httpx.Response(200, text=careers_html)
            return httpx.Response(404)

        async def run():
            transport = httpx.MockTransport(handler)
            async with httpx.AsyncClient(transport=transport) as client:
                with patch(
                    "backend.app.scraper.career_finder.SpaBrowserSession"
                ) as mock_browser:
                    res = await find_career_page(client, "https://static.example.com/", homepage_html=home_html)
                    return res, mock_browser.call_count

        res, browser_calls = asyncio.run(run())
        self.assertEqual(res["verification_status"], "CAREER_PAGE_FOUND")
        self.assertEqual(res["career_url"], "https://static.example.com/careers")
        self.assertEqual(res["playwright_fallbacks"], 0)
        self.assertEqual(browser_calls, 0)

    def test_spa_site_triggers_playwright_and_discovers_hiring_page(self):
        shell_html = "<!doctype html><html><body><div id='root'></div><script type='module' src='/app.js'></script></body></html>"
        rendered_home = (
            "<html><head><title>Spa Corp</title></head><body>"
            "<p>Spa Corp builds enterprise platforms worldwide with engineering centers.</p>"
            "<footer><a href='/careers'>Careers</a></footer></body></html>"
        )
        rendered_careers = (
            "<html><head><title>Careers at Spa Corp</title></head><body>"
            "<h1>Build Technology</h1><p>Join our team and explore open roles in Chennai.</p>"
            "<a href='/careers/hiring'>Explore open roles</a></body></html>"
        )
        rendered_hiring = (
            "<html><head><title>Careers at Spa Corp | Open Roles</title></head><body>"
            "<h1>Open Positions</h1><p>Current openings: Junior Software Engineer (0-2 years)</p>"
            "</body></html>"
        )
        index_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
            <sitemap><loc>https://spa.example.com/sitemap-all.xml</loc></sitemap>
        </sitemapindex>"""
        all_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
            <url><loc>https://spa.example.com/careers</loc></url>
            <url><loc>https://spa.example.com/careers/hiring</loc></url>
        </urlset>"""

        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if u == "https://spa.example.com/sitemap.xml":
                return httpx.Response(200, text=index_xml)
            if u == "https://spa.example.com/sitemap-all.xml":
                return httpx.Response(200, text=all_xml)
            return httpx.Response(200, text=shell_html)

        class FakeBrowserSession:
            async def render_page(self, url, **kwargs):
                if url.rstrip("/") == "https://spa.example.com":
                    return {"ok": True, "status_code": 200, "final_url": url, "html": rendered_home}
                if url.rstrip("/") == "https://spa.example.com/careers":
                    return {"ok": True, "status_code": 200, "final_url": url, "html": rendered_careers}
                if url.rstrip("/") == "https://spa.example.com/careers/hiring":
                    return {"ok": True, "status_code": 200, "final_url": url, "html": rendered_hiring}
                return {"ok": False, "status_code": 404, "final_url": url, "html": ""}

        async def run():
            transport = httpx.MockTransport(handler)
            async with httpx.AsyncClient(transport=transport) as client:
                return await find_career_page(
                    client,
                    "https://spa.example.com/",
                    homepage_html=shell_html,
                    browser_session=FakeBrowserSession(),
                )

        res = asyncio.run(run())
        self.assertEqual(res["verification_status"], "CAREER_PAGE_FOUND")
        self.assertEqual(res["career_url"], "https://spa.example.com/careers/hiring")
        self.assertIn("https://spa.example.com/careers", res["career_urls"])
        self.assertIn("https://spa.example.com/careers/hiring", res["career_urls"])
        self.assertGreaterEqual(res["playwright_fallbacks"], 2)


class RegistryAuditClassificationTests(unittest.TestCase):
    def test_classifies_all_company_categories(self):
        self.assertEqual(
            classify_company_result(
                website=None,
                website_accessible=False,
                career_res=None,
                link_res=None,
            ),
            "NEEDS_RESEARCH",
        )
        self.assertEqual(
            classify_company_result(
                website="https://down.example.com/",
                website_accessible=False,
                career_res=None,
                link_res=None,
            ),
            "WEBSITE_UNAVAILABLE",
        )
        self.assertEqual(
            classify_company_result(
                website="https://ats.example.com/",
                website_accessible=True,
                career_res={
                    "verification_status": "CAREER_PAGE_FOUND",
                    "career_url": "https://boards.greenhouse.io/acme",
                    "ats_platform": "Greenhouse",
                    "playwright_fallbacks": 0,
                },
                link_res=None,
            ),
            "ATS_CAREER_PAGE",
        )
        self.assertEqual(
            classify_company_result(
                website="https://spa.example.com/",
                website_accessible=True,
                career_res={
                    "verification_status": "CAREER_PAGE_FOUND",
                    "career_url": "https://spa.example.com/careers/hiring",
                    "ats_platform": None,
                    "playwright_fallbacks": 2,
                },
                link_res=None,
            ),
            "SPA_CAREER_PAGE",
        )
        self.assertEqual(
            classify_company_result(
                website="https://portal.example.com/",
                website_accessible=True,
                career_res={
                    "verification_status": "CAREER_PAGE_FOUND",
                    "career_url": "https://careers.portal.example.com/",
                    "ats_platform": None,
                    "playwright_fallbacks": 0,
                },
                link_res=None,
            ),
            "CUSTOM_CAREER_PORTAL",
        )
        self.assertEqual(
            classify_company_result(
                website="https://static.example.com/",
                website_accessible=True,
                career_res={
                    "verification_status": "CAREER_PAGE_FOUND",
                    "career_url": "https://static.example.com/careers",
                    "ats_platform": None,
                    "playwright_fallbacks": 0,
                },
                link_res={"used_playwright": False, "iframes": [], "forms": []},
            ),
            "STATIC_CAREER_PAGE",
        )

    def test_detects_expired_listings(self):
        self.assertTrue(_is_expired_listing({"status_code": 404}, None))
        self.assertTrue(
            _is_expired_listing(
                {"status_code": 200, "description_excerpt": "Sorry, this position has been filled."},
                None,
            )
        )
        self.assertFalse(
            _is_expired_listing(
                {"status_code": 200, "description_excerpt": "Open role for Backend Engineer."},
                None,
            )
        )


if __name__ == "__main__":
    unittest.main()
