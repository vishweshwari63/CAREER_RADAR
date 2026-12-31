from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SkillDetail(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    proficiency: Literal['unknown', 'beginner', 'intermediate', 'advanced'] = 'unknown'
    evidence: str | None = Field(default=None, max_length=1000)


class ProfileDetails(BaseModel):
    model_config = ConfigDict(extra='forbid')

    full_name: str | None = Field(default=None, max_length=200)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=40)
    college: str | None = Field(default='Anna University Regional Campus, Madurai', max_length=250)
    cgpa: float | None = Field(default=8.3, ge=0, le=10)
    internship_company: str | None = Field(default='L&T Precision Engineering Systems', max_length=200)
    internship_designation: str | None = Field(default='Full Stack Developer Intern', max_length=200)
    internship_start: str | None = '2026-02-23'
    internship_end: str | None = '2026-04-24'
    projects: list[str] = Field(default_factory=lambda: ['JUST US', 'WANDERLIT', 'CareerRadar'])
    skill_details: list[SkillDetail] = Field(default_factory=list)
    expected_salary: str | None = None
    joining_availability: str | None = None
    work_mode: str | None = None
    relocation_preference: str | None = None
    shift_preference: str | None = None
    internship_preference: str | None = None
    notice_period: str | None = None
    resume_paths: list[str] = Field(default_factory=list)
    github_url: str | None = None
    linkedin_url: str | None = None
    portfolio_url: str | None = None


def extract_profile_details(raw: dict) -> dict:
    fields = ProfileDetails.model_fields
    return ProfileDetails.model_validate({k: v for k, v in raw.items() if k in fields}).model_dump()
