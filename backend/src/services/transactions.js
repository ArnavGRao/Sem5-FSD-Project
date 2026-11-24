import { MongoError, ObjectId } from 'mongodb';
import {
  ACCOUNTS_COLLECTION,
  AUDIT_LOGS_COLLECTION,
  HISTORY_VIEW,
  TRANSACTIONS_COLLECTION,
  USERS_COLLECTION,
  formatDecimal,
  getCollection,
  getDatabase,
  negateDecimalString,
  parseObjectId,
  quantizeDecimalString,
  toDecimal128,
  utcNow,
} from '../config/db.js';
import { ServiceError } from '../utils/serviceError.js';
import { verifyVpaOwnerPassword } from './users.js';

/**
 * Centralized write hook replacing SQL AFTER INSERT / AFTER UPDATE triggers (FRC.1, FRC.2).
 */
async function recordAuditAndActivity(
  db,
  transactionId,
  actionType,
  oldStatus,
  newStatus,
  senderUserId,
  timestamp,
) {
  const auditLogs = getCollection(AUDIT_LOGS_COLLECTION, db);
  const users = getCollection(USERS_COLLECTION, db);

  await auditLogs.insertOne({
    transaction_id: transactionId,
    action_type: actionType,
    old_status: oldStatus,
    new_status: newStatus,
    logged_at: timestamp,
  });
  await users.updateOne({ _id: senderUserId }, { $set: { last_active: timestamp } });
}

async function transitionTransactionStatus(
  db,
  transactionId,
  oldStatus,
  newStatus,
  senderUserId,
) {
  const now = utcNow();
  const transactions = getCollection(TRANSACTIONS_COLLECTION, db);
  await transactions.updateOne(
    { _id: transactionId },
    { $set: { status: newStatus, updated_at: now } },
  );
  await recordAuditAndActivity(
    db,
    transactionId,
    'Updated',
    oldStatus,
    newStatus,
    senderUserId,
    now,
  );
}

function formatHistoryRows(rows, vpa) {
  const formatted = [];
  for (const row of rows) {
    let txnType;
    if (row.sender_vpa === vpa) {
      txnType = 'DEBIT';
    } else if (row.receiver_vpa === vpa) {
      txnType = 'CREDIT';
    } else {
      continue;
    }

    formatted.push({
      transaction_id: row.transaction_id.toString(),
      sender_vpa: row.sender_vpa,
      receiver_vpa: row.receiver_vpa,
      amount: formatDecimal(row.amount),
      status: row.status,
      created_at: row.created_at.toISOString(),
      type: txnType,
    });
  }
  return formatted;
}

/**
 * Execute a concurrency-safe P2P transfer on standalone MongoDB using
 * two-phase commit with atomic single-document conditional updates and
 * idempotent compensating rollback (FRB.1, FRB.2, FRC.1, FRC.2).
 */
export async function processTransfer(payload, db = null) {
  const senderVpa = payload.sender_vpa.trim().toLowerCase();
  const receiverVpa = payload.receiver_vpa.trim().toLowerCase();
  if (senderVpa === receiverVpa) {
    throw new ServiceError(400, 'Cannot transfer to self');
  }

  const targetDb = db ?? (await getDatabase());
  const accounts = getCollection(ACCOUNTS_COLLECTION, targetDb);
  const transactions = getCollection(TRANSACTIONS_COLLECTION, targetDb);

  const canonicalAmount = quantizeDecimalString(payload.amount);
  const amountDec128 = toDecimal128(canonicalAmount);
  const negAmountDec128 = toDecimal128(negateDecimalString(canonicalAmount));

  try {
    const sender = await accounts.findOne({ vpa: senderVpa });
    const receiver = await accounts.findOne({ vpa: receiverVpa });
    if (!sender || !receiver) {
      throw new ServiceError(400, 'Invalid VPA');
    }

    if (sender.status !== 'Active' || receiver.status !== 'Active') {
      throw new ServiceError(400, 'Account is not active');
    }

    // Phase 1: create Pending transaction record + audit entry + sender activity update.
    const now = utcNow();
    const txInsert = await transactions.insertOne({
      sender_account_id: sender._id,
      receiver_account_id: receiver._id,
      amount: amountDec128,
      status: 'Pending',
      created_at: now,
      updated_at: now,
    });
    const txId = txInsert.insertedId;
    await recordAuditAndActivity(
      targetDb,
      txId,
      'Created',
      null,
      'Pending',
      sender.user_id,
      now,
    );

    // Phase 2: atomic conditional debit guarantees no double-spend or negative balance.
    const debitedSender = await accounts.findOneAndUpdate(
      {
        _id: sender._id,
        status: 'Active',
        balance: { $gte: amountDec128 },
      },
      {
        $inc: { balance: negAmountDec128 },
        $push: { pending_transactions: txId },
      },
      { returnDocument: 'after' },
    );
    if (!debitedSender) {
      await transitionTransactionStatus(targetDb, txId, 'Pending', 'Failed', sender.user_id);
      throw new ServiceError(400, 'Insufficient balance');
    }

    // Phase 3: atomic receiver credit with idempotent compensating rollback on failure.
    try {
      const creditedReceiver = await accounts.findOneAndUpdate(
        {
          _id: receiver._id,
          status: 'Active',
          pending_transactions: { $ne: txId },
        },
        {
          $inc: { balance: amountDec128 },
          $push: { pending_transactions: txId },
        },
        { returnDocument: 'after' },
      );
      if (!creditedReceiver) {
        await accounts.updateOne(
          { _id: sender._id, pending_transactions: txId },
          {
            $inc: { balance: amountDec128 },
            $pull: { pending_transactions: txId },
          },
        );
        await transitionTransactionStatus(targetDb, txId, 'Pending', 'Failed', sender.user_id);
        throw new ServiceError(400, 'Receiver account is not active');
      }
    } catch (err) {
      if (err instanceof ServiceError) {
        throw err;
      }
      if (err instanceof MongoError) {
        await accounts.updateOne(
          { _id: sender._id, pending_transactions: txId },
          {
            $inc: { balance: amountDec128 },
            $pull: { pending_transactions: txId },
          },
        );
        await transitionTransactionStatus(targetDb, txId, 'Pending', 'Failed', sender.user_id);
        throw new ServiceError(500, `Database error during transfer credit: ${err.message}`);
      }
      throw err;
    }

    // Phase 4: mark Completed, write audit/activity hooks, and clear pending markers.
    await transitionTransactionStatus(targetDb, txId, 'Pending', 'Completed', sender.user_id);
    await accounts.updateOne({ _id: sender._id }, { $pull: { pending_transactions: txId } });
    await accounts.updateOne({ _id: receiver._id }, { $pull: { pending_transactions: txId } });
    return txId.toString();
  } catch (err) {
    if (err instanceof ServiceError) {
      throw err;
    }
    if (err?.code === 121) {
      throw new ServiceError(400, 'Insufficient balance');
    }
    if (err instanceof MongoError) {
      throw new ServiceError(500, `Database error: ${err.message}`);
    }
    throw err;
  }
}

export async function getTransactionHistory(vpa, db = null) {
  if (!vpa || !String(vpa).trim()) {
    throw new ServiceError(400, 'VPA is required');
  }

  const normalizedVpa = String(vpa).trim().toLowerCase();
  const targetDb = db ?? (await getDatabase());
  const accounts = getCollection(ACCOUNTS_COLLECTION, targetDb, { durable: false });
  const historyView = targetDb.collection(HISTORY_VIEW);

  try {
    const account = await accounts.findOne(
      { vpa: normalizedVpa },
      { projection: { _id: 1, hidden_transaction_ids: 1 } },
    );
    if (!account) {
      throw new ServiceError(404, 'No account found for this VPA');
    }

    const hiddenIds = account.hidden_transaction_ids ?? [];
    const queryFilter = {
      $or: [
        { sender_account_id: account._id },
        { receiver_account_id: account._id },
      ],
    };
    if (hiddenIds.length > 0) {
      queryFilter.transaction_id = { $nin: hiddenIds };
    }

    const rows = await historyView
      .find(queryFilter)
      .sort({ created_at: -1 })
      .toArray();
    return formatHistoryRows(rows, normalizedVpa);
  } catch (err) {
    if (err instanceof ServiceError) {
      throw err;
    }
    if (err instanceof MongoError) {
      throw new ServiceError(500, `Database error: ${err.message}`);
    }
    throw err;
  }
}

export async function hideTransactions(payload, db = null) {
  const targetDb = db ?? (await getDatabase());
  const account = await verifyVpaOwnerPassword(payload.vpa, payload.password, targetDb);
  const uniqueHexIds = [
    ...new Set(payload.transaction_ids.map((tid) => parseObjectId(tid, 'transaction_id').toHexString())),
  ];
  const uniqueTxOids = uniqueHexIds.map((hex) => new ObjectId(hex));

  const transactions = getCollection(TRANSACTIONS_COLLECTION, targetDb, { durable: false });
  const accounts = getCollection(ACCOUNTS_COLLECTION, targetDb);

  try {
    const ownedDocs = await transactions
      .find(
        {
          _id: { $in: uniqueTxOids },
          $or: [
            { sender_account_id: account._id },
            { receiver_account_id: account._id },
          ],
        },
        { projection: { _id: 1 } },
      )
      .toArray();

    const ownedOids = ownedDocs.map((doc) => doc._id);
    if (ownedOids.length !== uniqueTxOids.length) {
      throw new ServiceError(404, 'One or more transactions were not found for this account.');
    }

    const updated = await accounts.findOneAndUpdate(
      { _id: account._id },
      { $addToSet: { hidden_transaction_ids: { $each: ownedOids } } },
      { returnDocument: 'after' },
    );

    return {
      hidden_count: ownedOids.length,
      hidden_transaction_ids: (updated?.hidden_transaction_ids ?? []).map((oid) => oid.toString()),
    };
  } catch (err) {
    if (err instanceof ServiceError) {
      throw err;
    }
    if (err instanceof MongoError) {
      throw new ServiceError(500, `Database error while hiding transactions: ${err.message}`);
    }
    throw err;
  }
}

export async function unhideTransactions(payload, db = null) {
  const targetDb = db ?? (await getDatabase());
  const account = await verifyVpaOwnerPassword(payload.vpa, payload.password, targetDb);
  const txOids = payload.transaction_ids.map((tid) => parseObjectId(tid, 'transaction_id'));

  const accounts = getCollection(ACCOUNTS_COLLECTION, targetDb);

  try {
    const updated = await accounts.findOneAndUpdate(
      { _id: account._id },
      { $pull: { hidden_transaction_ids: { $in: txOids } } },
      { returnDocument: 'after' },
    );

    return {
      unhidden_count: txOids.length,
      hidden_transaction_ids: (updated?.hidden_transaction_ids ?? []).map((oid) => oid.toString()),
    };
  } catch (err) {
    if (err instanceof ServiceError) {
      throw err;
    }
    if (err instanceof MongoError) {
      throw new ServiceError(500, `Database error while unhiding transactions: ${err.message}`);
    }
    throw err;
  }
}

export async function getHiddenTransactions(payload, db = null) {
  const targetDb = db ?? (await getDatabase());
  const account = await verifyVpaOwnerPassword(payload.vpa, payload.password, targetDb);
  const hiddenIds = account.hidden_transaction_ids ?? [];
  if (hiddenIds.length === 0) {
    return [];
  }

  const historyView = targetDb.collection(HISTORY_VIEW);
  try {
    const rows = await historyView
      .find({
        transaction_id: { $in: hiddenIds },
        $or: [
          { sender_account_id: account._id },
          { receiver_account_id: account._id },
        ],
      })
      .sort({ created_at: -1 })
      .toArray();

    return formatHistoryRows(rows, payload.vpa.trim().toLowerCase());
  } catch (err) {
    if (err instanceof ServiceError) {
      throw err;
    }
    if (err instanceof MongoError) {
      throw new ServiceError(
        500,
        `Database error while fetching hidden transactions: ${err.message}`,
      );
    }
    throw err;
  }
}
