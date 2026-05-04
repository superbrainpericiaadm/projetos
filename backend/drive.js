// Google Drive integration via service account.
// Por enquanto, se o JSON do service account nao estiver presente, retorna mock
// pra permitir testar o fluxo end-to-end no portal antes do Chefe criar o
// projeto no Google Cloud Console.
'use strict';

const fs = require('fs');
const path = require('path');

const SA_JSON_PATH = path.join(__dirname, 'service-account.json');
const SA_EMAIL_PATH = path.join(__dirname, 'service-account-email.txt');

let _drive = null;
let _saEmailCache = null;

function getServiceAccountEmail() {
  if (_saEmailCache) return _saEmailCache;
  try {
    const raw = fs.readFileSync(SA_EMAIL_PATH, 'utf8').trim();
    if (raw) {
      _saEmailCache = raw;
      return raw;
    }
  } catch {}
  // tenta extrair do JSON real se existir
  try {
    const j = JSON.parse(fs.readFileSync(SA_JSON_PATH, 'utf8'));
    if (j && j.client_email) {
      _saEmailCache = j.client_email;
      return j.client_email;
    }
  } catch {}
  _saEmailCache = 'superbrain-drive@superbrain-pericial.iam.gserviceaccount.com';
  return _saEmailCache;
}

function isRealCredentialsAvailable() {
  try {
    const j = JSON.parse(fs.readFileSync(SA_JSON_PATH, 'utf8'));
    return !!(j && j.private_key && j.client_email);
  } catch {
    return false;
  }
}

async function getDriveClient() {
  if (_drive) return _drive;
  if (!isRealCredentialsAvailable()) return null;
  const { google } = require('googleapis');
  const auth = new google.auth.GoogleAuth({
    keyFile: SA_JSON_PATH,
    scopes: ['https://www.googleapis.com/auth/drive.readonly'],
  });
  _drive = google.drive({ version: 'v3', auth });
  return _drive;
}

// Aceita ID puro ou link completo do Drive
function extractFolderId(input) {
  if (!input) return null;
  const s = String(input).trim();
  const m = s.match(/\/folders\/([a-zA-Z0-9_-]+)/);
  if (m) return m[1];
  if (/^[a-zA-Z0-9_-]{10,}$/.test(s)) return s;
  return null;
}

async function listFolderFiles(folderId) {
  const drive = await getDriveClient();
  if (!drive) {
    // Mock: retorna estrutura compativel pra portal nao quebrar.
    return {
      mock: true,
      folderId,
      files: [
        {
          id: 'mock-1',
          name: '[MOCK] contrato-financiamento.pdf',
          mimeType: 'application/pdf',
          modifiedTime: new Date().toISOString(),
        },
        {
          id: 'mock-2',
          name: '[MOCK] extrato-banco.pdf',
          mimeType: 'application/pdf',
          modifiedTime: new Date().toISOString(),
        },
      ],
    };
  }
  const res = await drive.files.list({
    q: `'${folderId}' in parents and trashed = false`,
    fields: 'files(id, name, mimeType, modifiedTime, size)',
    pageSize: 100,
  });
  return {
    mock: false,
    folderId,
    files: res.data.files || [],
  };
}

module.exports = {
  getServiceAccountEmail,
  isRealCredentialsAvailable,
  extractFolderId,
  listFolderFiles,
};
