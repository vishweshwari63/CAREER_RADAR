"""Permitted discovery adapters. Portal alerts require an explicitly supplied loader.

Results from alerts are hints and must pass existing verification before recommendation.
"""
import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable


AlertLoader = Callable[[str], Awaitable[list[dict]]]


@dataclass
class AlertAdapter:
    name: str
    loader: AlertLoader | None = None
    authorized_query: str | None = None

    def health(self) -> str:
        return 'READY' if self.loader and self.authorized_query else 'AUTHORIZATION_REQUIRED'

    async def collect(self) -> dict:
        if self.health() != 'READY':
            return {'source': self.name, 'status': self.health(), 'jobs': []}
        try:
            items = await self.loader(self.authorized_query)
            return {'source': self.name, 'status': 'SUCCESS', 'jobs': [
                {**item, 'verification_status': 'UNVERIFIED'} for item in items
            ]}
        except Exception:
            return {'source': self.name, 'status': 'FAILED', 'jobs': []}


class NaukriAdapter(AlertAdapter):
    def __init__(self, **kwargs):
        super().__init__('Naukri', **kwargs)


class IndeedAdapter(AlertAdapter):
    def __init__(self, **kwargs):
        super().__init__('Indeed', **kwargs)


class FounditAdapter(AlertAdapter):
    def __init__(self, **kwargs):
        super().__init__('Foundit', **kwargs)


class LinkedInAdapter(AlertAdapter):
    def __init__(self, **kwargs):
        super().__init__('LinkedIn', **kwargs)


class CompanyCareersAdapter:
    name = 'Company careers'

    async def collect(self, engine, boards: list[dict]) -> dict:
        # Reuse the existing ATS collection and its rate-limit handling.
        jobs, failures = [], []
        for index, board in enumerate(boards):
            if index:
                await asyncio.sleep(0.5)
            try:
                result = await engine.collect_board(board, resolve_embedded_url=False)
                jobs.extend(result.get('jobs', []))
                if result.get('status') != 'SUCCESS':
                    failures.append(result.get('status', 'UNKNOWN'))
            except Exception:
                failures.append('FAILED')
        return {'source': self.name, 'status': 'PARTIAL' if failures else 'SUCCESS',
                'jobs': jobs, 'failures': failures}


def portal_adapters() -> list[AlertAdapter]:
    return [NaukriAdapter(), IndeedAdapter(), FounditAdapter(), LinkedInAdapter()]
