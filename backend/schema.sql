-- SuperBrain Portal v1 - schema sbportal
-- Roda no banco existente naia_memory

CREATE SCHEMA IF NOT EXISTS sbportal;

-- garantir gen_random_uuid (PG >=13)
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS sbportal.users (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  email TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  name TEXT,
  plan TEXT DEFAULT 'mensal',
  credits INTEGER DEFAULT 0,
  active BOOLEAN DEFAULT true,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sbportal.credit_ledger (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID REFERENCES sbportal.users(id) ON DELETE CASCADE,
  delta INTEGER NOT NULL,
  reason TEXT,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sbportal.executions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID REFERENCES sbportal.users(id) ON DELETE CASCADE,
  automation_id TEXT NOT NULL,
  status TEXT DEFAULT 'pending',
  result_summary TEXT,
  credits_used INTEGER DEFAULT 1,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_credit_ledger_user ON sbportal.credit_ledger(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_executions_user ON sbportal.executions(user_id, created_at DESC);

-- catalogo de automacoes (estatico por enquanto, pode virar tabela depois)
-- ID 'danilo-revisional' = primeira automacao disponivel
