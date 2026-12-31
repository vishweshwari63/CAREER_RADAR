from backend.app.core.database import engine
from backend.app.models.worker_execution import WorkerExecution, WorkerHeartbeat

if __name__ == '__main__':
    WorkerExecution.__table__.create(engine, checkfirst=True)
    WorkerHeartbeat.__table__.create(engine, checkfirst=True)
    print('Worker history and heartbeat tables are ready.')
