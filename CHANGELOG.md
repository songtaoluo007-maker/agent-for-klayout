# Changelog

All notable changes to **Agent Channel for KLayout (`agent-for-klayout`)** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), aligned with `plugin/grain.xml` versions.

## [0.5.10] - 2026-12-31

### Fixed (Round-9 Independent Red-Team Closure — Fail-Closed Deep Hierarchy, Subcell Target Preservation & Bit-Exact Native Path Polygons)
- **P1 — Fail-Closed Multi-Instance Hierarchy Guard on Child Errors, Deep Hierarchies & Unverifiable Overlaps (`tools/drc_repair.py`)**:
  - Propagated child `instance.query` errors/timeouts (`serr is not None`) and truncations (`strunc`) inside `_find_participating_instances()` as `direct_uncertain=True` instead of dropping the branch.
  - Raised default hierarchy traversal depth from `4` to `12` (`TOP -> L1 -> ... -> LEAF`), marking `max_depth`-cutoff branches as `direct_uncertain=True` so ultra-deep hierarchies never fall open to top-level patching.
  - Enforced root-level fail-closed invariant: decoy elimination only narrows instances when at least one real participant is verified/retained; when `TOP` has zero direct flat participating shapes and overlapping instances exist within `5 nm` yet zero shapes could be verified (e.g., unmapped layer aliases, plus added `resolve_layer_spec` normalization), overlapping candidates are retained so `drc_repair_plan` and `drc_batch_auto_fix` never blind-patch `TOP`.
- **P2 — Decouple Audited Active View Cell from Explicit Child Target `args['cell']` (`tools/drc_repair.py`, `harness.py`)**:
  - Keyed `harness.py` `by_cell` lookups and `_ensure_report_matches_live_cell()` strictly on KLayout's live active view cell (`ctx.active_cell`) rather than `args['cell']`, preserving `TOP`'s DRC report when targeting a child sub-cell `cell="SUB"` (in `drc_repair_plan`, `drc_apply_fix`, and `drc_batch_auto_fix`) while explicitly rejecting sibling top-level cells (`ALT in top_cells`).
- **P2 & P3 — KLayout-Exact Acute-Hairpin Bevel (`>90°`) & Circumscribed Semi-Ellipse Round Caps (`tools/drc_repair.py`)**:
  - Aligned `_build_path_segment_polys()` for acute bends (`dot < 0`) with KLayout `db::Path::polygon()` (`m_outer = hw`, exact `m_inner = hw * tan(theta/2)` with non-inversion guard, plus exact `[inner_corner, outer_end_i, outer_start_{i+1}]` bevel wedge triangles) and modeled `round=True` end-caps as circumscribed 32-gon semi-ellipses (`bgn_ext`/`end_ext` × `hw`), achieving `0` false-metal and `0` missed-metal across 57,185 native KLayout `0.30.13` sample points.
- **P3 — Child-Node Boolean Flag Validation & Natural Zero-Cluster Lower-Bound Markdown (`tools/rdb_parser.py`, `session_store.py`)**:
  - Validated strict boolean types on child category truncation/incomplete flags and abnormal child `status` values in `parse_klink_rdb_summary()`, and rendered `违例簇数待定位` instead of `至少 0 个违例簇` in `render_transcript_markdown()` when `totalClusters == 0` under lower-bound flags.

### Added
- **Round-9 Regression Suite & Closure Report (`tests/test_v5_2_redteam_fixes.py`, `docs/red-team-remediation-v0.5.10.md`)**:
  - Added 3 comprehensive Round-9 regression test suites (`173` total pytest tests passing) plus live KLayout `0.30.13` native `pya.Path.polygon()` verification.

## [0.5.9] - 2026-12-31

### Fixed (Round-8 Red-Team Remediation — Cross-Cell Isolation, Path/Multi-Instance Geometry, Redo Anomalies & Lower-Bound Reporting)
- **P1 — Strict Per-Cell DRC Cache & Report Isolation (`harness.py`, `tools/verify.py`, `tools/drc_repair.py`, `acp_server.py`)**:
  - Synced live `layout.info` (`ctx.refresh_layout_meta()`) before `drc_run` and bound every full-chip DRC report to its exact audited cell (`<top-cell>` -> `drc.run.audited_cell` -> live `active_cell`).
  - Upgraded `drc_cache[project_id]` from single-slot to per-cell `by_cell[cell_name]` isolation with strict `cached_cell == live_cell == rep_cell` verification at turn start, pre-tool, and post-tool (eliminating the `TOP ↔ ALT` 12 µm cross-cell coordinate leakage across consecutive turns and mid-turn switches), invalidating all cell buckets on write/revert.
  - Added `_ensure_report_matches_live_cell()` in `drc_repair_plan`, `drc_apply_fix`, and `drc_batch_auto_fix`, plus post-auto-refresh audited-cell verification to reject mismatched standalone DRC scripts.
- **P1 — Exact KLayout `pya.Path` Butt-Cap / End-Extension Geometry & Multi-Instance Hierarchy Disambiguation (`tools/drc_repair.py`)**:
  - Replaced capsule path approximation with exact mitered 4-corner segment polygons (`_path_to_segment_polys_um`, `_build_path_segment_polys`): flush butt-caps (`bgn_ext=0, end_ext=0`) have zero false overhang; explicit `bgn_ext`/`end_ext`/`round` are honored directly, and missing KLink 0.7.0 extension fields are inferred accurately from `bbox_dbu`.
  - Added `_find_participating_instances()` with tight `max(2*dbu, 5 nm)` spatial tolerance, `child_shapes_by_layer` filtering, exact inverse `pya.ICplxTrans` (rotation/mirror/mag + O(1) arbitrary-origin array lookup) child geometry verification, and recursive `TOP -> WRAP -> LEAF` traversal — eliminating nearby, hollow L/frame, and wrong-layer decoy instances while distinguishing internal child-cell violations from inter-instance placement violations.
- **P1 — Exhaustive Redo Receipt Anomaly Reconciliation (`tools/verify.py`, `acp_server.py`)**:
  - Added `_classify_edit_step_receipt()` so empty `{}`, non-dict, `ok=false`, and schema-less receipts return `status="error", receipt_anomalous=True` (never falsely counting as `done=1`).
  - Recorded `step_chain_hashes` across multi-step undo chains and rebuilt `_auto_redo_and_reply()` into a complete 3-outcome state machine: reconciles live-verified recovery for ANY redo anomaly (`timeout`/`error`/`partial`/`noop`/malformed `{}`), reports proven exact `undone=m` only when live canvas hash uniquely matches `chain_hashes[m]`, and reports `undoneConfirmed=False, canvasState="unknown"` for every unconfirmed/contradictory case (including `redo_ok=True` with failed readback or stack-top mismatch).
- **P2 — Unlocated Cluster Lower-Bound, Truthful Markdown Export & Extra RDB Anomaly Guards (`tools/rdb_parser.py`, `tools/verify.py`, `session_store.py`)**:
  - Tracked `located_items` across XML and KLink summary parsers so unlocated or truncated items (`located_items < total_violations`) automatically flag `clusters_is_lower_bound=True`.
  - Fixed `render_transcript_markdown()` for `drc_clusters` to fall back to `categories`/`primary_kind` (eliminating empty ``规则 `` ``), surface `clustersIsLowerBound` / unlocated lower bounds, and indicate `当前列出前 K 个` when truncated past 8 clusters.
  - Hardened `parse_lyrdb_xml()` against empty structural `<report-database/>` and hardened `parse_klink_rdb_summary()` to traverse ALL present child-list keys (`sub_categories` + `children` without early `break`) and fail closed on `errors`, `incomplete`/`partial`/`timed_out`, bad `status`, non-bool flags, malformed `multiplicity`, and `subcategories_checked=False` alongside `rdb_num_items=0`.

### Added
- **Round-8 Regression Suite & Closure Report (`tests/test_v5_2_redteam_fixes.py`, `docs/red-team-remediation-v0.5.9.md`)**:
  - Added 4 comprehensive Round-8 regression suites (`170` total pytest tests passing) plus live KLayout `0.30.13` native verification of `TOP ↔ ALT` cell switching across 2 turns, real `pya.Path` butt-cap/end-extension + `pya.ICplxTrans` multi-instance disambiguation, and real `pya.Manager` redo anomaly reconciliation.

## [0.5.8] - 2026-12-30

### Fixed (Round-7 Invariant-Complete Hardening — Final Release Candidate)
- **P1 — Full-Chip vs. Clipped DRC Cache State Machine Invariant (`harness.py`, `tools/verify.py`, `tools/drc_repair.py`)**:
  - Enforced strict state-machine invariant: `drc_cache[project_id]`'s live `(geom_hash, edit_sig, revision)` is ONLY stamped when `ctx.last_drc_report` is replaced by a brand-new full-chip DRC report object (`ctx.last_drc_report is not report_before_tool`).
  - Clipped local `drc_run` (via `clip_bbox_um` OR explicit Ruby `clip(...)` in `code`), failed `drc_run`, rolled-back `drc_apply_fix`, and cached `drc_repair_plan` NEVER re-stamp an old full-chip report with a post-manual-edit canvas fingerprint; running clipped/failed `drc_run` after a manual edit immediately invalidates the stale full-chip report so `drc_repair_plan` auto-refreshes live coordinates in both same-turn and next-turn flows.
  - `drc_apply_fix` now clears `ctx.last_drc_report = None` whenever an edit commits without an unclipped full-chip recheck (`use_local_clip`, `auto_verify=False`, or missing `recheck_code`).
- **P1 — Exact 2D Polygon / Hole / Path / Edge-Pair Hierarchy Ownership Guard (`tools/drc_repair.py`, `tools/rdb_parser.py`)**:
  - Replaced loose AABB + 50 nm bbox overlap with exact pure-Python 2D computational geometry (`_shape_touches_box_exact`, `_point_in_polygon_with_holes`, `_seg_to_seg_dist`, `_shape_participates_in_violation`) using tight `2 * dbu` (2 nm) tolerance.
  - Eliminated false top-level attribution from concave L/U-shape polygons, polygons with holes, bent paths, nearby unrelated same-layer rectangles (e.g. 30 nm bystander), corner-only kisses on `edge-pair` endpoints, and cross-layer flat shapes when `cluster["layers"]` is empty (extracting explicit `input(L, D)` layers from `ctx.last_drc_code`), applied consistently across `drc_repair_plan`, `drc_batch_auto_fix`, and `generate_bounded_repair_menu`.
- **P1 — Lost-Receipt Undo / Redo Live State Reconciliation (`acp_server.py`, `dock.py`)**:
  - `_auto_redo_and_reply()` now ALWAYS runs live geometry + `edit.status` readback after `edit.redo` regardless of RPC timeout/error: if the host actually executed redo and restored exact pre-click canvas & stack before its TCP receipt dropped, reconciles cleanly to `status="blocked_transaction_mismatch", undone=0, restoredViaRedo=True, receiptLostReconciled=True`; distinguishes proven 0-effect redo (`chk_hash == pre_redo_hash`, exact `undone`) from truly uncertain timeout states (`undoneConfirmed=False, canvasState="unknown"`, never fabricating an exact step count).
  - Mid-chain and single-step `edit.undo` timeouts now also reconcile via live canvas readback: reconciles exact executed step counts when `to_hash == ws_pre_hash`, triggers automatic `_auto_redo_and_reply()` recovery if a lost-receipt undo popped a wrong transaction on a reordered stack, and marks `canvasState="unknown", undoneConfirmed=False` if readback itself fails.
- **P2 — Exact >24 Cluster Totals & Exhaustive RDB Summary Anomaly Guards (`tools/rdb_parser.py`, `tools/verify.py`, `events.py`, `dock.py`, `ui/timeline.py`, `session_store.py`)**:
  - Added `cluster_violations_with_meta()` returning exact `total_clusters` and `clusters_truncated` (never capping reported total clusters at 24 when 30+ separated clusters exist), propagating `total_clusters` and `clusters_is_lower_bound` cleanly through `drc_run` payload/summary, `make_drc_clusters`, `dock.py`, Qt `timeline.py` headers, and Markdown exports.
  - Hardened `parse_lyrdb_xml()` (`root.tag == "report-database"`) and `parse_klink_rdb_summary()` to fail closed on non-list `categories`/`items`/`children`, non-dict entries, explicit `ok=False`/`status="error"`/`exception`, conflicting multiple total fields (no early `break`), truncation flags at 0 violations (`truncated`/`items_truncated`/`categories_truncated`/node-level truncation), and explicit `subcategories_checked=False` / `recursive_categories=False`.

### Added
- **Round-7 Invariant-Complete Regression Suite & Final RC Closure Report (`tests/test_v5_2_redteam_fixes.py`, `docs/red-team-remediation-v0.5.8.md`)**:
  - Added 4 comprehensive invariant test suites (`166` total pytest tests passing) plus live KLayout `0.30.13` native verification of concave `pya.Polygon` L-shape hierarchy ownership, lost-receipt `pya.Manager` redo reconciliation, and 30-cluster Qt `MainWindow` card rendering.

## [0.5.7] - 2026-12-30

### Fixed (Round-6 Stress-Test Closure against `docs/red-team-retest-v0.5.6.md`)
- **P0 — Fail-Closed on Missing Pre-Write Geometry Evidence (`harness.py`, `acp_server.py`, `tools/verify.py`)**:
  - Tagged `shape.query` exceptions with `error=True` in `capture_cell_geometry_fingerprint()` and recorded `pre_geom_available` / `pre_geom_error` / `post_geom_error` on every `write_steps` entry.
  - When a host supports geometry snapshots (or experienced a `shape.query` error/timeout) and ANY write step in the turn lacks verified `pre_geom_hash` (e.g., pre-write `shape.query` timed out before writing B, then A was deleted and redrawn in-place with the same label), `_handle_revert_turn()` now fails closed BEFORE popping any step (`status="blocked_unverified_stack", undone=0, requiresConfirm=True, stackVerified=False, turnReverted=False`), preserving both A and B with zero false revert marks and zero negative learning feedback.
  - Also refined mid-turn contiguity checks so a manual slip immediately undone (`A → M → undo M → B`, leaving live geometry equal to `post_geom_hash` and `(has_undo, undo_label)` intact) remains contiguous cleanly.
- **P1 — Truthful Partial-Undo & Auto-Redo Failure Messaging (`acp_server.py`, `dock.py`)**:
  - Mid-chain `edit.undo` timeouts now report cumulative turn progress (`已累计完成 X/Y 步`) alongside the failing step detail (and set `force_attempted=True`), with a matching safety prefix in `dock.py` so partial canvas changes are never hidden as `0/1`.
  - `_auto_redo_and_reply()` now passes only the cause string and emits "已自动重做并经画布读回核实恢复原状（净撤回 0 步）" ONLY after BOTH `edit.redo` AND post-redo geometry readback confirm `restored=True`; on `recovery_failed` it outputs a single consistent net-change warning (`自动重做恢复失败…当前实际净撤回 N 步`) with zero self-contradiction.
- **P1 — Same-Turn Manual Edit DRC Cache Validation & No Stale Re-Stamping (`harness.py`)**:
  - Extracted `_check_drc_cache_fresh()` and invoked it BOTH at turn start AND immediately before `drc_repair_plan` / `drc_apply_fix` within the SAME turn, automatically invalidating stale reports and triggering fresh DRC in both `1 → 0` (manual fill) and `0 → 1` (manual undo) directions.
  - Stopped `drc_repair_plan` from overwriting `drc_cache[project_id]`'s `geom_hash` / `edit_sig` unless DRC actually re-ran (`ctx.last_drc_report is not report_before_tool`), eliminating next-turn stale candidate carry-over.
- **P1 — Direct-Participation & Spatial-Filtered `instance.query` Hierarchy Guard (`tools/drc_repair.py`, `tools/verify.py`)**:
  - Restricted top-level participation check in `drc_repair_plan` and `drc_batch_auto_fix` from the ±8 µm `context_window_um` to flat shapes that actually touch/overlap the violation `bbox_um` (excluding texts and mismatched layers), preventing unrelated same-layer rectangles in `TOP` from masking `SUB` violations.
  - Passed spatial filter `bbox_um` (violation bbox ± 0.5 µm) and `limit=5000` to `instance.query` (catching instance #101+), raised fingerprint `instance.query` `limit` to `2000`, and failed closed whenever `instance.query` returns `truncated=True` without finding a direct flat participant.
- **P2 — Recursive Node-Level Error/Count Validation & Honest Qt DRC Cluster Card (`tools/rdb_parser.py`, `events.py`, `tools/verify.py`, `dock.py`, `ui/timeline.py`, `session_store.py`)**:
  - `parse_klink_rdb_summary()` now checks `error` / `items_error` / `categories_error` on every category node, descendant node, and item entry, and requires every category node to carry its own non-negative integer `count` even when `children: []` is declared.
  - `make_drc_clusters()` now transmits `totalClusters`, `shownClusters`, `countIsLowerBound`, and `unverifiedSubcategories` through `dock.py` into `timeline.py`, so Qt DRC cards accurately display both partial cluster truncation (`共 12 个违例簇，当前展示前 8 个`) and lower-bound counts (`至少 1 项违例（总数待核实）`).

### Added
- **Round-6 Adversarial Regression Suite & Closure Report (`tests/test_v5_2_redteam_fixes.py`, `docs/red-team-remediation-v0.5.7.md`)**:
  - Added 5 comprehensive round-6 regression suites (`162` total pytest tests passing) plus live KLayout `0.30.13` native verification of pre-write timeout blocking, 101-instance + unrelated same-layer box hierarchy protection, and live Qt `MainWindow` DRC cluster card headers.

## [0.5.6] - 2026-12-30

### Fixed (Round-5 Deep Integrity Closure against `docs/red-team-retest-v0.5.5.md`)
- **P0 — Per-Write Transaction Chain, Interleaved-Edit Blocking, Post-Undo Pre-State Auto-Redo Recovery & Readback Timeout Fail-Closed (`events.py`, `harness.py`, `acp_server.py`, `dock.py`, `tools/verify.py`)**:
  - Recorded per-write step snapshots (`write_steps`: `pre_geom_hash`, `post_geom_hash`, `pre_edit_sig`, `post_edit_sig`, `undo_steps`, `post_undo_label`) and `turn_contiguous` inside `AgentHarness` for every mutating tool call. If an external manual edit or external undo occurs between writes in the same turn (`A → Manual M → B`, `A → M → B → C`, or pre-turn `P` + `A → undo A → B`), `turn_contiguous` flips to `False` and `_handle_revert_turn()` blocks BEFORE popping any step (`status="blocked_interleaved_edit", undone=0, requiresConfirm=True, stackVerified=False, turnReverted=False`).
  - Replaced blind multi-step undo loops with step-by-step verified rollback that checks live geometry AFTER each popped step against its recorded `pre_geom_hash`: when final canvas matches but transaction order changed (`A, B → delete A → redraw A`, cross-layer same-position redraw, `undo 2 → redraw B then A`, or sub-millisecond mid-write race), `_handle_revert_turn()` immediately executes `edit.redo` to restore the exact pre-click canvas untouched (`undone=0, restoredViaRedo=True, status="blocked_transaction_mismatch", stackVerified=False, turnReverted=False`, zero shapes lost, zero negative learning feedback). Explicit `force=True` confirmation after mismatch stays strictly `forced_unverified` (`stackVerified=False, turnReverted=False`).
  - Fixed readback timeout fallthrough: when `expected_geom_hash` exists and `shape.query` times out / fails right before revert (`available=False`), `_handle_revert_turn()` now fails closed (`status="blocked_unverified_stack", undone=0`) instead of falling back to `undo_label` alone.
- **P1 — Recursive Hierarchical Fingerprint, KLink 0.7.0 `instance.query(parent=...)` Alignment & Incomplete-Evidence Honesty (`tools/verify.py`, `tools/drc_repair.py`, `harness.py`)**:
  - Aligned `instance.query` calls in `capture_cell_geometry_fingerprint()` and `drc_repair.py` Cell-First sub-cell guard to KLink 0.7.0's required `"parent"` parameter (fixing `KeyError('parent')`), and failed closed when `instance.query` errors while `local_shapes` is empty so `TOP` never receives blind top-level patch candidates for violations inside `SUB`.
  - Upgraded `capture_cell_geometry_fingerprint()` to recursively traverse all reachable child cells (cycle-safe BFS up to `max_cells=64`, optional `extra_cells`), hashing direct shapes and instances across the entire hierarchy; any `instance.query` error or truncation sets `complete=False` (`instance_query_failed=True`), forcing `harness.py` to auto-refresh DRC on `SUB` edits/undo/redo or incomplete hierarchy readbacks.
- **P1 — DRC Summary Lower-Bound Positive Warning, Per-Branch Sub-Category Coverage, Strict Boolean Check & `rdb_num_items` Reconciliation (`tools/rdb_parser.py`, `tools/verify.py`)**:
  - Enforced recursive per-branch sub-category coverage (`all_branches_verified`) so two zero-count categories where only one declares `children: []` (or unchecked deeper descendants) fail closed as `incomplete` (`unverified_subcategories=True`).
  - Replaced truthy `bool(...)` with strict Python boolean checks (`is True`) for `subcategories_checked` / `recursive_categories` (rejecting string `"false"`).
  - Always reconcile `rdb_num_items` when greater than `total` even when `total_items` is absent (`rdb_num_items=2` with `[{"name": "Metal", "count": 1}]` now accurately reports `2`).
  - When KLink JSON-only summary returns a positive top-level count (`>= 1`) without `.lyrdb` XML or verified sub-category coverage (e.g., parent `Metal=1` + child `Metal.Spacing=1` appearing as `1` in KLink 0.7.0 JSON), explicitly emit `count_complete=False`, `count_is_lower_bound=True`, `unverified_subcategories=True` and UI text `"检出至少 N 项违例（仅收到 KLink 顶层摘要，子分类未核实，总数待核实，请查看完整 .lyrdb）"` while preserving `verify_status="failed"`.

### Added
- **Round-5 Adversarial Regression Suite & Closure Report (`tests/test_v5_2_redteam_fixes.py`, `docs/red-team-remediation-v0.5.6.md`)**:
  - Added 4 comprehensive round-5 regression suites (`157` total pytest tests passing) plus live KLayout `0.30.13` native verification of interleaved `pya.Manager` edits, delete+redraw auto-redo recovery, hierarchical `TOP -> SUB` (`pya.CellInstArray`) recursive DRC invalidation & `parent` guard, and parent+child `pya.ReportDatabase` lower-bound flagging.

## [0.5.5] - 2026-12-30

### Fixed (Round-4 Deep Integrity Closure against `docs/red-team-retest-v0.5.4.md`)
- **Geometry-Fingerprinted Same-Label Undo Disambiguation (`tools/verify.py`, `events.py`, `harness.py`, `acp_server.py`, `dock.py`)**:
  - Added deterministic `capture_cell_geometry_fingerprint()` hashing all shapes (across all layers) and child instances of the active cell at the end of every mutating turn (`TurnCheckpoint.post_geom_hash` / `post_geom_complete` + `expected_has_redo`).
  - `_handle_revert_turn()` now verifies live canvas geometry against `post_geom_hash` before popping `edit.undo`, tracks `force_attempted` per turn, and guards duplicate-label / redo-drift stacks on hosts lacking `shape.query` — blocking ALL three same-label mis-undo scenarios (native Ctrl+Z B -> click B; external same-label C -> click B; force-undo B -> label restored -> retry B) with `blocked_canvas_changed` / `blocked_unverified_stack` while preserving legitimate sequential `B -> A` and native `Undo + Redo B -> click B` workflows (live-verified on KLayout `0.30.13` `pya.Manager`).
- **Out-of-Band & Revert-Aware Live DRC Cache Invalidation (`harness.py`, `acp_server.py`)**:
  - `session/revert_turn` (whenever `done > 0`) and `history_undo_redo` (whenever `done > 0`) now immediately increment the document's `revision` and invalidate cached `drc_cache[project_id]["report"]` while preserving `code`.
  - Every `drc_run` / `drc_apply_fix` / `drc_repair_plan` caches both live `geom_hash` and `edit_sig` (`read_edit_status_sig()`), verified at the start of every turn so host manual edits, host manual undo/redo, and `session/revert_turn` in BOTH directions (`1 → 0` and `0 → 1`) automatically trigger fresh DRC re-checks with zero stale repair candidates.
- **DRC Summary Error Rejection & KLink 0.7.0 Sub-Category Blind-Spot Guard (`tools/rdb_parser.py`, `tools/verify.py`)**:
  - `parse_klink_rdb_summary()` now fails closed (`ok=False, verify_status="failed"`) on ANY explicit error flag (`error`, `items_error`, `categories_error`) even when `total_items == 0`.
  - Added recursive `sub_categories`/`subcategories`/`children` aggregation and `rdb_num_items`/`num_items` cross-checking; when ONLY a KLink 0.7.0 top-level-only JSON summary is returned (without local `.lyrdb` XML) with `total == 0` AND non-empty 0-count top-level parent categories (e.g. `Metal`), refuses to pass as `0 violations` (`ok=False, verify_status="incomplete", unverified_subcategories=True`) while complete `.lyrdb` XML files accurately distinguish empty parent (`0`) vs nested `Metal.Spacing` (`1`) (live-verified on KLayout `0.30.13` `pya.ReportDatabase`).

### Added
- **Round-4 Adversarial Regression Suite & Closure Report (`tests/test_v5_2_redteam_fixes.py`, `docs/red-team-remediation-v0.5.5.md`)**:
  - Added 3 comprehensive round-4 test suites (`153` total pytest tests passing) plus live KLayout `0.30.13` native `pya.Manager` same-label disambiguation and `pya.ReportDatabase` nested sub-category verification.

## [0.5.4] - 2026-12-30

### Fixed (Round-3 Combinatorial Red-Team Closure against `docs/red-team-retest-v0.5.3.md`)
- **Strict Per-Document DRC Cache & Revision Isolation Across Unsaved Tabs (`harness.py`)**:
  - Switched `revisions` and `drc_cache` keying in `AgentHarness` from `normalize_layout_path()` (which collapsed all unsaved tabs to `"unsaved"`) to unique `self.store.project_id` + active `cell` matching, guaranteeing two unsaved documents with identical top cell names (`TOP`) never leak or overwrite each other's DRC reports or repair candidates in either direction (live-verified on KLayout `0.30.13` with native `pya.Region.space_check(30)` across two real unsaved tabs).
- **Truthful Unverified Force-Undo Separation (`acp_server.py`, `dock.py`)**:
  - When a user explicitly confirms `force=True` revert on a host lacking `undo_label` (`stackVerified=False`), `_handle_revert_turn()` now returns `status="forced_unverified", turnReverted=False` without marking `tracked_entry["reverted"] = True` or logging negative learning feedback; `dock.py` reports the actual popped step count honestly while keeping the turn card un-reverted and keeping earlier turns protected/blocked.
- **Strict Integer DRC Summary Validation (`tools/rdb_parser.py`)**:
  - Added `_parse_strict_nonneg_int()` in `parse_klink_rdb_summary()` rejecting fractional totals (e.g. `0.5`, `"0.5"`), NaN/negative values, and category dicts missing explicit `count` fields (e.g. `{"categories": [{"name": "Space"}]}`) instead of silently defaulting/truncating them to `0 violations`.
- **Self-Contained `_pya_canvas_state` Helper Fallback (`dock.py`)**:
  - Added inline fallback inside `_pya_canvas_state()` when invoked in isolated test harnesses that do not import `_resolve_unsaved_doc_id`.

### Added
- **Round-3 Combinatorial Regression Tests & Remediation Report (`tests/test_v5_2_redteam_fixes.py`, `docs/red-team-remediation-v0.5.4.md`)**:
  - Added 3 targeted round-3 adversarial tests (`150` total pytest tests passing) plus live KLayout `0.30.13` native `pya.Region.space_check` two-unsaved-tabs bidirectional DRC cache isolation proof.

## [0.5.3] - 2026-12-29

### Fixed (Round-2 Red-Team Edge-Case Closure against `docs/red-team-retest-v0.5.2.md`)
- **Fail-Closed Undo When Host Omits Transaction Label (`acp_server.py`, `acp_client.py`, `dock.py`)**:
  - When `edit.status` fails or omits `undo_label` (or the checkpoint lacks `expected_undo_label`), `_handle_revert_turn()` now pauses automatic revert with `status="blocked_unverified_stack", requiresConfirm=True, undone=0` instead of blindly popping a potential manual edit or attributing negative learning feedback.
  - Added explicit `force=True` confirmation flow (`QMessageBox.question` in `dock.py` `_revert_checkpoint()`) that preserves `stackVerified=False` and skips negative learning feedback when stack ownership could not be verified; also hardened `_revert_checkpoint()` against isolated calls without module-level `_pya_layout_path` and added unsaved `docId` mismatch checks.
- **Unresolved DRC `needs_recheck` Preservation Across Subsequent Writes (`harness.py`)**:
  - Subsequent writes within the same turn no longer delete unresolved `failed`/`incomplete`/`warning` verification categories: prior `passed` categories are dropped, while unresolved categories transition to `status="needs_recheck"` (`prior_status` preserved), blocking overall `verify_status` from becoming `"passed"` (`"incomplete"`) even if an unrelated `layout_verify` passes afterwards, until the unresolved category is re-verified.
- **Empty `rdb_summary: {}` Rejection (`tools/rdb_parser.py`)**:
  - `parse_klink_rdb_summary()` now requires verifiable violation count evidence (an explicit non-negative integer total field such as `total_items`/`total_violations`/`total`/`count` or non-empty `categories`/`items`); empty `{}` or `{"categories": []}` without an explicit total fails closed instead of passing as `0 violations`.
- **Same-Turn Edit DRC Cache Invalidation (`harness.py`, `tools/drc_repair.py`)**:
  - Any write tool (`did_write`, except `drc_apply_fix`) now immediately clears `ctx.last_drc_report = None` and marks the session DRC cache stale while preserving `ctx.last_drc_code` (including across subsequent turns), so calling `drc_repair_plan` right after a same-turn edit automatically re-runs DRC on the new revision instead of returning stale repair candidates.
- **1-to-1 Geometric Post-Write Route Readback Verification (`tools/route.py`)**:
  - Added `_verify_post_write_routes()` separating `planning_verified` from `post_write_readback` by verifying each committed path's layer, vertex polyline (forward or reversed), width, and 4-edge bounding box 1-to-1 against `shape.query` on `route_layer`.
  - Empty readbacks return `post_write_readback.status="unverified"` and `verify_status="incomplete"` (never `"passed"`); unrelated shapes with matching counts return `post_write_readback.status="mismatch", verified=False` and `verify_status="failed"`.
- **End-to-End Unsaved Document Isolation in Dock & ACP Client (`dock.py`, `acp_client.py`, `acp_server.py`)**:
  - Added `_resolve_unsaved_doc_id(view, cv)` deriving a stable per-layout/per-view `doc_id` (`unsaved_ly_<id>` / `unsaved_vw_<id>`) in `_pya_canvas_state()`, wired `doc_id` into `_last_canvas_sig`, `AcpClient.sync_context()` / `session/new` / `session/prompt` / `session/revert_turn`, and `SessionStore(..., doc_id=...)` transcript restoration & clearing.
  - Switching cells within the same unsaved tab preserves its `doc_id` and history; switching between two unsaved tabs — even with identical cell names (`TOP`) — triggers distinct `doc_id`s and isolated timelines/project stores (live-verified on KLayout `0.30.13` with two real unsaved tabs).

### Added
- **Round-2 Adversarial Regression Tests & Closure Report (`tests/test_v5_2_redteam_fixes.py`, `docs/red-team-remediation-v0.5.3.md`)**:
  - Added 6 targeted round-2 adversarial tests covering all 6 remaining re-audit scenarios (`147` total pytest tests passing, plus live KLayout `0.30.13` native `pya.Region`, `pya.Manager`, two-unsaved-tabs, and Qt GUI verification).

## [0.5.2] - 2026-12-29

### Fixed (Full 12-Group Red-Team Remediation against `docs/red-team-review-v0.5.1.md`)
- **Undo Stack Binding, Exact KLink Receipt & Stale Checkpoint Protection (`acp_server.py`, `acp_client.py`, `dock.py`, `ui/timeline.py`, `tools/verify.py`, `events.py`)**:
  - Bound every mutating turn's checkpoint to `(turn_id, layout_path, undo_steps, undo_top_label)` and maintained a per-document tracked write stack on `AcpAgentServer`.
  - `_handle_revert_turn()` now rejects stale non-latest cards (`blocked_not_latest`), rejects document switches (`blocked_layout_mismatch`), inspects live `edit.status` before popping to block overwriting subsequent manual edits (`blocked_manual_edit`), and executes verified step-by-step undo via `execute_verified_edit_steps()` inspecting real KLink 0.7.0 `before`/`after` snapshots (`completed` / `partial` / `noop` / `timeout` / `error`).
  - Removed the `res.get("undone") or steps` zero-substitution bug in `dock.py`, disabled superseded older revert buttons with tooltips (`stale_reason`), and re-enabled the preceding un-reverted card only after cleanly reverting the latest turn.
- **Order-Independent Per-Category Verification State (`harness.py`, `events.py`)**:
  - Replaced single-slot overwrite with `verify_by_category` (`drc`, `geometry`, `audit`, `lvs`, `route`, `connectivity`, `vision`) aggregated by strict worst-severity priority (`failed > incomplete > warning > passed > none`), ensuring a passing `layout_verify` can never erase an unresolved `drc_run` failure regardless of execution order; new layout writes invalidate stale check categories until re-verified.
- **Cross-Turn DRC Cache Persistence & Revision-Aware Auto-Refresh (`harness.py`, `acp_server.py`, `tools/drc_repair.py`)**:
  - Persisted per-document `(revision, last_drc_code, last_drc_report, drc_repair_history)` in `session_state` across turns on the same document; `drc_repair_plan` and `drc_apply_fix` reuse fresh reports across turns and automatically re-run DRC when intervening edits bump document revision.
- **Fail-Closed DRC, Rollback Timeout Unknown-State Guard & Honest `tapeout_audit` (`tools/verify.py`, `tools/drc_repair.py`, `tools/audit.py`)**:
  - `drc_run` now fails closed (`ok=False, verify_status="failed"`) when neither `.lyrdb` nor `rdb_summary` is returned, when `drc.run` reports `ok=False`, or when `.lyrdb` XML is truncated/corrupted.
  - `drc_apply_fix` triggers verified rollback on recheck failure/degradation; if rollback `edit.undo` times out or is partial, returns `ok=False, rolled_back=False, canvas_state="unknown"`, clears cached DRC report, and aborts batch repair immediately.
  - `tapeout_audit` now tracks RPC errors, `cell.list` truncation (`total > len(cells)`), and `shape.query` truncation, reporting honest `status="incomplete"` and `coverage="sampled"|"incomplete"` instead of false full-pass results.
- **Save Approval Target Lock, Strict Pre-Overwrite Backup Abort & Strict Layer Alias Validation (`harness.py`, `tools/verify.py`, `tools/registry.py`, `tools/build.py`, `tools/route.py`)**:
  - `RISK_PERSIST` (`save_layout`) re-queries `layout.info` AFTER user approval and aborts without writing if the active KLayout document changed during confirmation; `_backup_existing_layout()` failures now abort both regular overwrite saves and `clean_export` writes.
  - `resolve_layer_spec(..., strict=True)` rejects unrecognized layer aliases (e.g. `M1_typo`) and negative/malformed layer specs with explicit failure instead of silently falling back to `1/0`.
- **Exact Direct-Coordinate `fanout_bundle` Geometry & `net_trace` Tolerance Separation (`tools/route.py`, `tools/connectivity.py`)**:
  - Direct-coordinate `fanout_bundle` now queries `obstacle_layers`, actively detours around keepout rectangles with `width/2 + spacing_um` margin, runs exact width-expanded metal + miter-corner verification (`verify_bundle_geometry`) for inter-net crossings/overlaps, minimum spacing, keepout clearance, and target-length deficits, fails closed BEFORE committing any bad metal (`SWAPPED` and tight-pitch `LENGTH` write 0 shapes), and performs post-write readback checks (live-verified on KLayout 0.30.13 `pya.Region`: `0.0 µm²` overlap and `0` 3-µm separation violations on `KEEPOUT`).
  - `net_trace` strictly separates physical metal-to-metal contact (`tolerance_um`, default `0.0`) from exact-first seed picking (`pick_tolerance_um=0.05`) so 1 nm and 20 nm breaks remain OPEN regardless of start-point placement, and returns `connected=None, inconclusive=True, verify_status="incomplete"` on truncated layer queries.
- **`layout_verify` XOR / `_aabb_gap` & `draw_parametric` Translated Array Bbox / Guard-Ring Vias (`tools/verify.py`, `tools/parametric.py`)**:
  - Fixed `_aabb_gap()` to exact Euclidean box separation (`math.hypot(max(0, dx), max(0, dy))`) and aligned `layout_verify` `cell_xor` with KLink's `equal` / `layers_differing` / `diff` response schema.
  - Added `_expand_placed_bbox()` in `draw_parametric` so both preview and returned `written_bboxes` include `place_at_um` translation and full `array` expansion; `gen_guard_ring` now fails explicitly when `via_layer` is requested but 0 vias fit.
- **Memory Isolation, Chinese Tech IDs, Rule Superseding, Append-Only Episodes, Purge Verification, Skill Streak, `secure` Main LLM Gate & Dock Ownership (`session_store.py`, `memory/tech_fingerprint.py`, `memory/store.py`, `memory/reflector.py`, `harness.py`, `dock.py`, `ui/memory_drawer.py`)**:
  - Every unsaved document receives an isolated unique `doc_id` / `project_id`; non-ASCII/Chinese tech names (`工艺甲` vs `工艺乙`) receive stable cryptographic hash slugs instead of colliding on `tech_custom`; same-scope rule updates (`11/0 → 74/0`) supersede conflicting active rules cleanly.
  - `mark_last_episode_undone()` is now strictly append-only (preserving all `>200` episodes without truncation); `purge_sensitive_history()` and `clear_paste_cache()` report `ok=False` + `failed` when deletion fails; skill distillation requires an unbroken consecutive streak of `>= 2` verified-passed runs.
  - `access_mode="secure"` now blocks non-loopback remote main LLMs BEFORE calling `provider.stream_turn()` (`stopReason="blocked_secure_mode"`); `_find_docks()` matches exclusively by `objectName == "agent_for_klayout_channel"` or `AgentChannelWidget` panel without selecting foreign `"Agent"` docks.

### Added
- **Red-Team Regression Suite & Remediation Report (`tests/test_v5_2_redteam_fixes.py`, `docs/red-team-remediation-v0.5.2.md`)**:
  - Added 21 targeted regression tests covering all 12 red-team problem groups (`141` total pytest tests passing), backed by live KLayout `0.30.13` native `pya.Region`, `pya.Manager`, and Qt GUI verification.

## [0.5.1] - 2026-12-22

### Fixed
- **External-Team Proxy Compatibility (`agent_channel/acp_client.py`)**: Removed hardcoded `http://127.0.0.1:7897` proxy fallback that caused connection failures on external machines without a local proxy; now strictly respects OS proxy env vars while always keeping `localhost,127.0.0.1,::1` in `NO_PROXY`/`no_proxy`.
- **Cross-Platform `system_python()` & Public DeepSeek Model Preservation (`backends.py`, `session_store.py`, `composer.py`)**: Fixed `system_python()` to prefer `python3` on Linux/macOS and skip fake Microsoft Store `WindowsApps\python.exe` stubs on Windows; stopped overwriting explicit user-configured `deepseek-chat` / `deepseek-reasoner` models in `load_provider_settings()`; honored `AGENT_CHANNEL_HOME` in clipboard screenshot paste path.
- **Dock Button & DRC Auto-Fix Trigger Fixes (`agent_channel/dock.py`)**: Fixed `_add_custom_api` typo on quick-start/doctor buttons and fixed silent `_send_text_direct` (`self.input_edit` → `self.input`) so clicking the Timeline DRC Card's **「一键尝试自动修复」** button reliably triggers repair.
- **Enterprise OpenAI-Compatible & Local Ollama Provider Resilience (`providers/openai_compat.py`, `providers/ollama.py`, `harness.py`)**:
  - Allowed keyless local/LAN OpenAI-compatible servers (`127.0.0.1`/private LAN), stopped injecting DeepSeek-only `thinking`/`user_id` fields on non-DeepSeek endpoints, added automatic HTTP 400 strict-compat fallback (stripping optional fields), and added cancel-aware exponential backoff retries on transient HTTP `429`/`5xx` and socket errors.
  - Removed forced `num_gpu=0` from `OllamaProvider` (unlocking native CUDA/ROCm/Metal GPU acceleration), raised `num_predict` default to `4096`, added automatic HTTP 404 installed-model fallback (`/api/tags`) & HTTP 400 non-tool model fallback, and made `harness._parse_args` tolerant of markdown-fenced or trailing-comma JSON emitted by smaller local LLMs.

### Added
- **One-Click Team Installers (`install.ps1`, `install.sh`)**:
  - Upgraded `install.ps1` with Python 3.10+ verification, automatic `klayout-klink` + `pillow` installation & `klink plugin install`, safe copy-install default (preventing broken symlinks when external users clean `Downloads`; `-DevLink` preserved for developers), `-SkipPip` offline mode, `-CreateShortcut` (`klayout_app.exe -e` desktop shortcut), `-Uninstall`, and post-install self-check.
  - Added cross-platform Linux / macOS workstation installer `install.sh`.
- **Environment Doctor & Anonymized Support Bundle (`agent_core/diagnostics.py`, `agent_channel/ui/doctor_dialog.py`)**:
  - Added 6-point health check (`edit_mode`, `klink_bridge`, `python_deps`, `llm_backend` with secure-mode zero-egress protection, `vision_policy`, `tech_context`) accessible from the header **「诊断」** button and empty-state onboarding shortcuts, with offline direct fallback and one-click fix command copy.
  - Added strictly anonymized `.zip` Support Bundle exporter (`diagnostics/export_bundle`) guaranteed to strip `config.json`, API keys/tokens, private memories/chat logs, layout coordinates, and local home/username paths.
- **Team Tech Pack Sharing & Project Baseline (`agent_core/memory/store.py`, `ui/memory_drawer.py`, `context_engine.py`)**:
  - Added single-Tech key-free `export_team_tech_pack` and idempotent `import_team_tech_pack` (`memory/export_team_pack`, `memory/import_team_pack` + Memory Drawer Tech tab buttons) sharing only confirmed rules, sanitized `.lyp/.drc` summaries, and tech skills with `团队规范` provenance tagging.
  - Added passive project-root `.klayout-agent/` team baseline loader (`team_rules.md` / `team_pack.json`, strictly skipped for generic dirs like `Downloads`/`Desktop`).
- **Complete Custom API Lifecycle & Persistent Model Selection (`access_policy.py`, `ui/composer.py`, `dock.py`)**:
  - Persists the user's selected model backend across KLayout restarts (`load_selected_backend` / `save_selected_backend`).
  - Upgraded the Custom API dialog with **Edit** mode (preserving saved keys when left blank), **1-click 「测试连通」** probe (respecting `secure` mode), and inline **「改 / ×」** edit/delete actions inside the model picker (`delete_custom_api`).
- **Deterministic Batch Safe DRC Auto-Fix (`tools/drc_repair.py`)**:
  - Added `drc_apply_fix(cluster_id="ALL", max_clusters=5)` repairing multiple low/medium-risk flat DRC clusters in one deterministic tool call with per-cluster verification, automatic `edit.undo` backtracking, frozen-layer/sub-cell protection, one final full-layout DRC confirmation, and aggregated `undo_steps` for 1-click rollback (`3 → 0` live-verified on KLayout `0.30.13` with 4 clean M1 boxes).
- **Safety Backup on GDS Overwrite, Multi-GDS Timeline Isolation & Report Export (`tools/verify.py`, `session_store.py`, `dock.py`, `agent_channel.lym`)**:
  - `save_layout` now automatically saves a timestamped pre-overwrite safety copy in `.klayout_agent_backups/` before overwriting an existing GDS/OAS file.
  - Switching between open GDS tabs in KLayout while idle now cleanly isolates and restores each layout's own conversation timeline; added 1-click **「导出本次对话报告 (.md)」** in the header status menu (`render_transcript_markdown`).
  - Updated `plugin/pymacros/agent_channel.lym` to `v5.1 (0.5.1)` with a visible `QMessageBox.warning` fallback if startup ever fails, and enabled skill distillation tracking for `route_auto` / `drc_apply_fix` / `net_trace` workflows (`109` tests passing).
- **Pre-Tapeout 6-Point Scorecard (`tapeout_audit`), ECO Diff (`layout_diff`), Slash Commands & Composer History, Standalone CLI Doctor & `.klayout-agent/` Scaffolding (`tools/audit.py`, `diagnostics.py`, `memory/store.py`, `ui/composer.py`, `ui/memory_drawer.py`, `dock.py`)**:
  - Added read-only `tapeout_audit` running a 6-point pre-tapeout health scorecard in one call: klink reserved marker leak scan (`999/x`, `900/0`), unflattened dynamic PCell proxy scan, empty/multi-top cell hygiene, exact integer-DBU manufacturing grid alignment check (`mfg_grid_um`), strictly factual per-layer metal density report (checking user-supplied `density_bounds` only, never fabricating foundry specs), and optional golden-cell XOR regression with canvas highlights.
  - Added read-only `layout_diff` supporting both exact hierarchical per-layer `geometry.cell_xor` (cell-vs-cell with physical layer names and magenta `#D946EF` diff highlights) and zero-scar external `.gds`/`.oas` structural/layer/shape-count diffing via `layout.file_info`.
  - Upgraded the sidebar composer with `↑`/`↓` prompt history recall (`ComposerInput.record_history`) and an inline non-focus-stealing `/` Slash-Command quick launcher (`/inspect`, `/audit`, `/drc`, `/lvs`, `/net`, `/fill`, `/diff`, `/25d`, `/doctor`, `/export`, `/new`).
  - Added a standalone headless CLI entrypoint (`python plugin/python/agent_core/diagnostics.py --probe-network --export-bundle ... --init-team-dir ...`) plus 1-click **「初始化工程规范目录」** in Memory Drawer Tab 2 (`scaffold_project_team_dir` / `memory/init_team_dir`) to bootstrap git-ready `.klayout-agent/` team baselines (41 registered / 40 LLM-exposed / 35 MCP tools, `120` tests passing).
- **Selection Context Enrichment, In-Place Selection Editing, Full-Stack Physical Layer Resolution, Native Dummy Fill (`fill_region`), External IP Import (`layout_import`), Native LVS (`lvs_run`), Multi-Tab Navigation, 2.5D Auto-Stack & Connectivity Tracer (`tools/observe.py`, `tools/build.py`, `tools/parametric.py`, `tools/verify.py`, `tools/connectivity.py`, `project_files.py`, `ui/timeline.py`, `dock.py`)**:
  - Enriched `selection_get` and `<workspace_context>` with `layer_index` → physical layer name resolution, kind counts, and union `bbox_um`; upgraded `edit_modify` with `use_selection=true` (direct in-place transform/re-layer/delete on canvas selection) and `cell_flatten` (`cell.flatten`).
  - Completed full-stack physical tech layer name resolution (`M1`, `VIA1`, `M2`, `PASSIV`, etc., including imported Team Tech Packs without `name_to_ld`) across all 9 `draw_parametric` primitives, `draw_shapes`, `place_pcell`, `geometry_boolean`, `edit_modify`, `fill_region`, `layout_import`, `port_anchor_mark`, `shape_summary`, `layer_display`, `view_navigate(show_25d)`, `layout_verify(density_layer)`, `save_layout(allowlist_layers)`, and `lvs_run`; `drc_run` now auto-selects the project's single `.drc` file when omitted (never fabricating rules).
  - Added `fill_region` wrapping KLayout's native Fill Utility (`cell.fill_region`) with `auto_tile` dummy-cell generation, `exclude_layers` + `exclude_margin_um` keep-out, `use_selection=true`, intuitive `pitch_x_um`/`pitch_y_um` shorthands, and automatic KLayout `row_step (+X)` / `column_step (+Y)` axis normalization (live-verified placing 60 tiles on KLayout `0.30.13` in 1 undo step).
  - Added `layout_import` wrapping `layout.file_info` (read-only zero-pollution inspection of external `.gds`/`.oas` files) and `layout.import_file` (1-undo-step IP/pad-library merge with `on_conflict` and physical `layer_map` remapping), plus `view_navigate(action="list_tabs" | "activate_tab")` for multi-tab KLayout workspaces.
  - Added read-only `lvs_run` wrapping KLayout's native `lvs.run` engine for device netlist extraction and SPICE / structured reference netlist comparison (auto-populating conductor/via stacks from `TechStackProfile` and opening KLayout's Netlist/LVS cross-probe browser; live-verified both pass & mismatch cases on KLayout `0.30.13`).
  - Enabled `.lyp`, `.lyt`, `.lydrc`, `.sp`, `.spice`, `.cir`, `.cdl` file import in the composer file picker & drag-and-drop (preserving local path hints for `tech_inspect`/`drc_run`/`lvs_run` while keeping raw `.gds`/`.oas` binary chat injection blocked).
  - Enhanced `view_navigate(action="show_25d")` to auto-derive a schematic visualization z-stack from `TechStackProfile` or active layout layers when `displays` is omitted (clearly labeled schematic, never fabricating fab film thickness), and added a 1-click **「复制」** button (`#agentCopyBtn`) in every Agent reply footer.
  - Added read-only `net_trace` tool performing exact 2D geometric contact BFS across conductor & via stacks (supporting boxes, polygons, and segmented paths without L-bend AABB false shorts), open-break gap localization, forbidden-net short detection, and non-destructive canvas highlighting (39 registered / 38 LLM-exposed / 33 MCP tools, `117` tests passing).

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
