import asyncio
import json
import re
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx


BASE_DIR = Path(__file__).resolve().parents[3]
OUTPUT_FILE = BASE_DIR / "data" / "workday_jobs.json"

LOCALE_SEGMENT_RE = re.compile(r"^[a-z]{2}(?:-[a-z]{2})?$", re.IGNORECASE)


class WorkdayAdapter:

    PAGE_SIZE = 20
    MAX_RATE_LIMIT_RETRIES = 2
    MAX_RETRY_DELAY_SECONDS = 5.0
    PAGE_PACING_SECONDS = 1.5

    def parse_board_url(self, career_url):

        parsed = urlparse((career_url or "").strip())
        host = (parsed.hostname or "").lower()

        if not (host.endswith("myworkdayjobs.com") or host.endswith("myworkdaysite.com")):
            return None

        parts = [p for p in parsed.path.split("/") if p]
        if not parts:
            return None

        # Handle /wday/cxs/<tenant>/<site>/... API URLs directly
        if len(parts) >= 4 and parts[0].lower() == "wday" and parts[1].lower() == "cxs":
            return {
                "host": host,
                "tenant": parts[2],
                "site": parts[3],
                "locale": None,
            }

        locale = None
        if LOCALE_SEGMENT_RE.fullmatch(parts[0]):
            locale = parts[0]
            parts = parts[1:]

        if not parts:
            return None

        # Handle myworkdaysite.com/recruiting/<tenant>/<site>
        if host.endswith("myworkdaysite.com") and len(parts) >= 3 and parts[0].lower() == "recruiting":
            tenant = parts[1]
            site = parts[2]
        else:
            tenant = host.split(".")[0]
            site = parts[0]

        if not site or site.lower() in {"job", "details", "apply"}:
            return None

        return {
            "host": host,
            "tenant": tenant,
            "site": site,
            "locale": locale,
        }

    def build_job_url(self, board, external_path):

        if not external_path:
            return None

        if external_path.startswith(("http://", "https://")):
            return external_path

        path = external_path if external_path.startswith("/") else f"/{external_path}"
        site = board["site"]
        locale = board.get("locale")
        lower_path = path.lower()

        if lower_path.startswith(f"/{site.lower()}/") or (
            locale and lower_path.startswith(f"/{locale.lower()}/{site.lower()}/")
        ):
            full_path = path
        elif board["host"].endswith("myworkdaysite.com"):
            prefix = f"/{locale}/recruiting/{board['tenant']}/{site}" if locale else f"/recruiting/{board['tenant']}/{site}"
            full_path = f"{prefix}{path}"
        else:
            prefix = f"/{locale}/{site}" if locale else f"/{site}"
            full_path = f"{prefix}{path}"

        return f"https://{board['host']}{full_path}"

    async def fetch_page(
        self,
        client,
        board,
        offset
    ):

        url = (
            f"https://{board['host']}/wday/cxs/"
            f"{board['tenant']}/{board['site']}/jobs"
        )

        payload = {
            "appliedFacets": {},
            "limit": self.PAGE_SIZE,
            "offset": offset,
            "searchText": ""
        }

        for attempt in range(self.MAX_RATE_LIMIT_RETRIES + 1):
            response = await client.post(
                url,
                json=payload
            )

            if response.status_code == 429:
                response.raise_for_status()
            if response.status_code == 503 and attempt < self.MAX_RATE_LIMIT_RETRIES:
                retry_after = response.headers.get("Retry-After")
                try:
                    delay = float(retry_after) if retry_after else 1.5 * (attempt + 1)
                except ValueError:
                    delay = 1.5 * (attempt + 1)
                await asyncio.sleep(min(max(delay, 0.5), self.MAX_RETRY_DELAY_SECONDS))
                continue

            response.raise_for_status()
            return response.json()

    def normalize_job(self, job, company, board=None):

        bullet_fields = job.get("bulletFields") or []
        external_path = job.get("externalPath")
        external_id = (
            str(bullet_fields[0]).strip()
            if bullet_fields and bullet_fields[0]
            else external_path
        )
        job_url = (
            self.build_job_url(board, external_path)
            if board
            else external_path
        )

        return {
            "external_id": external_id,
            "company": company,
            "job_title": (job.get("title") or "").strip() or None,
            "location": (job.get("locationsText") or "").strip() or None,
            "posted_date": job.get("postedOn"),
            "job_url": job_url,
            "apply_url": job_url,
            "application_url": job_url,
            "source_type": "ATS",
            "source_platform": "Workday",
            "collected_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "collection_status": "COLLECTED"
        }

    async def collect_company_jobs(
        self,
        company,
        career_url
    ):

        board = self.parse_board_url(career_url)

        if not board:
            return {
                "company": company,
                "status": "INVALID_BOARD_URL",
                "jobs": []
            }

        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "CareerRadar/1.0"
        }

        all_jobs = []
        seen_ids = set()

        try:

            async with httpx.AsyncClient(
                timeout=30,
                follow_redirects=True,
                headers=headers
            ) as client:

                offset = 0
                first_page = True
                total = None

                while True:

                    data = await self.fetch_page(
                        client,
                        board,
                        offset
                    )

                    postings = data.get(
                        "jobPostings",
                        []
                    )

                    if first_page:
                        total = data.get("total", 0)
                        first_page = False

                    if not postings:
                        break

                    for job in postings:

                        external_path = job.get(
                            "externalPath"
                        )

                        if not external_path:
                            continue

                        job_id = external_path

                        if job_id in seen_ids:
                            continue

                        seen_ids.add(job_id)

                        normalized = self.normalize_job(
                            job,
                            company,
                            board=board
                        )

                        all_jobs.append(normalized)

                    offset += len(postings)

                    if offset >= total:
                        break

                    # Conservative request pacing
                    await asyncio.sleep(self.PAGE_PACING_SECONDS)

            return {
                "company": company,
                "status": "SUCCESS",
                "board": board,
                "reported_total": total,
                "collected_jobs": len(all_jobs),
                "jobs": all_jobs
            }

        except httpx.HTTPStatusError as error:

            status = error.response.status_code

            return {
                "company": company,
                "status": "RATE_LIMITED" if status == 429 else "HTTP_ERROR",
                "http_status": status,
                "error": str(error),
                "collected_jobs": len(all_jobs),
                "jobs": all_jobs
            }

        except Exception as error:

            return {
                "company": company,
                "status": "FAILED",
                "error": str(error),
                "jobs": []
            }


def save_jobs(new_jobs):

    OUTPUT_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    existing = []

    if OUTPUT_FILE.exists():

        with open(
            OUTPUT_FILE,
            "r",
            encoding="utf-8"
        ) as file:

            existing = json.load(file)

    # Deduplicate using source platform + company + job URL
    merged = {
        (
            job.get("source_platform"),
            job.get("company"),
            job.get("job_url")
        ): job
        for job in existing
    }

    for job in new_jobs:

        key = (
            job.get("source_platform"),
            job.get("company"),
            job.get("job_url")
        )

        merged[key] = job

    with open(
        OUTPUT_FILE,
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            list(merged.values()),
            file,
            indent=4,
            ensure_ascii=False
        )


async def main():

    adapter = WorkdayAdapter()

    career_url = (
        "https://temenos.wd103.myworkdayjobs.com/"
        "en-US/Temenoscareers"
    )

    result = await adapter.collect_company_jobs(
        "Temenos India Pvt. Ltd.",
        career_url
    )

    print("\n========== WORKDAY COLLECTION ==========")

    print("Company:", result["company"])
    print("Status:", result["status"])

    if result.get("board"):
        print("Tenant:", result["board"]["tenant"])
        print("Site:", result["board"]["site"])

    print("Reported jobs:", result.get("reported_total", 0))
    print("Collected jobs:", result.get("collected_jobs", 0))

    if result.get("error"):
        print("Error:", result["error"])

    if result.get("jobs"):

        save_jobs(result["jobs"])

        print("Saved:", OUTPUT_FILE)

    print("========================================")


if __name__ == "__main__":
    asyncio.run(main())