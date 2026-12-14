#!/bin/bash
# SessionStart hook: installs what `uv run ruff`, `uv run ty` and `uv run pytest`
# need in Claude Code cloud sessions. Does nothing on local machines.
set -euo pipefail

if [ "${CLAUDE_CODE_REMOTE:-}" != "true" ]; then
  exit 0
fi

cd "${CLAUDE_PROJECT_DIR:-.}"

export PATH="$HOME/.local/bin:$PATH"
if [ -n "${CLAUDE_ENV_FILE:-}" ]; then
  echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$CLAUDE_ENV_FILE"
fi

# uv: install it if missing or older than [tool.uv] required-version in pyproject.toml.
# The installer comes from uv's GitHub releases (astral.sh is not reachable from cloud sessions).
# Only lines between the [tool.uv] header (spaced or quoted forms such as [ tool."uv" ]
# included) and the next table header are searched, so [tool.ruff] required-version is not read.
ws='[[:space:]]*'
uv_table="^$ws\[$ws\"\{0,1\}tool\"\{0,1\}$ws\.$ws\"\{0,1\}uv\"\{0,1\}$ws\]"
uv_key="^${ws}required-version$ws=$ws\">=$ws\([0-9][0-9.]*\)\".*"
uv_min="$(sed -n "/$uv_table/,/^$ws\[/ s/$uv_key/\1/p" pyproject.toml)"
if [ -z "$uv_min" ]; then
  echo "session-start: cannot parse [tool.uv] required-version in pyproject.toml" >&2
  exit 1
fi
uv_have="$(uv --version 2>/dev/null | cut -d' ' -f2 || true)"
if [ -z "$uv_have" ] || [ "$(printf '%s\n%s\n' "$uv_min" "$uv_have" | sort -V | head -n1)" != "$uv_min" ]; then
  curl -LsSf https://github.com/astral-sh/uv/releases/latest/download/uv-installer.sh | env UV_NO_MODIFY_PATH=1 sh
fi

# Python from .python-version; a no-op when that interpreter is already installed.
uv python install

# Sync the project and its dev group (pytest, ruff, ty) into .venv only if a listed
# file has changed since the last successful sync.
hashes=.venv/.session-start.sha256
if ! sha256sum --check --status "$hashes" 2>/dev/null; then
  # Delete the old hashes first, so a failed sync runs again next time
  rm -f "$hashes" "$hashes.tmp"

  uv sync

  # Write to a temp file and rename, so a failed hash leaves no partial manifest
  sha256sum .claude/hooks/session-start.sh pyproject.toml uv.lock .python-version > "$hashes.tmp"
  mv "$hashes.tmp" "$hashes"
fi
