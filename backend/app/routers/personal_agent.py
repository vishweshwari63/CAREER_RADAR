from fastapi import APIRouter

from backend.app.matching.profile import load_candidate_profile, save_candidate_profile
from backend.app.matching.profile_details import ProfileDetails
from backend.app.scraper.personal_discovery import configured_portals as portal_adapters

router = APIRouter(prefix='/api/personal-agent', tags=['Personal Job Agent'])


@router.get('/sources')
def source_availability():
    return {'sources': [
        {'name': 'Company careers', 'status': 'EXISTING_ATS_PIPELINE'},
        *[{'name': adapter.name, 'status': adapter.health()} for adapter in portal_adapters()],
    ]}


@router.patch('/profile-details')
def update_profile_details(payload: ProfileDetails):
    current = load_candidate_profile()
    current.update(payload.model_dump(exclude_unset=True))
    return {'profile': save_candidate_profile(current)}


from pydantic import BaseModel, Field
from fastapi import Depends
from sqlalchemy.orm import Session
from backend.app.core.database import get_db
from backend.app.scraper.personal_discovery import configured_portals, preview_duplicates
from backend.app.scraper.personal_sources import CompanyCareersAdapter


class DiscoveryPreviewRequest(BaseModel):
    company_boards: int = Field(default=5, ge=0, le=25)
    include_alerts: bool = False


@router.post('/discovery/preview')
async def discovery_preview(payload: DiscoveryPreviewRequest, db: Session = Depends(get_db)):
    """Collect a bounded preview without saving jobs or sending notifications."""
    from backend.app.scraper.ats_collection_engine import ATSCollectionEngine
    results, jobs = [], []
    if payload.company_boards:
        engine = ATSCollectionEngine()
        boards = engine.load_boards(db)[:payload.company_boards]
        result = await CompanyCareersAdapter().collect(engine, boards)
        jobs.extend(result.pop('jobs'))
        results.append(result)
    if payload.include_alerts:
        for adapter in configured_portals():
            result = await adapter.collect()
            jobs.extend(result.pop('jobs'))
            results.append(result)
    return {'sources': results, 'jobs': preview_duplicates(jobs), 'persisted': False}
