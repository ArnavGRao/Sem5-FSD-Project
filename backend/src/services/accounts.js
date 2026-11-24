import { MongoError } from 'mongodb';
import {
  ACCOUNTS_COLLECTION,
  USERS_COLLECTION,
  formatDecimal,
  getCollection,
  getDatabase,
  parseObjectId,
  toDecimal128,
  utcNow,
} from '../config/db.js';
import { ServiceError } from '../utils/serviceError.js';

export async function createAccount(payload, db = null) {
  const userOid = parseObjectId(payload.user_id, 'user_id');
  const targetDb = db ?? (await getDatabase());
  const users = getCollection(USERS_COLLECTION, targetDb);
  const accounts = getCollection(ACCOUNTS_COLLECTION, targetDb);

  try {
    // Referential integrity check (FRA.3): account must reference an existing user.
    const userExists = await users.findOne({ _id: userOid }, { projection: { _id: 1 } });
    if (!userExists) {
      throw new ServiceError(404, 'User does not exist for the provided user_id.');
    }

    const now = utcNow();
    const result = await accounts.insertOne({
      user_id: userOid,
      vpa: payload.vpa,
      balance: toDecimal128(payload.initial_balance),
      status: 'Active',
      hidden_transaction_ids: [],
      pending_transactions: [],
      created_at: now,
    });

    // Equivalent of create_account_trigger: update owning user's last_active timestamp.
    await users.updateOne({ _id: userOid }, { $set: { last_active: now } });

    return result.insertedId.toString();
  } catch (err) {
    if (err instanceof ServiceError) {
      throw err;
    }
    if (err?.code === 11000) {
      const message = String(err.message || '').toLowerCase();
      if (message.includes('vpa')) {
        throw new ServiceError(409, 'VPA already exists.');
      }
      throw new ServiceError(409, 'Duplicate account data.');
    }
    if (err?.code === 121) {
      throw new ServiceError(400, 'Check constraint violated.');
    }
    if (err instanceof MongoError) {
      throw new ServiceError(500, `Database failure during account creation: ${err.message}`);
    }
    throw err;
  }
}

/**
 * Atomically increment an account's balance (test/admin feature).
 */
export async function addBalance(accountId, amount, db = null) {
  const accountOid = parseObjectId(accountId, 'account_id');
  const targetDb = db ?? (await getDatabase());
  const accounts = getCollection(ACCOUNTS_COLLECTION, targetDb);

  try {
    const updatedAccount = await accounts.findOneAndUpdate(
      { _id: accountOid },
      { $inc: { balance: toDecimal128(amount) } },
      { returnDocument: 'after' },
    );
    if (!updatedAccount) {
      throw new ServiceError(404, 'Account not found.');
    }

    return {
      account_id: updatedAccount._id.toString(),
      new_balance: formatDecimal(updatedAccount.balance),
    };
  } catch (err) {
    if (err instanceof ServiceError) {
      throw err;
    }
    if (err?.code === 121) {
      throw new ServiceError(400, 'Check constraint violated.');
    }
    if (err instanceof MongoError) {
      throw new ServiceError(500, `Database failure while adding balance: ${err.message}`);
    }
    throw err;
  }
}

/**
 * Get current account details including balance.
 */
export async function getAccountDetails(accountId, db = null) {
  const accountOid = parseObjectId(accountId, 'account_id');
  const targetDb = db ?? (await getDatabase());
  const accounts = getCollection(ACCOUNTS_COLLECTION, targetDb, { durable: false });

  try {
    const account = await accounts.findOne({ _id: accountOid });
    if (!account) {
      throw new ServiceError(404, 'Account not found.');
    }

    return {
      account_id: account._id.toString(),
      user_id: account.user_id.toString(),
      vpa: account.vpa,
      balance: formatDecimal(account.balance),
      status: account.status,
      created_at: account.created_at.toISOString(),
    };
  } catch (err) {
    if (err instanceof ServiceError) {
      throw err;
    }
    if (err instanceof MongoError) {
      throw new ServiceError(500, `Database failure while fetching account: ${err.message}`);
    }
    throw err;
  }
}
