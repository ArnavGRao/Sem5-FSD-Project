import { ObjectId } from 'mongodb';
import { parseDecimalParts, quantizeDecimalString } from '../config/db.js';
import { ServiceError } from '../utils/serviceError.js';

const VPA_PATTERN = /^[a-z0-9._-]{2,}@[a-z]{2,}$/;
const PHONE_PATTERN = /^[0-9]{10,15}$/;
const EMAIL_PATTERN = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/;

function ensureBodyObject(body) {
  return body && typeof body === 'object' && !Array.isArray(body) ? body : {};
}

function addError(errors, field, msg) {
  errors.push({ loc: ['body', field], msg });
}

function cleanVpa(value, field, errors) {
  if (typeof value !== 'string') {
    addError(errors, field, 'Value must be a string.');
    return null;
  }
  const trimmed = value.trim().toLowerCase();
  if (trimmed.length < 5 || trimmed.length > 100) {
    addError(errors, field, `${field} must be between 5 and 100 characters.`);
    return null;
  }
  if (!VPA_PATTERN.test(trimmed)) {
    addError(errors, field, 'VPA format is invalid. Expected something like name@bank.');
    return null;
  }
  return trimmed;
}

function cleanObjectId(value, field, errors) {
  if (typeof value !== 'string' && typeof value !== 'number') {
    addError(errors, field, `Invalid ${field} format.`);
    return null;
  }
  const cleaned = String(value).trim();
  if (!/^[a-fA-F0-9]{24}$/.test(cleaned) || !ObjectId.isValid(cleaned)) {
    addError(errors, field, `Invalid ${field} format.`);
    return null;
  }
  return cleaned;
}

function parseBoundedDecimal(value, field, errors, { allowZero = false } = {}) {
  try {
    const parts = parseDecimalParts(value);
    if (parts.frac.length > 2) {
      addError(errors, field, `${field} must have at most 2 decimal places.`);
      return null;
    }
    const significantWhole = parts.whole === '0' ? '' : parts.whole;
    if (significantWhole.length + parts.frac.length > 14 || parts.whole.length > 12) {
      addError(errors, field, `${field} must have at most 14 digits total.`);
      return null;
    }

    const quantized = quantizeDecimalString(value);
    if (quantized.startsWith('-')) {
      addError(errors, field, `${field} must not be negative.`);
      return null;
    }
    if (!allowZero && quantized === '0.00') {
      addError(errors, field, `${field} must be greater than 0.`);
      return null;
    }
    return quantized;
  } catch {
    addError(errors, field, `${field} must be a valid decimal amount.`);
    return null;
  }
}

export function validateUserRegistration(rawBody) {
  const body = ensureBodyObject(rawBody);
  const errors = [];

  let phone = null;
  if (typeof body.phone !== 'string') {
    addError(errors, 'phone', 'Phone is required.');
  } else {
    const cleaned = body.phone.trim();
    if (cleaned.length < 10 || cleaned.length > 15 || !PHONE_PATTERN.test(cleaned)) {
      addError(errors, 'phone', 'Phone must contain only digits and be 10 to 15 characters.');
    } else {
      phone = cleaned;
    }
  }

  let password = null;
  if (typeof body.password !== 'string') {
    addError(errors, 'password', 'Password is required.');
  } else if (body.password.length < 8 || body.password.length > 128) {
    addError(errors, 'password', 'Password must be between 8 and 128 characters.');
  } else {
    password = body.password;
  }

  let full_name = null;
  if (body.full_name !== undefined && body.full_name !== null) {
    if (typeof body.full_name !== 'string') {
      addError(errors, 'full_name', 'Full name must be a string.');
    } else {
      const cleaned = body.full_name.trim();
      if (!cleaned) {
        addError(errors, 'full_name', 'Full name cannot be empty.');
      } else if (cleaned.length < 2 || cleaned.length > 100) {
        addError(errors, 'full_name', 'Full name must be between 2 and 100 characters.');
      } else {
        full_name = cleaned;
      }
    }
  }

  let email = null;
  if (body.email !== undefined && body.email !== null) {
    if (typeof body.email !== 'string') {
      addError(errors, 'email', 'Email must be a string.');
    } else {
      const cleaned = body.email.trim().toLowerCase();
      if (cleaned.length < 5 || cleaned.length > 255 || !EMAIL_PATTERN.test(cleaned)) {
        addError(errors, 'email', 'Invalid email format.');
      } else {
        email = cleaned;
      }
    }
  }

  if (errors.length > 0) {
    throw new ServiceError(422, errors);
  }

  return { phone, password, full_name, email };
}

export function validateAccountCreate(rawBody) {
  const body = ensureBodyObject(rawBody);
  const errors = [];

  const user_id = cleanObjectId(body.user_id, 'user_id', errors);
  const vpa = cleanVpa(body.vpa, 'vpa', errors);

  let initial_balance = '0.00';
  if (body.initial_balance !== undefined && body.initial_balance !== null) {
    const parsed = parseBoundedDecimal(body.initial_balance, 'initial_balance', errors, {
      allowZero: true,
    });
    if (parsed !== null) {
      initial_balance = parsed;
    }
  }

  if (errors.length > 0) {
    throw new ServiceError(422, errors);
  }

  return { user_id, vpa, initial_balance };
}

export function validateTransfer(rawBody) {
  const body = ensureBodyObject(rawBody);
  const errors = [];

  const sender_vpa = cleanVpa(body.sender_vpa, 'sender_vpa', errors);
  const receiver_vpa = cleanVpa(body.receiver_vpa, 'receiver_vpa', errors);
  const amount = parseBoundedDecimal(body.amount, 'amount', errors, { allowZero: false });

  if (sender_vpa && receiver_vpa && sender_vpa === receiver_vpa) {
    addError(errors, 'receiver_vpa', 'Sender and receiver VPA must be different.');
  }

  if (errors.length > 0) {
    throw new ServiceError(422, errors);
  }

  return { sender_vpa, receiver_vpa, amount };
}

export function validateLogin(rawBody) {
  const body = ensureBodyObject(rawBody);
  const errors = [];

  let identifier = null;
  if (typeof body.identifier !== 'string' || body.identifier.length < 3 || body.identifier.length > 100) {
    addError(errors, 'identifier', 'Identifier must be between 3 and 100 characters.');
  } else {
    identifier = body.identifier;
  }

  let password = null;
  if (typeof body.password !== 'string' || body.password.length < 8 || body.password.length > 128) {
    addError(errors, 'password', 'Password must be between 8 and 128 characters.');
  } else {
    password = body.password;
  }

  if (errors.length > 0) {
    throw new ServiceError(422, errors);
  }

  return { identifier, password };
}

export function validateAddBalance(rawBody) {
  const body = ensureBodyObject(rawBody);
  const errors = [];

  let account_id = null;
  if (body.account_id !== undefined && body.account_id !== null) {
    account_id = cleanObjectId(body.account_id, 'account_id', errors);
  }

  const amount = parseBoundedDecimal(body.amount, 'amount', errors, { allowZero: false });

  if (errors.length > 0) {
    throw new ServiceError(422, errors);
  }

  return { account_id, amount };
}

function validatePrivacyIdsPayload(rawBody) {
  const body = ensureBodyObject(rawBody);
  const errors = [];

  const vpa = cleanVpa(body.vpa, 'vpa', errors);

  let password = null;
  if (typeof body.password !== 'string' || body.password.length < 1 || body.password.length > 128) {
    addError(errors, 'password', 'Password must be between 1 and 128 characters.');
  } else {
    password = body.password;
  }

  let transaction_ids = [];
  if (!Array.isArray(body.transaction_ids) || body.transaction_ids.length < 1) {
    addError(errors, 'transaction_ids', 'transaction_ids must contain at least one transaction ID.');
  } else {
    transaction_ids = body.transaction_ids.map((tid, idx) =>
      cleanObjectId(tid, `transaction_ids[${idx}]`, errors),
    );
  }

  if (errors.length > 0) {
    throw new ServiceError(422, errors);
  }

  return { vpa, password, transaction_ids };
}

export function validateHideTransactions(rawBody) {
  return validatePrivacyIdsPayload(rawBody);
}

export function validateUnhideTransactions(rawBody) {
  return validatePrivacyIdsPayload(rawBody);
}

export function validateViewHiddenTransactions(rawBody) {
  const body = ensureBodyObject(rawBody);
  const errors = [];

  const vpa = cleanVpa(body.vpa, 'vpa', errors);

  let password = null;
  if (typeof body.password !== 'string' || body.password.length < 1 || body.password.length > 128) {
    addError(errors, 'password', 'Password must be between 1 and 128 characters.');
  } else {
    password = body.password;
  }

  if (errors.length > 0) {
    throw new ServiceError(422, errors);
  }

  return { vpa, password };
}
