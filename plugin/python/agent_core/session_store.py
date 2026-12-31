"""Per-GDS isolated durable session log, user facts, and API settings loader."""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

SCHEMA = "klayout-agent-v3"
MAX_FACTS = 25
_LONG_NUMS = re.compile(r"(-?\d+\s*,\s*){12,}")


def store_root() -> Path:
    override = os.environ.get("AGENT_CHANNEL_HOME")
    if override:
        return Path(override)
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or str(Path.home())
    return Path(home) / "KLayout" / "agent_channel"


def config_path() -> Path:
    return store_root() / "config.json"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_layout_path(path: Optional[str]) -> str:
    raw = (path or "").strip()
    if not raw or raw.lower() == "unsaved":
        return "unsaved"
    try:
        resolved = os.path.abspath(raw)
    except OSError:
        resolved = raw
    return resolved.replace("\\", "/")


def current_user() -> str:
    for key in ("AGENT_CHANNEL_USER", "USERNAME", "USER"):
        val = (os.environ.get(key) or "").strip()
        if val:
            return val
    return "local"


def project_id(layout_path: Optional[str], user: Optional[str] = None, doc_id: Optional[str] = None) -> str:
    norm = normalize_layout_path(layout_path)
    if norm == "unsaved" and doc_id:
        norm = "unsaved:%s" % str(doc_id).strip()
    who = (user or current_user()).strip().lower() or "local"
    key = "%s|%s" % (who, norm.lower() if os.name == "nt" else norm)
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def sanitize_text(text: Any, limit: int = 8000) -> str:
    s = str(text or "")
    if "data:image" in s.lower() or "base64," in s[:240].lower():
        return "[已省略图像数据]"
    if "points_dbu" in s or "polygon_points" in s:
        return "[已省略原始坐标点列]"
    if _LONG_NUMS.search(s):
        s = _LONG_NUMS.sub("[已省略长坐标串]", s)
    if len(s) > limit:
        return s[:limit] + "…"
    return s


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(str(tmp), str(path))


def extract_user_facts(text: str) -> list[str]:
    """Extract durable user preferences/identity statements without brittle chat hacks."""
    raw = (text or "").strip()
    if not raw or len(raw) > 240:
        return []
    out: list[str] = []
    m = re.search(r"(?:记住|请记住)?(?:我是|我叫|叫我)\s*([A-Za-z0-9_\u4e00-\u9fff]{1,20})", raw)
    if m:
        name = m.group(1).strip("，。！？,.!?")
        if name and name not in ("谁", "什么", "什么名字", "版图师"):
            out.append("用户称呼：%s" % name)
    m2 = re.search(r"记住[：:，,\s]*(.{3,120})", raw)
    if m2 and not out:
        fact = m2.group(1).strip("。！？")
        if fact:
            out.append(fact)
    return out


class SessionStore:
    """Append-only event/transcript store + compact memory isolated by user + GDS path.

    Every unsaved document receives an isolated unique `doc_id` so two unsaved layouts
    never share transcripts, undo stacks, or project-scoped memory.
    """

    def __init__(
        self,
        layout_path: Optional[str] = None,
        root: Optional[Path] = None,
        doc_id: Optional[str] = None,
    ) -> None:
        self.root = Path(root) if root is not None else store_root()
        self.layout_path = normalize_layout_path(layout_path)
        if self.layout_path == "unsaved":
            self.doc_id = (str(doc_id).strip() if doc_id else uuid.uuid4().hex[:12])
        else:
            self.doc_id = str(doc_id).strip() if doc_id else ""
        self.project_id = project_id(self.layout_path, doc_id=self.doc_id or None)
        self.dir = self.root / "projects" / self.project_id
        self.session_path = self.dir / "session.jsonl"
        self.memory_path = self.dir / "memory.json"
        self.compaction_path = self.dir / "compaction.json"
        self.meta_path = self.dir / "meta.json"

    def rebind(self, layout_path: Optional[str], *, doc_id: Optional[str] = None) -> "SessionStore":
        norm = normalize_layout_path(layout_path)
        clean_doc = str(doc_id).strip() if doc_id else ""
        if norm == "unsaved":
            if self.layout_path == "unsaved" and (not clean_doc or clean_doc == self.doc_id):
                return self
            return SessionStore("unsaved", root=self.root, doc_id=clean_doc or None)
        if norm == self.layout_path:
            return self
        return SessionStore(norm, root=self.root)

    def _ensure_meta(self) -> None:
        if self.meta_path.exists():
            return
        payload = {
            "schema": SCHEMA,
            "project_id": self.project_id,
            "layout_path": self.layout_path,
            "updated": _now(),
        }
        try:
            _atomic_write(self.meta_path, json.dumps(payload, ensure_ascii=False, indent=2))
        except OSError:
            pass

    def append_record(self, role: str, content: str, extra: Optional[dict[str, Any]] = None) -> None:
        clean = sanitize_text(content, limit=12000)
        if not clean and not extra:
            return
        self._ensure_meta()
        rec: dict[str, Any] = {
            "ts": _now(),
            "role": role,
            "content": clean,
        }
        if extra:
            for k, v in extra.items():
                if k in ("data_url", "points_dbu", "polygon_points"):
                    continue
                rec[k] = v
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            with self.session_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass
        if role == "user":
            for fact in extract_user_facts(content):
                self.upsert_fact(fact)

    def load_records(self, limit: int = 200) -> list[dict[str, Any]]:
        if not self.session_path.exists():
            return []
        rows: list[dict[str, Any]] = []
        try:
            for line in self.session_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict) and obj.get("role"):
                    rows.append(obj)
        except OSError:
            return []
        return rows[-limit:] if limit > 0 else rows

    def display_turns(self, limit: int = 40) -> list[dict[str, Any]]:
        """Return UI-ready blocks for restoring recent chat history when reopening a GDS."""
        out: list[dict[str, Any]] = []
        for rec in self.load_records(limit=limit * 3):
            role = str(rec.get("role") or "")
            content = str(rec.get("content") or "")
            if role == "user":
                out.append({"kind": "user", "text": content})
            elif role == "assistant":
                out.append(
                    {
                        "kind": "agent",
                        "text": content,
                        "model": str(rec.get("model") or ""),
                        "ended": str(rec.get("ended") or ""),
                        "elapsed": str(rec.get("elapsed") or ""),
                        "tokens": str(rec.get("tokens") or ""),
                    }
                )
            elif role == "thought":
                out.append(
                    {
                        "kind": "thought",
                        "text": content,
                        "expanded": False,
                        "elapsedMs": int(rec.get("elapsed_ms") or 0),
                    }
                )
            elif role == "tool":
                out.append(
                    {
                        "kind": "tool",
                        "title": str(rec.get("title") or content[:48]),
                        "summary": str(rec.get("summary") or content),
                        "status": str(rec.get("status") or "completed"),
                        "groupId": str(rec.get("group_id") or ""),
                        "elapsedMs": int(rec.get("elapsed_ms") or 0),
                        "detail": str(rec.get("detail") or ""),
                    }
                )
            elif role == "checkpoint":
                out.append({"kind": "checkpoint", **(rec.get("checkpoint") or {})})
        return out[-limit:] if limit > 0 else out

    def clear_transcript(self) -> None:
        """Clear chat history & compaction summary, while keeping durable user facts."""
        for p in (self.session_path, self.compaction_path):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass

    def load_facts(self) -> list[dict[str, Any]]:
        data = self._read_json(self.memory_path)
        facts = data.get("facts") if isinstance(data, dict) else None
        if not isinstance(facts, list):
            return []
        clean = []
        for item in facts:
            if isinstance(item, dict) and item.get("text"):
                clean.append(
                    {
                        "id": str(item.get("id") or ""),
                        "text": sanitize_text(item["text"], 200),
                        "updated": item.get("updated"),
                    }
                )
        return clean[-MAX_FACTS:]

    def upsert_fact(self, text: str) -> None:
        fact = sanitize_text(text, 200).strip()
        if not fact:
            return
        facts = self.load_facts()
        for item in facts:
            if item.get("text") == fact:
                item["updated"] = _now()
                self._write_facts(facts)
                return
        if fact.startswith("用户称呼："):
            facts = [f for f in facts if not str(f.get("text") or "").startswith("用户称呼：")]
        facts.append({"id": "f%d" % (len(facts) + 1), "text": fact, "updated": _now()})
        self._write_facts(facts[-MAX_FACTS:])

    def _write_facts(self, facts: list[dict[str, Any]]) -> None:
        payload = {"schema": SCHEMA, "project_id": self.project_id, "facts": facts, "updated": _now()}
        try:
            _atomic_write(self.memory_path, json.dumps(payload, ensure_ascii=False, indent=2))
        except OSError:
            pass

    def load_compaction_summary(self) -> str:
        data = self._read_json(self.compaction_path)
        return str(data.get("summary") or "").strip()

    def save_compaction_summary(self, summary: str) -> None:
        payload = {"schema": SCHEMA, "summary": sanitize_text(summary, 4000), "updated": _now()}
        try:
            _atomic_write(self.compaction_path, json.dumps(payload, ensure_ascii=False, indent=2))
        except OSError:
            pass

    def _read_json(self, path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}


def _read_windows_cred(targets: tuple[str, ...]) -> str:
    if os.name != "nt":
        return ""
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return ""

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.c_void_p),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    cred_read = advapi.CredReadW
    cred_read.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
    cred_read.restype = wintypes.BOOL
    cred_free = advapi.CredFree
    cred_free.argtypes = [ctypes.c_void_p]
    cred_free.restype = None
    for target in targets:
        ptr = ctypes.POINTER(CREDENTIAL)()
        if not cred_read(target, 1, 0, ctypes.byref(ptr)):
            continue
        try:
            blob_size = int(ptr.contents.CredentialBlobSize)
            blob_ptr = ptr.contents.CredentialBlob
            if not blob_ptr or blob_size <= 0:
                continue
            raw = ctypes.string_at(blob_ptr, blob_size)
            for enc in ("utf-16-le", "utf-8"):
                try:
                    val = raw.decode(enc).strip("\x00").strip()
                except UnicodeDecodeError:
                    continue
                if val:
                    return val
        finally:
            cred_free(ptr)
    return ""


def load_provider_settings(profile: Optional[str] = None) -> dict[str, Any]:
    """Load API profile settings locally (never stored in repository)."""
    prof = (profile or os.environ.get("AGENT_CHANNEL_API_PROFILE") or "deepseek").strip()
    if prof and prof not in ("deepseek", "default"):
        try:
            from access_policy import load_custom_apis

            for item in load_custom_apis():
                if str(item.get("id") or "") == prof:
                    return {
                        "api_key": str(item.get("api_key") or "").strip(),
                        "model": str(item.get("model") or "").strip(),
                        "base_url": str(item.get("base_url") or "").rstrip("/"),
                        "thinking": bool(item.get("thinking")),
                        "profile": prof,
                    }
        except Exception:
            pass

    settings: dict[str, Any] = {
        "api_key": (os.environ.get("DEEPSEEK_API_KEY") or "").strip(),
        "model": (os.environ.get("DEEPSEEK_MODEL") or "deepseek-flash").strip() or "deepseek-flash",
        "base_url": (os.environ.get("DEEPSEEK_BASE_URL") or "https://api.deepseek.com").rstrip("/"),
        "thinking": True,
        "profile": "deepseek",
    }
    cfg = config_path()
    if cfg.exists():
        try:
            loaded = json.loads(cfg.read_text(encoding="utf-8"))
            data = loaded.get("deepseek") if isinstance(loaded.get("deepseek"), dict) else loaded
            if isinstance(data, dict):
                if not settings["api_key"]:
                    settings["api_key"] = str(data.get("api_key") or data.get("key") or "").strip()
                if data.get("model"):
                    settings["model"] = str(data.get("model")).strip()
                if data.get("base_url"):
                    settings["base_url"] = str(data.get("base_url")).rstrip("/")
        except (OSError, json.JSONDecodeError):
            pass
    if not settings["api_key"]:
        settings["api_key"] = _read_windows_cred(
            ("DeepSeek API Key", "DEEPSEEK_API_KEY", "agent-for-klayout/deepseek")
        )
    # Respect explicit user-configured models (e.g., public DeepSeek `deepseek-chat` / `deepseek-reasoner`);
    # never silently overwrite them!
    return settings


def render_transcript_markdown(
    blocks: list[dict[str, Any]],
    *,
    layout_path: str = "",
    exported_at: Optional[str] = None,
) -> str:
    """Format timeline blocks into a clean, shareable Markdown design/DRC audit report."""
    from . import __version__

    fname = Path(layout_path).name if layout_path and layout_path not in ("unsaved", "(未保存)") else "未保存版图"
    ts = exported_at or _now()
    lines: list[str] = [
        "# KLayout 版图设计分析与修改记录",
        "",
        "- **版图文件**：`%s`" % sanitize_text(fname, 120),
        "- **导出时间**：`%s`" % ts,
        "- **工具版本**：`Agent Channel for KLayout v%s`" % __version__,
        "",
        "---",
        "",
    ]
    turn_idx = 0
    for blk in blocks or []:
        if not isinstance(blk, dict):
            continue
        kind = str(blk.get("kind") or "")
        if kind == "user":
            turn_idx += 1
            txt = sanitize_text(blk.get("text") or "", 4000).strip()
            lines.append("## 第 %d 轮 · 设计师需求" % turn_idx)
            lines.append("")
            lines.append("> " + txt.replace("\n", "\n> "))
            lines.append("")
        elif kind == "tool_group":
            items = blk.get("items") or []
            if items:
                lines.append("### 执行步骤与核验")
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    st = "✓" if str(it.get("status") or "") == "completed" else "✕"
                    title = sanitize_text(it.get("title") or "工具", 80)
                    summ = sanitize_text(it.get("summary") or "", 300)
                    lines.append("- %s **%s**：%s" % (st, title, summ) if summ else "- %s **%s**" % (st, title))
                lines.append("")
        elif kind == "drc_clusters":
            clusters = [c for c in (blk.get("clusters") or []) if isinstance(c, dict)]
            tot = int(blk.get("totalViolations") or len(clusters))
            tot_c = int(blk.get("totalClusters") or len(clusters))
            if tot_c < len(clusters):
                tot_c = len(clusters)
            is_lb = bool(blk.get("countIsLowerBound") or blk.get("unverifiedSubcategories"))
            located_sum = sum(int(c.get("count") or 0) for c in clusters)
            unlocated_lb = bool(tot > 0 and tot_c == len(clusters) and located_sum < tot)
            clusters_lb = bool(blk.get("clustersIsLowerBound") or is_lb or unlocated_lb)
            viol_part = ("至少 %d 处（总数待核实）" % tot) if is_lb else ("共 %d 处" % tot)
            if clusters_lb and tot_c == 0:
                c_part = "违例簇数待定位"
            elif clusters_lb:
                c_part = "至少 %d 个违例簇" % tot_c
            else:
                c_part = "共 %d 个违例簇" % tot_c
            if tot_c > len(clusters) and clusters:
                c_part = "%s，当前列出前 %d 个" % (c_part, len(clusters))
            lines.append("### DRC 违例聚簇摘要（%s，%s）" % (viol_part, c_part))
            for c in clusters:
                rule_lbl = str(
                    c.get("rule_id")
                    or "/".join(str(x) for x in (c.get("categories") or []) if x)
                    or c.get("primary_kind")
                    or "DRC"
                )
                lines.append(
                    "- `%s` · 规则 `%s` · 层 `%s` · %d 处"
                    % (
                        str(c.get("cluster_id") or ""),
                        rule_lbl,
                        ",".join(str(x) for x in (c.get("layers") or [])),
                        int(c.get("count") or 1),
                    )
                )
            lines.append("")
        elif kind == "agent":
            txt = sanitize_text(blk.get("text") or "", 12000).strip()
            if txt:
                meta = " · ".join(x for x in (str(blk.get("model") or ""), str(blk.get("elapsed") or ""), str(blk.get("tokens") or "")) if x)
                lines.append("### Agent 分析与回复" + (("（%s）" % meta) if meta else ""))
                lines.append("")
                lines.append(txt)
                lines.append("")
        elif kind == "checkpoint":
            writes = int(blk.get("writes_count") or 0)
            undo_n = int(blk.get("undo_steps") or 0)
            vs = str(blk.get("verify_summary") or blk.get("verify_status") or "")
            lines.append(
                "- **改图交付快照**：写入 %d 项，可撤回 %d 步%s"
                % (writes, undo_n, ("，校验：" + sanitize_text(vs, 180)) if vs else "")
            )
            lines.append("")

    if turn_idx == 0:
        lines.append("（当前对话暂无记录）")
    return "\n".join(lines).rstrip() + "\n"
