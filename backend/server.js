// SuperBrain Portal v1 — backend Fastify
// Endpoints:
//   POST /auth/login
//   GET  /auth/me
//   POST /auth/logout
//   GET  /credits/balance
//   GET  /automations
//   POST /automations/:id/run
//   GET  /history
//   GET  /health
'use strict';

const Fastify = require('fastify');
const bcrypt = require('bcrypt');
const { query, withTx } = require('./db');
const { listForPlan, getById } = require('./automations');
const { encrypt, decrypt, fingerprint } = require('./crypto');
const {
  getServiceAccountEmail,
  isRealCredentialsAvailable,
  extractFolderId,
  listFolderFiles,
} = require('./drive');

const PORT = Number(process.env.PORT || 3010);
const HOST = process.env.HOST || '0.0.0.0';
const JWT_SECRET =
  process.env.JWT_SECRET ||
  'sbportal_dev_secret_change_me_in_production_3f9c2a1b8d6e4a7c';

const fastify = Fastify({
  logger: {
    level: process.env.LOG_LEVEL || 'info',
    transport: process.stdout.isTTY
      ? { target: 'pino-pretty', options: { colorize: true } }
      : undefined,
  },
});

// CORS liberado pra demo (em prod, restringir origin)
fastify.register(require('@fastify/cors'), {
  origin: true,
  credentials: true,
});

// JWT
fastify.register(require('@fastify/jwt'), {
  secret: JWT_SECRET,
  sign: { expiresIn: '24h' },
});

// blacklist de tokens em memoria (suficiente p/ MVP). Em prod usa Redis.
const tokenBlacklist = new Set();

// decorator de autenticacao
fastify.decorate('authenticate', async function (req, reply) {
  try {
    const auth = req.headers.authorization || '';
    const token = auth.replace(/^Bearer\s+/i, '');
    if (token && tokenBlacklist.has(token)) {
      return reply.code(401).send({ error: 'token_revoked' });
    }
    await req.jwtVerify();
    req.token = token;
  } catch (err) {
    return reply.code(401).send({ error: 'unauthorized' });
  }
});

// helper: pega usuario do banco a partir do payload do JWT
async function loadUser(req, reply) {
  const { sub } = req.user || {};
  if (!sub) return null;
  const r = await query(
    'SELECT id, email, name, plan, credits, active FROM sbportal.users WHERE id = $1',
    [sub]
  );
  if (!r.rows[0] || !r.rows[0].active) {
    reply.code(401).send({ error: 'user_inactive' });
    return null;
  }
  return r.rows[0];
}

// =========================
// Routes
// =========================

fastify.get('/health', async () => ({ ok: true, ts: new Date().toISOString() }));

// POST /auth/login { email, password } -> { token, user }
fastify.post('/auth/login', async (req, reply) => {
  const { email, password } = req.body || {};
  if (!email || !password) {
    return reply.code(400).send({ error: 'missing_credentials' });
  }
  const r = await query(
    'SELECT id, email, password_hash, name, plan, credits, active FROM sbportal.users WHERE email = $1',
    [String(email).toLowerCase().trim()]
  );
  const u = r.rows[0];
  if (!u || !u.active) {
    return reply.code(401).send({ error: 'invalid_credentials' });
  }
  const ok = await bcrypt.compare(password, u.password_hash);
  if (!ok) {
    return reply.code(401).send({ error: 'invalid_credentials' });
  }
  const token = await reply.jwtSign(
    { sub: u.id, email: u.email, plan: u.plan },
    { expiresIn: '24h' }
  );
  return {
    token,
    user: {
      id: u.id,
      email: u.email,
      name: u.name,
      plan: u.plan,
      credits: u.credits,
    },
  };
});

// GET /auth/me
fastify.get(
  '/auth/me',
  { onRequest: [fastify.authenticate] },
  async (req, reply) => {
    const u = await loadUser(req, reply);
    if (!u) return;
    return { user: u };
  }
);

// POST /auth/logout
fastify.post(
  '/auth/logout',
  { onRequest: [fastify.authenticate] },
  async (req) => {
    if (req.token) tokenBlacklist.add(req.token);
    return { ok: true };
  }
);

// GET /credits/balance
fastify.get(
  '/credits/balance',
  { onRequest: [fastify.authenticate] },
  async (req, reply) => {
    const u = await loadUser(req, reply);
    if (!u) return;
    return { credits: u.credits, plan: u.plan };
  }
);

// GET /automations
fastify.get(
  '/automations',
  { onRequest: [fastify.authenticate] },
  async (req, reply) => {
    const u = await loadUser(req, reply);
    if (!u) return;
    return { automations: listForPlan(u.plan) };
  }
);

// POST /automations/:id/run
fastify.post(
  '/automations/:id/run',
  { onRequest: [fastify.authenticate] },
  async (req, reply) => {
    const u = await loadUser(req, reply);
    if (!u) return;

    const automation = getById(req.params.id);
    if (!automation || !automation.enabled) {
      return reply.code(404).send({ error: 'automation_not_found' });
    }
    if (!automation.plans.includes(u.plan)) {
      return reply.code(403).send({ error: 'plan_not_authorized' });
    }

    const requiresIntegrations = automation.id === 'danilo-revisional';
    if (requiresIntegrations) {
      const r = await query(
        'SELECT anthropic_key_enc, drive_folder_id FROM sbportal.users WHERE id = $1',
        [u.id]
      );
      const row = r.rows[0] || {};
      const missing = [];
      if (!row.anthropic_key_enc) missing.push('anthropic');
      if (!row.drive_folder_id) missing.push('drive');
      if (missing.length) {
        return reply.code(412).send({
          error: 'integrations_required',
          missing,
          message:
            'Configure sua API Key da Anthropic e a pasta do Google Drive antes de executar.',
        });
      }
    }

    const cost = automation.cost_credits || 1;
    if ((u.credits || 0) < cost) {
      return reply.code(402).send({ error: 'insufficient_credits', balance: u.credits });
    }

    const exec = await withTx(async (client) => {
      const upd = await client.query(
        `UPDATE sbportal.users
         SET credits = credits - $1
         WHERE id = $2 AND credits >= $1
         RETURNING credits`,
        [cost, u.id]
      );
      if (!upd.rows[0]) {
        const err = new Error('insufficient_credits');
        err.statusCode = 402;
        throw err;
      }
      await client.query(
        `INSERT INTO sbportal.credit_ledger (user_id, delta, reason)
         VALUES ($1, $2, $3)`,
        [u.id, -cost, `run:${automation.id}`]
      );
      const ins = await client.query(
        `INSERT INTO sbportal.executions (user_id, automation_id, status, result_summary, credits_used)
         VALUES ($1, $2, 'pending', $3, $4)
         RETURNING id, automation_id, status, credits_used, created_at`,
        [
          u.id,
          automation.id,
          `Execucao enfileirada para ${automation.name}`,
          cost,
        ]
      );
      return { execution: ins.rows[0], balance_after: upd.rows[0].credits };
    });

    return {
      execution: exec.execution,
      balance: exec.balance_after,
      message: `Execucao da automacao ${automation.name} enfileirada. Voce sera notificado ao concluir.`,
    };
  }
);

// GET /history
fastify.get(
  '/history',
  { onRequest: [fastify.authenticate] },
  async (req, reply) => {
    const u = await loadUser(req, reply);
    if (!u) return;
    const r = await query(
      `SELECT id, automation_id, status, result_summary, credits_used, created_at
       FROM sbportal.executions
       WHERE user_id = $1
       ORDER BY created_at DESC
       LIMIT 50`,
      [u.id]
    );
    return { executions: r.rows };
  }
);

// =========================
// Integracoes (Anthropic + Google Drive)
// =========================

// POST /integrations/anthropic { apiKey }
fastify.post(
  '/integrations/anthropic',
  { onRequest: [fastify.authenticate] },
  async (req, reply) => {
    const u = await loadUser(req, reply);
    if (!u) return;
    const apiKey = String(((req.body || {}).apiKey || '')).trim();
    if (!apiKey || !apiKey.startsWith('sk-ant')) {
      return reply
        .code(400)
        .send({ error: 'invalid_key_format', message: 'Chave deve comecar com sk-ant' });
    }
    if (apiKey.length < 20) {
      return reply.code(400).send({ error: 'invalid_key_length' });
    }
    const enc = encrypt(apiKey);
    await query('UPDATE sbportal.users SET anthropic_key_enc = $1 WHERE id = $2', [enc, u.id]);
    return { ok: true, fingerprint: fingerprint(apiKey) };
  }
);

// POST /integrations/drive { folderId }
fastify.post(
  '/integrations/drive',
  { onRequest: [fastify.authenticate] },
  async (req, reply) => {
    const u = await loadUser(req, reply);
    if (!u) return;
    const raw = String(((req.body || {}).folderId || '')).trim();
    if (!raw) return reply.code(400).send({ error: 'folder_id_required' });
    const folderId = extractFolderId(raw);
    if (!folderId) {
      return reply.code(400).send({
        error: 'invalid_folder_id',
        message: 'Cole o link da pasta ou o ID puro (ex: 1ABC...).',
      });
    }
    await query('UPDATE sbportal.users SET drive_folder_id = $1 WHERE id = $2', [folderId, u.id]);
    return {
      ok: true,
      folderId,
      serviceAccountEmail: getServiceAccountEmail(),
      realCredentials: isRealCredentialsAvailable(),
    };
  }
);

// GET /integrations/status
fastify.get(
  '/integrations/status',
  { onRequest: [fastify.authenticate] },
  async (req, reply) => {
    const u = await loadUser(req, reply);
    if (!u) return;
    const r = await query(
      'SELECT anthropic_key_enc, drive_folder_id FROM sbportal.users WHERE id = $1',
      [u.id]
    );
    const row = r.rows[0] || {};
    const decKey = row.anthropic_key_enc ? decrypt(row.anthropic_key_enc) : null;
    return {
      anthropic: {
        configured: !!decKey,
        fingerprint: decKey ? fingerprint(decKey) : null,
      },
      drive: {
        configured: !!row.drive_folder_id,
        folderId: row.drive_folder_id || null,
        serviceAccountEmail: getServiceAccountEmail(),
        realCredentials: isRealCredentialsAvailable(),
      },
    };
  }
);

// DELETE /integrations/anthropic
fastify.delete(
  '/integrations/anthropic',
  { onRequest: [fastify.authenticate] },
  async (req, reply) => {
    const u = await loadUser(req, reply);
    if (!u) return;
    await query('UPDATE sbportal.users SET anthropic_key_enc = NULL WHERE id = $1', [u.id]);
    return { ok: true };
  }
);

// DELETE /integrations/drive
fastify.delete(
  '/integrations/drive',
  { onRequest: [fastify.authenticate] },
  async (req, reply) => {
    const u = await loadUser(req, reply);
    if (!u) return;
    await query('UPDATE sbportal.users SET drive_folder_id = NULL WHERE id = $1', [u.id]);
    return { ok: true };
  }
);

// GET /integrations/drive/files (debug/preview)
fastify.get(
  '/integrations/drive/files',
  { onRequest: [fastify.authenticate] },
  async (req, reply) => {
    const u = await loadUser(req, reply);
    if (!u) return;
    const r = await query('SELECT drive_folder_id FROM sbportal.users WHERE id = $1', [u.id]);
    const folderId = r.rows[0]?.drive_folder_id;
    if (!folderId) return reply.code(400).send({ error: 'drive_not_configured' });
    try {
      const out = await listFolderFiles(folderId);
      return out;
    } catch (e) {
      req.log.error({ err: e }, 'drive list failed');
      return reply.code(502).send({ error: 'drive_list_failed', message: e.message });
    }
  }
);

// =========================
// Bootstrap
// =========================

async function ensureAdminUser() {
  const email = 'superbrainpericia.adm@gmail.com';
  const password = 'SuperBrain2026';
  const credits = 150;
  const r = await query('SELECT id, credits FROM sbportal.users WHERE email = $1', [email]);
  if (r.rows[0]) {
    if ((r.rows[0].credits || 0) < credits) {
      await query('UPDATE sbportal.users SET credits = $1 WHERE id = $2', [credits, r.rows[0].id]);
    }
    fastify.log.info(`[bootstrap] usuario admin ja existe (${email})`);
    return;
  }
  const hash = await bcrypt.hash(password, 12);
  const ins = await query(
    `INSERT INTO sbportal.users (email, password_hash, name, plan, credits, active)
     VALUES ($1, $2, $3, $4, $5, true)
     RETURNING id`,
    [email, hash, 'Admin SuperBrain', 'enterprise', credits]
  );
  await query(
    `INSERT INTO sbportal.credit_ledger (user_id, delta, reason)
     VALUES ($1, $2, 'bootstrap_admin')`,
    [ins.rows[0].id, credits]
  );
  fastify.log.info(`[bootstrap] usuario admin criado (${email})`);
}

async function start() {
  try {
    await fastify.ready();
    await ensureAdminUser();
    await fastify.listen({ host: HOST, port: PORT });
    fastify.log.info(`SuperBrain Portal API rodando em http://${HOST}:${PORT}`);
  } catch (err) {
    fastify.log.error(err);
    process.exit(1);
  }
}

start();
