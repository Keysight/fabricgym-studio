# Default: list recipes (avoids accidentally invoking dev-link)
default:
    @just --list

# Install dev dependencies. --inexact keeps plugins added with `plugins add`.
setup:
    uv sync --inexact

# Ruff lint
lint *args='':
    uv run ruff check fabricgym_studio/ tests/ scripts/ {{ args }}

# Ruff lint with autofix
lint-fix:
    uv run ruff check --fix fabricgym_studio/ tests/ scripts/

# Ruff format
fmt:
    uv run ruff format fabricgym_studio/ tests/ scripts/

# Ruff format check (no writes)
fmt-check:
    uv run ruff format --check fabricgym_studio/ tests/ scripts/

# Type-check with mypy.
typecheck:
    uv run mypy fabricgym_studio scripts

# Unit tests, after the editor bundle's node tests. CI also sets
# FABRICGYM_TEST_FORBID_SKIPS=1 (tests/_skip_gate.py).
test *args='': test-js
    uv run pytest tests/ --cov=fabricgym_studio --cov-branch --cov-report=term-missing:skip-covered --cov-fail-under=90 {{ args }}

# The editor bundle's node tests (scripts/editor-bundle/*.test.mjs). Locally, without node or
# the bundle's node_modules (`npm ci` in scripts/editor-bundle) it skips, saying so; in CI
# (CI set) that is a failure: the tests did not run.
test-js:
    @if ! command -v node >/dev/null 2>&1; then \
        if [ -n "$CI" ]; then echo "test-js: node is not installed (Node 20+ runs scripts/editor-bundle/*.test.mjs)" >&2; exit 1; fi; \
        echo "test-js: skipped: node is not installed (Node 20+ runs scripts/editor-bundle/*.test.mjs)"; \
    elif [ ! -d scripts/editor-bundle/node_modules ]; then \
        if [ -n "$CI" ]; then echo "test-js: no scripts/editor-bundle/node_modules; run 'npm ci' there first" >&2; exit 1; fi; \
        echo "test-js: skipped: no scripts/editor-bundle/node_modules; run 'npm ci' there first"; \
    else \
        node --test scripts/editor-bundle/*.test.mjs; \
    fi

# Fail loudly if pyproject.toml is in dev-link mode (committing this state
# would yank fabricgym's editable install in anyone else's venv).
check-dev-state:
    @if grep -q '^fabricgym = { path = ' pyproject.toml; then \
        echo "ERROR: pyproject.toml is in dev-link mode (fabricgym resolves from sibling path)."; \
        echo "       Run 'just unlink' before committing."; \
        exit 1; \
    fi

# Lint + format-check + tests + dev-state assertion
check: lint fmt-check test check-dev-state

# Rewrite [tool.uv.sources].fabricgym to resolve from ../fabricgym (sibling
# editable) so local edits to fabricgym take effect immediately and cross-repo
# `uv pip install -e ../fabricgym-studio` from a fabricgym venv doesn't yank
# the editable fabricgym. Reverse with `just unlink` before committing.
dev-link:
    python3 scripts/_toggle_source.py dev
    uv sync --inexact

# Back to the committed form: FabricGym from PyPI.
unlink:
    python3 scripts/_toggle_source.py release
    uv sync --inexact
