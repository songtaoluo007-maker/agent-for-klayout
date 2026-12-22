# Changelog

All notable changes to **Agent Channel for KLayout (`agent-for-klayout`)** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), aligned with `plugin/grain.xml` versions.

## [0.5.0] - 2026-12-21

### Fixed
- **Critical `drc_run` Silent False-Pass Bug (`tools/verify.py`)**: Always injects a managed temporary `output_rdb` path and rewrites 1-arg `report("title")` (or missing `report`) to `report("title", $output_rdb)` so KLayout reliably writes `.lyrdb`. Ruby execution `exception` responses now fail explicitly instead of silently returning `0 violations`.
- **`.lyp` Group-Header Isolation & Markdown Inline-Code Rendering (`tech_ingest.py`, `vision_critic.py`, `ui/markdown.py`)**: Filters `-1/-1` `.lyp` virtual group header nodes from parsed physical layer maps while preserving `-1/-1` during `layer.set_visible(..., exclusive=True)` so grouped `.lyp` layers remain visible in isolated screenshots; fixed `_soft_break_token` chopping `\x00CODE1\x00` placeholders inside long Chinese prose.

### Added
- **Zero-Dependency `.lyrdb` XML Parser, Spatial Clustering & Interactive DRC Card (`tools/rdb_parser.py`, `events.py`, `ui/timeline.py`)**:
  - Parses KLayout ReportDatabase XML including both symmetric (`|`) and asymmetric (`/` for `enclosing`/`separation`/`overlap`) `edge-pair`, `polygon`, `box`, and `edge` markers, computes exact Euclidean separation, deficit (`deficit_um`), and unit normal vectors (`normal_vec`), and spatially clusters adjacent violations into bounded `RepairCluster` objects with crimson canvas highlighting.
  - Emits `drc_clusters` events on unclipped violation runs and renders an interactive responsive **DRC Violation Cluster Card (`#drcClusterCard`)** in the timeline with per-cluster **「定位」** (`session/focus_bbox`) buttons and a primary **「一键尝试自动修复」** trigger.
- **Automatic `.lyp` / `.lyt` / `.drc` Tech Ingestion (`knowledge/tech_ingest.py`, `tools/observe.py`)**:
  - Deterministically parses `.lyp` XML (recursive `<group-members>` and `@1` suffix cleanup), `.lyt` technology metadata (auto-naming Tech profiles such as `V5LiveDemoTech`), live KLayout `layer.display_list`, whitelisted project tech subdirectories (`tech`/`technology`/`pdk`/`drc`/`rules`/`klayout`/`lyp`/`layermap`/`layers` up to depth 2, strictly excluding generic/unorganized dirs like `Downloads`/`Desktop`), optional global `~/KLayout/tech/<name>`, and conservative literal rules from `.drc`/`.lydrc` scripts (honestly tracking dynamic Ruby loops in `dynamic_unparsed_count` without guessing PDK values).
  - Builds a `klink.process_stack.StackSpec`-compatible `TechStackProfile`, persists it in the v4.0 `Tech` memory domain (`tech/<tech_id>/tech_ingest.json`), injects compact summaries into `<workspace_context>`, and enables physical layer name resolution (e.g., `M1`, `VIA1`) across tools.
  - Added `tech_inspect` tool, `memory/rescan_tech` ACP RPC, and `.lyp/.drc` rescan button + summary card in the Memory Drawer Tech tab.
- **Zero-Reinvention Intent-Driven Routing & Selection Port Extraction (`tools/route.py`)**:
  - Added `port_anchor_manage` (`mark_ports` via `port.mark_many`, **`mark_ports_from_selection`** auto-extracting inward edge ports from currently selected pads, `list_ports`, `unmark_ports`, `mark_anchor`, `list_anchors`, `measure_gap` via `annotation.measure`, plus merged `add_ruler`/`list_rulers`/`clear_rulers`) with action-aware risk tiers, and hid deprecated duplicate `port_anchor_mark` from the LLM schema via `ToolDef.llm_exposed=False`.
  - Added `route_auto` orchestrating installed `klink.routing` backends (`obstacle_avoid` via `tapered_hybrid`/`damped`/`tapered_polygon`, `fanout_bundle` via `gdsfactory` or upgraded **strictly non-crossing river-routing + exclusive half-gap multi-pleat accordion length-matching** fallback achieving `max_skew = 0.002 µm` on 4-trace fanout, `steiner`, `global_channel`, and `multilayer_via` with strict PDK-honest layer validation) plus nested `groups[i]` post-route collision/overlap auditing.
- **Local `clip()` DRC, Clean In-Place Box Replacement & Sub-Cell Protection (`tools/verify.py`, `tools/drc_repair.py`)**:
  - Added `clip_bbox_um` / `clip_pad_um` to `drc_run` injecting native KLayout `clip(l.um, b.um, r.um, t.um)` for fast regional checks, and `local_clip="auto" | True | False` to `drc_apply_fix` with apples-to-apples local pre/post comparison without overwriting full `ctx.last_drc_code`.
  - Added `drc_repair_plan` & `drc_apply_fix` (DRC-Aid / EvoDRC paradigm): deterministically generates 2–4 grid-snapped discrete edit candidates (`min_space`/`separation` via nearest-neighbor `_bbox_distance`, `min_width` & `enclosure` via clean **in-place box replacement** verified with `shape.delete(dry_run=True)` and `-normal_vec` outward extension, `min_area`) honoring `frozen_cells`, `frozen_layers`, and **Cell-First sub-cell hierarchy protection** (refusing top-level patches when violations originate inside child instances).
  - Performs immediate DRC re-verification with automatic `edit.undo` rollback, full `copy.deepcopy` restoration of `last_drc_report`, stale highlight clearing on convergence, anti-cycle blacklisting, and `drc_events` wiring into v4.0 Reflector.
- **Hybrid Neuro-Symbolic Vision Critic & `display_panel` Skill (`tools/vision_critic.py`, `agent_channel/backends.py`, `knowledge/skills.py`)**:
  - Added `visual_inspect`: temporarily isolates 2–4 target layers (`try...finally` guaranteed restoration), overlays Set-of-Mark `A1–D4` grid, bottom-right micron viewport bar (unobstructing KLayout's bottom-left scale bar), highlight frames, and dynamically sized top-right layer legend locally via Pillow.
  - Added dynamic `list_vision_critic_profiles()` filtering out text-only models and labeling local loopback vs cloud profiles; enforces strict `secure` mode isolation (blocks cloud vision models, allows local loopback Ollama/VLM only, and strips `image_data_url` from the main LLM transcript).
  - Added `display_panel` built-in vertical skill (GOA / Fanout / FPC Bonding / Pixel Array workflows), illustrated release notes (`docs/release-notes-v5.md`), updated registry (35 registered / 34 LLM-exposed / 29 MCP tools, `klink_mcp.py` v0.5.0), and comprehensive v5.0 unit/integration tests (`tests/test_v5_tech_route_drc_vision.py`, 91 total tests passing).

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
