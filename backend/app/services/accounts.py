from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, PyMongoError, WriteError

from app.core.db import (
    ACCOUNTS_COLLECTION,
    USERS_COLLECTION,
    format_decimal,
    get_collection,
    get_database,
    parse_object_id,
    to_decimal128,
    utc_now,
)
from app.core.service_errors import ServiceError
from app.models.requests import AccountCreateRequest


def create_account(payload: AccountCreateRequest, db: Database | None = None) -> str:
    user_oid = parse_object_id(payload.user_id, "user_id")
    target_db = db if db is not None else get_database()
    users = get_collection(USERS_COLLECTION, target_db)
    accounts = get_collection(ACCOUNTS_COLLECTION, target_db)

    try:
        # Referential integrity check (FRA.3): account must reference an existing user.
        if users.find_one({"_id": user_oid}, {"_id": 1}) is None:
            raise ServiceError(
                status_code=404,
                detail="User does not exist for the provided user_id.",
            )

        now = utc_now()
        result = accounts.insert_one(
            {
                "user_id": user_oid,
                "vpa": payload.vpa,
                "balance": to_decimal128(payload.initial_balance),
                "status": "Active",
                "hidden_transaction_ids": [],
                "pending_transactions": [],
                "created_at": now,
            }
        )

        # Equivalent of create_account_trigger: update owning user's last_active timestamp.
        users.update_one({"_id": user_oid}, {"$set": {"last_active": now}})

        return str(result.inserted_id)
    except ServiceError:
        raise
    except DuplicateKeyError as err:
        message = str(err).lower()
        if "vpa" in message:
            raise ServiceError(status_code=409, detail="VPA already exists.") from err
        raise ServiceError(status_code=409, detail="Duplicate account data.") from err
    except WriteError as err:
        if err.code == 121:
            raise ServiceError(status_code=400, detail="Check constraint violated.") from err
        raise ServiceError(
            status_code=500,
            detail=f"Database failure during account creation: {err}",
        ) from err
    except PyMongoError as err:
        raise ServiceError(
            status_code=500,
            detail=f"Database failure during account creation: {err}",
        ) from err


def add_balance(account_id: str, amount: object, db: Database | None = None) -> dict[str, object]:
    """Atomically increment an account's balance (test/admin feature)."""
    account_oid = parse_object_id(account_id, "account_id")
    target_db = db if db is not None else get_database()
    accounts = get_collection(ACCOUNTS_COLLECTION, target_db)

    try:
        updated_account = accounts.find_one_and_update(
            {"_id": account_oid},
            {"$inc": {"balance": to_decimal128(amount)}},
            return_document=ReturnDocument.AFTER,
        )
        if updated_account is None:
            raise ServiceError(status_code=404, detail="Account not found.")

        return {
            "account_id": str(updated_account["_id"]),
            "new_balance": format_decimal(updated_account["balance"]),
        }
    except ServiceError:
        raise
    except WriteError as err:
        if err.code == 121:
            raise ServiceError(status_code=400, detail="Check constraint violated.") from err
        raise ServiceError(
            status_code=500,
            detail=f"Database failure while adding balance: {err}",
        ) from err
    except PyMongoError as err:
        raise ServiceError(
            status_code=500,
            detail=f"Database failure while adding balance: {err}",
        ) from err


def get_account_details(account_id: str, db: Database | None = None) -> dict[str, object]:
    """Get current account details including balance."""
    account_oid = parse_object_id(account_id, "account_id")
    target_db = db if db is not None else get_database()
    accounts = get_collection(ACCOUNTS_COLLECTION, target_db, durable=False)

    try:
        account = accounts.find_one({"_id": account_oid})
        if account is None:
            raise ServiceError(status_code=404, detail="Account not found.")

        return {
            "account_id": str(account["_id"]),
            "user_id": str(account["user_id"]),
            "vpa": account["vpa"],
            "balance": format_decimal(account["balance"]),
            "status": account["status"],
            "created_at": account["created_at"].isoformat(),
        }
    except ServiceError:
        raise
    except PyMongoError as err:
        raise ServiceError(
            status_code=500,
            detail=f"Database failure while fetching account: {err}",
        ) from err
