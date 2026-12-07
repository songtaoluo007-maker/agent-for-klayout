# Security Policy

## Security & Privacy Architecture

`agent-for-klayout` is designed for semiconductor, photonics, and MEMS layout engineers working with sensitive GDSII/OASIS designs:

- **No Arbitrary Code / Shell Execution**: The agent runtime and MCP server never expose `exec.python`, shell commands, or arbitrary filesystem writes. Geometry computation runs inside an AST-whitelisted, zero-I/O pure-math sandbox (`geometry_compute`).
- **Local-Only Credentials**: API keys are never stored in this repository or in `plugin/grain.xml`. Custom OpenAI-compatible keys are saved strictly to the user's local `%USERPROFILE%\KLayout\agent_channel\config.json` (or read from environment variables / OS credential storage).
- **No Unrequested Disk Overwrites**: All drawing operations modify only the in-memory KLayout canvas as undoable transactions. Saving to disk (`save_layout`) and destructive deletions (`cell_manage(delete)`, `edit_modify(delete_*)`) are gated under explicit `persist` / `destructive` risk tiers and cannot be bypassed by `allow-turn`.
- **Three Access Modes**:
  - `approve` (default): Canvas amber highlight preview + explicit confirmation before writes.
  - `local`: Autonomous execution for trusted local sessions.
  - `secure`: Blocks all outbound web search and viewport screenshot egress.
- **Project Sandbox & Generic Folder Privacy**: `project_read` never reads GDS/OAS binary bytes or polygon dumps, strictly rejects path traversal (`..`), blocks sensitive filenames (`.env*`, `*secret*`, `*recovery*`, `*password*`, `*api_key*`, `*.pem`, `*.key`, `desktop.ini`), and switches to sidecar-only filtering inside generic user directories (`Downloads`, `Desktop`, `Documents`, etc.).

## Reporting a Vulnerability

If you discover a security or privacy issue, please **do not** open a public issue containing exploit details or sensitive layout data. Report it privately via GitHub Security Advisories or contact the repository maintainer directly.
