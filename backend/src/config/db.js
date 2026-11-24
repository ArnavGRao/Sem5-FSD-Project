import { Decimal128, MongoClient, ObjectId } from 'mongodb';
import { getConfig } from './env.js';
import { ServiceError } from '../utils/serviceError.js';

export const USERS_COLLECTION = 'users';
export const ACCOUNTS_COLLECTION = 'accounts';
export const TRANSACTIONS_COLLECTION = 'transactions';
export const AUDIT_LOGS_COLLECTION = 'transaction_audit_logs';
export const HISTORY_VIEW = 'vw_user_transaction_history';

// WiredTiger journaled writes ensure committed changes survive an immediate crash (NFRD.1).
export const DURABLE_WRITE_CONCERN = { w: 'majority', journal: true };

const DECIMAL_RE = /^([+-])?(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/;

let _client = null;
let _connectPromise = null;

export function utcNow() {
  return new Date();
}

export function parseDecimalParts(value) {
  if (value === null || value === undefined || typeof value === 'boolean') {
    throw new Error('Invalid decimal value.');
  }

  let raw;
  if (value instanceof Decimal128 || value?._bsontype === 'Decimal128') {
    raw = value.toString();
  } else if (typeof value === 'number') {
    if (!Number.isFinite(value)) {
      throw new Error('Decimal value must be finite.');
    }
    raw = String(value);
  } else if (typeof value === 'string' || typeof value === 'bigint') {
    raw = String(value).trim();
  } else {
    throw new Error('Invalid decimal value.');
  }

  const match = DECIMAL_RE.exec(raw);
  if (!match) {
    throw new Error(`Invalid decimal format: ${raw}`);
  }

  const sign = match[1] === '-' ? -1 : 1;
  const intPart = match[2] ?? '';
  const fracPart = match[3] ?? match[4] ?? '';
  const exp = match[5] ? Number.parseInt(match[5], 10) : 0;

  const digits = `${intPart}${fracPart}`;
  const decimalPos = intPart.length + exp;

  let whole;
  let frac;
  if (decimalPos <= 0) {
    whole = '0';
    frac = `${'0'.repeat(-decimalPos)}${digits}`;
  } else if (decimalPos >= digits.length) {
    whole = `${digits}${'0'.repeat(decimalPos - digits.length)}`;
    frac = '';
  } else {
    whole = digits.slice(0, decimalPos);
    frac = digits.slice(decimalPos);
  }

  whole = whole.replace(/^0+(?=\d)/, '') || '0';
  return { sign, whole, frac };
}

export function quantizeDecimalString(value) {
  const { sign, whole, frac } = parseDecimalParts(value);
  const paddedFrac = `${frac}00`;
  const twoDecimalDigits = paddedFrac.slice(0, 2);
  let scaled = BigInt(`${whole}${twoDecimalDigits}`);

  if (frac.length > 2 && frac[2] >= '5') {
    scaled += 1n;
  }

  if (scaled === 0n) {
    return '0.00';
  }

  const rawScaled = scaled.toString().padStart(3, '0');
  const formatted = `${rawScaled.slice(0, -2)}.${rawScaled.slice(-2)}`;
  return sign < 0 ? `-${formatted}` : formatted;
}

export function negateDecimalString(canonicalString) {
  const normalized = quantizeDecimalString(canonicalString);
  if (normalized === '0.00') {
    return '0.00';
  }
  return normalized.startsWith('-') ? normalized.slice(1) : `-${normalized}`;
}

export function toDecimal128(value) {
  return Decimal128.fromString(quantizeDecimalString(value));
}

export function formatDecimal(value) {
  return quantizeDecimalString(value);
}

export function parseObjectId(value, fieldName = 'id') {
  const cleaned = String(value ?? '').trim();
  if (!/^[a-fA-F0-9]{24}$/.test(cleaned) || !ObjectId.isValid(cleaned)) {
    throw new ServiceError(400, `Invalid ${fieldName} format.`);
  }
  return new ObjectId(cleaned);
}

export async function getClient() {
  if (_client && _connectPromise) {
    await _connectPromise;
    return _client;
  }

  const { mongoUri } = getConfig();
  const client = new MongoClient(mongoUri, {
    serverSelectionTimeoutMS: 5000,
  });

  _client = client;
  _connectPromise = client.connect().catch((err) => {
    _client = null;
    _connectPromise = null;
    throw err;
  });

  await _connectPromise;
  return _client;
}

export async function closeClient() {
  if (_client) {
    const clientToClose = _client;
    _client = null;
    _connectPromise = null;
    await clientToClose.close();
  }
}

export async function getDatabase(dbName = null) {
  const client = await getClient();
  return client.db(dbName || getConfig().mongoDbName);
}

export function getCollection(name, db, { durable = true } = {}) {
  if (durable) {
    return db.collection(name, { writeConcern: DURABLE_WRITE_CONCERN });
  }
  return db.collection(name);
}

function getCollectionValidators() {
  return {
    [USERS_COLLECTION]: {
      $jsonSchema: {
        bsonType: 'object',
        required: ['mobile_number', 'password_hash', 'last_active', 'created_at'],
        properties: {
          mobile_number: { bsonType: 'string', pattern: '^[0-9]{10,15}$' },
          password_hash: { bsonType: 'string', minLength: 20 },
          full_name: { bsonType: ['string', 'null'] },
          email: { bsonType: ['string', 'null'] },
          last_active: { bsonType: 'date' },
          created_at: { bsonType: 'date' },
        },
      },
    },
    [ACCOUNTS_COLLECTION]: {
      $jsonSchema: {
        bsonType: 'object',
        required: [
          'user_id',
          'vpa',
          'balance',
          'status',
          'hidden_transaction_ids',
          'pending_transactions',
          'created_at',
        ],
        properties: {
          user_id: { bsonType: 'objectId' },
          vpa: { bsonType: 'string', pattern: '^[a-z0-9._-]{2,}@[a-z]{2,}$' },
          balance: { bsonType: 'decimal', minimum: Decimal128.fromString('0.00') },
          status: { bsonType: 'string', enum: ['Active', 'Flagged', 'Frozen'] },
          hidden_transaction_ids: {
            bsonType: 'array',
            items: { bsonType: 'objectId' },
          },
          pending_transactions: {
            bsonType: 'array',
            items: { bsonType: 'objectId' },
          },
          created_at: { bsonType: 'date' },
        },
      },
    },
    [TRANSACTIONS_COLLECTION]: {
      $jsonSchema: {
        bsonType: 'object',
        required: [
          'sender_account_id',
          'receiver_account_id',
          'amount',
          'status',
          'created_at',
          'updated_at',
        ],
        properties: {
          sender_account_id: { bsonType: 'objectId' },
          receiver_account_id: { bsonType: 'objectId' },
          amount: {
            bsonType: 'decimal',
            minimum: Decimal128.fromString('0.00'),
            exclusiveMinimum: true,
          },
          status: { bsonType: 'string', enum: ['Pending', 'Completed', 'Failed'] },
          created_at: { bsonType: 'date' },
          updated_at: { bsonType: 'date' },
        },
      },
    },
    [AUDIT_LOGS_COLLECTION]: {
      $jsonSchema: {
        bsonType: 'object',
        required: ['transaction_id', 'action_type', 'new_status', 'logged_at'],
        properties: {
          transaction_id: { bsonType: 'objectId' },
          action_type: { bsonType: 'string', enum: ['Created', 'Updated'] },
          old_status: {
            bsonType: ['string', 'null'],
            enum: ['Pending', 'Completed', 'Failed', null],
          },
          new_status: { bsonType: 'string', enum: ['Pending', 'Completed', 'Failed'] },
          logged_at: { bsonType: 'date' },
        },
      },
    },
  };
}

function getHistoryViewPipeline() {
  return [
    {
      $lookup: {
        from: ACCOUNTS_COLLECTION,
        localField: 'sender_account_id',
        foreignField: '_id',
        as: 'sender_account',
      },
    },
    { $unwind: '$sender_account' },
    {
      $lookup: {
        from: ACCOUNTS_COLLECTION,
        localField: 'receiver_account_id',
        foreignField: '_id',
        as: 'receiver_account',
      },
    },
    { $unwind: '$receiver_account' },
    {
      $project: {
        _id: 0,
        transaction_id: '$_id',
        sender_account_id: 1,
        receiver_account_id: 1,
        sender_vpa: '$sender_account.vpa',
        receiver_vpa: '$receiver_account.vpa',
        amount: 1,
        status: 1,
        created_at: 1,
        updated_at: 1,
      },
    },
  ];
}

/**
 * Idempotently configure collections, JSON Schema assertions, indexes, and views.
 */
export async function ensureDatabaseSetup(db = null) {
  const targetDb = db ?? (await getDatabase());
  const existing = await targetDb.listCollections({}, { nameOnly: true }).toArray();
  const existingNames = new Set(existing.map((entry) => entry.name));

  for (const [collName, validator] of Object.entries(getCollectionValidators())) {
    if (!existingNames.has(collName)) {
      await targetDb.createCollection(collName, {
        validator,
        validationLevel: 'strict',
        validationAction: 'error',
      });
    } else {
      await targetDb.command({
        collMod: collName,
        validator,
        validationLevel: 'strict',
        validationAction: 'error',
      });
    }
  }

  await targetDb.collection(USERS_COLLECTION).createIndex(
    { mobile_number: 1 },
    { unique: true, name: 'uniq_users_mobile_number' },
  );
  await targetDb.collection(ACCOUNTS_COLLECTION).createIndex(
    { vpa: 1 },
    { unique: true, name: 'uniq_accounts_vpa' },
  );
  await targetDb.collection(ACCOUNTS_COLLECTION).createIndex(
    { user_id: 1 },
    { name: 'idx_accounts_user_id' },
  );
  await targetDb.collection(TRANSACTIONS_COLLECTION).createIndex(
    { sender_account_id: 1, created_at: -1 },
    { name: 'idx_transactions_sender_created' },
  );
  await targetDb.collection(TRANSACTIONS_COLLECTION).createIndex(
    { receiver_account_id: 1, created_at: -1 },
    { name: 'idx_transactions_receiver_created' },
  );
  await targetDb.collection(TRANSACTIONS_COLLECTION).createIndex(
    { created_at: -1 },
    { name: 'idx_transactions_created_at' },
  );
  await targetDb.collection(AUDIT_LOGS_COLLECTION).createIndex(
    { transaction_id: 1, logged_at: -1 },
    { name: 'idx_audit_transaction_logged' },
  );
  await targetDb.collection(AUDIT_LOGS_COLLECTION).createIndex(
    { logged_at: -1 },
    { name: 'idx_audit_logged_at' },
  );

  const pipeline = getHistoryViewPipeline();
  if (!existingNames.has(HISTORY_VIEW)) {
    await targetDb.command({
      create: HISTORY_VIEW,
      viewOn: TRANSACTIONS_COLLECTION,
      pipeline,
    });
  } else {
    await targetDb.command({
      collMod: HISTORY_VIEW,
      viewOn: TRANSACTIONS_COLLECTION,
      pipeline,
    });
  }
}
