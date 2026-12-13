from typing import Any, Protocol


class JobSourceAdapter(Protocol):
    """
    Common interface for all CareerRadar job source adapters.

    Implementations may connect to ATS platforms or authorized
    external job-board integrations.
    """

    async def collect_company_jobs(
        self,
        company: str,
        source_url: str
    ) -> dict[str, Any]:
        """
        Collect and normalize jobs from a source.

        Expected result:
        {
            "company": str,
            "status": str,
            "jobs": list[dict]
        }
        """
        ...