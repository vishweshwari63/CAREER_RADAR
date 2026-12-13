from sqlalchemy import text
from backend.app.core.database import engine

MIGRATIONS = [
    """
    CREATE TABLE IF NOT EXISTS job_applications (
        id SERIAL PRIMARY KEY,
        application_key VARCHAR(255) NOT NULL UNIQUE,
        record_id VARCHAR(30) REFERENCES jobs(record_id) ON DELETE SET NULL,
        company_id INTEGER REFERENCES companies(id) ON DELETE SET NULL,
        company_name VARCHAR(255),
        job_title VARCHAR(500) NOT NULL,
        city VARCHAR(100),
        opportunity_type VARCHAR(50),
        eligibility_status VARCHAR(50),
        job_url TEXT,
        application_url TEXT,
        status VARCHAR(50) NOT NULL DEFAULT 'SAVED',
        notes TEXT,
        saved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        applied_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_job_applications_record_id
    ON job_applications (record_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_job_applications_company_id
    ON job_applications (company_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_job_applications_status_updated
    ON job_applications (status, updated_at DESC)
    """,
]


def migrate():
    with engine.begin() as connection:
        for statement in MIGRATIONS:
            connection.execute(text(statement))

    print("Application tracker migration completed successfully.")


if __name__ == "__main__":
    migrate()
