# Vendored front-end assets

These files are vendored so the dashboard works without internet access. Nothing is
loaded from a CDN at runtime. Plotly's JS is not vendored here: it is served from the
installed `plotly` package at `/static/plotly.min.js`.

| File | Source | Version | sha256 |
| --- | --- | --- | --- |
| htmx.min.js | https://unpkg.com/htmx.org@2.0.4/dist/htmx.min.js | htmx 2.0.4 | e209dda5c8235479f3166defc7750e1dbcd5a5c1808b7792fc2e6733768fb447 |
| codemirror.min.js | https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.18/codemirror.min.js | CodeMirror 5.65.18 | 5df4d971e24aea483bf8ed5b48e026f3806792436ef29b1248aef7c754d161f9 |
| codemirror.min.css | https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.18/codemirror.min.css | CodeMirror 5.65.18 | 11077112ab6955d29fe41085c62365c7d4a2f00a570c7475e2aec2a8cbc85fc4 |
| sql.min.js | https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.18/mode/sql/sql.min.js | CodeMirror 5.65.18 (sql mode) | 8b2eb6ce3ada53b11cef6e80afb0b290de6a57a3722c08f8efb3d1dc06a80919 |
| editor/editor.js | scripts/editor-bundle (built by build.sh) | monaco-editor 0.52.2 + monaco-yaml 5.5.1 + yaml 2.9.1, bundled with esbuild 0.28.2 | d6f30fd4e26babbe8996c1091ae160a4bbbd0eaabb8a38a3dd90110a710c61e6 |
| editor/editor.css | scripts/editor-bundle (built by build.sh) | monaco-editor 0.52.2 styles + lab-editor.css | afa052096d8b1b36f069f6aa202bbeee4de2006ecbedf158099298a0c52161ea |
| editor/editor.worker.js | scripts/editor-bundle (built by build.sh) | monaco-editor 0.52.2 (editor worker) | 8bb12a240994eae1707dbf81123e04a091c22d755ec5703723e61a9a9145defd |
| editor/yaml.worker.js | scripts/editor-bundle (built by build.sh) | monaco-yaml 5.5.1 (YAML language worker) | a849839238396f67dc182951d956bb003d45e8f6ccf5317e01025698583a0a44 |
| editor/codicon.ttf | monaco-editor/esm/vs/base/browser/ui/codicons/codicon/codicon.ttf | monaco-editor 0.52.2 (codicon font) | 0f1d5219934e96e83b8db162d60b4d8c09b5de1e7d38031cbafe4a3c0f2889c9 |
| editor/THIRD_PARTY_LICENSES.txt | scripts/editor-bundle (built by build.sh, from esbuild metafiles) | Package, version and licence of everything in the editor bundle | fb164ad2bb05c63c2eb8f9aeca4bf7b750f393ae080a9fc5397f3ceee373df62 |
| inter/InterVariable.woff2 | https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip (web/InterVariable.woff2; zip sha256 9883fdd4a49d4fb66bd8177ba6625ef9a64aa45899767dde3d36aa425756b11e) | Inter 4.1 (variable, roman) | 693b77d4f32ee9b8bfc995589b5fad5e99adf2832738661f5402f9978429a8e3 |
| inter/LICENSE.txt | https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip (LICENSE.txt) | Inter 4.1 | 262481e844521b326f5ecd053e59b98c8b2da78c8ee1bdbb6e8174305e54935a |
| lucide/sprite.svg | built by scripts/build_icon_sprite.py from https://registry.npmjs.org/lucide-static/-/lucide-static-1.61.0.tgz (tarball sha256 62773cd2ee411ad2e37c1973d1e4c4b49f9a6c57da6b5d5d0abca08756ba75f1) | lucide-static@1.61.0 | 579eb2a23a25b3891616eef92f3d9aff42e12f0094048de6884cd7e232b7ca3e |
| lucide/LICENSE | https://registry.npmjs.org/lucide-static/-/lucide-static-1.61.0.tgz (package/LICENSE, written by scripts/build_icon_sprite.py) | lucide-static@1.61.0 | b495047bd93a9b06913511076f504daba17d5bbeb3e0650f3bb53a4220329c57 |

Licenses:

- htmx is MIT licensed.
- CodeMirror is MIT licensed.
- monaco-editor and monaco-yaml are MIT licensed. The YAML parser bundled with them (yaml) is
  ISC licensed. The codicon font is licensed CC-BY-4.0 (Microsoft, vscode-codicons).
- `editor/THIRD_PARTY_LICENSES.txt` lists every package in the editor bundle with its version
  and licence, and carries the codicon CC-BY-4.0 attribution.
- Inter is licensed under the SIL Open Font License 1.1. Lucide is ISC licensed.

The `editor/` files are generated, not downloaded: run `scripts/editor-bundle/build.sh`
(Node 20+, network) to rebuild them, then update the sha256 values above. monaco-editor is
pinned to 0.52.2 because monaco-yaml 5.5.1 creates its worker through the
`{label, moduleId, createData}` form of `createWebWorker`, which monaco-editor 0.54 and later (checked 0.54, 0.55 and 0.57)
ignore (the YAML worker is then never loaded and validation silently stops).

To change the icon sprite, edit `ICONS` in `scripts/build_icon_sprite.py`, run
`uv run python scripts/build_icon_sprite.py` (network), then update the `lucide/sprite.svg`
sha256 above.
