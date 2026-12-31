"""Review and send company application emails."""
import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.services import company_outreach as outreach

router = APIRouter(prefix='/api/company-outreach', tags=['Company outreach'])


class DraftEdit(BaseModel):
    subject: str = Field(min_length=1, max_length=250)
    body: str = Field(min_length=1, max_length=12000)
    followup: bool = False


class SendRequest(BaseModel):
    confirmed: bool = False
    followup: bool = False


class AutoSetting(BaseModel):
    enabled: bool
    confirmed: bool = False


@router.get('')
def list_outreach():
    return {'results': outreach.list_drafts(), 'auto_enabled': outreach.auto_enabled()}


@router.put('/settings/auto-send')
def set_auto(payload: AutoSetting):
    if payload.enabled and not payload.confirmed:
        raise HTTPException(400, 'Confirm automatic email sending first')
    outreach.set_auto_enabled(payload.enabled)
    return {'auto_enabled': payload.enabled}


@router.post('/prepare')
async def prepare():
    return await outreach.prepare_outreach()


@router.put('/{id}')
def edit(id: int, payload: DraftEdit):
    if '\n' in payload.subject or '\r' in payload.subject:
        raise HTTPException(400, 'Subject must be a single line')
    try:
        outreach.edit_draft(id, payload.subject, payload.body, payload.followup)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {'saved': True}


@router.post('/{id}/bounce')
def bounce(id: int, payload: SendRequest):
    if not payload.confirmed:
        raise HTTPException(400, 'Confirm the bounced address')
    try:
        outreach.mark_bounced(id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {'blocked': True}


@router.post('/{id}/send')
async def send(id: int, payload: SendRequest):
    if not payload.confirmed:
        raise HTTPException(400, 'Review and confirm the email before sending')
    try:
        return await outreach.send_draft(id, payload.followup)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (httpx.HTTPError, PermissionError, TimeoutError) as exc:
        raise HTTPException(503, 'Verification or Gmail failed. Check Gmail Sent before retrying.') from exc
