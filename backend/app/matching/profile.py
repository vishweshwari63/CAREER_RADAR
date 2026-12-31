"""Configurable candidate profile management for eligibility evaluation."""

from __future__ import annotations

import json
from backend.app.matching.profile_details import extract_profile_details
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[3]
PROFILE_FILE = BASE_DIR / "data" / "candidate_profile.json"

DEFAULT_CANDIDATE_PROFILE: dict[str, Any] = {
    "graduation_year": 2026,
    "degree": "B.E.",
    "branch": "Computer Science and Engineering",
    "experience_years": 0,
    "experience_months": 0,
    "skills": [
        "Java",
        "Spring Boot",
        "Python",
        "React",
        "Angular",
        "JavaScript",
        "TypeScript",
        "SQL",
        "MySQL",
        "PostgreSQL",
        "FastAPI",
        "HTML",
        "CSS",
        "Node.js",
        "Git",
    ],
    "preferred_locations": [
        "Chennai",
        "Madurai",
        "Bengaluru",
        "Coimbatore",
    ],
    "preferred_industries": [],
}


def normalize_profile(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Return a clean, validated candidate profile dictionary."""
    data = dict(DEFAULT_CANDIDATE_PROFILE)
    if isinstance(raw, dict):
        for key in (
            "graduation_year",
            "degree",
            "branch",
            "experience_years",
            "experience_months",
            "skills",
            "preferred_locations",
            "preferred_industries",
        ):
            if key in raw and raw[key] is not None:
                data[key] = raw[key]

    try:
        data["graduation_year"] = int(data["graduation_year"])
    except (TypeError, ValueError):
        data["graduation_year"] = DEFAULT_CANDIDATE_PROFILE["graduation_year"]

    # Keep experience_years and experience_months synchronized.
    if raw and "experience_months" in raw and raw["experience_months"] is not None and "experience_years" not in raw:
        months = max(0, int(raw["experience_months"]))
        data["experience_months"] = months
        data["experience_years"] = round(months / 12.0, 2)
    else:
        try:
            years = max(0.0, float(data.get("experience_years", 0)))
        except (TypeError, ValueError):
            years = 0.0
        data["experience_years"] = int(years) if years.is_integer() else years
        if raw and "experience_months" in raw and raw["experience_months"] is not None:
            try:
                data["experience_months"] = max(0, int(raw["experience_months"]))
            except (TypeError, ValueError):
                data["experience_months"] = int(round(years * 12))
        else:
            data["experience_months"] = int(round(years * 12))

    data["degree"] = str(data.get("degree") or "B.E.").strip()
    data["branch"] = str(data.get("branch") or "Computer Science and Engineering").strip()

    for list_key in ("skills", "preferred_locations", "preferred_industries"):
        val = data.get(list_key) or []
        if isinstance(val, str):
            val = [item.strip() for item in val.split(",") if item.strip()]
        data[list_key] = list(dict.fromkeys(str(item).strip() for item in val if str(item).strip()))

    data.update(extract_profile_details(raw or {}))
    return data


def load_candidate_profile(profile_path: Path | None = None) -> dict[str, Any]:
    """Load the configured candidate profile from disk, falling back to default."""
    target = profile_path or PROFILE_FILE
    if not target.exists():
        return normalize_profile(None)
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        return normalize_profile(raw)
    except (OSError, json.JSONDecodeError):
        return normalize_profile(None)


def save_candidate_profile(payload: dict[str, Any], profile_path: Path | None = None) -> dict[str, Any]:
    """Persist an updated candidate profile to disk and return the normalized profile."""
    target = profile_path or PROFILE_FILE
    normalized = normalize_profile(payload)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(normalized, indent=4, ensure_ascii=False), encoding="utf-8")
    return normalized
