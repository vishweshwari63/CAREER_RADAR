import asyncio
import html
import json
import re
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import httpx


BASE_DIR = Path(__file__).resolve().parents[3]
OUTPUT_FILE = BASE_DIR / "data" / "greenhouse_jobs.json"


class GreenhouseAdapter:

    BASE_URL = "https://boards-api.greenhouse.io/v1/boards"

    def extract_board_token(self, career_url):

        parsed = urlparse((career_url or "").strip())
        hostname = (parsed.hostname or "").lower()

        if "greenhouse.io" not in hostname:
            return None

        query_for = parse_qs(parsed.query).get("for")
        if query_for and query_for[0].strip():
            return query_for[0].strip()

        parts = [p for p in parsed.path.strip("/").split("/") if p]

        if not parts:
            return None

        if parts[0].lower() == "embed":
            return None

        return parts[0]

    async def fetch_jobs(self, board_token):

        url = f"{self.BASE_URL}/{board_token}/jobs"

        params = {
            "content": "true"
        }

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

        location = job.get("location") or {}

        description = html.unescape(job.get("content") or "")

        # Remove HTML tags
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

        job_url = job.get("absolute_url")
        ext_id = job.get("id")

        return {
            "external_id": str(ext_id) if ext_id is not None else None,
            "company": company,
            "job_title": job.get("title"),
            "location": location.get("name"),
            "description": description,
            "job_url": job_url,
            "apply_url": job_url,
            "application_url": job_url,
            "department": [
                item.get("name")
                for item in job.get("departments", [])
            ],
            "offices": [
                item.get("name")
                for item in job.get("offices", [])
            ],
            "posted_date": job.get("created_at"),
            "source_type": "ATS",
            "source_platform": "Greenhouse",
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

        board_token = self.extract_board_token(
            career_url
        )

        if not board_token:
            return {
                "company": company,
                "status": "INVALID_BOARD_URL",
                "jobs": []
            }

        try:

            data = await self.fetch_jobs(
                board_token
            )

            jobs = data.get("jobs", [])

            normalized_jobs = [
                self.normalize_job(job, company)
                for job in jobs
            ]

            return {
                "company": company,
                "board_token": board_token,
                "status": "SUCCESS",
                "total_jobs": len(normalized_jobs),
                "jobs": normalized_jobs
            }

        except httpx.HTTPStatusError as error:

            return {
                "company": company,
                "board_token": board_token,
                "status": "HTTP_ERROR",
                "error": str(error),
                "jobs": []
            }

        except Exception as error:

            return {
                "company": company,
                "board_token": board_token,
                "status": "FAILED",
                "error": str(error),
                "jobs": []
            }


async def main():

    adapter = GreenhouseAdapter()

    # Example board URL.
    # Replace this with a real discovered Greenhouse board.
    test_company = "Example Company"
    test_url = "https://boards.greenhouse.io/example"

    result = await adapter.collect_company_jobs(
        test_company,
        test_url
    )

    print("\n========== GREENHOUSE COLLECTION ==========")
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

    print("===========================================")


if __name__ == "__main__":
    asyncio.run(main())