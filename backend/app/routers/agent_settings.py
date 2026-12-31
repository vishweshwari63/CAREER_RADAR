from fastapi import APIRouter
from backend.app.services.agent_settings import AgentSettings, load_settings, save_settings

router = APIRouter(prefix='/api/personal-agent/settings', tags=['Personal Agent Settings'])


@router.get('')
def get_settings():
    return {**load_settings().model_dump(), 'timezone': 'Asia/Kolkata', 'application_mode': 'GREENHOUSE_AUTO' if load_settings().auto_apply_enabled else 'REVIEW'}


@router.put('')
def update_settings(payload: AgentSettings):
    return {**save_settings(payload).model_dump(), 'timezone': 'Asia/Kolkata', 'application_mode': 'GREENHOUSE_AUTO' if load_settings().auto_apply_enabled else 'REVIEW'}
