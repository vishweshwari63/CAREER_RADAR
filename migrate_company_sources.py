from sqlalchemy import text
from backend.app.core.database import engine

MIGRATIONS = [
    """
    CREATE TABLE IF NOT EXISTS company_sources (
        id SERIAL PRIMARY KEY,
        company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
        source_url TEXT NOT NULL,
        source_type VARCHAR(50) NOT NULL DEFAULT 'CAREER_PAGE',
        location_filter VARCHAR(100),
        location_aliases JSONB NOT NULL DEFAULT '[]'::jsonb,
        ats_platform VARCHAR(100),
        last_successful_scan TIMESTAMPTZ,
        next_scheduled_scan TIMESTAMPTZ,
        last_discovered_job_count INTEGER NOT NULL DEFAULT 0,
        extraction_status VARCHAR(50) NOT NULL DEFAULT 'PENDING',
        failure_reason TEXT,
        monitoring_enabled BOOLEAN NOT NULL DEFAULT TRUE,
        metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT uq_company_source_url UNIQUE (company_id, source_url)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_company_sources_company_id
    ON company_sources (company_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_company_sources_status
    ON company_sources (extraction_status, monitoring_enabled)
    """,
]


def migrate():
    with engine.begin() as connection:
        for statement in MIGRATIONS:
            connection.execute(text(statement))

    print("Company sources migration completed successfully.")


if __name__ == "__main__":
    migrate()
