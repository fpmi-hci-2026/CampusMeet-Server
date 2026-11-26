#!/usr/bin/env bash
# Lab 8: verify the MCP server with the official MCP Inspector (CLI mode).
# Usage: bash scripts/inspector_check.sh [output-file]
# Requires Node.js 20+ (npx) and Python with requirements installed.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="${1:-evidence/mcp-inspector-lab8.txt}"
PY="${PYTHON:-python3}"
DB="$(mktemp -d)/inspector.db"
export CAMPUSMEET_DB="$DB" CAMPUSMEET_JWT_SECRET="${CAMPUSMEET_JWT_SECRET:-inspector-check-secret-0123456789abcdef}"
inspect() {
  echo "### npx @modelcontextprotocol/inspector --cli $PY -m campusmeet.mcp_server --token demo-artem $*"
  npx -y @modelcontextprotocol/inspector --cli "$PY" -m campusmeet.mcp_server --token demo-artem "$@" 2>/dev/null
  echo
}
{
  echo "# MCP Inspector CLI session — $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "### tools/list (summary)"
  npx -y @modelcontextprotocol/inspector --cli "$PY" -m campusmeet.mcp_server --token demo-artem --method tools/list 2>/dev/null \
    | "$PY" -c "import json,sys; d=json.load(sys.stdin); print('tools:', len(d['tools'])); [print(' -', t['name'], '—', t['description']) for t in d['tools']]"
  echo
  inspect --method resources/list
  inspect --method prompts/list
  inspect --method tools/call --tool-name list_events --tool-arg query=хакатон
  inspect --method tools/call --tool-name get_event_schedule --tool-arg event_id=ev-ux-workshop-2026
  inspect --method tools/call --tool-name register_for_event --tool-arg event_id=ev-mobile-lecture-2027 --tool-arg join_waitlist=true --tool-arg idempotency_key=inspector-1
  inspect --method tools/call --tool-name list_my_tickets
  inspect --method resources/read --uri policy://ticket-cancellation
} > "$OUT"
echo "Saved $OUT"
