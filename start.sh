#!/bin/bash
# Inicia o backend do SuperBrain Portal
set -euo pipefail
cd "$(dirname "$0")/backend"
if [ ! -d node_modules ]; then
  npm install --omit=dev
fi
exec node server.js
