from sqlalchemy import text
from backend.app.core.database import engine

MIGRATIONS = [
    """
    CREATE TABLE IF NOT EXISTS linkedin_opportunities (
        id SERIAL PRIMARY KEY,
        opportunity_uid VARCHAR(255) NOT NULL UNIQUE,
        collection_source VARCHAR(50) NOT NULL,
        gmail_message_id VARCHAR(255),
        source_url TEXT,
        raw_subject VARCHAR(500),
        raw_text TEXT,
        company_name VARCHAR(255),
        matched_company_id INTEGER REFERENCES companies(id) ON DELETE SET NULL,
        job_title VARCHAR(500) NOT NULL,
        normalized_title VARCHAR(500) NOT NULL,
        location VARCHAR(255),
        experience_requirement VARCHAR(255),
        graduation_year_eligibility VARCHAR(255),
        required_skills JSONB NOT NULL DEFAULT '[]'::jsonb,
        salary VARCHAR(255),
        application_url TEXT,
        career_page_url TEXT,
        recruiter_email VARCHAR(255),
        posted_date VARCHAR(100),
        deadline VARCHAR(100),
        classification VARCHAR(50) NOT NULL DEFAULT 'NOT_RELEVANT',
        eligibility_match_score INTEGER NOT NULL DEFAULT 0,
        eligibility_reason TEXT,
        employer_verified BOOLEAN NOT NULL DEFAULT FALSE,
        official_website_url TEXT,
        application_link_status VARCHAR(50) NOT NULL DEFAULT 'UNVERIFIED',
        verification_status VARCHAR(50) NOT NULL DEFAULT 'NEEDS_VERIFICATION',
        is_expired BOOLEAN NOT NULL DEFAULT FALSE,
        is_duplicate_of_existing BOOLEAN NOT NULL DEFAULT FALSE,
        duplicate_job_record_id VARCHAR(30) REFERENCES jobs(record_id) ON DELETE SET NULL,
        suspicious_flags JSONB NOT NULL DEFAULT '[]'::jsonb,
        validation_notes JSONB NOT NULL DEFAULT '[]'::jsonb,
        user_status VARCHAR(50) NOT NULL DEFAULT 'NEW',
        saved_at TIMESTAMPTZ,
        applied_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_linkedin_opportunities_classification
    ON linkedin_opportunities (classification)
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_linkedin_opportunities_verification
    ON linkedin_opportunities (verification_status)
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_linkedin_opportunities_user_status
    ON linkedin_opportunities (user_status)
    """,
]


def migrate():
    with engine.begin() as connection:
        for statement in MIGRATIONS:
            connection.execute(text(statement))

    print("LinkedIn opportunities migration completed successfully.")


if __name__ == "__main__":
    migrate()
