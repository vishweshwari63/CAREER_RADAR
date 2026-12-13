import json
from pathlib import Path
from datetime import datetime, timezone

from sqlalchemy import select

from backend.app.core.database import SessionLocal
from backend.app.models.models import (
    Company,
    Job,
    JobSource,
    JobSkill,
    ScanHistory,
)

INPUT_FILE = Path("data/normalized_jobs.json")


def as_list(value):
    if isinstance(value, list):
        return value
    if value is None:
        return []
    return [value]


def import_jobs():
    with INPUT_FILE.open("r", encoding="utf-8") as file:
        records = json.load(file)

    session = SessionLocal()

    imported = 0
    skipped = 0
    invalid = 0
    sources_added = 0
    skills_added = 0

    # Create activity entry before starting the import.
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

    try:
        for record in records:
            record_id = record.get("record_id")
            company_name = record.get("company")

            if not record_id or not company_name:
                print("SKIPPED: Missing record ID or company")
                invalid += 1
                continue

            existing_job = session.get(Job, record_id)

            if existing_job:
                skipped += 1
                continue

            company = session.scalar(
                select(Company).where(Company.name == company_name)
            )

            if not company:
                company = Company(name=company_name)
                session.add(company)
                session.flush()

            technologies = as_list(record.get("technologies"))
            experiences = as_list(record.get("experience_mentions"))
            quality_issues = as_list(record.get("quality_issues"))

            job = Job(
                record_id=record_id,
                company_id=company.id,
                job_title=record.get("job_title") or "Unknown",
                normalized_title=record.get("normalized_title") or "",
                description=record.get("description"),
                source_type=record.get("source_type"),
                extraction_status=record.get("extraction_status"),
                error=record.get("error"),
                opportunity_type=record.get("opportunity_type") or "UNKNOWN",
                review_status=record.get("review_status") or "PENDING_VERIFICATION",
                eligibility_status="UNKNOWN",
                publication_status="UNVERIFIED",
                technologies=technologies,
                experience_mentions=experiences,
                quality_issues=quality_issues,
                is_duplicate=bool(record.get("is_duplicate", False)),
                duplicate_of=record.get("duplicate_of"),
            )

            session.add(job)
            session.flush()

            source_url = record.get("source_url")
            canonical_url = record.get("canonical_url")

            if source_url:
                session.add(
                    JobSource(
                        job_id=record_id,
                        source_url=source_url,
                        canonical_url=canonical_url,
                        source_type=record.get("source_type"),
                    )
                )
                sources_added += 1

            unique_skills = {
                str(skill).strip()
                for skill in technologies
                if skill and str(skill).strip()
            }

            for skill in unique_skills:
                session.add(
                    JobSkill(
                        job_id=record_id,
                        skill_name=skill,
                    )
                )
                skills_added += 1

            imported += 1

        # Commit imported records first.
        session.commit()

        # Update activity after successful commit.
        scan = session.get(ScanHistory, scan_id)

        scan.records_saved = imported
        scan.records_failed = invalid
        scan.status = (
            "COMPLETED_WITH_ERRORS"
            if invalid
            else "SUCCESS"
        )
        scan.completed_at = datetime.now(timezone.utc)

        session.commit()

        print("\n========== IMPORT REPORT ==========")
        print("Source records:", len(records))
        print("Successfully imported:", imported)
        print("Already existing / skipped:", skipped)
        print("Invalid records:", invalid)
        print("Source URLs saved:", sources_added)
        print("Skill records saved:", skills_added)
        print("===================================")

    except Exception:
        session.rollback()

        # Record the failed transaction separately.
        scan = session.get(ScanHistory, scan_id)

        if scan:
            scan.status = "FAILED"
            scan.records_saved = 0
            scan.records_failed = len(records) - skipped
            scan.completed_at = datetime.now(timezone.utc)

            session.commit()

        raise

    finally:
        session.close()


if __name__ == "__main__":
    import_jobs()
