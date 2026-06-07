#!/usr/bin/env bash

# ------------------------------------------------------------
# run_project.sh - One‑command script to launch the Smart Job Matcher
# ------------------------------------------------------------
# Prerequisites:
#   • Homebrew PostgreSQL, Redis, Python 3.12+, Node.js, and npm
#   • pgvector is installed automatically with Homebrew when possible
# ------------------------------------------------------------

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Prefer Homebrew tools in non-interactive shells.
export PATH="/opt/homebrew/bin:/opt/homebrew/opt/node/bin:$PATH"

# Helper to print highlighted messages
info() { echo -e "\033[1;34m[INFO]\033[0m $*"; }
error() { echo -e "\033[1;31m[ERROR]\033[0m $*" >&2; }

port_in_use() {
  lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
}

wait_for_command() {
  local description="$1"
  local attempts="$2"
  shift 2

  for _ in $(seq 1 "$attempts"); do
    if "$@" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done

  error "Timed out waiting for $description."
  return 1
}

find_postgres_formula() {
  if ! command -v brew >/dev/null 2>&1; then
    return 1
  fi

  for formula in postgresql@18 postgresql@17 postgresql@16 postgresql@15 postgresql@14 postgresql; do
    if brew list --formula "$formula" >/dev/null 2>&1; then
      echo "$formula"
      return 0
    fi
  done

  return 1
}

POSTGRES_STARTED_BY_SCRIPT=0
REDIS_STARTED_BY_SCRIPT=0
FRONTEND_PID=""

# ------------------------------------------------------------
# Load environment variables (if .env exists)
# ------------------------------------------------------------
if [[ -f .env ]]; then
  info "Loading environment variables from .env"
  # Export variables without affecting current shell's environment
  set -a
  source .env
  set +a
else
  info ".env file not found – proceeding with defaults"
fi

# This script runs locally, not inside Docker. If .env was copied from the
# Docker defaults, translate service hostnames to local loopback hosts.
export DATABASE_URL="${DATABASE_URL:-postgresql+asyncpg://postgres:postgres@localhost:5432/postgres}"
export REDIS_URL="${REDIS_URL:-redis://localhost:6379/0}"
DATABASE_URL="${DATABASE_URL/@db:/@localhost:}"
REDIS_URL="${REDIS_URL/redis:6379/localhost:6379}"
export DATABASE_URL REDIS_URL

POSTGRES_HOST="${POSTGRES_HOST:-localhost}"
POSTGRES_PORT="${POSTGRES_PORT:-5432}"
POSTGRES_USER="${POSTGRES_USER:-postgres}"
REDIS_HOST="${REDIS_HOST:-localhost}"
REDIS_PORT="${REDIS_PORT:-6379}"

# ------------------------------------------------------------
# Start and verify PostgreSQL
# ------------------------------------------------------------
if ! command -v pg_isready >/dev/null 2>&1; then
  error "pg_isready is not installed. Install PostgreSQL locally first."
  exit 1
fi

info "Checking PostgreSQL readiness..."
if ! pg_isready -h "$POSTGRES_HOST" -p "$POSTGRES_PORT" -U "$POSTGRES_USER" >/dev/null 2>&1; then
  info "PostgreSQL is not running. Starting local PostgreSQL..."

  POSTGRES_FORMULA="$(find_postgres_formula || true)"
  if [[ -n "$POSTGRES_FORMULA" ]]; then
    brew services start "$POSTGRES_FORMULA" >/dev/null
    POSTGRES_STARTED_BY_SCRIPT=1
  else
    error "No Homebrew PostgreSQL formula found. Install one, for example: brew install postgresql@18"
    exit 1
  fi
fi

wait_for_command "PostgreSQL" 30 pg_isready -h "$POSTGRES_HOST" -p "$POSTGRES_PORT" -U "$POSTGRES_USER"

if ! command -v psql >/dev/null 2>&1; then
  error "psql is not installed. Install PostgreSQL locally first."
  exit 1
fi

info "Ensuring pgvector extension is available..."
PSQL_DATABASE_URL="${DATABASE_URL/postgresql+asyncpg:/postgresql:}"
if ! psql "$PSQL_DATABASE_URL" -tAc "select 1 from pg_available_extensions where name='vector';" | grep -q 1; then
  if command -v brew >/dev/null 2>&1; then
    info "pgvector is not installed. Installing pgvector with Homebrew..."
    brew install pgvector
    POSTGRES_FORMULA="${POSTGRES_FORMULA:-$(find_postgres_formula || true)}"
    if [[ -n "$POSTGRES_FORMULA" ]]; then
      brew services restart "$POSTGRES_FORMULA" >/dev/null
      POSTGRES_STARTED_BY_SCRIPT=1
      wait_for_command "PostgreSQL after pgvector install" 30 pg_isready -h "$POSTGRES_HOST" -p "$POSTGRES_PORT" -U "$POSTGRES_USER"
    fi
  fi
fi

info "Ensuring pgvector extension is enabled..."
psql "$PSQL_DATABASE_URL" -v ON_ERROR_STOP=1 -q -c "CREATE EXTENSION IF NOT EXISTS vector;" || {
  error "Could not enable pgvector. Install it locally first, e.g. 'brew install pgvector', then restart PostgreSQL."
  exit 1
}

# ------------------------------------------------------------
# Start and verify Redis
# ------------------------------------------------------------
if ! command -v redis-cli >/dev/null 2>&1; then
  error "redis-cli is not installed. Install Redis locally first."
  exit 1
fi

info "Pinging Redis..."
if ! redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" ping 2>/dev/null | grep -q PONG; then
  info "Redis is not running. Starting local Redis..."

  if command -v brew >/dev/null 2>&1 && brew list --formula redis >/dev/null 2>&1; then
    brew services start redis >/dev/null
    REDIS_STARTED_BY_SCRIPT=1
  elif command -v redis-server >/dev/null 2>&1; then
    redis-server --daemonize yes
    REDIS_STARTED_BY_SCRIPT=1
  else
    error "Redis is not installed. Install it locally first, for example: brew install redis"
    exit 1
  fi
fi

wait_for_command "Redis" 30 bash -c "redis-cli -h '$REDIS_HOST' -p '$REDIS_PORT' ping | grep -q PONG"

# ------------------------------------------------------------
# Install Python dependencies (once per environment)
# ------------------------------------------------------------
if [[ ! -d venv ]]; then
  info "Creating virtual environment and installing Python deps..."
  python3 -m venv venv
  source venv/bin/activate
  pip install --upgrade pip
  pip install -r backend/requirements.txt
else
  info "Activating existing virtual environment"
  source venv/bin/activate
fi
info "Ensuring Python dependencies are installed..."
pip install -q -r backend/requirements.txt

# ------------------------------------------------------------
# Install Frontend dependencies (once per repo)
# ------------------------------------------------------------
if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  error "Node.js and npm are required. Install them locally first, for example: brew install node"
  exit 1
fi

NODE_VERSION="$(node -p "process.versions.node")"
NODE_MAJOR="${NODE_VERSION%%.*}"
if (( NODE_MAJOR < 20 )); then
  error "Node.js $NODE_VERSION is too old for Vite. Install Node.js 20.19+ or 22.12+."
  exit 1
fi

if [[ ! -d frontend/node_modules ]]; then
  info "Installing frontend NPM packages..."
  (cd frontend && npm install)
fi

# ------------------------------------------------------------
# Start backend (Uvicorn) in background
# ------------------------------------------------------------
info "Launching FastAPI backend..."
# Use uvicorn directly; the app instance is named `app` in backend/main.py
# Redirect logs to a file for later inspection.
export PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}"
if port_in_use "${PORT:-8000}"; then
  error "Port ${PORT:-8000} is already in use. Stop the existing backend or set PORT to another value."
  exit 1
fi
uvicorn backend.main:app \
  --host 0.0.0.0 \
  --port ${PORT:-8000} \
  > backend.log 2>&1 &
BACKEND_PID=$!
info "Backend PID: $BACKEND_PID"

# ------------------------------------------------------------
# Start frontend (Vite) in background
# ------------------------------------------------------------
info "Launching React frontend..."
if port_in_use 5173; then
  info "Frontend port 5173 is already in use; assuming Vite is already running."
  FRONTEND_PID=""
else
  (cd frontend && npm run dev -- --host 127.0.0.1 > ../frontend.log 2>&1) &
  FRONTEND_PID=$!
  info "Frontend PID: $FRONTEND_PID"
fi

# ------------------------------------------------------------
# Graceful shutdown handler (Ctrl+C)
# ------------------------------------------------------------
cleanup() {
  info "Shutting down backend${FRONTEND_PID:+ and frontend}"
  kill "$BACKEND_PID" 2>/dev/null || true
  if [[ -n "$FRONTEND_PID" ]]; then
    kill "$FRONTEND_PID" 2>/dev/null || true
    wait "$FRONTEND_PID" 2>/dev/null || true
  fi
  wait "$BACKEND_PID" 2>/dev/null || true
  if [[ "$REDIS_STARTED_BY_SCRIPT" == "1" ]]; then
    info "Stopping Redis started by this script..."
    if command -v brew >/dev/null 2>&1 && brew list --formula redis >/dev/null 2>&1; then
      brew services stop redis >/dev/null || true
    else
      redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" shutdown >/dev/null 2>&1 || true
    fi
  fi
  if [[ "$POSTGRES_STARTED_BY_SCRIPT" == "1" ]]; then
    info "Stopping PostgreSQL started by this script..."
    POSTGRES_FORMULA="${POSTGRES_FORMULA:-$(find_postgres_formula || true)}"
    if [[ -n "$POSTGRES_FORMULA" ]]; then
      brew services stop "$POSTGRES_FORMULA" >/dev/null || true
    fi
  fi
  info "All processes stopped."
  exit 0
}
trap cleanup SIGINT SIGTERM

# ------------------------------------------------------------
# Keep script running until user aborts
# ------------------------------------------------------------
info "Project is running. Backend: http://localhost:${PORT:-8000}
Frontend: http://localhost:5173 (or the URL shown by Vite)"
info "Press Ctrl+C to stop."
# Wait indefinitely – the trap will handle termination.
while true; do sleep 86400; done
