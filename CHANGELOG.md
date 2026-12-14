# Changelog

All notable changes to **Agent Channel for KLayout (`agent-for-klayout`)** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), aligned with `plugin/grain.xml` versions.

## [0.4.0] - 2026-12-14

### Added
- **Glass-Box Three-Domain Self-Evolving Memory Engine (`plugin/python/agent_core/memory/`)**:
  - **Three-domain hard isolation (`store.py`, `tech_fingerprint.py`)**: Strictly separates **Global** personal lexicon/preferences, **Tech/PDK** auto-fingerprinted (`dbu` + layer-set Jaccard >= 0.75 or `klayout_tech.json`) process rules, and **Project/GDS** local context so multi-process designers never suffer cross-PDK contamination.
  - **Zero-dependency hybrid retrieval (`index.py`)**: Local stdlib `sqlite3` FTS5 (CJK bigram + intact ASCII/layer tokenizer) + BM25 + RRF + ACE utility weighting + exponential time decay with hard SQL domain filtering; `memory_index.sqlite` is strictly derived and losslessly rebuildable from human-readable JSON/Markdown files.
  - **Rename/Move GDS Resilience**: Stores lightweight structural layout fingerprints (`dbu` + top cells + layer signature) in project metadata to detect moved/renamed GDS files and offer 1-click project memory inheritance.
  - **Asynchronous Post-Turn / Sleep-Time Reflector (`reflector.py`)**: Event-driven, zero-TTFT background learning from explicit directives (`"记住..."`), `ask_user` decisions, `TurnCheckpoint` undo+retry contrast pairs, verified DRC repair loops, and manual canvas edits, guarded by an ephemeral-utterance filter and 4-state bi-temporal lifecycle (`observed -> candidate -> confirmed -> superseded/decayed/discarded`). Strictly offline (zero outbound LLM calls) in `secure` mode.
  - **Canvas Manual-Edit Diff Observer (`diff_observer.py`)**: Metadata-only post-turn snapshot comparison (zero polygon vertex dumps) detecting designer layer swaps, instance moves, and manual refinements between turns.
  - **Declarative Workflow Skill Auto-Distiller**: Proposes reusable Markdown skills (`global/skills/` or `tech/<tech_id>/skills/`) when a composite layout workflow succeeds >= 2 times, auto-discovered by `knowledge/skills.py` (`load_domain_skill`).
- **Glass-Box Memory & Storage Governance UI (`agent_channel/ui/`)**:
  - Timeline **Memory Provenance Chip** (`📎 参考了 N 条你的个人/工艺经验`) with expandable citations and 1-click `停用`.
  - Non-blocking **`MemoryProposalBar`** toast above the composer for 1-click `[✓ 记住] [仅本图] [全局生效] [× 忽略]`, skill distillation confirmation, and moved-GDS memory inheritance.
  - **4-Tab Glass-Box Memory & Data Governance Drawer (`memory_drawer.py`)**: manage `话语与偏好`、`工艺与避坑` (with Tech renaming)、`专属技能`、and `硬盘与隐私治理` (disk size breakdown, `paste/` cleanup, index rebuild, key-free `.zip` export/import excluding `config.json`, and 1-click confidentiality purge).
- **L0 KV-Cache Preservation**: Personalized memories are dynamically injected in `<personalized_memory>` after `<workspace_context>`, keeping L0 `SYSTEM_PROMPT` 100% byte-identical across turns.

## [0.3.0] - 2026-12-07

### Added
- **Autonomous Vertical KLayout Agent Core (`plugin/python/agent_core/`)**:
  - Single high-autonomy ReAct harness (`harness.py`) with `update_plan` live checklists, `ask_user` structured design clarification cards, and per-turn `TurnCheckpoint` rollback tracking.
  - True token-by-token SSE streaming providers (`providers/openai_compat.py`, `providers/ollama.py`) with DeepSeek Interleaved Thinking support (`reasoning_content` preserved in-turn, stripped across turns) and cooperative cancellation (`session/cancel`) without killing subprocesses.
  - Prefix-cache-stable `ContextEngine` with byte-stable L0 system prompt (Senior KLayout Layout Designer 8 Tenets), dynamic `<workspace_context>` injection, L1 tool-result clearing, and L2 rolling compaction.
  - Deterministic grid-snapped parametric geometry engine (`draw_parametric`: `pad_array`, `guard_ring`, `via_array`, `alignment_mark`, `meander`, `taper`, `interdigitated`, `bus_route`, `regular_polygon`) with optional Cell-First encapsulation.
  - Zero-I/O AST-whitelisted pure-math geometry calculator (`geometry_compute`) blocking imports, dunders, and unauthorized calls statically.
  - Full `klink 0.7.0` vertical toolset: `cell_manage`, `draw_shapes`, `place_instance`, `place_pcell` (with `convert_to_static`), `geometry_boolean`, `edit_modify`, `port_anchor_mark`, `region_occupancy`, `layout_verify`, `drc_run`, `view_navigate`, `view_screenshot`, `layer_display`, `history_undo_redo`, `save_layout`.
  - Pluggable progressive-disclosure domain skills (`ic_analog_teg`, `silicon_photonics`, `mems_nanodevice`) plus auto-discovery of project/global tech profiles (`klayout_tech.json`, `.klayout-agent/skills/*.md`).
  - Action-aware safety guardrails (`destructive` delete and `persist` save operations are never bypassed by `allow-turn`).
- **Modular Responsive Qt Dock UI (`plugin/python/agent_channel/ui/`)**:
  - Split monolithic dock into `theme.py`, `markdown.py`, `timeline.py`, `composer.py`, and `dock.py`.
  - Responsive viewport-clamped `_ResponsiveScrollArea` with live resize reflow, soft-break Markdown tables/code blocks, auto-collapsing thought timers, read-only tool-group accordions, canvas-linked amber highlight approval cards, redesigned multi-line `AskUserCard`, native `Qt.Popup` pickers (dismiss on outside click/Esc), focus-aware placeholder, and `pya`-safe `Enter` send / `Shift+Enter` newline / `Ctrl+V` paste.
  - Real-time canvas file, active cell, and multi-window `klink` port synchronization (`session/sync_context`).
- **Unified MCP Export (`klink_mcp.py`)**: Dynamically exports 23 vertical tools from the shared `ToolRegistry`.
- **Documentation & Testing**:
  - Full white-box + live KLayout black-box test report (`docs/test-report-v3-20261207.md`).
  - Step-by-step annotated visual installation guide (`docs/install-guide.md`, `docs/install-guide/*.png`, and Word `.docx`).

### Changed
- Strict sidecar-only privacy filtering for generic/unorganized directories (`Downloads`, `Desktop`, etc.) and global sensitive-file denylist in `project_files.py`.
- Removed obsolete `v2` rigid state machine (`job_card.py`, `aci.py`, `craft.py`, `layout_check.py`, `playbook.py`, `stub_acp.py`, `memory_store.py`).

## [0.2.1] - 2026-12-06
- Bound each KLayout sidebar to its owning window's `klink` TCP port (`8765+`) and added full-local autonomous access mode.

## [0.1.26] - 2026-12-02
- Initial KLayout Agent Channel dock with ACP stdio client, DeepSeek/Ollama backends, three access modes, and klink 0.7.0 integration.
