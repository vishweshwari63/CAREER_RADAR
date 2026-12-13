import asyncio
import os
from dataclasses import dataclass, field
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()

GOOGLE_API_KEY = os.getenv("GOOGLE_PLACES_API_KEY")

PLACES_API_URL = "https://places.googleapis.com/v1/places:searchText"

FIELD_MASK = ",".join([
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.websiteUri",
    "places.googleMapsUri",
    "places.businessStatus",
    "places.types",
    "places.primaryType",
    "places.location",
    "nextPageToken",
])


@dataclass
class QuotaTracker:
    """Tracks and enforces Google Places API request budgets across a run."""

    max_requests: int = 40
    requests_made: int = 0
    pages_fetched: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    quota_exhausted: bool = False
    stopped_reason: str | None = None

    def can_request(self) -> bool:
        if self.quota_exhausted:
            return False
        if self.requests_made >= self.max_requests:
            self.stopped_reason = f"Reached max_api_requests budget ({self.max_requests})"
            return False
        return True

    def record_error(self, context: str, status_code: int | None, message: str):
        self.errors.append({
            "context": context,
            "status_code": status_code,
            "message": message[:300],
        })


def _get_api_key() -> str | None:
    load_dotenv(override=False)
    return os.getenv("GOOGLE_PLACES_API_KEY") or GOOGLE_API_KEY


def _extract_city_record(place: dict[str, Any], city: str) -> dict[str, Any]:
    location = place.get("location") or {}
    return {
        "place_id": place.get("id"),
        "name": (place.get("displayName") or {}).get("text"),
        "address": place.get("formattedAddress"),
        "website": place.get("websiteUri"),
        "google_maps_url": place.get("googleMapsUri"),
        "business_status": place.get("businessStatus"),
        "primary_type": place.get("primaryType"),
        "types": place.get("types", []),
        "latitude": location.get("latitude"),
        "longitude": location.get("longitude"),
        "city": city,
    }


async def search_places_text(
    client: httpx.AsyncClient,
    text_query: str,
    city: str,
    *,
    page_size: int = 20,
    max_pages: int = 3,
    location_bias: dict[str, Any] | None = None,
    page_delay_seconds: float = 2.1,
    request_delay_seconds: float = 0.25,
    max_retries: int = 2,
    budget: QuotaTracker | None = None,
) -> dict[str, Any]:
    """Execute a paginated Google Places Text Search (New) with retry and quota guards."""
    api_key = _get_api_key()
    if not api_key:
        raise ValueError("Google Places API key is missing.")

    tracker = budget or QuotaTracker(max_requests=max(max_pages + 2, 10))

    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": FIELD_MASK,
    }

    collected: list[dict[str, Any]] = []
    pages_fetched = 0
    next_page_token: str | None = None

    for page_index in range(max_pages):
        if not tracker.can_request():
            break

        if page_index > 0:
            if not next_page_token:
                break
            await asyncio.sleep(page_delay_seconds)
        elif request_delay_seconds > 0 and tracker.requests_made > 0:
            await asyncio.sleep(request_delay_seconds)

        payload: dict[str, Any] = {
            "textQuery": text_query,
            "pageSize": min(max(page_size, 1), 20),
        }
        if location_bias:
            payload["locationBias"] = location_bias
        if next_page_token:
            payload["pageToken"] = next_page_token

        data: dict[str, Any] | None = None
        for attempt in range(max_retries + 1):
            if not tracker.can_request():
                break
            tracker.requests_made += 1
            try:
                response = await client.post(
                    PLACES_API_URL,
                    headers=headers,
                    json=payload,
                )
            except httpx.HTTPError as exc:
                if attempt < max_retries:
                    await asyncio.sleep(min(2.0 * (attempt + 1), 6.0))
                    continue
                tracker.record_error(text_query, None, f"{type(exc).__name__}: {exc}")
                data = None
                break

            if response.status_code == 200:
                data = response.json()
                break

            body_snippet = (response.text or "")[:250]
            if response.status_code == 429 and (
                "per day" in body_snippet.lower()
                or "daily" in body_snippet.lower()
            ):
                tracker.quota_exhausted = True
                tracker.stopped_reason = "Google Places HTTP 429 daily quota limit"
                tracker.record_error(text_query, response.status_code, body_snippet)
                break

            if response.status_code in (429, 500, 502, 503, 504):
                if attempt < max_retries:
                    retry_after = response.headers.get("Retry-After")
                    try:
                        delay = float(retry_after) if retry_after else 2.0 * (attempt + 1)
                    except ValueError:
                        delay = 2.0 * (attempt + 1)
                    await asyncio.sleep(min(max(delay, 1.0), 8.0))
                    continue
                if response.status_code == 429:
                    tracker.quota_exhausted = True
                    tracker.stopped_reason = "Google Places HTTP 429 rate/quota limit"
                tracker.record_error(text_query, response.status_code, body_snippet)
                break

            if response.status_code == 400 and next_page_token and attempt < max_retries:
                # Google Places nextPageToken occasionally needs slightly longer activation delay
                await asyncio.sleep(2.5)
                continue

            if response.status_code in (401, 403):
                tracker.quota_exhausted = True
                tracker.stopped_reason = f"Google Places auth/quota error HTTP {response.status_code}"
            tracker.record_error(text_query, response.status_code, body_snippet)
            break

        if not data:
            break

        pages_fetched += 1
        tracker.pages_fetched += 1

        for place in data.get("places", []):
            collected.append(_extract_city_record(place, city))

        next_page_token = data.get("nextPageToken")
        if not next_page_token:
            break

    return {
        "places": collected,
        "pages_fetched": pages_fetched,
        "has_more_pages": bool(next_page_token),
    }


async def discover_hubs_for_city(
    client: httpx.AsyncClient,
    city: str,
    country: str = "India",
    budget: QuotaTracker | None = None,
) -> list[dict[str, Any]]:
    """Discover major IT parks, SEZs, and business hubs for any configured city."""
    query = f"IT park tech park industrial estate business park in {city}, {country}"
    result = await search_places_text(
        client,
        query,
        city,
        page_size=20,
        max_pages=1,
        budget=budget,
    )
    hubs: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for item in result["places"]:
        name = (item.get("name") or "").strip()
        if not name:
            continue
        norm_name = name.lower()
        if norm_name in seen_names:
            continue
        seen_names.add(norm_name)
        hubs.append({
            "name": name,
            "latitude": item.get("latitude"),
            "longitude": item.get("longitude"),
            "source": "places_hub_discovery",
        })
    return hubs


async def discover_companies(
    city: str,
    query: str = "software companies",
    max_pages: int = 3,
) -> list[dict[str, Any]]:
    """Discover companies for a city/query using paginated Google Places search."""
    tracker = QuotaTracker(max_requests=max_pages)
    async with httpx.AsyncClient(timeout=30) as client:
        res = await search_places_text(
            client,
            f"{query} in {city}, India",
            city,
            page_size=20,
            max_pages=max_pages,
            budget=tracker,
        )
    return res["places"]
