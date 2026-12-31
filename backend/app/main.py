from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta
import asyncio
import logging
import os
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from backend.app.core.database import SessionLocal
from backend.app.linkedin_intel.live_feed import monitor_live_feed
from backend.app.discovery.company_discovery import (
    get_configured_locations,
    run_discovery,
)
from backend.app.routers import (
    personal_agent,
    activity,
    applications,
    collection_notifications,
    companies,
    dashboard,
    discovery,
    jobs,
    linkedin_opportunities,
    profile,
    sources,
    verification,
)
from backend.app.scraper.ats_collection_engine import ATSCollectionEngine
from backend.app.scraper.company_monitor import run_monitor
from backend.app.services.notification_service import process_pending_notifications
from backend.app.routers import company_outreach
from backend.app.services.company_outreach import scheduled_outreach
from backend.app.routers import smart_search
from backend.app.routers.smart_search import run_cycle

logger = logging.getLogger("careerradar.scheduler")

scheduler = BackgroundScheduler(timezone="Asia/Kolkata")

COMPANY_MONITOR_INTERVAL_HOURS = int(os.getenv("COMPANY_MONITOR_INTERVAL_HOURS", "6"))
ATS_COLLECTION_INTERVAL_HOURS = int(os.getenv("ATS_COLLECTION_INTERVAL_HOURS", "3"))
NOTIFICATION_INTERVAL_MINUTES = int(os.getenv("NOTIFICATION_INTERVAL_MINUTES", "3"))
NOTIFICATION_RETRY_INTERVAL_MINUTES = int(os.getenv("NOTIFICATION_RETRY_INTERVAL_MINUTES", "15"))

DISCOVERY_INTERVAL_HOURS = int(os.getenv("DISCOVERY_INTERVAL_HOURS", "168"))
DISCOVERY_MAX_API_REQUESTS = int(os.getenv("DISCOVERY_MAX_API_REQUESTS", "30"))
DISCOVERY_ENABLED = os.getenv("DISCOVERY_ENABLED", "false").lower() == "true"
AUTOMATION_ENABLED = os.getenv("AUTOMATION_ENABLED", "true").lower() == "true"

_DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173,"
    "http://127.0.0.1:5173,"
    "http://localhost:4173,"
    "http://127.0.0.1:4173"
)
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", _DEFAULT_CORS_ORIGINS).split(",")
    if origin.strip()
]
CORS_ORIGIN_REGEX = os.getenv("CORS_ORIGIN_REGEX") or None


def scheduled_company_scan() -> None:
    try:
        asyncio.run(run_monitor())
    except Exception:
        logger.exception("Scheduled company scan failed")


def scheduled_ats_collection() -> None:
    try:
        engine = ATSCollectionEngine()
        asyncio.run(engine.run(persist_to_db=True, write_json_artifacts=True))
    except Exception:
        logger.exception("Scheduled ATS collection failed")


def scheduled_pending_notifications() -> None:
    try:
        with SessionLocal() as db:
            asyncio.run(process_pending_notifications(db, limit=25, include_failed_retries=False))
    except Exception:
        logger.exception("Scheduled notification delivery failed")


def scheduled_failed_notification_retries() -> None:
    try:
        with SessionLocal() as db:
            asyncio.run(process_pending_notifications(db, limit=25, include_failed_retries=True))
    except Exception:
        logger.exception("Scheduled notification retry failed")


def scheduled_company_discovery() -> None:
    try:
        asyncio.run(
            run_discovery(
                max_areas_per_city=3,
                max_queries_per_area=3,
                max_pages_per_query=2,
                max_api_requests=DISCOVERY_MAX_API_REQUESTS,
                discover_hubs=True,
                force_refresh=False,
                run_career_discovery=True,
                dry_run=False,
            )
        )
    except Exception:
        logger.exception("Scheduled company discovery failed")


def register_scheduled_jobs(target_scheduler: BackgroundScheduler) -> None:
    """Register independent non-overlapping background jobs in Asia/Kolkata timezone."""
    target_scheduler.add_job(
        scheduled_company_scan,
        trigger="interval",
        hours=COMPANY_MONITOR_INTERVAL_HOURS,
        id="company_monitor",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )

    if AUTOMATION_ENABLED:
        target_scheduler.add_job(
            scheduled_ats_collection,
            trigger="interval",
            hours=ATS_COLLECTION_INTERVAL_HOURS,
            id="ats_job_collection",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        target_scheduler.add_job(
            scheduled_pending_notifications,
            trigger="interval",
            minutes=NOTIFICATION_INTERVAL_MINUTES,
            id="notification_delivery",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        target_scheduler.add_job(
            scheduled_failed_notification_retries,
            trigger="interval",
            minutes=NOTIFICATION_RETRY_INTERVAL_MINUTES,
            id="notification_retry",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )

    if DISCOVERY_ENABLED:
        target_scheduler.add_job(
            scheduled_company_discovery,
            trigger="interval",
            hours=DISCOVERY_INTERVAL_HOURS,
            next_run_time=datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(hours=DISCOVERY_INTERVAL_HOURS),
            id="company_discovery",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )


async def outreach_loop():
    await asyncio.sleep(30)
    while True:
        try:
            await scheduled_outreach()
        except Exception:
            logger.exception("Company outreach preparation failed")
        await asyncio.sleep(3 * 60 * 60)


async def smart_search_loop():
    await asyncio.sleep(45)
    while True:
        started = asyncio.get_running_loop().time()
        try:
            await run_cycle()
        except Exception:
            logger.exception("Smart search failed")
        await asyncio.sleep(max(0, 900 - (asyncio.get_running_loop().time() - started)))


@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.getenv('LEGACY_SCHEDULER_ENABLED', 'true').lower() == 'true':
        register_scheduled_jobs(scheduler)
        if not scheduler.running:
            scheduler.start()

    smart_task = asyncio.create_task(smart_search_loop()) if AUTOMATION_ENABLED else None
    outreach_task = asyncio.create_task(outreach_loop()) if AUTOMATION_ENABLED else None
    live_monitor = asyncio.create_task(monitor_live_feed())
    try:
        yield
    finally:
        if smart_task:
            smart_task.cancel()
            with suppress(asyncio.CancelledError):
                await smart_task
        if outreach_task:
            outreach_task.cancel()
            with suppress(asyncio.CancelledError):
                await outreach_task
        live_monitor.cancel()
        with suppress(asyncio.CancelledError):
            await live_monitor
        if scheduler.running:
            scheduler.shutdown(wait=False)


app = FastAPI(
    title="CareerRadar API",
    description="Location-based Company and Job Intelligence System",
    version="1.0.0",
    lifespan=lifespan,
)

# Allow React frontend to communicate with FastAPI
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=CORS_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register API routers
app.include_router(jobs.router)
app.include_router(companies.router)
app.include_router(dashboard.router)
app.include_router(activity.router)
app.include_router(sources.router)
app.include_router(discovery.router)
app.include_router(applications.router)
app.include_router(company_outreach.router)
app.include_router(smart_search.router)
app.include_router(linkedin_opportunities.router)
app.include_router(profile.router)
app.include_router(personal_agent.router)
from backend.app.routers import personal_reports
app.include_router(personal_reports.router)
from backend.app.routers import personal_worker
app.include_router(personal_worker.router)
from backend.app.routers import agent_settings
app.include_router(agent_settings.router)
from backend.app.routers import report_delivery
app.include_router(report_delivery.router)
from backend.app.routers import personal_preparation
app.include_router(personal_preparation.router)
app.include_router(verification.router)
app.include_router(collection_notifications.collection_router)
app.include_router(collection_notifications.notifications_router)


@app.get("/")
async def home():
    return {
        "application": "CareerRadar",
        "message": "CareerRadar API is running!",
        "status": "success",
    }


@app.get("/health")
async def health_check():
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        return {
            "status": "healthy",
            "database": "connected",
            "service": "CareerRadar Backend",
        }
    except Exception:
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "database": "disconnected",
                "service": "CareerRadar Backend",
            },
        )


@app.get("/locations")
async def get_locations():
    return {
        "locations": get_configured_locations()
    }


@app.get("/api/monitor/scheduler")
async def scheduler_status():
    monitor_job = scheduler.get_job("company_monitor")
    ats_job = scheduler.get_job("ats_job_collection")
    notif_job = scheduler.get_job("notification_delivery")
    retry_job = scheduler.get_job("notification_retry")
    discovery_job = scheduler.get_job("company_discovery")

    return {
        "scheduler_running": scheduler.running,
        "timezone": "Asia/Kolkata",
        "company_monitor_scheduled": monitor_job is not None,
        "next_run_time": str(monitor_job.next_run_time) if monitor_job else None,
        "interval": f"Every {COMPANY_MONITOR_INTERVAL_HOURS} hours",
        "ats_collection_scheduled": ats_job is not None,
        "ats_collection_next_run_time": str(ats_job.next_run_time) if ats_job else None,
        "ats_collection_interval": f"Every {ATS_COLLECTION_INTERVAL_HOURS} hours",
        "notification_delivery_scheduled": notif_job is not None,
        "notification_next_run_time": str(notif_job.next_run_time) if notif_job else None,
        "notification_interval": f"Every {NOTIFICATION_INTERVAL_MINUTES} minutes",
        "notification_retry_scheduled": retry_job is not None,
        "notification_retry_next_run_time": str(retry_job.next_run_time) if retry_job else None,
        "notification_retry_interval": f"Every {NOTIFICATION_RETRY_INTERVAL_MINUTES} minutes",
        "company_discovery_scheduled": discovery_job is not None,
        "discovery_next_run_time": str(discovery_job.next_run_time) if discovery_job else None,
        "discovery_interval": f"Every {DISCOVERY_INTERVAL_HOURS} hours",
    }
