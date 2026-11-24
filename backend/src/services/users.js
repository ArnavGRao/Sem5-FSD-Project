import { MongoError } from 'mongodb';
import {
  ACCOUNTS_COLLECTION,
  USERS_COLLECTION,
  formatDecimal,
  getCollection,
  getDatabase,
  parseObjectId,
  utcNow,
} from '../config/db.js';
import { hashPassword, verifyPassword } from '../utils/security.js';
import { ServiceError } from '../utils/serviceError.js';

export async function registerUser(payload, db = null) {
  const targetDb = db ?? (await getDatabase());
  const users = getCollection(USERS_COLLECTION, targetDb);

  const now = utcNow();
  const userDoc = {
    mobile_number: payload.phone,
    password_hash: await hashPassword(payload.password),
    last_active: now,
    created_at: now,
  };
  if (payload.full_name !== null && payload.full_name !== undefined) {
    userDoc.full_name = payload.full_name;
  }
  if (payload.email !== null && payload.email !== undefined) {
    userDoc.email = payload.email;
  }

  try {
    const result = await users.insertOne(userDoc);
    return result.insertedId.toString();
  } catch (err) {
    if (err instanceof ServiceError) {
      throw err;
    }
    if (err?.code === 11000) {
      throw new ServiceError(409, 'Duplicate user identity. Email or phone is already registered.');
    }
    if (err?.code === 121) {
      throw new ServiceError(400, 'Invalid user input for current DB schema.');
    }
    if (err instanceof MongoError) {
      throw new ServiceError(500, `Database failure during registration: ${err.message}`);
    }
    throw err;
  }
}

export async function authenticateUser(payload, db = null) {
  const identifier = payload.identifier.trim().toLowerCase();
  const targetDb = db ?? (await getDatabase());
  const users = getCollection(USERS_COLLECTION, targetDb, { durable: false });
  const accountsColl = getCollection(ACCOUNTS_COLLECTION, targetDb, { durable: false });

  try {
    let user = await users.findOne({ mobile_number: identifier });

    if (!user) {
      const account = await accountsColl.findOne(
        { vpa: identifier },
        { projection: { user_id: 1 } },
      );
      if (account) {
        user = await users.findOne({ _id: account.user_id });
      }
    }

    if (!user || !(await verifyPassword(payload.password, user.password_hash))) {
      throw new ServiceError(401, 'Invalid credentials.');
    }

    const accountDocs = await accountsColl
      .find({ user_id: user._id })
      .sort({ created_at: 1, _id: 1 })
      .toArray();

    const accounts = accountDocs.map((account, index) => ({
      id: account._id.toString(),
      name: `Account ${index + 1}`,
      vpa: account.vpa,
      balance: formatDecimal(account.balance),
      status: account.status,
    }));

    return {
      user_id: user._id.toString(),
      mobile_number: user.mobile_number,
      accounts,
      active_account_id: accounts[0]?.id ?? null,
    };
  } catch (err) {
    if (err instanceof ServiceError) {
      throw err;
    }
    if (err instanceof MongoError) {
      throw new ServiceError(500, `Database failure during login: ${err.message}`);
    }
    throw err;
  }
}

/**
 * Validate that the provided password belongs to the owner of the given VPA (FRD.4).
 */
export async function verifyVpaOwnerPassword(vpa, password, db = null) {
  const normalizedVpa = vpa.trim().toLowerCase();
  const targetDb = db ?? (await getDatabase());
  const accountsColl = getCollection(ACCOUNTS_COLLECTION, targetDb, { durable: false });
  const usersColl = getCollection(USERS_COLLECTION, targetDb, { durable: false });

  try {
    const account = await accountsColl.findOne({ vpa: normalizedVpa });
    if (!account) {
      throw new ServiceError(404, 'Account not found for this VPA.');
    }

    const user = await usersColl.findOne(
      { _id: account.user_id },
      { projection: { password_hash: 1 } },
    );
    if (!user || !(await verifyPassword(password, user.password_hash))) {
      throw new ServiceError(401, 'Invalid password.');
    }

    return account;
  } catch (err) {
    if (err instanceof ServiceError) {
      throw err;
    }
    if (err instanceof MongoError) {
      throw new ServiceError(500, `Database failure during password verification: ${err.message}`);
    }
    throw err;
  }
}

/**
 * Delete a user only if no accounts reference it (FRA.3 ON DELETE RESTRICT equivalent).
 */
export async function deleteUser(userId, db = null) {
  const userOid = parseObjectId(userId, 'user_id');
  const targetDb = db ?? (await getDatabase());
  const accountsColl = getCollection(ACCOUNTS_COLLECTION, targetDb, { durable: false });
  const usersColl = getCollection(USERS_COLLECTION, targetDb);

  try {
    const existingAccount = await accountsColl.findOne(
      { user_id: userOid },
      { projection: { _id: 1 } },
    );
    if (existingAccount) {
      throw new ServiceError(409, 'Cannot delete user with existing accounts.');
    }

    const result = await usersColl.deleteOne({ _id: userOid });
    if (result.deletedCount === 0) {
      throw new ServiceError(404, 'User not found.');
    }
  } catch (err) {
    if (err instanceof ServiceError) {
      throw err;
    }
    if (err instanceof MongoError) {
      throw new ServiceError(500, `Database failure while deleting user: ${err.message}`);
    }
    throw err;
  }
}
