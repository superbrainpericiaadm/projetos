// AES-256-GCM helpers para encriptar segredos por usuario (ex: anthropic key).
// Chave mestra vem de SBPORTAL_ENC_KEY (env). Em dev, fallback derivado do JWT_SECRET.
'use strict';

const crypto = require('crypto');

const RAW_KEY =
  process.env.SBPORTAL_ENC_KEY ||
  process.env.JWT_SECRET ||
  'sbportal_dev_secret_change_me_in_production_3f9c2a1b8d6e4a7c';

// deriva 32 bytes (256 bits) da master string
const KEY = crypto.createHash('sha256').update(String(RAW_KEY)).digest();

function encrypt(plain) {
  if (plain == null) return null;
  const iv = crypto.randomBytes(12); // 96 bits, padrao GCM
  const cipher = crypto.createCipheriv('aes-256-gcm', KEY, iv);
  const ct = Buffer.concat([cipher.update(String(plain), 'utf8'), cipher.final()]);
  const tag = cipher.getAuthTag();
  // formato: base64(iv) . base64(tag) . base64(ct)
  return [iv.toString('base64'), tag.toString('base64'), ct.toString('base64')].join('.');
}

function decrypt(payload) {
  if (!payload) return null;
  try {
    const [ivB64, tagB64, ctB64] = String(payload).split('.');
    if (!ivB64 || !tagB64 || !ctB64) return null;
    const iv = Buffer.from(ivB64, 'base64');
    const tag = Buffer.from(tagB64, 'base64');
    const ct = Buffer.from(ctB64, 'base64');
    const decipher = crypto.createDecipheriv('aes-256-gcm', KEY, iv);
    decipher.setAuthTag(tag);
    const out = Buffer.concat([decipher.update(ct), decipher.final()]);
    return out.toString('utf8');
  } catch (e) {
    return null;
  }
}

// "...XXXX" pra exibir confirmacao sem vazar a chave
function fingerprint(plain) {
  if (!plain) return null;
  const s = String(plain);
  return s.slice(-4);
}

module.exports = { encrypt, decrypt, fingerprint };
