"""Explainable scoring using stored job and candidate facts."""
import re
from datetime import datetime, timezone
from backend.app.matching.search_preferences import location_match as search_location_match, role_matches
from urllib.parse import urlsplit
from pydantic import BaseModel, Field, model_validator


class ScoreWeights(BaseModel):
    skills: int = Field(default=27, ge=0, le=100)
    eligibility: int = Field(default=23, ge=0, le=100)
    experience: int = Field(default=13, ge=0, le=100)
    location: int = Field(default=13, ge=0, le=100)
    role: int = Field(default=9, ge=0, le=100)
    salary: int = Field(default=5, ge=0, le=100)
    freshness: int = Field(default=4, ge=0, le=100)
    availability: int = Field(default=3, ge=0, le=100)
    graduation: int = Field(default=3, ge=0, le=100)

    @model_validator(mode='before')
    @classmethod
    def upgrade_weights(cls, value):
        if isinstance(value, dict) and set(value) == {'skills', 'eligibility', 'experience', 'location', 'role', 'salary'} and sum(value.values()) == 100:
            scaled = {k: v * .9 for k, v in value.items()}
            result = {k: int(v) for k, v in scaled.items()}
            for key in sorted(scaled, key=lambda k: scaled[k] - result[k], reverse=True)[:90-sum(result.values())]:
                result[key] += 1
            return {**result, 'freshness': 4, 'availability': 3, 'graduation': 3}
        return value

    @model_validator(mode='after')
    def check_total(self):
        if sum(self.model_dump().values()) != 100:
            raise ValueError('Weights must total 100')
        return self


def skill_key(value):
    key = re.sub(r'\s+', ' ', str(value).strip().lower())
    return {'react.js': 'react', 'reactjs': 'react', 'nodejs': 'node.js',
            'javascript (es6+)': 'javascript', 'springboot': 'spring boot'}.get(key, key)


ROLE_PATTERN = re.compile(r'\b(developer|software engineer|software tester|testing engineer|qa engineer|manual tester|automation testing|graduate engineer|application support|technical support|it support|service desk|full[ -]?stack|front[ -]?end|back[ -]?end)\b', re.I)


def annual_inr(value):
    """Compare only explicitly expressed annual INR amounts."""
    text = (value or '').lower().replace(',', '')
    match = re.search(r'(\d+(?:\.\d+)?)\s*(?:lpa|lakh(?:s)?\s*(?:per annum|a year|annually))\b', text)
    if match:
        return float(match.group(1)) * 100000
    match = re.search(r'(?:inr|rs\.?|₹)\s*(\d+(?:\.\d+)?)\s*(?:per annum|per year|/year|annually)\b', text)
    return float(match.group(1)) if match else None


def score_job(job: dict, profile: dict, weights: ScoreWeights | None = None) -> dict:
    if weights is None:
        from backend.app.services.agent_settings import load_settings
        weights = load_settings().weights
    w = weights.model_dump()
    required = {skill_key(s) for s in job.get('skills', []) if s}
    known = {skill_key(s) for s in profile.get('skills', []) if s}
    known.update(skill_key(s['name']) for s in profile.get('skill_details', []) if s.get('name'))
    matched = sorted(required & known)
    eligibility = (job.get('eligibility') or 'UNKNOWN').upper()
    flags = []
    if eligibility == 'NOT_ELIGIBLE': flags.append('Mandatory eligibility failure')
    if job.get('expired'): flags.append('Expired or closed listing')
    if job.get('duplicate'): flags.append('Duplicate listing')
    text = (job.get('description') or '').lower()
    if re.search(r'\bunpaid internship\b|\bno stipend\b', text): flags.append('Unpaid internship')
    if re.search(r'\b(pay|payment of) (?:an? )?(?:application|registration|recruitment) fee\b', text): flags.append('Application fee')
    if re.search(r'\b(service bond|employment bond|mandatory bond)\b', text): flags.append('Bond restriction')
    if not job.get('application_url'): flags.append('Missing application URL')
    else:
        try:
            url = urlsplit(job['application_url'])
            if url.scheme not in ('http', 'https') or not url.hostname:
                flags.append('Suspicious application URL')
        except ValueError:
            flags.append('Suspicious application URL')
    if re.search(r'\b(?:send|share|provide) (?:your )?(?:bank details|bank account details)\b', text):
        flags.append('Suspicious recruitment request')
    minimum = job.get('experience_min_months')
    months = profile.get('experience_months') or 0
    if minimum is not None and minimum > months: flags.append('Experience exceeds profile')
    blocked = bool(flags)
    location_match = search_location_match(job.get('location'))
    role_match = role_matches(job.get('title'))
    if not role_match:
        flags.append('Role outside search preferences')
        blocked = True
    posted = job.get('posted_date')
    age_days = None
    try:
        if posted:
            raw = str(posted).strip()
            if raw.isdigit() and len(raw) in (10, 13):
                stamp = datetime.fromtimestamp(int(raw) / (1000 if len(raw) == 13 else 1), timezone.utc)
            else:
                stamp = datetime.fromisoformat(raw.replace('Z', '+00:00'))
                if stamp.tzinfo is None: stamp = stamp.replace(tzinfo=timezone.utc)
            age_days = (datetime.now(timezone.utc) - stamp).total_seconds() / 86400
    except (ValueError, OverflowError, OSError):
        pass
    years = [str(y) for y in (job.get('graduation_years') or [])]
    graduation_match = bool(years and str(profile.get('graduation_year')) in years)
    expected = annual_inr(profile.get('expected_salary'))
    offered = annual_inr(job.get('salary'))
    salary_comparable = expected is not None and offered is not None
    fractions = {
        'skills': len(matched) / len(required) if required else 0,
        'eligibility': 1 if eligibility == 'ELIGIBLE' else .5 if eligibility == 'POTENTIALLY_ELIGIBLE' else 0,
        'experience': 1 if minimum is not None and minimum <= months else 0,
        'location': location_match,
        'freshness': (1 if age_days is not None and 0 <= age_days <= 7 else .5 if age_days is not None and 7 < age_days <= 30 else 0),
        'availability': 1 if job.get('verified') else 0,
        'graduation': 1 if graduation_match else 0,
        'role': 1 if role_match else 0,
        # Unknown salary preference or incomparable units earns no assumed match.
        'salary': (1 if offered >= expected else 0) if salary_comparable else 0,
    }
    points = {key: round(w[key] * fraction, 2) for key, fraction in fractions.items()}
    total = round(sum(points.values()))
    category = 'Excluded' if blocked else 'High Match' if total >= 80 else 'Possible Match' if total >= 65 else 'Low Match'
    return {'total': total, 'category': category, 'points': points, 'weights': w,
            'matched_skills': matched, 'missing_skills': sorted(required - known),
            'flags': flags, 'eligibility': eligibility,
            'notes': ([] if salary_comparable else ['Salary comparison unavailable']) + (['Experience requirement unknown'] if minimum is None else []) + (['Posting date unavailable'] if age_days is None else []) + (['Graduation year requirement unknown'] if not years else []) + ([] if job.get('verified') else ['Application link needs verification'])}
