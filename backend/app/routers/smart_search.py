import asyncio
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.matching.profile import load_candidate_profile
from backend.app.matching.search_preferences import save_preferences
from backend.app.services import smart_search as search
from backend.app.core.database import SessionLocal
from backend.app.models.models import Job
from careerradar_board_discovery import canonical_board

router = APIRouter(prefix='/api/smart-search', tags=['Smart search'])
running = False


class Preferences(BaseModel):
    roles: list[str] = Field(min_length=1, max_length=30)
    locations: list[str] = Field(min_length=1, max_length=30)


class Alert(BaseModel):
    sender: str = Field(max_length=254)
    enabled: bool = False
    confirmed: bool = False


class Board(BaseModel):
    company: str = Field(min_length=2, max_length=255)
    url: str = Field(max_length=1000)


async def run_cycle():
    global running
    if running:
        return
    running = True
    try:
        await search.smart_cycle()
    finally:
        running = False


@router.get('')
def overview():
    return {**search.dashboard(), 'running': running}


@router.post('/run')
async def run():
    if running:
        return {'started': False, 'running': True}
    asyncio.create_task(run_cycle())
    return {'started': True}


@router.put('/preferences')
def update_preferences(payload: Preferences):
    roles = list(dict.fromkeys(s.strip() for s in payload.roles if s.strip()))
    locations = list(dict.fromkeys(s.strip() for s in payload.locations if s.strip()))
    if not roles or not locations or any(len(s) > 100 for s in roles + locations):
        raise HTTPException(400, 'Enter valid roles and locations')
    return save_preferences(roles, locations)


@router.put('/alerts/{source}')
def update_alert(source: str, payload: Alert):
    if payload.enabled and not payload.confirmed:
        raise HTTPException(400, 'Confirm access to alerts from this sender')
    try:
        search.configure_alert(source, payload.sender, payload.enabled)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {'saved': True}


@router.post('/boards')
def add_board(payload: Board):
    board = canonical_board(payload.url)
    if not board or not search.board_matches_company(board, payload.company):
        raise HTTPException(400, 'Use a supported employer board URL with a matching company name')
    with SessionLocal() as db:
        return {'registered': search.register_board(db, board, payload.company.strip(), payload.url)}


@router.get('/messages/{job_id}')
def message_drafts(job_id: str):
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if not job or not search.role_matches(job.job_title):
            raise HTTPException(404, 'Matching job not found')
        name = load_candidate_profile().get('full_name') or ''
        return {'connection': f'Hi, I am {name}, a software development candidate interested in {job.company.name}. I would be glad to connect and learn about opportunities on your team.',
                'referral': f'Dear Hiring Team, I am interested in the {job.job_title} role at {job.company.name}. If appropriate, could you refer me to the hiring team or share the best way to apply? Thank you for your time.\n\n{name}'}
