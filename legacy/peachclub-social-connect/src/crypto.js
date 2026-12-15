// Encrypts platform tokens before they touch the database (AES-256-GCM).
import crypto from 'node:crypto';

const KEY = Buffer.from(process.env.TOKEN_ENC_KEY || '', 'base64');
if (KEY.length !== 32) {
  throw new Error('TOKEN_ENC_KEY must be 32 bytes, base64-encoded');
}

export function encrypt(plain) {
  const iv = crypto.randomBytes(12);
  const cipher = crypto.createCipheriv('aes-256-gcm', KEY, iv);
  const enc = Buffer.concat([cipher.update(plain, 'utf8'), cipher.final()]);
  return Buffer.concat([iv, cipher.getAuthTag(), enc]).toString('base64');
}

export function decrypt(stored) {
  const buf = Buffer.from(stored, 'base64');
  const decipher = crypto.createDecipheriv('aes-256-gcm', KEY, buf.subarray(0, 12));
  decipher.setAuthTag(buf.subarray(12, 28));
  return Buffer.concat([decipher.update(buf.subarray(28)), decipher.final()]).toString('utf8');
}
