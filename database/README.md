# MongoDB Database Setup

This folder contains the MongoDB initialization script [init_mongodb.js](init_mongodb.js) for the UPI Transaction System (`UPI_System` database).

## SRS Feature Mapping (SQL to MongoDB)

| SRS Requirement | Original SQL Mechanism | MongoDB Implementation |
| --- | --- | --- |
| **FRA.1** Unique VPA & Mobile | `UNIQUE` constraints | Unique indexes `uniq_accounts_vpa` and `uniq_users_mobile_number` |
| **FRA.2** Non-negative Balance & Positive Amount | `CHECK (balance >= 0.00)` | Collection-level `$jsonSchema` validators (`validationLevel: "strict"`, `validationAction: "error"`) with `Decimal128` (`balance >= 0.00`, `amount > 0.00`) |
| **FRA.3** Referential Integrity (`ON DELETE RESTRICT`) | Foreign keys | `ObjectId` references (`accounts.user_id`, `transactions.sender_account_id`, `transactions.receiver_account_id`) validated before writes and guarded in `deleteUser` |
| **FRB.1 / FRB.2** Atomic & Concurrency-Safe Transfers | Stored procedure + SQL transactions | Two-phase commit with atomic single-document conditional `$inc` (`balance >= amount`), `pending_transactions` idempotency markers, and compensating rollback (works on standalone MongoDB without a replica set) |
| **FRC.1 / FRC.2** Audit Trail & `last_active` Triggers | `AFTER INSERT` / `AFTER UPDATE` triggers | Centralized service write hooks recording `transaction_audit_logs` (`Created` / `Updated`) and updating `users.last_active` on account creation, transaction creation, and status transitions |
| **FRD.2 / NFRA.2** Transaction History View | SQL `VIEW` | Native MongoDB read-only View `vw_user_transaction_history` backed by `$lookup` aggregation pipeline |
| **FRD.3 / FRD.4** Password-Protected Hidden Transactions | Backend privacy endpoints | Per-account `hidden_transaction_ids` array in `accounts` updated via `$addToSet`/`$pull` only after bcrypt password verification (`/api/transactions/hide`, `/unhide`, `/hidden`) |
| **NFRA.1** Query Indexing | Non-clustered indexes | Indexes on `accounts.vpa`, `accounts.user_id`, `transactions.(sender_account_id, created_at)`, `transactions.(receiver_account_id, created_at)`, and `transaction_audit_logs.(transaction_id, logged_at)` |
| **NFRB.2** Credential Security | Bcrypt hashes | Bcrypt hashing and verification (`bcryptjs`) with no plain-text storage |
| **NFRD.1** Durability | InnoDB commits | WiredTiger storage engine with durable write concern (`w: "majority"`, `journal: true`) |

## Initialize MongoDB

### 1. Ensure `mongod` is running

In the devcontainer, MongoDB starts automatically on `127.0.0.1:27017`. You can verify with:

```bash
mongosh --quiet --eval "db.adminCommand({ ping: 1 })"
```

### 2. Run the initialization script

From the repository root:

```bash
mongosh --file database/init_mongodb.js
```

To target a different database name, set `MONGO_DB_NAME`:

```bash
MONGO_DB_NAME=UPI_System mongosh --file database/init_mongodb.js
```

The Express backend also runs `ensureDatabaseSetup()` idempotently at startup, so validators, indexes, and the view stay aligned automatically.

### 3. Verify collections, indexes, and view

```bash
mongosh UPI_System --eval "printjson(db.getCollectionNames()); printjson(db.accounts.getIndexes()); printjson(db.transactions.getIndexes())"
```

Expected collections and view:
- `users`
- `accounts`
- `transactions`
- `transaction_audit_logs`
- `vw_user_transaction_history` (MongoDB View)
