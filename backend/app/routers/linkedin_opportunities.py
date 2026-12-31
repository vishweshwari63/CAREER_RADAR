from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import time
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
import httpx
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.linkedin_intel.collector import (
    DEFAULT_GMAIL_TOKEN_PATH,
    GMAIL_READONLY_SCOPE,
    GMAIL_REQUIRED_SCOPES,
    GMAIL_TOKEN_ENDPOINT,
    get_gmail_oauth_status,
)
from backend.app.linkedin_intel.live_feed import (
    checked_at_for,
    deduplicate_rows,
    feed_state,
    start_refresh,
)
from backend.app.linkedin_intel.pipeline import (
    ingest_email_notification_text,
    ingest_single_candidate,
    sync_gmail_alerts_pipeline,
)
from backend.app.models.models import LinkedInOpportunity
from backend.app.verification.service import compute_linkedin_verification_snapshot

router = APIRouter(
    prefix="/api/linkedin-opportunities",
    tags=["LinkedIn Opportunities"],
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
GOOGLE_CREDENTIALS_PATH = PROJECT_ROOT / "secrets" / "credentials.json"

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_REDIRECT_URI = (
    "http://localhost:8000/api/linkedin-opportunities/gmail/callback"
)

GMAIL_OAUTH_STATES: dict[str, float] = {}

class SubmitPostRequest(BaseModel):
    post_url: str | None = None
    post_text: str | None = None
    title_hint: str | None = None
    company_hint: str | None = None
    location_hint: str | None = None
    application_url: str | None = None
    career_page_url: str | None = None
    fetch_public_metadata: bool = False
    verify_live_links: bool = False


class ParseEmailRequest(BaseModel):
    subject: str | None = None
    plain_text: str | None = None
    html_body: str | None = None
    gmail_message_id: str | None = None
    verify_live_links: bool = False


class GmailSyncRequest(BaseModel):
    max_results: int = Field(default=10, ge=1, le=50)
    verify_live_links: bool = False


class UpdateUserStatusRequest(BaseModel):
    user_status: Literal["NEW", "SAVED", "APPLIED", "DISMISSED"]


def serialize_linkedin_opportunity(item: LinkedInOpportunity, *, live=False) -> dict:
    snap = compute_linkedin_verification_snapshot(item)
    return {
        "id": item.id,
        "opportunity_uid": item.opportunity_uid,
        "collection_source": item.collection_source,
        "gmail_message_id": item.gmail_message_id,
        "source_url": item.source_url,
        "raw_subject": item.raw_subject,
        "company_name": item.company_name,
        "matched_company_id": item.matched_company_id,
        "job_title": item.job_title,
        "normalized_title": item.normalized_title,
        "location": item.location,
        "experience_requirement": item.experience_requirement,
        "graduation_year_eligibility": item.graduation_year_eligibility,
        "required_skills": item.required_skills or [],
        "salary": item.salary,
        "application_url": item.application_url,
        "resolved_application_url": snap["resolved_application_url"],
        "career_page_url": item.career_page_url or snap["company_career_url"],
        "recruiter_email": item.recruiter_email,
        "posted_date": item.posted_date,
        "deadline": item.deadline,
        "classification": item.classification,
        "eligibility_match_score": item.eligibility_match_score,
        "eligibility_reason": item.eligibility_reason,
        "employer_verified": item.employer_verified,
        "official_website_url": item.official_website_url,
        "application_link_status": item.application_link_status,
        "verification_status": snap["verification_status"],
        "source_category": snap["source_category"],
        "application_availability": snap["application_availability"],
        "has_valid_application_destination": snap["has_valid_application_destination"],
        "verification_confidence": snap["verification_confidence"],
        "verification_evidence": snap["verification_evidence"],
        "confidence_disclaimer": snap["confidence_disclaimer"],
        "verification_reason": snap["verification_reason"],
        "is_expired": item.is_expired,
        "is_duplicate_of_existing": item.is_duplicate_of_existing,
        "duplicate_job_record_id": item.duplicate_job_record_id,
        "suspicious_flags": item.suspicious_flags or [],
        "validation_notes": item.validation_notes or [],
        "user_status": item.user_status,
        "saved_at": item.saved_at,
        "applied_at": item.applied_at,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
        **({
            "verification_status": "VERIFIED",
            "application_availability": "DIRECT_APPLICATION_OPEN",
            "has_valid_application_destination": True,
            "resolved_application_url": item.application_url,
            "verification_reason": "Employer listing checked live for matching title and application signals",
            "live_checked_at": checked_at_for(item.id),
        } if live else {}),
    }


def _compute_tab_counts(db: Session, live_ids: set[int] | None = None) -> dict[str, int]:
    query = select(LinkedInOpportunity)
    if live_ids is not None:
        query = query.where(LinkedInOpportunity.id.in_(live_ids))
    all_rows = deduplicate_rows(db.scalars(query).all())
    return {
        "all": len(all_rows),
        "new": sum(1 for r in all_rows if r.user_status == "NEW" and not r.is_expired),
        "fresher": sum(
            1 for r in all_rows
            if r.classification in {"FRESHER", "GRADUATE_TRAINEE"} and not r.is_expired
        ),
        "internship": sum(1 for r in all_rows if r.classification == "INTERNSHIP" and not r.is_expired),
        "needs_verification": sum(
            1 for r in all_rows
            if r.verification_status in {"NEEDS_VERIFICATION", "SUSPICIOUS"} and not r.is_expired
        ),
        "expired": sum(1 for r in all_rows if r.is_expired or r.verification_status == "EXPIRED"),
        "saved": sum(1 for r in all_rows if r.user_status == "SAVED"),
        "applied": sum(1 for r in all_rows if r.user_status == "APPLIED"),
    }


@router.get("/live-status")
async def live_status():
    return feed_state()[0]


@router.post("/live-refresh")
async def live_refresh(force: bool = False):
    return start_refresh(force=force)


@router.get("/gmail/status")
def gmail_status():
    return get_gmail_oauth_status()

@router.get("/gmail/connect")
async def gmail_connect():
    if not GOOGLE_CREDENTIALS_PATH.exists():
        raise HTTPException(
            status_code=500,
            detail="Google OAuth credentials.json not found in secrets folder.",
        )

    try:
        credentials = json.loads(
            GOOGLE_CREDENTIALS_PATH.read_text(encoding="utf-8")
        )
        client = credentials["web"]
        client_id = client["client_id"]
        if not client.get("client_secret"):
            raise KeyError("client_secret")
    except (KeyError, ValueError, OSError):
        raise HTTPException(
            status_code=500,
            detail="Invalid Google OAuth credentials file.",
        )

    now = time.time()
    for stale_state, exp in list(GMAIL_OAUTH_STATES.items()):
        if exp < now:
            GMAIL_OAUTH_STATES.pop(stale_state, None)

    state = secrets.token_urlsafe(32)
    GMAIL_OAUTH_STATES[state] = now + 600

    params = {
        "client_id": client_id,
        "redirect_uri": GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": GMAIL_READONLY_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }

    return RedirectResponse(
        url=f"{GOOGLE_AUTH_URL}?{urlencode(params)}"
    )


@router.get("/gmail/callback")
async def gmail_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    if error:
        raise HTTPException(
            status_code=400,
            detail=f"Google authorization failed: {error}",
        )

    if not code or not state:
        raise HTTPException(
            status_code=400,
            detail="Missing Google authorization code or state.",
        )

    expiry = GMAIL_OAUTH_STATES.pop(state, None)

    if expiry is None or expiry < time.time():
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired OAuth state. Please reconnect Gmail.",
        )

    try:
        credentials = json.loads(
            GOOGLE_CREDENTIALS_PATH.read_text(encoding="utf-8")
        )
        client = credentials["web"]

        async with httpx.AsyncClient(timeout=20) as http:
            response = await http.post(
                GMAIL_TOKEN_ENDPOINT,
                data={
                    "code": code,
                    "client_id": client["client_id"],
                    "client_secret": client["client_secret"],
                    "redirect_uri": GOOGLE_REDIRECT_URI,
                    "grant_type": "authorization_code",
                },
            )

        response.raise_for_status()
        token_data = response.json()

    except httpx.HTTPError:
        raise HTTPException(
            status_code=502,
            detail="Google token exchange failed.",
        )
    except (KeyError, ValueError, OSError):
        raise HTTPException(
            status_code=500,
            detail="Unable to read Google OAuth credentials.",
        )

    refresh_token = token_data.get("refresh_token")

    if not refresh_token:
        raise HTTPException(
            status_code=400,
            detail="Google did not return a refresh token. Revoke the app's existing access and reconnect.",
        )

    token_payload = {
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "refresh_token": refresh_token,
        "access_token": token_data.get("access_token"),
        "token_type": token_data.get("token_type"),
        "scope": token_data.get("scope"),
    }

    token_path = DEFAULT_GMAIL_TOKEN_PATH
    if not token_path.is_absolute():
        token_path = PROJECT_ROOT / token_path

    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(
        json.dumps(token_payload, indent=2),
        encoding="utf-8",
    )

    return {
        "success": True,
        "message": "Gmail connected successfully.",
        "gmail_status": get_gmail_oauth_status(),
    }
    
@router.get("")
def list_linkedin_opportunities(
    tab: str = Query(
        "all",
        pattern="^(all|new|fresher|internship|needs_verification|expired|saved|applied)$",
    ),
    search: str | None = None,
    live_only: bool = False,
    classification: str | None = None,
    verification_status: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    try:
        query = select(LinkedInOpportunity)
        live_ids = feed_state()[1] if live_only else None
        if live_ids is not None:
            query = query.where(LinkedInOpportunity.id.in_(live_ids))

        if tab == "new":
            query = query.where(LinkedInOpportunity.user_status == "NEW", LinkedInOpportunity.is_expired.is_(False))
        elif tab == "fresher":
            query = query.where(
                LinkedInOpportunity.classification.in_(["FRESHER", "GRADUATE_TRAINEE"]),
                LinkedInOpportunity.is_expired.is_(False),
            )
        elif tab == "internship":
            query = query.where(
                LinkedInOpportunity.classification == "INTERNSHIP",
                LinkedInOpportunity.is_expired.is_(False),
            )
        elif tab == "needs_verification":
            query = query.where(
                LinkedInOpportunity.verification_status.in_(["NEEDS_VERIFICATION", "SUSPICIOUS"]),
                LinkedInOpportunity.is_expired.is_(False),
            )
        elif tab == "expired":
            query = query.where(
                or_(LinkedInOpportunity.is_expired.is_(True), LinkedInOpportunity.verification_status == "EXPIRED")
            )
        elif tab == "saved":
            query = query.where(LinkedInOpportunity.user_status == "SAVED")
        elif tab == "applied":
            query = query.where(LinkedInOpportunity.user_status == "APPLIED")

        if search and search.strip():
            term = f"%{search.strip()}%"
            query = query.where(
                or_(
                    LinkedInOpportunity.job_title.ilike(term),
                    LinkedInOpportunity.company_name.ilike(term),
                    LinkedInOpportunity.location.ilike(term),
                    LinkedInOpportunity.raw_text.ilike(term),
                )
            )

        if classification:
            query = query.where(LinkedInOpportunity.classification == classification.upper())
        if verification_status:
            query = query.where(LinkedInOpportunity.verification_status == verification_status.upper())

        all_matched = db.scalars(
            query.order_by(LinkedInOpportunity.created_at.desc(), LinkedInOpportunity.id.desc())
        ).all()
        deduped = deduplicate_rows(all_matched)
        # Preserve original newest-first ordering across kept unique opportunities
        kept_ids = {r.id for r in deduped}
        ordered_unique = [r for r in all_matched if r.id in kept_ids]
        total = len(ordered_unique)
        items = ordered_unique[offset : offset + limit]

        return {
            "table_ready": True,
            "total": total,
            "limit": limit,
            "offset": offset,
            "tab_counts": _compute_tab_counts(db, live_ids),
            "results": [serialize_linkedin_opportunity(i, live=live_only) for i in items],
        }
    except (ProgrammingError, OperationalError):
        db.rollback()
        return {
            "table_ready": False,
            "migration_required": "python migrate_linkedin_opportunities.py",
            "total": 0,
            "limit": limit,
            "offset": offset,
            "tab_counts": {
                "all": 0,
                "new": 0,
                "fresher": 0,
                "internship": 0,
                "needs_verification": 0,
                "expired": 0,
                "saved": 0,
                "applied": 0,
            },
            "results": [],
        }


@router.post("/submit-post")
async def submit_linkedin_post(
    payload: SubmitPostRequest,
    db: Session = Depends(get_db),
):
    if not any([
        (payload.post_url or "").strip(),
        (payload.post_text or "").strip(),
        (payload.career_page_url or "").strip(),
        (payload.application_url or "").strip(),
    ]):
        raise HTTPException(
            status_code=422,
            detail="Provide a LinkedIn post URL, post text, or public company career URL.",
        )

    source_kind = (
        "LINKEDIN_POST_URL"
        if (payload.post_url or "").strip() and not (payload.post_text or "").strip()
        else ("CAREER_PAGE_LINK" if (payload.career_page_url or "").strip() and not (payload.post_url or "").strip() else "POST_TEXT")
    )

    try:
        record, created = await ingest_single_candidate(
            db,
            collection_source=source_kind,
            post_url=payload.post_url,
            raw_text=payload.post_text,
            title_hint=payload.title_hint,
            company_hint=payload.company_hint,
            location_hint=payload.location_hint,
            application_url_hint=payload.application_url,
            career_page_url_hint=payload.career_page_url,
            fetch_public_metadata=payload.fetch_public_metadata,
            verify_live_links=payload.verify_live_links,
        )
        return {
            "created": created,
            "duplicate_detected": not created,
            "opportunity": serialize_linkedin_opportunity(record),
        }
    except (ProgrammingError, OperationalError):
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="linkedin_opportunities table is not migrated yet. Run migrate_linkedin_opportunities.py.",
        )


@router.post("/parse-email")
async def parse_job_alert_email(
    payload: ParseEmailRequest,
    db: Session = Depends(get_db),
):
    if not any([(payload.plain_text or "").strip(), (payload.html_body or "").strip()]):
        raise HTTPException(status_code=422, detail="Provide email plain_text or html_body.")

    try:
        res = await ingest_email_notification_text(
            db,
            subject=payload.subject,
            plain_text=payload.plain_text,
            html_body=payload.html_body,
            gmail_message_id=payload.gmail_message_id,
            verify_live_links=payload.verify_live_links,
        )
        return {
            "parsed_candidates": res["parsed_candidates"],
            "created_count": len(res["created"]),
            "duplicate_count": len(res["duplicates"]),
            "created": [serialize_linkedin_opportunity(i) for i in res["created"]],
        }
    except (ProgrammingError, OperationalError):
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="linkedin_opportunities table is not migrated yet. Run migrate_linkedin_opportunities.py.",
        )


@router.post("/sync-gmail")
async def sync_gmail_job_alerts(
    payload: GmailSyncRequest,
    db: Session = Depends(get_db),
):
    try:
        res = await sync_gmail_alerts_pipeline(
            db,
            max_results=payload.max_results,
            verify_live_links=payload.verify_live_links,
        )
        return {
            "fetched_candidates": res["fetched_candidates"],
            "created_count": len(res["created"]),
            "duplicate_count": len(res["duplicates"]),
            "created": [serialize_linkedin_opportunity(i) for i in res["created"]],
        }
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc))
    except (ProgrammingError, OperationalError):
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="linkedin_opportunities table is not migrated yet. Run migrate_linkedin_opportunities.py.",
        )


def _update_item_status(db: Session, opp_id: int, next_status: str) -> LinkedInOpportunity:
    try:
        item = db.get(LinkedInOpportunity, opp_id)
    except (ProgrammingError, OperationalError):
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="linkedin_opportunities table is not migrated yet. Run migrate_linkedin_opportunities.py.",
        )
    if item is None:
        raise HTTPException(status_code=404, detail="LinkedIn opportunity not found")

    now = datetime.now(timezone.utc)
    if next_status == "SAVED":
        item.user_status = "SAVED" if item.user_status != "SAVED" else "NEW"
        item.saved_at = now if item.user_status == "SAVED" else None
    elif next_status == "APPLIED":
        item.user_status = "APPLIED"
        item.applied_at = item.applied_at or now
    else:
        item.user_status = next_status
        if next_status == "NEW":
            item.saved_at = None

    db.commit()
    db.refresh(item)
    return item


@router.post("/{opp_id}/save")
def save_linkedin_opportunity(opp_id: int, db: Session = Depends(get_db)):
    item = _update_item_status(db, opp_id, "SAVED")
    return {"opportunity": serialize_linkedin_opportunity(item)}


@router.post("/{opp_id}/apply")
def apply_linkedin_opportunity(opp_id: int, db: Session = Depends(get_db)):
    item = _update_item_status(db, opp_id, "APPLIED")
    return {"opportunity": serialize_linkedin_opportunity(item)}


@router.patch("/{opp_id}")
def patch_linkedin_opportunity(
    opp_id: int,
    payload: UpdateUserStatusRequest,
    db: Session = Depends(get_db),
):
    item = _update_item_status(db, opp_id, payload.user_status)
    return {"opportunity": serialize_linkedin_opportunity(item)}
