from bson import ObjectId
from pymongo import DESCENDING, ReturnDocument
from pymongo.database import Database
from pymongo.errors import PyMongoError, WriteError

from app.core.db import (
    ACCOUNTS_COLLECTION,
    AUDIT_LOGS_COLLECTION,
    HISTORY_VIEW,
    TRANSACTIONS_COLLECTION,
    USERS_COLLECTION,
    format_decimal,
    get_collection,
    get_database,
    parse_object_id,
    to_decimal128,
    utc_now,
)
from app.core.service_errors import ServiceError
from app.models.requests import (
    HideTransactionsRequest,
    TransferRequest,
    UnhideTransactionsRequest,
    ViewHiddenTransactionsRequest,
)
from app.services.users import verify_vpa_owner_password


def _record_audit_and_activity(
    db: Database,
    transaction_id: ObjectId,
    action_type: str,
    old_status: str | None,
    new_status: str,
    sender_user_id: ObjectId,
    timestamp: object,
) -> None:
    """Centralized write hook replacing SQL AFTER INSERT / AFTER UPDATE triggers (FRC.1, FRC.2)."""
    audit_logs = get_collection(AUDIT_LOGS_COLLECTION, db)
    users = get_collection(USERS_COLLECTION, db)

    audit_logs.insert_one(
        {
            "transaction_id": transaction_id,
            "action_type": action_type,
            "old_status": old_status,
            "new_status": new_status,
            "logged_at": timestamp,
        }
    )
    users.update_one({"_id": sender_user_id}, {"$set": {"last_active": timestamp}})


def _transition_transaction_status(
    db: Database,
    transaction_id: ObjectId,
    old_status: str,
    new_status: str,
    sender_user_id: ObjectId,
) -> None:
    now = utc_now()
    transactions = get_collection(TRANSACTIONS_COLLECTION, db)
    transactions.update_one(
        {"_id": transaction_id},
        {"$set": {"status": new_status, "updated_at": now}},
    )
    _record_audit_and_activity(
        db=db,
        transaction_id=transaction_id,
        action_type="Updated",
        old_status=old_status,
        new_status=new_status,
        sender_user_id=sender_user_id,
        timestamp=now,
    )


def _format_history_rows(rows: list[dict[str, object]], vpa: str) -> list[dict[str, object]]:
    formatted: list[dict[str, object]] = []
    for row in rows:
        if row["sender_vpa"] == vpa:
            txn_type = "DEBIT"
        elif row["receiver_vpa"] == vpa:
            txn_type = "CREDIT"
        else:
            continue

        formatted.append(
            {
                "transaction_id": str(row["transaction_id"]),
                "sender_vpa": row["sender_vpa"],
                "receiver_vpa": row["receiver_vpa"],
                "amount": format_decimal(row["amount"]),
                "status": row["status"],
                "created_at": row["created_at"].isoformat(),
                "type": txn_type,
            }
        )
    return formatted


def process_transfer(payload: TransferRequest, db: Database | None = None) -> str:
    """
    Execute a concurrency-safe P2P transfer on standalone MongoDB using
    two-phase commit with atomic single-document conditional updates and
    idempotent compensating rollback (FRB.1, FRB.2, FRC.1, FRC.2).
    """
    sender_vpa = payload.sender_vpa.strip().lower()
    receiver_vpa = payload.receiver_vpa.strip().lower()
    if sender_vpa == receiver_vpa:
        raise ServiceError(400, "Cannot transfer to self")

    target_db = db if db is not None else get_database()
    accounts = get_collection(ACCOUNTS_COLLECTION, target_db)
    transactions = get_collection(TRANSACTIONS_COLLECTION, target_db)

    amount_dec128 = to_decimal128(payload.amount)
    neg_amount_dec128 = to_decimal128(-payload.amount)

    try:
        sender = accounts.find_one({"vpa": sender_vpa})
        receiver = accounts.find_one({"vpa": receiver_vpa})
        if sender is None or receiver is None:
            raise ServiceError(400, "Invalid VPA")

        if sender["status"] != "Active" or receiver["status"] != "Active":
            raise ServiceError(400, "Account is not active")

        # Phase 1: create Pending transaction record + audit entry + sender activity update.
        now = utc_now()
        tx_insert = transactions.insert_one(
            {
                "sender_account_id": sender["_id"],
                "receiver_account_id": receiver["_id"],
                "amount": amount_dec128,
                "status": "Pending",
                "created_at": now,
                "updated_at": now,
            }
        )
        tx_id = tx_insert.inserted_id
        _record_audit_and_activity(
            db=target_db,
            transaction_id=tx_id,
            action_type="Created",
            old_status=None,
            new_status="Pending",
            sender_user_id=sender["user_id"],
            timestamp=now,
        )

        # Phase 2: atomic conditional debit guarantees no double-spend or negative balance.
        debited_sender = accounts.find_one_and_update(
            {
                "_id": sender["_id"],
                "status": "Active",
                "balance": {"$gte": amount_dec128},
            },
            {
                "$inc": {"balance": neg_amount_dec128},
                "$push": {"pending_transactions": tx_id},
            },
            return_document=ReturnDocument.AFTER,
        )
        if debited_sender is None:
            _transition_transaction_status(target_db, tx_id, "Pending", "Failed", sender["user_id"])
            raise ServiceError(400, "Insufficient balance")

        # Phase 3: atomic receiver credit with idempotent compensating rollback on failure.
        try:
            credited_receiver = accounts.find_one_and_update(
                {
                    "_id": receiver["_id"],
                    "status": "Active",
                    "pending_transactions": {"$ne": tx_id},
                },
                {
                    "$inc": {"balance": amount_dec128},
                    "$push": {"pending_transactions": tx_id},
                },
                return_document=ReturnDocument.AFTER,
            )
            if credited_receiver is None:
                accounts.update_one(
                    {"_id": sender["_id"], "pending_transactions": tx_id},
                    {
                        "$inc": {"balance": amount_dec128},
                        "$pull": {"pending_transactions": tx_id},
                    },
                )
                _transition_transaction_status(target_db, tx_id, "Pending", "Failed", sender["user_id"])
                raise ServiceError(400, "Receiver account is not active")
        except ServiceError:
            raise
        except PyMongoError as err:
            accounts.update_one(
                {"_id": sender["_id"], "pending_transactions": tx_id},
                {
                    "$inc": {"balance": amount_dec128},
                    "$pull": {"pending_transactions": tx_id},
                },
            )
            _transition_transaction_status(target_db, tx_id, "Pending", "Failed", sender["user_id"])
            raise ServiceError(500, f"Database error during transfer credit: {err}") from err

        # Phase 4: mark Completed, write audit/activity hooks, and clear pending markers.
        _transition_transaction_status(target_db, tx_id, "Pending", "Completed", sender["user_id"])
        accounts.update_one({"_id": sender["_id"]}, {"$pull": {"pending_transactions": tx_id}})
        accounts.update_one({"_id": receiver["_id"]}, {"$pull": {"pending_transactions": tx_id}})
        return str(tx_id)
    except ServiceError:
        raise
    except WriteError as err:
        if err.code == 121:
            raise ServiceError(400, "Insufficient balance") from err
        raise ServiceError(500, f"Database error: {err}") from err
    except PyMongoError as err:
        raise ServiceError(500, f"Database error: {err}") from err


def get_transaction_history(vpa: str, db: Database | None = None) -> list[dict[str, object]]:
    if not vpa or not vpa.strip():
        raise ServiceError(400, "VPA is required")

    normalized_vpa = vpa.strip().lower()
    target_db = db if db is not None else get_database()
    accounts = get_collection(ACCOUNTS_COLLECTION, target_db, durable=False)
    history_view = target_db[HISTORY_VIEW]

    try:
        account = accounts.find_one({"vpa": normalized_vpa}, {"_id": 1, "hidden_transaction_ids": 1})
        if account is None:
            raise ServiceError(404, "No account found for this VPA")

        hidden_ids = account.get("hidden_transaction_ids", [])
        query_filter: dict[str, object] = {
            "$or": [
                {"sender_account_id": account["_id"]},
                {"receiver_account_id": account["_id"]},
            ]
        }
        if hidden_ids:
            query_filter["transaction_id"] = {"$nin": hidden_ids}

        rows = list(history_view.find(query_filter).sort("created_at", DESCENDING))
        return _format_history_rows(rows, normalized_vpa)
    except ServiceError:
        raise
    except PyMongoError as err:
        raise ServiceError(500, f"Database error: {err}") from err


def hide_transactions(payload: HideTransactionsRequest, db: Database | None = None) -> dict[str, object]:
    target_db = db if db is not None else get_database()
    account = verify_vpa_owner_password(payload.vpa, payload.password, db=target_db)
    tx_oids = [parse_object_id(tid, "transaction_id") for tid in payload.transaction_ids]

    transactions = get_collection(TRANSACTIONS_COLLECTION, target_db, durable=False)
    accounts = get_collection(ACCOUNTS_COLLECTION, target_db)

    try:
        unique_tx_oids = list(dict.fromkeys(tx_oids))
        owned_docs = list(
            transactions.find(
                {
                    "_id": {"$in": unique_tx_oids},
                    "$or": [
                        {"sender_account_id": account["_id"]},
                        {"receiver_account_id": account["_id"]},
                    ],
                },
                {"_id": 1},
            )
        )
        owned_oids = [doc["_id"] for doc in owned_docs]
        if len(owned_oids) != len(unique_tx_oids):
            raise ServiceError(404, "One or more transactions were not found for this account.")

        updated = accounts.find_one_and_update(
            {"_id": account["_id"]},
            {"$addToSet": {"hidden_transaction_ids": {"$each": owned_oids}}},
            return_document=ReturnDocument.AFTER,
        )
        return {
            "hidden_count": len(owned_oids),
            "hidden_transaction_ids": [str(oid) for oid in updated.get("hidden_transaction_ids", [])],
        }
    except ServiceError:
        raise
    except PyMongoError as err:
        raise ServiceError(500, f"Database error while hiding transactions: {err}") from err


def unhide_transactions(payload: UnhideTransactionsRequest, db: Database | None = None) -> dict[str, object]:
    target_db = db if db is not None else get_database()
    account = verify_vpa_owner_password(payload.vpa, payload.password, db=target_db)
    tx_oids = [parse_object_id(tid, "transaction_id") for tid in payload.transaction_ids]

    accounts = get_collection(ACCOUNTS_COLLECTION, target_db)

    try:
        updated = accounts.find_one_and_update(
            {"_id": account["_id"]},
            {"$pull": {"hidden_transaction_ids": {"$in": tx_oids}}},
            return_document=ReturnDocument.AFTER,
        )
        return {
            "unhidden_count": len(tx_oids),
            "hidden_transaction_ids": [str(oid) for oid in updated.get("hidden_transaction_ids", [])],
        }
    except ServiceError:
        raise
    except PyMongoError as err:
        raise ServiceError(500, f"Database error while unhiding transactions: {err}") from err


def get_hidden_transactions(
    payload: ViewHiddenTransactionsRequest, db: Database | None = None
) -> list[dict[str, object]]:
    target_db = db if db is not None else get_database()
    account = verify_vpa_owner_password(payload.vpa, payload.password, db=target_db)
    hidden_ids = account.get("hidden_transaction_ids", [])
    if not hidden_ids:
        return []

    history_view = target_db[HISTORY_VIEW]
    try:
        rows = list(
            history_view.find(
                {
                    "transaction_id": {"$in": hidden_ids},
                    "$or": [
                        {"sender_account_id": account["_id"]},
                        {"receiver_account_id": account["_id"]},
                    ],
                }
            ).sort("created_at", DESCENDING)
        )
        return _format_history_rows(rows, payload.vpa.strip().lower())
    except ServiceError:
        raise
    except PyMongoError as err:
        raise ServiceError(500, f"Database error while fetching hidden transactions: {err}") from err
