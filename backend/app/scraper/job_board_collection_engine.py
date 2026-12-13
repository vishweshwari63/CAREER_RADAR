import json
from pathlib import Path
from datetime import datetime, timezone

from backend.app.core.database import SessionLocal
from backend.app.models.models import ScanHistory


BASE_DIR = Path(__file__).resolve().parents[3]

REGISTRY_FILE = BASE_DIR / "data" / "source_registry.json"

REPORT_FILE = BASE_DIR / "data" / "job_board_collection_report.json"


class JobBoardCollectionEngine:

    def __init__(self):
        self.adapters = {}

    def load_registry(self):

        if not REGISTRY_FILE.exists():
            raise FileNotFoundError(REGISTRY_FILE)

        with open(REGISTRY_FILE, encoding="utf-8") as file:
            return json.load(file)

    def get_sources(self):

        registry = self.load_registry()

        return [
            source
            for source in registry
            if source.get("category") == "JOB_BOARD"
        ]

    def check_source_readiness(self):

        sources = self.get_sources()
        results = []

        for source in sources:

            name = source["name"]
            reg_status = (source.get("status") or "").upper()
            integration = (source.get("integration") or "").upper()

            adapter_available = name in self.adapters
            authorized = reg_status == "ACTIVE"

            if adapter_available and authorized:
                status = "READY"
            elif reg_status == "RATE_LIMITED":
                status = "RATE_LIMITED"
            elif not adapter_available:
                status = (
                    "AUTHORIZATION_REQUIRED"
                    if "AUTH" in integration or "PERMISSION" in integration or "PARTNER" in integration
                    else ("NOT_CONNECTED" if reg_status == "NOT_CONNECTED" else "ADAPTER_NOT_AVAILABLE")
                )
            else:
                status = "NOT_CONNECTED"

            results.append({
                "source": name,
                "status": status,
                "adapter_available": adapter_available,
                "registry_status": source.get("status")
            })

        return results

    def save_report(self, results):

        ready = sum(
            item["status"] == "READY"
            for item in results
        )

        report = {
            "total_sources": len(results),
            "ready_sources": ready,
            "not_connected": len(results) - ready,
            "results": results
        }

        REPORT_FILE.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with open(REPORT_FILE, "w", encoding="utf-8") as file:
            json.dump(report, file, indent=4, ensure_ascii=False)

        return report

    def run(self):

        session = SessionLocal()
        scan = None

        try:

            scan = ScanHistory(
                scan_type="JOB_BOARD_SOURCE_CHECK",
                status="RUNNING",
                records_discovered=0,
                records_saved=0,
                records_failed=0
            )

            session.add(scan)
            session.commit()
            session.refresh(scan)

            results = self.check_source_readiness()
            report = self.save_report(results)

            scan.records_discovered = len(results)
            scan.records_saved = 0
            scan.records_failed = 0
            scan.status = "SUCCESS"
            scan.completed_at = datetime.now(timezone.utc)

            session.commit()

            print("\n========== JOB BOARD SOURCE CHECK ==========")

            for item in results:
                print(f"{item['source']}: {item['status']}")

            print("--------------------------------------------")
            print("Total sources:", report["total_sources"])
            print("Ready:", report["ready_sources"])
            print("Not connected:", report["not_connected"])
            print("Report:", REPORT_FILE)
            print("Activity: Saved to PostgreSQL")
            print("============================================")

        except Exception:

            session.rollback()

            if scan and scan.id is not None:

                failed_scan = session.get(
                    ScanHistory,
                    scan.id
                )

                if failed_scan:
                    failed_scan.status = "FAILED"
                    failed_scan.completed_at = datetime.now(timezone.utc)
                    session.commit()

            raise

        finally:
            session.close()


if __name__ == "__main__":

    engine = JobBoardCollectionEngine()
    engine.run()