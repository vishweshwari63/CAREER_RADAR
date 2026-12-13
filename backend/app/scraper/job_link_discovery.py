import asyncio
import json
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from backend.app.scraper.spa_renderer import (
    SpaBrowserSession,
    needs_spa_fallback,
    render_spa_page,
)


KEYWORDS = [
    "job", "jobs", "career", "careers",
    "opening", "vacancy", "apply",
    "recruitment", "position", "hiring",
    "opportunity", "internship", "join us"
]


SUBPAGE_KEYWORDS = (
    "open roles",
    "open positions",
    "explore open roles",
    "view openings",
    "current openings",
    "/hiring",
    "/openings",
    "/open-positions",
)


def _extract_links_and_meta(html_text: str, final_url: str):
    soup = BeautifulSoup(html_text or "", "html.parser")
    job_links = []
    iframes = []
    forms = []
    job_related_text = []

    for link in soup.find_all("a", href=True):
        href = urljoin(final_url, link["href"])
        text = link.get_text(" ", strip=True)
        if any(word in (text + " " + href).lower() for word in KEYWORDS):
            job_links.append({
                "text": text,
                "url": href,
            })

    for iframe in soup.find_all("iframe", src=True):
        iframes.append(urljoin(final_url, iframe["src"]))

    for form in soup.find_all("form"):
        forms.append({
            "action": urljoin(final_url, form.get("action", "")),
            "method": form.get("method", "GET"),
        })

    for element in soup.find_all(["h1", "h2", "h3", "p"]):
        text = element.get_text(" ", strip=True)
        if text and any(word in text.lower() for word in KEYWORDS):
            job_related_text.append(text[:250])

    return job_links, iframes, forms, job_related_text


async def _fetch_with_conditional_spa(
    client: httpx.AsyncClient,
    url: str,
    browser_session: SpaBrowserSession | None,
    *,
    expand_card_buttons: bool = True,
) -> dict:
    response = await client.get(url, follow_redirects=True, timeout=25)
    status_code = response.status_code
    final_url = str(response.url)
    html_text = response.text or ""
    used_playwright = False
    card_links = []

    if status_code < 400 and needs_spa_fallback(html_text):
        spa_res = await render_spa_page(
            final_url,
            browser_session=browser_session,
            expand_card_buttons=expand_card_buttons,
        )
        if spa_res["ok"] and spa_res["html"]:
            used_playwright = True
            status_code = spa_res["status_code"] or status_code
            final_url = spa_res["final_url"] or final_url
            html_text = spa_res["html"]
            card_links = spa_res.get("card_links", [])

    return {
        "status_code": status_code,
        "final_url": final_url,
        "html": html_text,
        "used_playwright": used_playwright,
        "card_links": card_links,
    }


async def inspect_page(
    client,
    company,
    browser_session: SpaBrowserSession | None = None,
):

    url = company.get("career_url")

    if not url:
        return None

    result = {
        "company": company["name"],
        "career_url": url,
        "job_links": [],
        "iframes": [],
        "forms": [],
        "job_related_text": [],
        "used_playwright": False,
        "playwright_fallbacks": 0,
        "status": "failed",
    }

    try:
        fetched = await _fetch_with_conditional_spa(
            client,
            url,
            browser_session,
            expand_card_buttons=True,
        )
        result["status"] = fetched["status_code"]
        if fetched["used_playwright"]:
            result["used_playwright"] = True
            result["playwright_fallbacks"] += 1

        if fetched["status_code"] >= 400:
            return result

        final_url = fetched["final_url"]
        job_links, iframes, forms, job_related_text = _extract_links_and_meta(
            fetched["html"],
            final_url,
        )

        # Merge interactive SPA card links revealed by expanding cards
        merged_by_url: dict[str, dict] = {}
        for item in fetched["card_links"]:
            clean = urldefrag(item["url"])[0]
            if clean not in merged_by_url:
                merged_by_url[clean] = item
        for item in job_links:
            clean = urldefrag(item["url"])[0]
            if clean not in merged_by_url:
                merged_by_url[clean] = item

        # Follow up to 2 dedicated listing subpages (e.g. /careers -> /careers/hiring)
        # when no interactive card links were found directly on the career overview page.
        if not fetched["card_links"]:
            base_host = (urlparse(final_url).hostname or "").lower()
            base_clean = urldefrag(final_url)[0].rstrip("/")
            subpages = []
            for link in job_links:
                link_clean = urldefrag(link["url"])[0]
                if link_clean.rstrip("/") == base_clean:
                    continue
                if (urlparse(link_clean).hostname or "").lower() != base_host:
                    continue
                combined = f"{link.get('text', '')} {link_clean}".lower()
                if any(kw in combined for kw in SUBPAGE_KEYWORDS) and link_clean not in subpages:
                    subpages.append(link_clean)
                if len(subpages) >= 2:
                    break

            for sub_url in subpages:
                try:
                    sub_fetched = await _fetch_with_conditional_spa(
                        client,
                        sub_url,
                        browser_session,
                        expand_card_buttons=True,
                    )
                    if sub_fetched["used_playwright"]:
                        result["used_playwright"] = True
                        result["playwright_fallbacks"] += 1
                    if sub_fetched["status_code"] >= 400:
                        continue
                    sub_links, sub_iframes, sub_forms, sub_texts = _extract_links_and_meta(
                        sub_fetched["html"],
                        sub_fetched["final_url"],
                    )
                    for item in sub_fetched["card_links"] + sub_links:
                        clean = urldefrag(item["url"])[0]
                        if clean not in merged_by_url:
                            merged_by_url[clean] = item
                    iframes.extend(sub_iframes)
                    forms.extend(sub_forms)
                    job_related_text.extend(sub_texts)
                except httpx.HTTPError:
                    continue

        result["job_links"] = list(merged_by_url.values())
        result["iframes"] = list(dict.fromkeys(iframes))
        result["forms"] = forms
        result["job_related_text"] = list(dict.fromkeys(job_related_text))

        return result

    except httpx.HTTPError as error:

        result["error"] = str(error)

        return result


async def main():

    input_file = Path("data/verified_companies.json")
    output_file = Path("data/job_link_discovery.json")

    with open(input_file, encoding="utf-8") as file:
        companies = json.load(file)

    targets = [
        company for company in companies
        if company.get("career_page_found")
    ]

    semaphore = asyncio.Semaphore(3)

    async with httpx.AsyncClient(
        headers={"User-Agent": "CareerRadar/1.0"},
        timeout=25
    ) as client, SpaBrowserSession() as browser_session:

        async def limited_inspection(company):
            async with semaphore:
                return await inspect_page(client, company, browser_session=browser_session)

        results = await asyncio.gather(
            *[limited_inspection(c) for c in targets]
        )

    results = [r for r in results if r]

    with open(output_file, "w", encoding="utf-8") as file:
        json.dump(results, file, indent=4, ensure_ascii=False)

    print("\n========== JOB LINK DISCOVERY ==========")

    print("Companies inspected:", len(results))

    print(
        "Companies with job-related links:",
        sum(bool(r["job_links"]) for r in results)
    )

    print(
        "Companies with embedded frames:",
        sum(bool(r["iframes"]) for r in results)
    )

    print(
        "Companies with forms:",
        sum(bool(r["forms"]) for r in results)
    )

    print("\nDISCOVERED JOB LINKS:")

    for company in results:

        if company["job_links"]:

            print("\n", company["company"])

            for link in company["job_links"][:10]:
                print(" ", link["text"], "->", link["url"])

    print("\nSaved to:", output_file)


if __name__ == "__main__":
    asyncio.run(main())