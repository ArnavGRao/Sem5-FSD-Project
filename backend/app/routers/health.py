from fastapi import APIRouter
from pymongo.errors import PyMongoError

from app.core.db import get_database

router = APIRouter()


@router.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "backend"}


@router.get("/health/db")
def health_db_check() -> dict[str, str]:
    try:
        get_database().command("ping")
        return {"status": "ok", "database": "connected"}
    except PyMongoError as err:
        return {
            "status": "error",
            "database": "not connected",
            "details": str(err),
        }
    except Exception as err:
        return {
            "status": "error",
            "database": "not connected",
            "details": str(err),
        }
