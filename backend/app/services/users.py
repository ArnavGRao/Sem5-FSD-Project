from pymongo import ASCENDING
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, PyMongoError, WriteError

from app.core.db import (
    ACCOUNTS_COLLECTION,
    USERS_COLLECTION,
    format_decimal,
    get_collection,
    get_database,
    parse_object_id,
    utc_now,
)
from app.core.security import hash_password, verify_password
from app.core.service_errors import ServiceError
from app.models.requests import LoginRequest, UserRegistrationRequest


def register_user(payload: UserRegistrationRequest, db: Database | None = None) -> str:
    target_db = db if db is not None else get_database()
    users = get_collection(USERS_COLLECTION, target_db)

    now = utc_now()
    user_doc: dict[str, object] = {
        "mobile_number": payload.phone,
        "password_hash": hash_password(payload.password),
        "last_active": now,
        "created_at": now,
    }
    if payload.full_name is not None:
        user_doc["full_name"] = payload.full_name
    if payload.email is not None:
        user_doc["email"] = payload.email

    try:
        result = users.insert_one(user_doc)
        return str(result.inserted_id)
    except DuplicateKeyError as err:
        raise ServiceError(
            status_code=409,
            detail="Duplicate user identity. Email or phone is already registered.",
        ) from err
    except WriteError as err:
        if err.code == 121:
            raise ServiceError(status_code=400, detail="Invalid user input for current DB schema.") from err
        raise ServiceError(
            status_code=500,
            detail=f"Database failure during registration: {err}",
        ) from err
    except PyMongoError as err:
        raise ServiceError(
            status_code=500,
            detail=f"Database failure during registration: {err}",
        ) from err


def authenticate_user(payload: LoginRequest, db: Database | None = None) -> dict[str, object]:
    identifier = payload.identifier.strip().lower()
    target_db = db if db is not None else get_database()
    users = get_collection(USERS_COLLECTION, target_db, durable=False)
    accounts_coll = get_collection(ACCOUNTS_COLLECTION, target_db, durable=False)

    try:
        user = users.find_one({"mobile_number": identifier})

        if user is None:
            account = accounts_coll.find_one({"vpa": identifier}, {"user_id": 1})
            if account is not None:
                user = users.find_one({"_id": account["user_id"]})

        if user is None or not verify_password(payload.password, user["password_hash"]):
            raise ServiceError(status_code=401, detail="Invalid credentials.")

        account_cursor = accounts_coll.find({"user_id": user["_id"]}).sort(
            [("created_at", ASCENDING), ("_id", ASCENDING)]
        )
        accounts = [
            {
                "id": str(account["_id"]),
                "name": f"Account {index + 1}",
                "vpa": account["vpa"],
                "balance": format_decimal(account["balance"]),
                "status": account["status"],
            }
            for index, account in enumerate(account_cursor)
        ]

        return {
            "user_id": str(user["_id"]),
            "mobile_number": user["mobile_number"],
            "accounts": accounts,
            "active_account_id": accounts[0]["id"] if accounts else None,
        }
    except ServiceError:
        raise
    except PyMongoError as err:
        raise ServiceError(
            status_code=500,
            detail=f"Database failure during login: {err}",
        ) from err


def verify_vpa_owner_password(vpa: str, password: str, db: Database | None = None) -> dict[str, object]:
    """Validate that the provided password belongs to the owner of the given VPA (FRD.4)."""
    normalized_vpa = vpa.strip().lower()
    target_db = db if db is not None else get_database()
    accounts_coll = get_collection(ACCOUNTS_COLLECTION, target_db, durable=False)
    users_coll = get_collection(USERS_COLLECTION, target_db, durable=False)

    try:
        account = accounts_coll.find_one({"vpa": normalized_vpa})
        if account is None:
            raise ServiceError(status_code=404, detail="Account not found for this VPA.")

        user = users_coll.find_one({"_id": account["user_id"]}, {"password_hash": 1})
        if user is None or not verify_password(password, user["password_hash"]):
            raise ServiceError(status_code=401, detail="Invalid password.")

        return account
    except ServiceError:
        raise
    except PyMongoError as err:
        raise ServiceError(
            status_code=500,
            detail=f"Database failure during password verification: {err}",
        ) from err


def delete_user(user_id: str, db: Database | None = None) -> None:
    """Delete a user only if no accounts reference it (FRA.3 ON DELETE RESTRICT equivalent)."""
    user_oid = parse_object_id(user_id, "user_id")
    target_db = db if db is not None else get_database()
    accounts_coll = get_collection(ACCOUNTS_COLLECTION, target_db, durable=False)
    users_coll = get_collection(USERS_COLLECTION, target_db)

    try:
        if accounts_coll.find_one({"user_id": user_oid}, {"_id": 1}) is not None:
            raise ServiceError(
                status_code=409,
                detail="Cannot delete user with existing accounts.",
            )

        result = users_coll.delete_one({"_id": user_oid})
        if result.deleted_count == 0:
            raise ServiceError(status_code=404, detail="User not found.")
    except ServiceError:
        raise
    except PyMongoError as err:
        raise ServiceError(
            status_code=500,
            detail=f"Database failure while deleting user: {err}",
        ) from err
