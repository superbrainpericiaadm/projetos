// Conexao PostgreSQL — schema sbportal dentro do banco naia_memory
'use strict';

const { Pool } = require('pg');

const pool = new Pool({
  host: process.env.PGHOST || '127.0.0.1',
  port: Number(process.env.PGPORT || 5432),
  user: process.env.PGUSER || 'naia',
  password: process.env.PGPASSWORD || '8c296fcd2cba70310492fa28d735479a1b211f4ebee4b225',
  database: process.env.PGDATABASE || 'naia_memory',
  max: 10,
  idleTimeoutMillis: 30000,
});

pool.on('error', (err) => {
  console.error('[db] erro inesperado no pool', err);
});

async function query(text, params) {
  const start = Date.now();
  const res = await pool.query(text, params);
  const dur = Date.now() - start;
  if (dur > 200) console.warn(`[db] query lenta (${dur}ms): ${text.slice(0, 80)}`);
  return res;
}

async function withTx(fn) {
  const client = await pool.connect();
  try {
    await client.query('BEGIN');
    const out = await fn(client);
    await client.query('COMMIT');
    return out;
  } catch (e) {
    await client.query('ROLLBACK');
    throw e;
  } finally {
    client.release();
  }
}

module.exports = { pool, query, withTx };
