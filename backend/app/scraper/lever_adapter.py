import asyncio
import html
import json
import re
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx


BASE_DIR = Path(__file__).resolve().parents[3]
OUTPUT_FILE = BASE_DIR / "data" / "lever_jobs.json"


class LeverAdapter:

    BASE_URL = "https://api.lever.co/v0/postings"

    def extract_site_token(self, career_url):
        parsed = urlparse((career_url or "").strip())
        hostname = (parsed.hostname or "").lower()

        if not (hostname.startswith("jobs.") and hostname.endswith("lever.co")):
            return None

        parts = [p for p in parsed.path.strip("/").split("/") if p]

        return parts[0] if parts else None

    async def fetch_jobs(self, site_token):

        url = f"{self.BASE_URL}/{site_token}"

        params = {"mode": "json"}

        headers = {
            "Accept": "application/json",
            "User-Agent": "CareerRadar/1.0"
        }

        async with httpx.AsyncClient(
            timeout=30,
            follow_redirects=True
        ) as client:

            response = await client.get(
                url,
                params=params,
                headers=headers
            )

            response.raise_for_status()

            return response.json()

    def normalize_job(self, job, company):

        categories = job.get("categories") or {}

        raw_description = (
            job.get("descriptionPlain")
            or job.get("description")
            or ""
        )
        description = html.unescape(raw_description)

        description = re.sub(
            r"<[^>]+>",
            " ",
            description
        )

        description = re.sub(
            r"\s+",
            " ",
            description
        ).strip()

        hosted_url = job.get("hostedUrl") or job.get("applyUrl")
        apply_url = job.get("applyUrl") or hosted_url
        ext_id = job.get("id")

        return {
            "external_id": str(ext_id) if ext_id is not None else None,
            "company": company,
            "job_title": job.get("text"),
            "location": categories.get("location"),
            "department": categories.get("department"),
            "team": categories.get("team"),
            "employment_type": categories.get("commitment"),
            "description": description,
            "job_url": hosted_url,
            "apply_url": apply_url,
            "application_url": apply_url,
            "posted_date": job.get("createdAt"),
            "workplace_type": job.get("workplaceType"),
            "source_type": "ATS",
            "source_platform": "Lever",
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

        site_token = self.extract_site_token(
            career_url
        )

        if not site_token:
            return {
                "company": company,
                "status": "INVALID_BOARD_URL",
                "jobs": []
            }

        try:

            data = await self.fetch_jobs(site_token)

            normalized_jobs = [
                self.normalize_job(job, company)
                for job in data
            ]

            return {
                "company": company,
                "board_token": site_token,
                "status": "SUCCESS",
                "total_jobs": len(normalized_jobs),
                "jobs": normalized_jobs
            }

        except httpx.HTTPStatusError as error:

            return {
                "company": company,
                "status": "HTTP_ERROR",
                "error": str(error),
                "jobs": []
            }

        except Exception as error:

            return {
                "company": company,
                "status": "FAILED",
                "error": str(error),
                "jobs": []
            }


async def main():

    adapter = LeverAdapter()

    # Placeholder for testing URL extraction.
    test_url = "https://jobs.lever.co/example"

    result = await adapter.collect_company_jobs(
        "Example Company",
        test_url
    )

    print("\n========== LEVER COLLECTION ==========")
    print("Company:", result["company"])
    print("Status:", result["status"])
    print("Jobs:", result.get("total_jobs", 0))

    if result.get("error"):
        print("Error:", result["error"])

    if result.get("jobs"):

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

        existing.extend(result["jobs"])

        with open(
            OUTPUT_FILE,
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                existing,
                file,
                indent=4,
                ensure_ascii=False
            )

        print("Saved:", OUTPUT_FILE)

    print("======================================")


if __name__ == "__main__":
    asyncio.run(main())