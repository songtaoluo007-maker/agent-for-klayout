# Contributing to Agent Channel for KLayout

Thank you for your interest in contributing to **agent-for-klayout**!

## Development Setup

1. **Prerequisites**:
   - KLayout `0.28+` (tested on `0.30.13`) launched in edit mode (`-e`)
   - System Python `3.10+` (tested on `3.12`)
   - `klayout-klink` (`python -m pip install klayout-klink && klink plugin install`)
2. **Link the plugin locally** (Windows PowerShell):
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```
   This creates an NTFS junction from `%USERPROFILE%\KLayout\salt\agent_for_klayout` to `./plugin`, so edits take effect immediately on KLayout restart.

## Running Tests

Always run both syntax compilation and the full pytest suite before opening a PR:

```bash
python -m compileall -q plugin/python
python -m pytest tests -v
```

## Architecture Boundaries (Non-Negotiable)

Please respect these core engineering invariants in all contributions:

1. **Process Isolation**: Never run LLM HTTP streaming or heavy inference inside KLayout's GUI thread (`plugin/python/agent_channel/` runs in KLayout's embedded Python; `plugin/python/agent_core/` runs in a separate system Python subprocess over ACP stdio).
2. **No Arbitrary Execution**: Never expose `exec.python`, shell/PowerShell execution, or arbitrary file-write tools to the LLM or MCP server.
3. **Reversible by Default**: All layout mutations must go through `klink` undoable transactions; never auto-save or overwrite a GDS/OAS file on disk unless the user explicitly requests `save_layout`.
4. **No Secrets in Git**: Never commit API keys, tokens, `config.json`, or proprietary foundry PDK rules.
5. **Qt5 / Qt6 `pya` Compatibility**: In KLayout's `pya` bindings, Qt getters (`modifiers`, `viewport`, `verticalScrollBar`, `isVisible`) may be properties or callables depending on KLayout version. Always use `qt_get()` and `qt_enum()` from `agent_channel/ui/theme.py`, and always scope container QSS to `QFrame#<objectName>` so child `QLabel`s never inherit borders.

## Pull Request Checklist

- [ ] `python -m compileall -q plugin/python` passes with 0 errors
- [ ] `python -m pytest tests -v` passes with 0 failures
- [ ] New tools declare explicit `risk` tiers (`read`/`view`/`mutate`/`destructive`/`persist`/`external`) and return dual-channel outputs (compact JSON for the model + concise summary for the UI)
- [ ] Updated docs (`README.md` / `docs/`) if user-facing behavior changed
