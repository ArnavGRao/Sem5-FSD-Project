// MongoDB initialization script for the Database-Centric UPI Transaction System.
// Idempotent: safe to re-run via `mongosh < database/init_mongodb.js` or
// `mongosh --file database/init_mongodb.js`.

const dbName = (typeof process !== "undefined" && process.env && process.env.MONGO_DB_NAME)
  ? process.env.MONGO_DB_NAME
  : "UPI_System";

const targetDb = db.getSiblingDB(dbName);

function ensureCollection(name, validator) {
  const existing = targetDb.getCollectionInfos({ name: name });
  if (existing.length === 0) {
    targetDb.createCollection(name, {
      validator: validator,
      validationLevel: "strict",
      validationAction: "error",
    });
  } else {
    targetDb.runCommand({
      collMod: name,
      validator: validator,
      validationLevel: "strict",
      validationAction: "error",
    });
  }
}

// 1. Users collection
ensureCollection("users", {
  $jsonSchema: {
    bsonType: "object",
    required: ["mobile_number", "password_hash", "last_active", "created_at"],
    properties: {
      mobile_number: {
        bsonType: "string",
        pattern: "^[0-9]{10,15}$",
        description: "Unique 10-15 digit mobile number.",
      },
      password_hash: {
        bsonType: "string",
        minLength: 20,
        description: "Bcrypt password hash (never plain text).",
      },
      full_name: {
        bsonType: ["string", "null"],
      },
      email: {
        bsonType: ["string", "null"],
      },
      last_active: {
        bsonType: "date",
        description: "Automatically updated on account and transaction activity.",
      },
      created_at: {
        bsonType: "date",
      },
    },
  },
});

targetDb.users.createIndex(
  { mobile_number: 1 },
  { unique: true, name: "uniq_users_mobile_number" }
);

// 2. Accounts collection (FRA.1 unique VPA, FRA.2 balance >= 0.00 assertion, FRA.3 user_id reference)
ensureCollection("accounts", {
  $jsonSchema: {
    bsonType: "object",
    required: [
      "user_id",
      "vpa",
      "balance",
      "status",
      "hidden_transaction_ids",
      "pending_transactions",
      "created_at",
    ],
    properties: {
      user_id: {
        bsonType: "objectId",
        description: "Reference to users._id.",
      },
      vpa: {
        bsonType: "string",
        pattern: "^[a-z0-9._-]{2,}@[a-z]{2,}$",
        description: "Unique Virtual Payment Address.",
      },
      balance: {
        bsonType: "decimal",
        minimum: NumberDecimal("0.00"),
        description: "Non-negative account balance (CHECK constraint equivalent).",
      },
      status: {
        bsonType: "string",
        enum: ["Active", "Flagged", "Frozen"],
      },
      hidden_transaction_ids: {
        bsonType: "array",
        items: { bsonType: "objectId" },
        description: "Transactions hidden by the account owner (FRD.3/FRD.4).",
      },
      pending_transactions: {
        bsonType: "array",
        items: { bsonType: "objectId" },
        description: "In-flight transfer IDs for atomic two-phase commit idempotency.",
      },
      created_at: {
        bsonType: "date",
      },
    },
  },
});

targetDb.accounts.createIndex(
  { vpa: 1 },
  { unique: true, name: "uniq_accounts_vpa" }
);
targetDb.accounts.createIndex(
  { user_id: 1 },
  { name: "idx_accounts_user_id" }
);

// 3. Transactions collection (amount > 0.00 assertion, indexed sender/receiver for NFRA.1)
ensureCollection("transactions", {
  $jsonSchema: {
    bsonType: "object",
    required: [
      "sender_account_id",
      "receiver_account_id",
      "amount",
      "status",
      "created_at",
      "updated_at",
    ],
    properties: {
      sender_account_id: {
        bsonType: "objectId",
      },
      receiver_account_id: {
        bsonType: "objectId",
      },
      amount: {
        bsonType: "decimal",
        minimum: NumberDecimal("0.00"),
        exclusiveMinimum: true,
        description: "Transfer amount strictly greater than 0.00.",
      },
      status: {
        bsonType: "string",
        enum: ["Pending", "Completed", "Failed"],
      },
      created_at: {
        bsonType: "date",
      },
      updated_at: {
        bsonType: "date",
      },
    },
  },
});

targetDb.transactions.createIndex(
  { sender_account_id: 1, created_at: -1 },
  { name: "idx_transactions_sender_created" }
);
targetDb.transactions.createIndex(
  { receiver_account_id: 1, created_at: -1 },
  { name: "idx_transactions_receiver_created" }
);
targetDb.transactions.createIndex(
  { created_at: -1 },
  { name: "idx_transactions_created_at" }
);

// 4. Transaction Audit Log collection (FRC.1 / FRC.2)
ensureCollection("transaction_audit_logs", {
  $jsonSchema: {
    bsonType: "object",
    required: ["transaction_id", "action_type", "new_status", "logged_at"],
    properties: {
      transaction_id: {
        bsonType: "objectId",
      },
      action_type: {
        bsonType: "string",
        enum: ["Created", "Updated"],
      },
      old_status: {
        bsonType: ["string", "null"],
        enum: ["Pending", "Completed", "Failed", null],
      },
      new_status: {
        bsonType: "string",
        enum: ["Pending", "Completed", "Failed"],
      },
      logged_at: {
        bsonType: "date",
      },
    },
  },
});

targetDb.transaction_audit_logs.createIndex(
  { transaction_id: 1, logged_at: -1 },
  { name: "idx_audit_transaction_logged" }
);
targetDb.transaction_audit_logs.createIndex(
  { logged_at: -1 },
  { name: "idx_audit_logged_at" }
);

// 5. Read-only MongoDB View for Transaction History (FRD.2 & NFRA.2)
const viewName = "vw_user_transaction_history";
const viewPipeline = [
  {
    $lookup: {
      from: "accounts",
      localField: "sender_account_id",
      foreignField: "_id",
      as: "sender_account",
    },
  },
  { $unwind: "$sender_account" },
  {
    $lookup: {
      from: "accounts",
      localField: "receiver_account_id",
      foreignField: "_id",
      as: "receiver_account",
    },
  },
  { $unwind: "$receiver_account" },
  {
    $project: {
      _id: 0,
      transaction_id: "$_id",
      sender_account_id: 1,
      receiver_account_id: 1,
      sender_vpa: "$sender_account.vpa",
      receiver_vpa: "$receiver_account.vpa",
      amount: 1,
      status: 1,
      created_at: 1,
      updated_at: 1,
    },
  },
];

const existingView = targetDb.getCollectionInfos({ name: viewName });
if (existingView.length === 0) {
  targetDb.createView(viewName, "transactions", viewPipeline);
} else {
  targetDb.runCommand({
    collMod: viewName,
    viewOn: "transactions",
    pipeline: viewPipeline,
  });
}

print(`Initialized MongoDB database "${dbName}" successfully.`);
