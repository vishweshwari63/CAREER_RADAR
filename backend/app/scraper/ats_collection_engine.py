"""Unified ATS job collection workflow (Greenhouse, Lever, Workday -> PostgreSQL + Verification + Notification Outbox)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import httpx
from sqlalchemy import select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from backend.app.core.database import SessionLocal
from backend.app.discovery.company_discovery import normalize_company_name
from backend.app.models.models import Company, CompanySource, ScanHistory
from backend.app.scraper.ats_detector import detect_ats_platform
from backend.app.scraper.greenhouse_adapter import GreenhouseAdapter
from backend.app.scraper.lever_adapter import LeverAdapter
from backend.app.scraper.workday_adapter import WorkdayAdapter
from backend.app.services.ats_persistence import COLLECTION_LOCK, persist_collected_jobs

logger = logging.getLogger("careerradar.ats_collection")

BASE_DIR = Path(__file__).resolve().parents[3]
INPUT_FILE = BASE_DIR / "data" / "unique_ats_boards.json"
OUTPUT_FILE = BASE_DIR / "data" / "ats_collected_jobs.json"
REPORT_FILE = BASE_DIR / "data" / "ats_collection_report.json"

SUPPORTED_ATS_PLATFORMS = ("Greenhouse", "Lever", "Workday")
RATE_LIMITED_PLATFORMS: set[str] = set()

_EMBED_BOARD_PATTERNS: dict[str, re.Pattern[str]] = {
    "Greenhouse": re.compile(r"https?://(?:boards(?:\.eu)?|job-boards)\.greenhouse\.io/[^\s\"'<>]+", re.I),
    "Lever": re.compile(r"https?://jobs(?:\.eu)?\.lever\.co/[^\s\"'<>]+", re.I),
    "Workday": re.compile(r"https?://[A-Za-z0-9\-]+\.(?:wd\d+\.)?(?:myworkdayjobs|myworkdaysite)\.com/[^\s\"'<>]+", re.I),
}


def _is_direct_ats_board_url(url: str | None, platform: str) -> bool:
    if not url:
        return False
    detected = detect_ats_platform(url=url)
    return detected == platform


async def discover_embedded_ats_board_url(
    careers_url: str,
    platform: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str | None:
    """Safely inspect a public company career page HTML to find its direct Greenhouse/Lever/Workday board link."""
    pattern = _EMBED_BOARD_PATTERNS.get(platform)
    if not pattern or not careers_url:
        return None
    try:
        async with httpx.AsyncClient(
            timeout=12.0,
            follow_redirects=True,
            transport=transport,
            headers={"User-Agent": "CareerRadar/1.0 (+ATS board resolution)"},
        ) as client:
            resp = await client.get(careers_url)
            if resp.status_code >= 400:
                return None
            final_url = str(resp.url)
            if _is_direct_ats_board_url(final_url, platform):
                return final_url
            html_text = resp.text or ""
            soup = BeautifulSoup(html_text, "lxml")
            for tag in soup.find_all(["a", "iframe", "script"]):
                for attr in ("href", "src"):
                    val = tag.get(attr)
                    if not val:
                        continue
                    abs_url = urljoin(final_url, val)
                    if _is_direct_ats_board_url(abs_url, platform):
                        return abs_url
            m = pattern.search(html_text)
            if m:
                return m.group(0)
    except Exception:
        return None
    return None


class ATSCollectionEngine:
    def __init__(self) -> None:
        self.adapters = {
            "Greenhouse": GreenhouseAdapter(),
            "Lever": LeverAdapter(),
            "Workday": WorkdayAdapter(),
        }

    def load_boards(self, db: Session | None = None) -> list[dict[str, Any]]:
        """Gather Greenhouse, Lever, and Workday boards from DB companies, sources, and unique_ats_boards.json."""
        boards: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        db_companies: list[Company] = []

        if db is not None:
            db_companies = db.scalars(
                select(Company).where(Company.monitoring_enabled.is_(True)).order_by(Company.id)
            ).all()

            for comp in db_companies:
                detected_from_url = detect_ats_platform(url=comp.career_url or "")
                platform = (
                    comp.ats_platform
                    if comp.ats_platform in SUPPORTED_ATS_PLATFORMS
                    else (detected_from_url if detected_from_url in SUPPORTED_ATS_PLATFORMS else None)
                )
                if not platform or not comp.career_url:
                    continue
                key = (platform, comp.career_url.strip().rstrip("/").lower())
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                boards.append({
                    "company_id": comp.id,
                    "company": comp.name,
                    "ats_platform": platform,
                    "board_url": comp.career_url,
                    "source": "companies_registry",
                })

            try:
                src_rows = db.scalars(
                    select(CompanySource).where(CompanySource.monitoring_enabled.is_(True))
                ).all()
            except (OperationalError, ProgrammingError):
                db.rollback()
                src_rows = []

            comp_map = {c.id: c for c in db_companies}
            for src in src_rows:
                plat = src.ats_platform if src.ats_platform in SUPPORTED_ATS_PLATFORMS else detect_ats_platform(url=src.source_url)
                if plat not in SUPPORTED_ATS_PLATFORMS:
                    continue
                comp_obj = comp_map.get(src.company_id) or db.get(Company, src.company_id)
                key = (plat, src.source_url.strip().rstrip("/").lower())
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                boards.append({
                    "company_id": src.company_id,
                    "company": comp_obj.name if comp_obj else f"Company-{src.company_id}",
                    "ats_platform": plat,
                    "board_url": src.source_url,
                    "source": "company_sources",
                })

        if INPUT_FILE.exists():
            seed_boards = json.loads(INPUT_FILE.read_text(encoding="utf-8"))
            by_norm_name = {normalize_company_name(c.name): c for c in db_companies}
            for item in seed_boards:
                platform = item.get("ats_platform")
                board_url = item.get("board_url")
                if not platform or not board_url:
                    continue
                key = (platform, board_url.strip().rstrip("/").lower())
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                comp_obj = by_norm_name.get(normalize_company_name(item.get("company", "")))
                boards.append({
                    "company_id": comp_obj.id if comp_obj else None,
                    "company": item["company"],
                    "ats_platform": platform,
                    "board_url": board_url,
                    "source": "unique_ats_boards",
                })

        return boards

    def save_jobs(self, new_jobs: list[dict[str, Any]]) -> None:
        existing = []
        if OUTPUT_FILE.exists():
            with open(OUTPUT_FILE, encoding="utf-8") as file:
                existing = json.load(file)

        merged = {}
        for job in existing + new_jobs:
            key = (
                job.get("source_platform"),
                job.get("company"),
                job.get("external_id") or job.get("job_url"),
            )
            merged[key] = job

        OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(OUTPUT_FILE, "w", encoding="utf-8") as file:
            json.dump(list(merged.values()), file, indent=4, ensure_ascii=False)

    async def collect_board(
        self,
        board: dict[str, Any],
        *,
        resolve_embedded_url: bool = True,
    ) -> dict[str, Any]:
        company = board["company"]
        company_id = board.get("company_id")
        platform = board["ats_platform"]
        board_url = board["board_url"]

        if platform in RATE_LIMITED_PLATFORMS:
            return {
                "company_id": company_id,
                "company": company,
                "platform": platform,
                "board_url": board_url,
                "status": "SKIPPED_RATE_LIMITED",
                "jobs_collected": 0,
                "jobs": [],
            }

        adapter = self.adapters.get(platform)
        if not adapter:
            return {
                "company_id": company_id,
                "company": company,
                "platform": platform,
                "board_url": board_url,
                "status": "ADAPTER_NOT_AVAILABLE",
                "jobs_collected": 0,
                "jobs": [],
            }

        resolved_board_url = board_url
        if resolve_embedded_url and not _is_direct_ats_board_url(board_url, platform):
            discovered = await discover_embedded_ats_board_url(board_url, platform)
            if discovered:
                resolved_board_url = discovered

        try:
            result = await adapter.collect_company_jobs(company, resolved_board_url)
            jobs = result.get("jobs", [])
            for j in jobs:
                j["company_id"] = company_id
                j["board_url"] = resolved_board_url
            return {
                "company_id": company_id,
                "company": company,
                "platform": platform,
                "board_url": resolved_board_url,
                "status": result.get("status", "UNKNOWN"),
                "jobs_collected": len(jobs),
                "error": result.get("error"),
                "jobs": jobs,
            }
        except Exception as error:
            return {
                "company_id": company_id,
                "company": company,
                "platform": platform,
                "board_url": resolved_board_url,
                "status": "FAILED",
                "jobs_collected": 0,
                "error": str(error),
                "jobs": [],
            }

    async def run(
        self,
        *,
        db: Session | None = None,
        persist_to_db: bool = True,
        write_json_artifacts: bool = True,
        boards_override: list[dict[str, Any]] | None = None,
        resolve_embedded_url: bool = True,
        verify_live_urls: bool = False,
        notify_on_updates: bool = False,
        queue_notifications: bool = True,
    ) -> dict[str, Any]:
        """Collect jobs across supported ATS boards, persist to PostgreSQL, and log ScanHistory."""
        if not COLLECTION_LOCK.acquire(blocking=False):
            return {
                "status": "ALREADY_RUNNING",
                "skipped_concurrent": True,
                "total_boards": 0,
                "total_jobs_collected": 0,
            }

        owns_session = db is None
        session = SessionLocal() if owns_session else db
        try:
            boards = boards_override if boards_override is not None else self.load_boards(session)
            results: list[dict[str, Any]] = []
            collected_jobs: list[dict[str, Any]] = []

            for board in boards:
                result = await self.collect_board(board, resolve_embedded_url=resolve_embedded_url)
                results.append(result)
                collected_jobs.extend(result.get("jobs", []))
                if boards_override is None:
                    await asyncio.sleep(0.5)

            persistence_summary: dict[str, Any] = {
                "discovered": len(collected_jobs),
                "new_jobs_saved": 0,
                "jobs_updated": 0,
                "duplicates_skipped": 0,
                "expired_marked": 0,
                "verification_failures": 0,
                "collection_failures": sum(
                    r["status"] in {"FAILED", "HTTP_ERROR", "RATE_LIMITED"} for r in results
                ),
                "notifications_queued": 0,
                "scan_id": None,
            }

            if persist_to_db:
                persistence_summary = await persist_collected_jobs(
                    session,
                    collected_jobs,
                    board_results=results,
                    scan_type="ATS_JOB_COLLECTION",
                    verify_live_urls=verify_live_urls,
                    notify_on_updates=notify_on_updates,
                    queue_notifications=queue_notifications,
                )

            if write_json_artifacts:
                self.save_jobs(collected_jobs)

            report = {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "total_boards": len(boards),
                "successful_boards": sum(r["status"] == "SUCCESS" for r in results),
                "skipped_boards": sum(r["status"] in {"SKIPPED_RATE_LIMITED", "RATE_LIMITED"} for r in results),
                "failed_boards": sum(r["status"] in {"FAILED", "HTTP_ERROR", "INVALID_BOARD_URL"} for r in results),
                "total_jobs_collected": len(collected_jobs),
                "database_persisted": persist_to_db,
                "persistence": {
                    k: v
                    for k, v in persistence_summary.items()
                    if k not in {"saved_record_ids", "updated_record_ids"}
                },
                "results": [{k: v for k, v in r.items() if k != "jobs"} for r in results],
            }

            if write_json_artifacts:
                REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
                REPORT_FILE.write_text(json.dumps(report, indent=4, ensure_ascii=False), encoding="utf-8")

            return report
        finally:
            if owns_session:
                session.close()
            COLLECTION_LOCK.release()


def get_latest_collection_status(db: Session) -> dict[str, Any]:
    """Return latest ATS_JOB_COLLECTION scan record + report metadata."""
    latest_scan = db.scalar(
        select(ScanHistory)
        .where(ScanHistory.scan_type == "ATS_JOB_COLLECTION")
        .order_by(ScanHistory.started_at.desc())
    )
    report = None
    if REPORT_FILE.exists():
        try:
            report = json.loads(REPORT_FILE.read_text(encoding="utf-8"))
        except Exception:
            report = None

    return {
        "in_progress": COLLECTION_LOCK.locked(),
        "latest_scan": (
            {
                "id": latest_scan.id,
                "status": latest_scan.status,
                "records_discovered": latest_scan.records_discovered,
                "records_saved": latest_scan.records_saved,
                "records_failed": latest_scan.records_failed,
                "started_at": latest_scan.started_at,
                "completed_at": latest_scan.completed_at,
            }
            if latest_scan
            else None
        ),
        "latest_report": report,
    }


async def main() -> None:
    engine = ATSCollectionEngine()
    await engine.run()


if __name__ == "__main__":
    asyncio.run(main())
