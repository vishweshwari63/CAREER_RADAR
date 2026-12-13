"""Phase 1 — Authorized collection from Gmail OAuth alerts, emails, post URLs, and text."""

from __future__ import annotations

import base64
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

from bs4 import BeautifulSoup, Tag
import httpx

from backend.app.linkedin_intel.extractor import (
    KNOWN_CITIES,
    clean_extracted_url,
    classify_urls,
    extract_linkedin_job_id,
    extract_urls,
    is_generic_job_label,
    is_linkedin_url,
    parse_email_subject,
)

GMAIL_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GMAIL_MESSAGES_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
GMAIL_SEND_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_REQUIRED_SCOPES = (GMAIL_READONLY_SCOPE, GMAIL_SEND_SCOPE)
DEFAULT_GMAIL_TOKEN_PATH = Path(os.getenv("GMAIL_TOKEN_PATH", "data/gmail_oauth_token.json"))

DEFAULT_ALERT_QUERY = (
    '(from:jobalerts-noreply@linkedin.com OR from:jobs-noreply@linkedin.com '
    'OR subject:"LinkedIn" OR "linkedin.com/jobs" OR "linkedin.com/posts")'
)


def _mask_email(addr: str | None) -> str | None:
    if not addr or "@" not in addr:
        return None
    local, domain = addr.split("@", 1)
    if len(local) <= 2:
        masked = local[0] + "*"
    else:
        masked = local[:2] + "*" * min(5, len(local) - 2)
    return f"{masked}@{domain}"


def get_gmail_oauth_status() -> dict[str, Any]:
    client_id = bool(os.getenv("GOOGLE_GMAIL_CLIENT_ID", "").strip())
    client_secret = bool(os.getenv("GOOGLE_GMAIL_CLIENT_SECRET", "").strip())
    refresh_token = bool(os.getenv("GOOGLE_GMAIL_REFRESH_TOKEN", "").strip())
    token_file_exists = DEFAULT_GMAIL_TOKEN_PATH.exists()
    token_payload = _load_authorized_token_payload()
    raw_scope = (token_payload or {}).get("scope") or ""
    granted_scopes = [s.strip() for s in raw_scope.split() if s.strip()]

    ready = (client_id and client_secret and refresh_token) or token_file_exists
    has_readonly = GMAIL_READONLY_SCOPE in granted_scopes or (ready and not granted_scopes)
    has_send = GMAIL_SEND_SCOPE in granted_scopes

    recipient = (os.getenv("NOTIFICATION_EMAIL") or "").strip()
    recipient_configured = bool(recipient and "@" in recipient and "." in recipient.split("@", 1)[-1])

    return {
        "oauth_client_configured": client_id and client_secret,
        "refresh_token_configured": refresh_token or token_file_exists,
        "ready": ready,
        "scope": " ".join(GMAIL_REQUIRED_SCOPES),
        "required_scopes": list(GMAIL_REQUIRED_SCOPES),
        "granted_scopes": granted_scopes,
        "has_readonly_scope": has_readonly,
        "has_send_scope": has_send,
        "reauthorization_required": bool(ready and not has_send),
        "notification_email_configured": recipient_configured,
        "notification_email_masked": _mask_email(recipient) if recipient_configured else None,
        "send_ready": bool(ready and has_send and recipient_configured),
        "token_path": str(DEFAULT_GMAIL_TOKEN_PATH),
    }


def _load_authorized_token_payload() -> dict[str, Any] | None:
    if DEFAULT_GMAIL_TOKEN_PATH.exists():
        try:
            data = json.loads(DEFAULT_GMAIL_TOKEN_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and (data.get("access_token") or data.get("refresh_token")):
                return data
        except Exception:
            pass

    client_id = os.getenv("GOOGLE_GMAIL_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_GMAIL_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv("GOOGLE_GMAIL_REFRESH_TOKEN", "").strip()
    access_token = os.getenv("GOOGLE_GMAIL_ACCESS_TOKEN", "").strip()

    if access_token or (client_id and client_secret and refresh_token):
        return {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "access_token": access_token or None,
        }
    return None


async def refresh_gmail_access_token(
    client: httpx.AsyncClient,
    token_payload: dict[str, Any],
) -> str:
    """Exchange an authorized OAuth refresh_token for a fresh Gmail access token."""
    access_token = token_payload.get("access_token")
    refresh_token = token_payload.get("refresh_token")
    client_id = token_payload.get("client_id") or os.getenv("GOOGLE_GMAIL_CLIENT_ID", "").strip()
    client_secret = token_payload.get("client_secret") or os.getenv("GOOGLE_GMAIL_CLIENT_SECRET", "").strip()

    if refresh_token and client_id and client_secret:
        resp = await client.post(
            GMAIL_TOKEN_ENDPOINT,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=15,
        )
        resp.raise_for_status()
        body = resp.json()
        if body.get("access_token"):
            return str(body["access_token"])

    if access_token:
        return str(access_token)

    raise PermissionError(
        "Gmail API OAuth credentials are not connected. Configure authorized OAuth credentials or sign in first."
    )


def _decode_b64url(data: str | None) -> str:
    if not data:
        return ""
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")


def extract_gmail_message_bodies(payload: dict[str, Any]) -> tuple[str, str]:
    """Recursively extract plain-text and HTML bodies from a Gmail API message payload."""
    plain_parts: list[str] = []
    html_parts: list[str] = []

    def walk(part: dict[str, Any]) -> None:
        mime = (part.get("mimeType") or "").lower()
        body_data = (part.get("body") or {}).get("data")
        if body_data:
            decoded = _decode_b64url(body_data)
            if mime == "text/plain":
                plain_parts.append(decoded)
            elif mime == "text/html":
                html_parts.append(decoded)
        for child in part.get("parts") or []:
            walk(child)

    walk(payload)
    return "\n".join(plain_parts).strip(), "\n".join(html_parts).strip()


_CARD_NOISE_RE = re.compile(
    r"^(?:easy\s+apply|actively\s+recruiting|be\s+an\s+early\s+applicant|"
    r"view\s+job|view\s+jobs|apply(?:\s+now)?|see\s+more\s+jobs|save|share|"
    r"jobs\s+similar\s+to|promoted|sponsored|\d+\s+(?:school|company)\s+alumn[ia]|"
    r"\d+\s+connections?\s+work\s+here|\d+\s+(?:hours?|days?|weeks?|months?)\s+ago|"
    r"just\s+now|today|yesterday|at|in)$",
    re.I,
)

_NON_JOB_LINK_PATH_RE = re.compile(
    r"/(?:jobs/search|comm/jobs/search|jobs/collections|notifications|psettings|"
    r"help|unsubscribe|privacy|terms|premium|learning|messaging|mynetwork|feed/?$)",
    re.I,
)

_LOGO_ALT_NOISE_RE = re.compile(
    r"^(?:linkedin|company\s+logo|logo|icon|profile\s+photo|arrow|badge)$",
    re.I,
)


def _canonical_job_key(url: str) -> str:
    job_id = extract_linkedin_job_id(url)
    if job_id:
        return f"li_job:{job_id}"
    return f"url:{url.lower().rstrip('/')}"


def _is_candidate_job_url(url: str) -> bool:
    lower = url.lower()
    if _NON_JOB_LINK_PATH_RE.search(lower):
        return False
    if (
        "linkedin.com/jobs/view" in lower
        or "linkedin.com/comm/jobs/view" in lower
        or "linkedin.com/posts/" in lower
        or "linkedin.com/feed/update/" in lower
    ):
        return True
    groups = classify_urls([url])
    return bool(groups["career_or_ats_urls"])


def _extract_card_lines(container: Tag) -> list[str]:
    raw_lines = [
        " ".join(line.split())
        for line in container.get_text("\n", strip=True).splitlines()
    ]
    lines: list[str] = []
    seen: set[str] = set()
    for line in raw_lines:
        if not line or _CARD_NOISE_RE.match(line):
            continue
        if line.lower().startswith(("http://", "https://", "www.")):
            continue
        if line.lower() not in seen:
            seen.add(line.lower())
            lines.append(line)
    return lines


def _parse_company_and_location_from_lines(
    lines: list[str],
    title_hint: str | None,
    card_soup: Tag,
) -> tuple[str | None, str | None]:
    company_hint: str | None = None
    location_hint: str | None = None

    title_lower = (title_hint or "").strip().lower()
    remaining = [ln for ln in lines if ln.strip().lower() != title_lower]

    for ln in remaining:
        # Handle LinkedIn pattern "Company · Bengaluru (Hybrid)" or "Company • Chennai"
        if re.search(r"[·•|]", ln):
            parts = [p.strip() for p in re.split(r"\s*[·•|]\s*", ln) if p.strip() and not _CARD_NOISE_RE.match(p.strip())]
            if len(parts) >= 2:
                company_hint = company_hint or parts[0]
                location_hint = location_hint or ", ".join(parts[1:])
                break
        # Handle "Company - Location"
        if " - " in ln:
            p0, p1 = [p.strip() for p in ln.split(" - ", 1)]
            if any(re.search(rf"\b{re.escape(c)}\b", p1, re.I) for c in KNOWN_CITIES):
                company_hint = company_hint or p0
                location_hint = location_hint or p1
                break

    if not company_hint and remaining:
        for ln in remaining:
            if any(re.fullmatch(rf"{re.escape(c)}(?:\s*\([^)]+\))?", ln, re.I) for c in KNOWN_CITIES):
                location_hint = location_hint or ln
                continue
            if not company_hint and len(ln) <= 80:
                company_hint = ln
                continue
            if not location_hint and len(ln) <= 80:
                location_hint = ln
                break

    if not location_hint:
        for ln in remaining:
            if ln == company_hint:
                continue
            if any(re.search(rf"\b{re.escape(c)}\b", ln, re.I) for c in KNOWN_CITIES):
                location_hint = ln
                break

    # Check logo <img alt="..."> inside the card as clean company fallback
    if not company_hint:
        for img in card_soup.find_all("img", alt=True):
            alt = " ".join((img.get("alt") or "").split()).strip()
            if (
                alt
                and len(alt) >= 2
                and len(alt) <= 80
                and not _LOGO_ALT_NOISE_RE.match(alt)
                and alt.lower() != title_lower
            ):
                company_hint = alt
                break

    return company_hint, location_hint


def _find_card_container(anchor: Tag, anchor_key_map: dict[int, str], target_key: str) -> Tag:
    """Walk up DOM to find the enclosing job-card container without bleeding into sibling cards."""
    candidate = anchor.parent if isinstance(anchor.parent, Tag) else anchor
    best = candidate
    for _ in range(6):
        parent = candidate.parent
        if not isinstance(parent, Tag) or parent.name in {"body", "html", "[document]"}:
            break
        contained_keys = {
            anchor_key_map[id(a)]
            for a in parent.find_all("a", href=True)
            if id(a) in anchor_key_map
        }
        if len(contained_keys) > 1:
            break
        text_len = len(parent.get_text(" ", strip=True))
        if text_len > 1800:
            break
        best = parent
        candidate = parent
    return best


def _split_plain_text_blocks(text_source: str) -> list[str]:
    """Split a plain-text job alert email into independent candidate blocks."""
    # 1. Explicit horizontal separators
    sep_blocks = [
        b.strip()
        for b in re.split(r"\n\s*[-=_*]{3,}\s*\n", text_source)
        if b.strip()
    ]
    if len(sep_blocks) > 1:
        return sep_blocks

    # 2. Repeated Role: / Job Title: headers
    role_starts = [m.start() for m in re.finditer(r"(?im)^\s*(?:role|job\s*title|position)\s*[:\-–]", text_source)]
    if len(role_starts) > 1:
        blocks = []
        for idx, start in enumerate(role_starts):
            end = role_starts[idx + 1] if idx + 1 < len(role_starts) else len(text_source)
            blocks.append(text_source[start:end].strip())
        return [b for b in blocks if b]

    # 3. Blank-line paragraphs when multiple distinct job URLs exist across paragraphs
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", text_source) if p.strip()]
    if len(paragraphs) > 1:
        job_url_paras = [
            p for p in paragraphs
            if any(_is_candidate_job_url(u) for u in extract_urls(p))
        ]
        if len(job_url_paras) > 1:
            return paragraphs

    return [text_source]


def parse_email_notification(
    *,
    subject: str | None = None,
    plain_text: str | None = None,
    html_body: str | None = None,
    gmail_message_id: str | None = None,
    received_date: str | None = None,
) -> list[dict[str, Any]]:
    """Parse LinkedIn job-alert / recruiter email notifications into candidate job items.

    Supports both multi-listing LinkedIn job alert HTML emails and plain-text alerts.
    """
    clean_subject = " ".join((subject or "").split()).strip()
    subj_parsed = parse_email_subject(clean_subject)
    items: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    if html_body and html_body.strip():
        soup = BeautifulSoup(html_body, "lxml")
        for tag in soup(["script", "style"]):
            tag.decompose()

        anchors_by_key: dict[str, list[tuple[Tag, str, str]]] = {}
        anchor_key_map: dict[int, str] = {}

        for anchor in soup.find_all("a", href=True):
            href = clean_extracted_url(anchor.get("href"))
            if not href or not _is_candidate_job_url(href):
                continue
            label = " ".join(anchor.get_text(" ", strip=True).split())
            key = _canonical_job_key(href)
            anchor_key_map[id(anchor)] = key
            anchors_by_key.setdefault(key, []).append((anchor, href, label))

        total_cards = len(anchors_by_key)
        for key, group in anchors_by_key.items():
            if key in seen_keys:
                continue
            seen_keys.add(key)

            # Pick the most informative anchor (non-generic text preferred over logo/button)
            primary_anchor, primary_href, primary_label = max(
                group,
                key=lambda tup: (0 if is_generic_job_label(tup[2]) else len(tup[2]), 1 if is_linkedin_url(tup[1]) else 2),
            )
            card = _find_card_container(primary_anchor, anchor_key_map, key)
            card_lines = _extract_card_lines(card)

            title_hint: str | None = None
            if not is_generic_job_label(primary_label):
                title_hint = primary_label
            else:
                # Look for heading or first non-noise line in the card
                for heading in card.find_all(["h1", "h2", "h3", "strong", "b"]):
                    h_txt = " ".join(heading.get_text(" ", strip=True).split())
                    if not is_generic_job_label(h_txt) and not _CARD_NOISE_RE.match(h_txt):
                        title_hint = h_txt
                        break
                if not title_hint and card_lines:
                    title_hint = card_lines[0]

            company_hint, location_hint = _parse_company_and_location_from_lines(
                card_lines,
                title_hint,
                card,
            )

            # Only apply subject-derived hints when single-card email or subject isn't a generic digest
            if total_cards == 1 or not subj_parsed["is_digest"]:
                if not title_hint and total_cards == 1:
                    title_hint = subj_parsed.get("job_title")
                if not company_hint and (total_cards == 1 or not subj_parsed["is_digest"]):
                    # Avoid forcing a digest's primary company onto unrelated digest cards
                    if total_cards == 1:
                        company_hint = subj_parsed.get("company")
                if not location_hint and total_cards == 1:
                    location_hint = subj_parsed.get("location")

            group_urls = list(dict.fromkeys(h for _, h, _ in group))
            card_text_urls = extract_urls(card.get_text(" ", strip=True))
            all_card_urls = list(dict.fromkeys([*group_urls, *card_text_urls]))
            url_groups = classify_urls(all_card_urls)

            post_url = url_groups["linkedin_urls"][0] if url_groups["linkedin_urls"] else None
            ext_app = url_groups["career_or_ats_urls"][0] if url_groups["career_or_ats_urls"] else None
            clean_card_text = "\n".join(card_lines)

            items.append({
                "collection_source": "GMAIL_ALERT" if gmail_message_id else "EMAIL_TEXT",
                "gmail_message_id": gmail_message_id,
                "raw_subject": clean_subject or None,
                "post_url": post_url,
                "application_url_hint": ext_app,
                "career_page_url_hint": ext_app,
                "title_hint": title_hint,
                "company_hint": company_hint,
                "location_hint": location_hint,
                "posted_date_hint": received_date,
                "raw_text": "\n".join(filter(None, [clean_card_text, *all_card_urls])),
            })

    # Plain-text extraction when HTML produced zero structured cards
    text_source = (plain_text or "").strip()
    if not text_source and html_body:
        text_source = BeautifulSoup(html_body, "lxml").get_text("\n", strip=True)

    if not items and text_source:
        all_urls = extract_urls(text_source)
        has_job_urls = any(_is_candidate_job_url(u) for u in all_urls)
        # Skip pure alert-management reminders that carry no job postings
        if subj_parsed["is_reminder"] and not has_job_urls:
            return []

        blocks = _split_plain_text_blocks(text_source)
        is_single_block = len(blocks) == 1
        for block in blocks:
            urls = extract_urls(block)
            job_urls = [u for u in urls if _is_candidate_job_url(u)]
            if not is_single_block and not job_urls and not re.search(r"(?im)^\s*(?:role|job\s*title|company)\s*:", block):
                continue

            block_key = _canonical_job_key(job_urls[0]) if job_urls else f"text:{hash(block.lower())}"
            if block_key in seen_keys:
                continue
            seen_keys.add(block_key)

            groups = classify_urls(urls)
            post_url = groups["linkedin_urls"][0] if groups["linkedin_urls"] else None
            career_or_ats = groups["career_or_ats_urls"][0] if groups["career_or_ats_urls"] else None

            items.append({
                "collection_source": "GMAIL_ALERT" if gmail_message_id else "EMAIL_TEXT",
                "gmail_message_id": gmail_message_id,
                "raw_subject": clean_subject or None,
                "post_url": post_url,
                "application_url_hint": career_or_ats,
                "career_page_url_hint": career_or_ats,
                "title_hint": subj_parsed.get("job_title") if (is_single_block and not subj_parsed["is_digest"]) else None,
                "company_hint": subj_parsed.get("company") if (is_single_block and not subj_parsed["is_digest"]) else None,
                "location_hint": subj_parsed.get("location") if is_single_block else None,
                "posted_date_hint": received_date,
                "raw_text": block,
            })

    return items


async def fetch_gmail_job_alerts(
    *,
    query: str = DEFAULT_ALERT_QUERY,
    max_results: int = 10,
    access_token_override: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, Any]]:
    """Fetch authorized Gmail messages matching LinkedIn job alerts using Gmail REST API."""
    token_payload = (
        {"access_token": access_token_override}
        if access_token_override
        else _load_authorized_token_payload()
    )
    if not token_payload:
        raise PermissionError(
            "Gmail API OAuth is not configured/connected. Supply authorized OAuth credentials or an access token."
        )

    async with httpx.AsyncClient(transport=transport, timeout=20) as client:
        token = await refresh_gmail_access_token(client, token_payload)
        headers = {"Authorization": f"Bearer {token}"}

        list_resp = await client.get(
            GMAIL_MESSAGES_ENDPOINT,
            headers=headers,
            params={"q": query, "maxResults": max_results},
        )
        if list_resp.status_code in (401, 403):
            raise PermissionError(f"Gmail API authorization rejected (HTTP {list_resp.status_code})")
        list_resp.raise_for_status()

        msg_refs = list_resp.json().get("messages") or []
        collected: list[dict[str, Any]] = []

        for ref in msg_refs:
            msg_id = ref.get("id")
            if not msg_id:
                continue
            detail_resp = await client.get(
                f"{GMAIL_MESSAGES_ENDPOINT}/{msg_id}",
                headers=headers,
                params={"format": "full"},
            )
            detail_resp.raise_for_status()
            msg_json = detail_resp.json()
            payload = msg_json.get("payload") or {}
            msg_headers = {
                (h.get("name") or "").lower(): h.get("value") or ""
                for h in (payload.get("headers") or [])
            }
            subject = msg_headers.get("subject", "")
            date_header = msg_headers.get("date", "")
            parsed_date = date_header
            if date_header:
                try:
                    parsed_date = parsedate_to_datetime(date_header).date().isoformat()
                except Exception:
                    pass

            plain_text, html_body = extract_gmail_message_bodies(payload)
            parsed_items = parse_email_notification(
                subject=subject,
                plain_text=plain_text,
                html_body=html_body,
                gmail_message_id=msg_id,
                received_date=parsed_date,
            )
            collected.extend(parsed_items)

        return collected


async def inspect_public_url_safely(
    url: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Fetch only publicly accessible metadata/text without login automation or bypass."""
    clean = clean_extracted_url(url)
    if not clean:
        return {"ok": False, "status_code": None, "final_url": None, "title": None, "text": "", "auth_wall": False}

    try:
        async with httpx.AsyncClient(
            transport=transport,
            headers={"User-Agent": "CareerRadar/1.0 (+public metadata verification)"},
            follow_redirects=True,
            timeout=12,
        ) as client:
            resp = await client.get(clean)
            final_url = str(resp.url)
            if resp.status_code in (401, 403, 429, 999) or "/login" in final_url.lower() or "/authwall" in final_url.lower():
                return {
                    "ok": False,
                    "status_code": resp.status_code,
                    "final_url": final_url,
                    "title": None,
                    "text": "",
                    "auth_wall": True,
                }
            soup = BeautifulSoup(resp.text or "", "lxml")
            og_title = soup.find("meta", property="og:title")
            og_desc = soup.find("meta", property="og:description")
            title = (og_title.get("content") if og_title else None) or (soup.title.get_text(" ", strip=True) if soup.title else None)
            visible = soup.get_text(" ", strip=True)
            desc = (og_desc.get("content") if og_desc else "") or ""
            return {
                "ok": resp.status_code < 400,
                "status_code": resp.status_code,
                "final_url": final_url,
                "title": title,
                "text": "\n".join(filter(None, [title or "", desc, visible[:4000]])),
                "auth_wall": False,
            }
    except Exception:
        return {"ok": False, "status_code": None, "final_url": clean, "title": None, "text": "", "auth_wall": False}
