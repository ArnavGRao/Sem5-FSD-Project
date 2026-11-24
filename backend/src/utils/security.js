import bcrypt from 'bcryptjs';

const BCRYPT_SALT_ROUNDS = 10;

export async function hashPassword(plainPassword) {
  return bcrypt.hash(plainPassword, BCRYPT_SALT_ROUNDS);
}

export async function verifyPassword(plainPassword, storedHash) {
  if (typeof storedHash !== 'string' || !storedHash.startsWith('$2')) {
    return false;
  }

  try {
    return await bcrypt.compare(plainPassword, storedHash);
  } catch {
    return false;
  }
}
