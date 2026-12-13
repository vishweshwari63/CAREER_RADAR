from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import Base, _resolve_database_url, get_db
from backend.app.main import app
from backend.app.models.models import Company, Job


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "TEXT"


class LaunchReadinessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)

        with self.Session() as db:
            db.add(Company(id=1, name="Acme Tech", city="Chennai"))
            db.add_all([
                Job(
                    record_id="CR-00001",
                    company_id=1,
                    job_title="Python Fresher Developer",
                    normalized_title="python fresher developer",
                    opportunity_type="EMPLOYMENT",
                    eligibility_status="FRESHER_ELIGIBLE",
                ),
                Job(
                    record_id="CR-00002",
                    company_id=1,
                    job_title="Software Engineer",
                    normalized_title="software engineer",
                    opportunity_type="EMPLOYMENT",
                    eligibility_status="UNKNOWN",
                ),
                Job(
                    record_id="CR-00003",
                    company_id=1,
                    job_title="Staff Architect",
                    normalized_title="staff architect",
                    opportunity_type="EMPLOYMENT",
                    eligibility_status="NOT_FRESHER_ELIGIBLE",
                ),
            ])
            db.commit()

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.engine.dispose()

    def test_database_url_normalization(self) -> None:
        with patch.dict(os.environ, {"DATABASE_URL": "postgres://user:pass@host:5432/db"}):
            self.assertEqual(
                _resolve_database_url(),
                "postgresql+psycopg://user:pass@host:5432/db",
            )
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://user:pass@host:5432/db"}):
            self.assertEqual(
                _resolve_database_url(),
                "postgresql+psycopg://user:pass@host:5432/db",
            )

    def test_eligibility_classification_never_treats_unknown_as_fresher(self) -> None:
        def _override_get_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = _override_get_db
        client = TestClient(app)

        fresher_res = client.get("/api/jobs", params={"eligibility_status": "FRESHER"})
        self.assertEqual(fresher_res.status_code, 200)
        ids = [j["record_id"] for j in fresher_res.json()["results"]]
        self.assertEqual(ids, ["CR-00001"])

        stats = client.get("/api/dashboard/stats").json()
        self.assertEqual(stats["eligibility"]["fresher"], 1)
        self.assertEqual(stats["eligibility"]["experienced"], 1)
        self.assertEqual(stats["eligibility"]["unknown"], 1)

    def test_health_endpoint_handles_db_success_and_failure(self) -> None:
        with patch("backend.app.main.SessionLocal", self.Session):
            client = TestClient(app)
            ok_res = client.get("/health")
            self.assertEqual(ok_res.status_code, 200)
            self.assertEqual(ok_res.json()["status"], "healthy")
            self.assertEqual(ok_res.json()["database"], "connected")

        def _broken_session():
            raise RuntimeError("DB unreachable")

        with patch("backend.app.main.SessionLocal", side_effect=_broken_session):
            client = TestClient(app)
            err_res = client.get("/health")
            self.assertEqual(err_res.status_code, 503)
            self.assertEqual(err_res.json()["status"], "unhealthy")
            self.assertEqual(err_res.json()["database"], "disconnected")


if __name__ == "__main__":
    unittest.main()
