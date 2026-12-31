"""API endpoints for configurable candidate profile and eligibility recomputation."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.app.core.database import get_db
from backend.app.matching.job_classifier import evaluate_candidate_eligibility
from backend.app.matching.profile import load_candidate_profile, save_candidate_profile
from backend.app.models.models import Job

router = APIRouter(prefix="/api/profile", tags=["Candidate Profile"])


class CandidateProfileUpdate(BaseModel):
    graduation_year: int = Field(default=2026, ge=1990, le=2035)
    degree: str = Field(default="B.E.", min_length=1, max_length=100)
    branch: str = Field(default="Computer Science and Engineering", min_length=1, max_length=200)
    experience_years: float = Field(default=0, ge=0, le=50)
    experience_months: int | None = Field(default=None, ge=0, le=600)
    skills: list[str] = Field(default_factory=list)
    preferred_locations: list[str] = Field(default_factory=list)
    preferred_industries: list[str] = Field(default_factory=list)


def recompute_all_job_eligibility(db: Session, profile: dict[str, Any]) -> int:
    """Recompute candidate_eligibility across all stored jobs without altering job validity or storage."""
    jobs = db.scalars(select(Job).options(selectinload(Job.company))).all()
    updated = 0
    for job in jobs:
        res = evaluate_candidate_eligibility(
            {
                "job_title": job.job_title,
                "description": job.description,
                "opportunity_type": job.opportunity_type,
                "employment_type": job.employment_type,
                "experience_level": job.experience_level,
                "experience_min_months": job.experience_min_months,
                "experience_max_months": job.experience_max_months,
                "graduation_years": job.graduation_years or [],
                "required_qualifications": job.required_qualifications or [],
            },
            profile=profile,
        )
        job.candidate_eligibility = res["candidate_eligibility"]
        job.eligibility_reason = res["eligibility_reason"]
        updated += 1
    db.commit()
    return updated


@router.get("")
def get_profile():
    return {"profile": load_candidate_profile()}


@router.put("")
def update_profile(
    payload: CandidateProfileUpdate,
    recompute: bool = True,
    db: Session = Depends(get_db),
):
    saved = save_candidate_profile({**load_candidate_profile(), **payload.model_dump()})
    recomputed_count = recompute_all_job_eligibility(db, saved) if recompute else 0
    return {
        "profile": saved,
        "recomputed_jobs": recomputed_count,
    }
