"""Shared personal-agent settings for the API and independent worker."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from pydantic import BaseModel, Field, field_validator
from backend.app.matching.personal_scoring import ScoreWeights

ROOT = Path(__file__).resolve().parents[3]


class AgentSettings(BaseModel):
    auto_apply_enabled: bool = False
    daily_target: int = Field(default=10, ge=1, le=100)
    discovery_interval_hours: int = Field(default=3, ge=1, le=24)
    report_recipient: str | None = Field(default=None, max_length=254)
    weights: ScoreWeights = Field(default_factory=ScoreWeights)

    @field_validator('report_recipient')
    @classmethod
    def valid_recipient(cls, value):
        if value is None or not value.strip(): return None
        import re
        value = value.strip()
        if not re.fullmatch(r'[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+', value):
            raise ValueError('Invalid email address')
        return value


def settings_path():
    return Path(os.getenv('PERSONAL_AGENT_SETTINGS_FILE', str(ROOT / 'data' / 'personal_agent_settings.json'))).resolve()


def load_settings():
    path = settings_path()
    if path.exists(): return AgentSettings.model_validate_json(path.read_text(encoding='utf-8'))
    return AgentSettings(daily_target=os.getenv('PERSONAL_DAILY_PREPARATION_TARGET', 10),
        discovery_interval_hours=os.getenv('PERSONAL_DISCOVERY_INTERVAL_HOURS', 3),
        report_recipient=os.getenv('PERSONAL_REPORT_RECIPIENT') or None)


def save_settings(settings):
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(settings.model_dump_json(indent=2))
    try: temp.replace(path)
    finally: temp.unlink(missing_ok=True)
    return settings
