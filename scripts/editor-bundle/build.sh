#!/usr/bin/env bash
# Rebuild the vendored editor bundle. Maintainer-only: needs Node 20+ and network for
# `npm ci`. The output is committed; CI rebuilds it (job check:editor-bundle) and diffs it
# against the commit, so rerun this and commit the result after any source or lockfile edit.
# The test suite and the wheel build never run this.
set -euo pipefail
cd "$(dirname "$0")"
out=../../fabricgym_studio/static/vendor/editor
meta=$(mktemp -d)
trap 'rm -rf "$meta"' EXIT
npm ci --no-audit --no-fund
# findPaths and the picker's edit (paths.test.mjs): no browser needed.
node --test .
rm -rf "$out"
mkdir -p "$out"
# editor.js + editor.css (Monaco's CSS and our own); the codicon font lands beside them.
npx esbuild entry.js --bundle --minify --format=iife --target=es2022 \
  --outfile="$out/editor.js" --loader:.ttf=file --asset-names='[name]' --metafile="$meta/editor.json"
# The two web workers, each a standalone script fetched from /static/vendor/editor/.
npx esbuild node_modules/monaco-editor/esm/vs/editor/editor.worker.js --bundle --minify \
  --format=iife --target=es2022 --outfile="$out/editor.worker.js" --metafile="$meta/editor-worker.json"
npx esbuild node_modules/monaco-yaml/yaml.worker.js --bundle --minify \
  --format=iife --target=es2022 --outfile="$out/yaml.worker.js" --metafile="$meta/yaml-worker.json"
node licenses.mjs "$meta"/*.json > "$out/THIRD_PARTY_LICENSES.txt"
# Paste these into ../../fabricgym_studio/static/vendor/VERSIONS.md.
(cd "$out" && shasum -a 256 *)
