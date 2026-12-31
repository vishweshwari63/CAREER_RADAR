"""Gmail outbound job notifications and persistent NotificationOutbox service."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import html
import logging
import os
from typing import Any

import httpx
from sqlalchemy import desc, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session, selectinload

from backend.app.linkedin_intel.collector import (
    GMAIL_SEND_ENDPOINT,
    GMAIL_SEND_SCOPE,
    _load_authorized_token_payload,
    get_gmail_oauth_status,
    refresh_gmail_access_token,
)
from backend.app.models.models import Job, NotificationOutbox
from backend.app.verification.service import compute_job_verification_snapshot

logger = logging.getLogger("careerradar.notifications")

MAX_NOTIFICATION_ATTEMPTS = int(os.getenv("NOTIFICATION_MAX_ATTEMPTS", "5"))


def get_notification_recipient() -> str | None:
    """Return configured NOTIFICATION_EMAIL or None without ever inventing an address."""
    raw = (os.getenv("NOTIFICATION_EMAIL") or "").strip()
    if not raw or "@" not in raw:
        return None
    domain = raw.split("@", 1)[1]
    if "." not in domain:
        return None
    return raw


def _include_unverified_notifications() -> bool:
    return (os.getenv("NOTIFY_INCLUDE_UNVERIFIED") or "false").strip().lower() == "true"


def is_job_notification_eligible(
    job: Job,
    *,
    include_unverified: bool | None = None,
) -> tuple[bool, str]:
    """Check whether a Job record satisfies all safety & quality rules before notifying."""
    if job.is_duplicate:
        return False, "Duplicate job excluded from notifications"
    if job.is_expired or (job.publication_status or "").upper() in {"EXPIRED", "CLOSED", "EXPIRED_OR_CLOSED"}:
        return False, "Expired or closed job excluded from notifications"

    snap = compute_job_verification_snapshot(job)
    if snap["verification_status"] in {"EXPIRED", "CLOSED", "INVALID_URL"}:
        return False, f"Status {snap['verification_status']} excluded from notifications"
    if snap["application_availability"] != "DIRECT_APPLICATION_OPEN" or not snap["resolved_application_url"]:
        return False, f"Application availability {snap['application_availability']} (direct apply required)"

    allow_unverified = _include_unverified_notifications() if include_unverified is None else include_unverified
    if not allow_unverified and snap["verification_status"] != "VERIFIED":
        return False, f"Verification status {snap['verification_status']} requires VERIFIED before notifying"

    return True, "Eligible"


def queue_job_notification(
    db: Session,
    job: Job,
    *,
    notification_type: str = "NEW_JOB",
    recipient_email: str | None = None,
    include_unverified: bool | None = None,
) -> NotificationOutbox | None:
    """Enqueue a PENDING notification inside the current transaction without duplicates."""
    recipient = recipient_email or get_notification_recipient()
    if not recipient:
        return None

    eligible, reason = is_job_notification_eligible(job, include_unverified=include_unverified)
    if not eligible:
        logger.debug("Skipping notification queue for %s: %s", job.record_id, reason)
        return None

    try:
        existing = db.scalar(
            select(NotificationOutbox).where(
                NotificationOutbox.job_record_id == job.record_id,
                NotificationOutbox.recipient_email == recipient,
                NotificationOutbox.notification_type == notification_type,
            )
        )
        if existing is not None:
            return None

        record = NotificationOutbox(
            job_record_id=job.record_id,
            recipient_email=recipient,
            notification_type=notification_type,
            delivery_status="PENDING",
            attempts=0,
        )
        db.add(record)
        db.flush()
        return record
    except IntegrityError:
        db.rollback()
        return None
    except (OperationalError, ProgrammingError):
        logger.warning("notification_outbox table unavailable while queueing %s", job.record_id)
        return None


def _build_subject(job: Job, notification_type: str) -> str:
    company_name = job.company.name if job.company else "Verified Company"
    emp = (job.employment_type or job.opportunity_type or "").upper()
    exp = (job.experience_level or "").upper()

    if notification_type == "JOB_UPDATE":
        prefix = "Job Update"
    elif "INTERN" in emp or "INTERN" in exp:
        prefix = "New Internship"
    elif "TRAINEE" in emp or "GRADUATE_TRAINEE" in emp:
        prefix = "New Graduate Trainee Job"
    elif exp == "FRESHER" or (job.eligibility_status or "").upper() == "FRESHER_ELIGIBLE":
        prefix = "New Fresher Job"
    else:
        prefix = "New Verified Job"

    return f"[CareerRadar] {prefix} – {job.job_title} at {company_name}"


def build_job_notification_email(
    job: Job,
    *,
    recipient_email: str,
    notification_type: str = "NEW_JOB",
) -> dict[str, Any]:
    """Construct desktop/mobile-friendly MIME message and base64url payload for Gmail API."""
    snap = compute_job_verification_snapshot(job)
    company_name = job.company.name if job.company else "Company Unavailable"
    location = job.location or (job.company.city if job.company else None) or "Not specified"
    opp_type = (job.employment_type or job.opportunity_type or "UNKNOWN").replace("_", " ").title()
    exp_req = job.original_experience_text or (
        job.experience_level.replace("_", " ").title()
        if job.experience_level and job.experience_level != "NOT_SPECIFIED"
        else "Not specified"
    )
    skills = [s.skill_name for s in job.skills] if job.skills else (job.technologies or [])
    skills_text = ", ".join(skills) if skills else "Not specified"
    quals_text = ", ".join(job.required_qualifications or []) or "Not specified"
    grad_text = ", ".join(str(y) for y in (job.graduation_years or [])) or "Not specified"
    verif_status = snap["verification_status"]
    apply_url = snap["resolved_application_url"] or job.application_url or ""
    source_url = snap["original_source_url"] or job.source_url or apply_url
    discovered_dt = job.first_discovered_at or job.created_at or datetime.now(timezone.utc)
    discovered_str = (
        discovered_dt.strftime("%Y-%m-%d %H:%M UTC")
        if isinstance(discovered_dt, datetime)
        else str(discovered_dt)
    )

    subject = _build_subject(job, notification_type)

    plain_lines = [
        f"CareerRadar Alert: {subject}",
        "",
        f"Company: {company_name}",
        f"Job Title: {job.job_title}",
        f"Location: {location}",
        f"Opportunity Type: {opp_type}",
        f"Experience Requirement: {exp_req}",
        f"Required Skills: {skills_text}",
        f"Qualifications: {quals_text}",
        f"Graduation Eligibility: {grad_text}",
        f"Verification Status: {verif_status}",
        f"Discovered: {discovered_str}",
        f"Application Link: {apply_url}",
        f"Original Source Link: {source_url}",
    ]
    plain_body = "\n".join(plain_lines)

    esc = html.escape
    html_body = f"""<!doctype html>
<html>
<body style="margin:0;padding:0;background:#FAF9F6;font-family:Inter,Arial,sans-serif;color:#252B29;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="padding:20px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" style="max-width:600px;background:#FFFFFF;border:1px solid #E6EAE6;border-radius:14px;overflow:hidden;">
          <tr>
            <td style="background:#123C32;padding:18px 22px;color:#EAF7F0;">
              <div style="font-size:11px;letter-spacing:1px;text-transform:uppercase;color:#8FE0BC;font-weight:700;">CareerRadar Alert</div>
              <h2 style="margin:6px 0 0;font-size:19px;line-height:1.3;color:#FFFFFF;">{esc(job.job_title)}</h2>
              <div style="margin-top:4px;font-size:14px;color:#DDF3E9;">{esc(company_name)} · {esc(location)}</div>
            </td>
          </tr>
          <tr>
            <td style="padding:20px 22px;font-size:14px;line-height:1.55;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="6" style="border-collapse:collapse;">
                <tr><td style="color:#737C77;width:40%;"><strong>Opportunity Type</strong></td><td>{esc(opp_type)}</td></tr>
                <tr><td style="color:#737C77;"><strong>Experience</strong></td><td>{esc(exp_req)}</td></tr>
                <tr><td style="color:#737C77;"><strong>Required Skills</strong></td><td>{esc(skills_text)}</td></tr>
                <tr><td style="color:#737C77;"><strong>Qualifications</strong></td><td>{esc(quals_text)}</td></tr>
                <tr><td style="color:#737C77;"><strong>Graduation Batch</strong></td><td>{esc(grad_text)}</td></tr>
                <tr><td style="color:#737C77;"><strong>Verification</strong></td><td><span style="display:inline-block;padding:2px 9px;border-radius:999px;background:#EAF7F0;color:#16845B;font-weight:600;font-size:12px;">{esc(verif_status)}</span></td></tr>
                <tr><td style="color:#737C77;"><strong>Discovered</strong></td><td>{esc(discovered_str)}</td></tr>
              </table>
              <div style="margin-top:18px;">
                <a href="{esc(apply_url)}" style="display:inline-block;padding:11px 18px;background:#087F5B;color:#FFFFFF;text-decoration:none;border-radius:8px;font-weight:600;">Apply Directly</a>
              </div>
              <p style="margin:14px 0 0;font-size:12px;color:#737C77;word-break:break-all;">
                Original Source: <a href="{esc(source_url)}" style="color:#087F5B;">{esc(source_url)}</a>
              </p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    msg = MIMEMultipart("alternative")
    msg["To"] = recipient_email
    msg["Subject"] = subject
    msg.attach(MIMEText(plain_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    return {
        "subject": subject,
        "recipient_email": recipient_email,
        "raw": raw_b64,
    }


def _safe_error_message(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"Gmail API HTTP {exc.response.status_code}"
    if isinstance(exc, PermissionError):
        return str(exc)[:300]
    return f"{type(exc).__name__}: {str(exc)[:240]}"


async def send_gmail_message(
    *,
    raw_b64_message: str,
    access_token_override: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """Send a base64url MIME payload using the authorized Gmail REST API."""
    if access_token_override:
        token_payload = {"access_token": access_token_override}
    else:
        status = get_gmail_oauth_status()
        if not status["ready"]:
            raise PermissionError(
                "Gmail OAuth credentials are not connected. Authorize Gmail first."
            )
        if not status["has_send_scope"]:
            raise PermissionError(
                f"Gmail OAuth token missing required send scope ({GMAIL_SEND_SCOPE}). "
                "Re-authorize via /api/linkedin-opportunities/gmail/connect."
            )
        token_payload = _load_authorized_token_payload()
        if not token_payload:
            raise PermissionError("Gmail OAuth token payload is unavailable.")

    async with httpx.AsyncClient(transport=transport, timeout=20) as client:
        access_token = await refresh_gmail_access_token(client, token_payload)
        response = await client.post(
            GMAIL_SEND_ENDPOINT,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json={"raw": raw_b64_message, **({"threadId": thread_id} if thread_id else {})},
        )
        if response.status_code in (401, 403):
            raise PermissionError(f"Gmail API send authorization rejected (HTTP {response.status_code})")
        response.raise_for_status()
        return response.json()


async def process_pending_notifications(
    db: Session,
    *,
    limit: int = 20,
    include_failed_retries: bool = False,
    access_token_override: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Deliver queued PENDING notifications (and due FAILED retries) via Gmail API."""
    now = datetime.now(timezone.utc)
    try:
        query = (
            select(NotificationOutbox)
            .options(
                selectinload(NotificationOutbox.job).selectinload(Job.company),
                selectinload(NotificationOutbox.job).selectinload(Job.sources),
                selectinload(NotificationOutbox.job).selectinload(Job.skills),
            )
            .order_by(NotificationOutbox.created_at, NotificationOutbox.id)
        )
        if include_failed_retries:
            query = query.where(
                or_(
                    NotificationOutbox.delivery_status == "PENDING",
                    (
                        (NotificationOutbox.delivery_status == "FAILED")
                        & (NotificationOutbox.attempts < MAX_NOTIFICATION_ATTEMPTS)
                        & ((NotificationOutbox.next_retry_at.is_(None)) | (NotificationOutbox.next_retry_at <= now))
                    ),
                )
            )
        else:
            query = query.where(NotificationOutbox.delivery_status == "PENDING")

        rows = db.scalars(query.limit(limit)).all()
    except (OperationalError, ProgrammingError):
        db.rollback()
        return {
            "table_ready": False,
            "processed": 0,
            "sent": 0,
            "failed": 0,
            "skipped": 0,
        }

    sent = 0
    failed = 0
    skipped = 0

    for item in rows:
        job = item.job
        if job is None:
            item.delivery_status = "FAILED"
            item.attempts = MAX_NOTIFICATION_ATTEMPTS
            item.error_message = "Associated job record missing"
            item.next_retry_at = None
            skipped += 1
            continue

        eligible, reason = is_job_notification_eligible(job)
        if not eligible:
            item.delivery_status = "FAILED"
            item.attempts = MAX_NOTIFICATION_ATTEMPTS
            item.error_message = f"Superseded before delivery: {reason}"
            item.next_retry_at = None
            skipped += 1
            continue

        try:
            mime_payload = build_job_notification_email(
                job,
                recipient_email=item.recipient_email,
                notification_type=item.notification_type,
            )
            await send_gmail_message(
                raw_b64_message=mime_payload["raw"],
                access_token_override=access_token_override,
                transport=transport,
            )
            item.delivery_status = "SENT"
            item.sent_at = datetime.now(timezone.utc)
            item.attempts = (item.attempts or 0) + 1
            item.error_message = None
            item.next_retry_at = None
            sent += 1
        except Exception as exc:
            attempts = (item.attempts or 0) + 1
            backoff_minutes = min(60, 5 * (2 ** max(0, attempts - 1)))
            item.delivery_status = "FAILED"
            item.attempts = attempts
            item.error_message = _safe_error_message(exc)
            item.next_retry_at = (
                datetime.now(timezone.utc) + timedelta(minutes=backoff_minutes)
                if attempts < MAX_NOTIFICATION_ATTEMPTS
                else None
            )
            failed += 1

    db.commit()
    return {
        "table_ready": True,
        "processed": len(rows),
        "sent": sent,
        "failed": failed,
        "skipped": skipped,
    }


def get_notification_summary(db: Session) -> dict[str, Any]:
    """Return non-sensitive Gmail & NotificationOutbox configuration and delivery counts."""
    oauth_status = get_gmail_oauth_status()
    recipient_configured = oauth_status["notification_email_configured"]

    try:
        rows = db.scalars(
            select(NotificationOutbox).order_by(desc(NotificationOutbox.updated_at))
        ).all()
        counts = {
            "total": len(rows),
            "pending": sum(1 for r in rows if r.delivery_status == "PENDING"),
            "sent": sum(1 for r in rows if r.delivery_status == "SENT"),
            "failed": sum(1 for r in rows if r.delivery_status == "FAILED"),
        }
        table_ready = True
    except (OperationalError, ProgrammingError):
        db.rollback()
        counts = {"total": 0, "pending": 0, "sent": 0, "failed": 0}
        table_ready = False

    return {
        "table_ready": table_ready,
        "recipient_configured": recipient_configured,
        "recipient_masked": oauth_status["notification_email_masked"],
        "gmail_oauth": {
            "oauth_client_configured": oauth_status["oauth_client_configured"],
            "refresh_token_configured": oauth_status["refresh_token_configured"],
            "ready_readonly": oauth_status["ready"] and oauth_status["has_readonly_scope"],
            "has_send_scope": oauth_status["has_send_scope"],
            "reauthorization_required": oauth_status["reauthorization_required"],
            "send_ready": oauth_status["send_ready"],
            "required_scopes": oauth_status["required_scopes"],
        },
        "counts": counts,
    }
