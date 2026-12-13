from pydantic import BaseModel, Field
from fastapi import APIRouter

from backend.app.discovery.company_discovery import (
    DISCOVERY_REPORT_FILE,
    DISCOVERY_STATE_FILE,
    load_json,
    run_discovery,
)


router = APIRouter(
    prefix="/api/discovery",
    tags=["Discovery"],
)


class DiscoveryRunRequest(BaseModel):
    cities: list[str] | None = None
    max_areas_per_city: int = Field(default=3, ge=1, le=20)
    max_queries_per_area: int = Field(default=3, ge=1, le=9)
    max_pages_per_query: int = Field(default=2, ge=1, le=3)
    max_api_requests: int = Field(default=20, ge=1, le=100)
    discover_hubs: bool = True
    force_refresh: bool = False
    run_career_discovery: bool = True
    dry_run: bool = False


@router.get("/status")
def get_discovery_status():
    state = load_json(DISCOVERY_STATE_FILE, {})
    report = load_json(DISCOVERY_REPORT_FILE, None)
    return {
        "last_run": state.get("last_run"),
        "tracked_area_queries": len(state.get("searches", {})),
        "tracked_hub_cities": list((state.get("hubs") or {}).keys()),
        "latest_report_status": report.get("status") if report else None,
        "latest_report_summary": (
            {
                "generated_at": report.get("generated_at"),
                "locations_searched": report.get("locations_searched"),
                "unique_companies_identified": report.get("unique_companies_identified"),
                "new_companies_registered": report.get("new_companies_registered"),
                "career_pages_discovered": report.get("career_pages_discovered"),
            }
            if report
            else None
        ),
    }


@router.get("/report")
def get_discovery_report():
    report = load_json(DISCOVERY_REPORT_FILE, None)
    if not report:
        return {"status": "NO_DISCOVERY_RUN_YET"}
    return report


@router.post("/run")
async def trigger_discovery(request: DiscoveryRunRequest):
    return await run_discovery(
        cities=request.cities,
        max_areas_per_city=request.max_areas_per_city,
        max_queries_per_area=request.max_queries_per_area,
        max_pages_per_query=request.max_pages_per_query,
        max_api_requests=request.max_api_requests,
        discover_hubs=request.discover_hubs,
        force_refresh=request.force_refresh,
        run_career_discovery=request.run_career_discovery,
        dry_run=request.dry_run,
    )
