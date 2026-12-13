from backend.app.core.database import Base, engine
from backend.app.models import models

try:
    Base.metadata.create_all(bind=engine)

    print("DATABASE TABLES CREATED SUCCESSFULLY")

    for table in Base.metadata.sorted_tables:
        print("-", table.name)

except Exception as error:
    print("TABLE CREATION FAILED")
    print(error)
