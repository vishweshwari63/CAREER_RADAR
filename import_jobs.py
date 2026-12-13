import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, func, select

from backend.app.core.database import SessionLocal
from backend.app.models.models import (
    Company,
    Job,
    JobSkill,
    JobSource,
    ScanHistory,
)

INPUT_FILE = Path("data/normalized_jobs.json")


def as_list(value):
    if isinstance(value, list):
        return value
    if value is None:
        return []
    return [value]


def resolve_company(session, company_name: str) -> Company:
    clean_name = company_name.strip()
    company = session.scalar(
        select(Company).where(Company.name == clean_name)
    )
    if company:
        return company

    company = session.scalar(
        select(Company).where(
            func.lower(func.trim(Company.name)) == clean_name.lower()
        )
    )
    if company:
        return company

    company = Company(name=clean_name)
    session.add(company)
    session.flush()
    return company


def build_stored_source_type(record: dict) -> str | None:
    ats_platform = record.get("ats_platform")
    source_type = record.get("source_type")
    if ats_platform:
        return f"ATS ({ats_platform})"
    return source_type


def import_jobs(input_file: Path = INPUT_FILE):
    with input_file.open("r", encoding="utf-8") as file:
        records = json.load(file)

    session = SessionLocal()

    inserted = 0
    updated = 0
    unchanged = 0
    invalid = 0
    sources_added = 0
    skills_saved = 0

    scan = ScanHistory(
        scan_type="DATABASE_IMPORT",
        status="RUNNING",
        records_discovered=len(records),
        records_saved=0,
        records_failed=0,
        started_at=datetime.now(timezone.utc),
    )

    session.add(scan)
    session.commit()
    scan_id = scan.id

    record_id_map: dict[str, str] = {}

    try:
        for record in records:
            record_id = record.get("record_id")
            company_name = record.get("company")
            source_url = (
                record.get("source_url")
                or record.get("job_url")
                or record.get("application_url")
                or record.get("apply_url")
            )
            canonical_url = record.get("canonical_url")
            canonical_app_url = record.get("canonical_application_url")

            if not record_id or not company_name or not source_url:
                print("SKIPPED: Missing record ID, company, or source URL")
                invalid += 1
                continue

            company = resolve_company(session, company_name)

            # First match by company + canonical URL (source or application URL).
            existing_job = None
            for cand_canonical in dict.fromkeys(
                u for u in (canonical_url, canonical_app_url) if u
            ):
                existing_job = session.scalar(
                    select(Job)
                    .join(JobSource, JobSource.job_id == Job.record_id)
                    .where(
                        Job.company_id == company.id,
                        JobSource.canonical_url == cand_canonical,
                    )
                    .limit(1)
                )
                if existing_job:
                    break

            # Fallback to normalized record ID.
            if not existing_job:
                existing_job = session.get(Job, record_id)

            is_new = existing_job is None

            technologies = as_list(record.get("technologies"))
            experiences = as_list(record.get("experience_mentions"))
            quality_issues = as_list(record.get("quality_issues"))
            unique_skills = sorted(
                {
                    str(skill).strip()
                    for skill in technologies
                    if skill and str(skill).strip()
                }
            )

            desired_source_type = build_stored_source_type(record)
            desired_title = record.get("job_title") or "Unknown"
            desired_norm_title = record.get("normalized_title") or ""
            desired_description = record.get("description")
            desired_extraction_status = (
                record.get("extraction_status")
                or record.get("collection_status")
            )
            desired_error = record.get("error")
            desired_opportunity_type = (
                record.get("opportunity_type") or "UNKNOWN"
            )
            desired_is_duplicate = bool(record.get("is_duplicate", False))
            raw_duplicate_of = record.get("duplicate_of")
            desired_duplicate_of = (
                record_id_map.get(raw_duplicate_of, raw_duplicate_of)
                if raw_duplicate_of
                else None
            )

            if is_new:
                job = Job(
                    record_id=record_id,
                    company_id=company.id,
                    job_title=desired_title,
                    normalized_title=desired_norm_title,
                    description=desired_description,
                    source_type=desired_source_type,
                    extraction_status=desired_extraction_status,
                    error=desired_error,
                    opportunity_type=desired_opportunity_type,
                    eligibility_status="UNKNOWN",
                    publication_status="UNVERIFIED",
                    review_status=(
                        record.get("review_status") or "PENDING_VERIFICATION"
                    ),
                    technologies=technologies,
                    experience_mentions=experiences,
                    quality_issues=quality_issues,
                    is_duplicate=desired_is_duplicate,
                    duplicate_of=desired_duplicate_of,
                )
                session.add(job)
                session.flush()
                inserted += 1
                job_changed = True
            else:
                job = existing_job
                fields_changed = (
                    job.company_id != company.id
                    or job.job_title != desired_title
                    or job.normalized_title != desired_norm_title
                    or job.description != desired_description
                    or job.source_type != desired_source_type
                    or job.extraction_status != desired_extraction_status
                    or job.error != desired_error
                    or job.opportunity_type != desired_opportunity_type
                    or (job.technologies or []) != technologies
                    or (job.experience_mentions or []) != experiences
                    or (job.quality_issues or []) != quality_issues
                    or bool(job.is_duplicate) != desired_is_duplicate
                    or job.duplicate_of != desired_duplicate_of
                )
                job_changed = fields_changed

                if fields_changed:
                    # Preserve existing manual review/eligibility/publication decisions.
                    job.company_id = company.id
                    job.job_title = desired_title
                    job.normalized_title = desired_norm_title
                    job.description = desired_description
                    job.source_type = desired_source_type
                    job.extraction_status = desired_extraction_status
                    job.error = desired_error
                    job.opportunity_type = desired_opportunity_type
                    job.technologies = technologies
                    job.experience_mentions = experiences
                    job.quality_issues = quality_issues
                    job.is_duplicate = desired_is_duplicate
                    job.duplicate_of = desired_duplicate_of
                    session.flush()

            record_id_map[record_id] = job.record_id

            # Sync primary source URL + any alternate/application URLs safely.
            candidate_urls = [(source_url, canonical_url)]
            app_url = record.get("application_url")
            if app_url and app_url != source_url:
                candidate_urls.append((app_url, canonical_app_url or canonical_url))
            for alt_url in as_list(record.get("alternate_source_urls")):
                if alt_url and alt_url != source_url:
                    candidate_urls.append((alt_url, canonical_url))

            source_changed = False
            seen_urls = set()
            for url_val, canon_val in candidate_urls:
                if not url_val or url_val in seen_urls:
                    continue
                seen_urls.add(url_val)

                existing_source = session.scalar(
                    select(JobSource).where(
                        JobSource.job_id == job.record_id,
                        JobSource.source_url == url_val,
                    )
                )
                if existing_source:
                    if (
                        existing_source.canonical_url != canon_val
                        or existing_source.source_type != desired_source_type
                    ):
                        existing_source.canonical_url = canon_val
                        existing_source.source_type = desired_source_type
                        source_changed = True
                else:
                    session.add(
                        JobSource(
                            job_id=job.record_id,
                            source_url=url_val,
                            canonical_url=canon_val,
                            source_type=desired_source_type,
                        )
                    )
                    sources_added += 1
                    source_changed = True

            # Refresh extracted skills only when the skill set actually changed.
            existing_skills = sorted(
                session.scalars(
                    select(JobSkill.skill_name).where(
                        JobSkill.job_id == job.record_id
                    )
                ).all()
            )
            skills_changed = existing_skills != unique_skills
            if skills_changed:
                session.execute(
                    delete(JobSkill).where(JobSkill.job_id == job.record_id)
                )
                for skill in unique_skills:
                    session.add(
                        JobSkill(
                            job_id=job.record_id,
                            skill_name=skill,
                        )
                    )
                    skills_saved += 1

            if not is_new:
                if job_changed or source_changed or skills_changed:
                    updated += 1
                else:
                    unchanged += 1

        session.commit()

        scan = session.get(ScanHistory, scan_id)
        scan.records_saved = inserted + updated
        scan.records_failed = invalid
        scan.status = "COMPLETED_WITH_ERRORS" if invalid else "SUCCESS"
        scan.completed_at = datetime.now(timezone.utc)

        session.commit()

        report = {
            "source_records": len(records),
            "inserted": inserted,
            "updated": updated,
            "unchanged": unchanged,
            "invalid": invalid,
            "sources_added": sources_added,
            "skills_saved": skills_saved,
        }

        print("\n========== IMPORT REPORT ==========")
        print("Source records:", len(records))
        print("New jobs inserted:", inserted)
        print("Existing jobs updated:", updated)
        print("Unchanged jobs skipped:", unchanged)
        print("Invalid records:", invalid)
        print("New source URLs:", sources_added)
        print("Skill records refreshed:", skills_saved)
        print("===================================")
        return report

    except Exception:
        session.rollback()

        scan = session.get(ScanHistory, scan_id)
        if scan:
            scan.status = "FAILED"
            scan.records_saved = 0
            scan.records_failed = len(records)
            scan.completed_at = datetime.now(timezone.utc)
            session.commit()

        raise

    finally:
        session.close()


if __name__ == "__main__":
    import_jobs()
