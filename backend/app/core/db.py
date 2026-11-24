from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from bson import ObjectId
from bson.decimal128 import Decimal128
from bson.errors import InvalidId
from pymongo import ASCENDING, DESCENDING, MongoClient, WriteConcern
from pymongo.collection import Collection
from pymongo.database import Database

from app.core.config import settings
from app.core.service_errors import ServiceError

USERS_COLLECTION = "users"
ACCOUNTS_COLLECTION = "accounts"
TRANSACTIONS_COLLECTION = "transactions"
AUDIT_LOGS_COLLECTION = "transaction_audit_logs"
HISTORY_VIEW = "vw_user_transaction_history"

# WiredTiger journaled writes ensure committed changes survive an immediate crash (NFRD.1).
DURABLE_WRITE_CONCERN = WriteConcern(w="majority", j=True)

_QUANTIZE_EXP = Decimal("0.01")
_client: MongoClient | None = None


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_decimal128(value: Decimal | str | int | float) -> Decimal128:
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    return Decimal128(dec.quantize(_QUANTIZE_EXP, rounding=ROUND_HALF_UP))


def format_decimal(value: Decimal128 | Decimal | int | float) -> str:
    dec = value.to_decimal() if isinstance(value, Decimal128) else Decimal(str(value))
    return str(dec.quantize(_QUANTIZE_EXP, rounding=ROUND_HALF_UP))


def parse_object_id(value: str, field_name: str = "id") -> ObjectId:
    try:
        return ObjectId(str(value).strip())
    except (InvalidId, TypeError) as err:
        raise ServiceError(status_code=400, detail=f"Invalid {field_name} format.") from err


def get_client() -> MongoClient:
    global _client
    if _client is None:
        _client = MongoClient(
            settings.mongo_uri,
            tz_aware=True,
            tzinfo=timezone.utc,
            serverSelectionTimeoutMS=5000,
        )
    return _client


def close_client() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None


def get_database(db_name: str | None = None) -> Database:
    return get_client()[db_name or settings.mongo_db_name]


def get_collection(name: str, db: Database | None = None, *, durable: bool = True) -> Collection:
    target_db = db if db is not None else get_database()
    if durable:
        return target_db.get_collection(name, write_concern=DURABLE_WRITE_CONCERN)
    return target_db.get_collection(name)


def _collection_validators() -> dict[str, dict[str, Any]]:
    return {
        USERS_COLLECTION: {
            "$jsonSchema": {
                "bsonType": "object",
                "required": ["mobile_number", "password_hash", "last_active", "created_at"],
                "properties": {
                    "mobile_number": {"bsonType": "string", "pattern": "^[0-9]{10,15}$"},
                    "password_hash": {"bsonType": "string", "minLength": 20},
                    "full_name": {"bsonType": ["string", "null"]},
                    "email": {"bsonType": ["string", "null"]},
                    "last_active": {"bsonType": "date"},
                    "created_at": {"bsonType": "date"},
                },
            }
        },
        ACCOUNTS_COLLECTION: {
            "$jsonSchema": {
                "bsonType": "object",
                "required": [
                    "user_id",
                    "vpa",
                    "balance",
                    "status",
                    "hidden_transaction_ids",
                    "pending_transactions",
                    "created_at",
                ],
                "properties": {
                    "user_id": {"bsonType": "objectId"},
                    "vpa": {"bsonType": "string", "pattern": "^[a-z0-9._-]{2,}@[a-z]{2,}$"},
                    "balance": {"bsonType": "decimal", "minimum": Decimal128("0.00")},
                    "status": {"bsonType": "string", "enum": ["Active", "Flagged", "Frozen"]},
                    "hidden_transaction_ids": {
                        "bsonType": "array",
                        "items": {"bsonType": "objectId"},
                    },
                    "pending_transactions": {
                        "bsonType": "array",
                        "items": {"bsonType": "objectId"},
                    },
                    "created_at": {"bsonType": "date"},
                },
            }
        },
        TRANSACTIONS_COLLECTION: {
            "$jsonSchema": {
                "bsonType": "object",
                "required": [
                    "sender_account_id",
                    "receiver_account_id",
                    "amount",
                    "status",
                    "created_at",
                    "updated_at",
                ],
                "properties": {
                    "sender_account_id": {"bsonType": "objectId"},
                    "receiver_account_id": {"bsonType": "objectId"},
                    "amount": {
                        "bsonType": "decimal",
                        "minimum": Decimal128("0.00"),
                        "exclusiveMinimum": True,
                    },
                    "status": {"bsonType": "string", "enum": ["Pending", "Completed", "Failed"]},
                    "created_at": {"bsonType": "date"},
                    "updated_at": {"bsonType": "date"},
                },
            }
        },
        AUDIT_LOGS_COLLECTION: {
            "$jsonSchema": {
                "bsonType": "object",
                "required": ["transaction_id", "action_type", "new_status", "logged_at"],
                "properties": {
                    "transaction_id": {"bsonType": "objectId"},
                    "action_type": {"bsonType": "string", "enum": ["Created", "Updated"]},
                    "old_status": {
                        "bsonType": ["string", "null"],
                        "enum": ["Pending", "Completed", "Failed", None],
                    },
                    "new_status": {"bsonType": "string", "enum": ["Pending", "Completed", "Failed"]},
                    "logged_at": {"bsonType": "date"},
                },
            }
        },
    }


def _history_view_pipeline() -> list[dict[str, Any]]:
    return [
        {
            "$lookup": {
                "from": ACCOUNTS_COLLECTION,
                "localField": "sender_account_id",
                "foreignField": "_id",
                "as": "sender_account",
            }
        },
        {"$unwind": "$sender_account"},
        {
            "$lookup": {
                "from": ACCOUNTS_COLLECTION,
                "localField": "receiver_account_id",
                "foreignField": "_id",
                "as": "receiver_account",
            }
        },
        {"$unwind": "$receiver_account"},
        {
            "$project": {
                "_id": 0,
                "transaction_id": "$_id",
                "sender_account_id": 1,
                "receiver_account_id": 1,
                "sender_vpa": "$sender_account.vpa",
                "receiver_vpa": "$receiver_account.vpa",
                "amount": 1,
                "status": 1,
                "created_at": 1,
                "updated_at": 1,
            }
        },
    ]


def ensure_database_setup(db: Database | None = None) -> None:
    """Idempotently configure collections, JSON Schema assertions, indexes, and views."""
    target_db = db if db is not None else get_database()
    existing_names = set(target_db.list_collection_names())

    for coll_name, validator in _collection_validators().items():
        if coll_name not in existing_names:
            target_db.create_collection(
                coll_name,
                validator=validator,
                validationLevel="strict",
                validationAction="error",
            )
        else:
            target_db.command(
                {
                    "collMod": coll_name,
                    "validator": validator,
                    "validationLevel": "strict",
                    "validationAction": "error",
                }
            )

    target_db[USERS_COLLECTION].create_index(
        [("mobile_number", ASCENDING)],
        unique=True,
        name="uniq_users_mobile_number",
    )
    target_db[ACCOUNTS_COLLECTION].create_index(
        [("vpa", ASCENDING)],
        unique=True,
        name="uniq_accounts_vpa",
    )
    target_db[ACCOUNTS_COLLECTION].create_index(
        [("user_id", ASCENDING)],
        name="idx_accounts_user_id",
    )
    target_db[TRANSACTIONS_COLLECTION].create_index(
        [("sender_account_id", ASCENDING), ("created_at", DESCENDING)],
        name="idx_transactions_sender_created",
    )
    target_db[TRANSACTIONS_COLLECTION].create_index(
        [("receiver_account_id", ASCENDING), ("created_at", DESCENDING)],
        name="idx_transactions_receiver_created",
    )
    target_db[TRANSACTIONS_COLLECTION].create_index(
        [("created_at", DESCENDING)],
        name="idx_transactions_created_at",
    )
    target_db[AUDIT_LOGS_COLLECTION].create_index(
        [("transaction_id", ASCENDING), ("logged_at", DESCENDING)],
        name="idx_audit_transaction_logged",
    )
    target_db[AUDIT_LOGS_COLLECTION].create_index(
        [("logged_at", DESCENDING)],
        name="idx_audit_logged_at",
    )

    pipeline = _history_view_pipeline()
    if HISTORY_VIEW not in existing_names:
        target_db.command(
            {
                "create": HISTORY_VIEW,
                "viewOn": TRANSACTIONS_COLLECTION,
                "pipeline": pipeline,
            }
        )
    else:
        target_db.command(
            {
                "collMod": HISTORY_VIEW,
                "viewOn": TRANSACTIONS_COLLECTION,
                "pipeline": pipeline,
            }
        )
