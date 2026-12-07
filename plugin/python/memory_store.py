"""On-disk Agent memory, scoped by (user, GDS absolute path).

Lives in the Agent subprocess, not in pya. DeepSeek's context cache is
not memory: this store is. Tool blobs must be spoken summaries only.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

SCHEMA = 1
RECENT_MESSAGES = 16
HISTORY_CHAR_BUDGET = 8000
# v2 L3 window only; v1 assemble keeps 16/8000.
V2_RECENT_MESSAGES = 8
V2_HISTORY_CHAR_BUDGET = 4000
MAX_LAYOUT_CARDS = 12
CARD_INJECT_CHARS = 400
PLAYBOOK_INJECT_MAX = 8
TRANSIENT_CARD_INTENTS = frozenset(("inspect", "chat"))

_NAME_PATTERNS = (
    re.compile(r"我叫\s*([^\s，。,!！？?]{1,20})"),
    re.compile(r"我的名字是\s*([^\s，。,!！？?]{1,20})"),
    re.compile(r"我是\s*([^\s，。,!！？?]{1,20})"),
)
_COORD_MARKERS = ("points_dbu", "pointlist", '"points"', "polygon_points")
_IMAGE_MARKERS = ("data:image", "base64,")
_LONG_NUMS = re.compile(r"(-?\d+\s*,\s*){8,}")


def store_root() -> Path:
    override = os.environ.get("AGENT_CHANNEL_HOME")
    if override:
        return Path(override)
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or str(Path.home())
    return Path(home) / "KLayout" / "agent_channel"


def config_path() -> Path:
    return store_root() / "config.json"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def normalize_layout_path(path: str) -> str:
    raw = (path or "").strip()
    if not raw:
        return "unsaved"
    try:
        return os.path.normcase(os.path.abspath(raw))
    except Exception:
        return raw


def current_user() -> str:
    return (
        os.environ.get("USERNAME")
        or os.environ.get("USER")
        or "local"
    ).strip() or "local"


def project_id(layout_path: str, user: Optional[str] = None) -> str:
    key = "%s|%s" % (user or current_user(), normalize_layout_path(layout_path))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def sanitize_text(text: str, limit: int = 4000) -> str:
    raw = str(text or "")
    lowered = raw.lower()
    if any(mark in lowered for mark in _COORD_MARKERS) or _LONG_NUMS.search(raw):
        return "[已省略坐标]"
    if any(mark in lowered for mark in _IMAGE_MARKERS) or (len(raw) > 8000 and "base64" in lowered):
        return "[已省略截图]"
    if len(raw) > limit:
        return raw[:limit] + "…"
    return raw


def layout_from_params(params: dict) -> str:
    if not isinstance(params, dict):
        return os.environ.get("AGENT_CHANNEL_LAYOUT") or ""
    for key in ("layoutPath", "layout_path", "layout"):
        value = params.get(key)
        if value:
            return str(value)
    return os.environ.get("AGENT_CHANNEL_LAYOUT") or ""


def _layout_file_name(path: str) -> str:
    raw = (path or "").strip()
    if not raw or raw == "unsaved":
        return ""
    return os.path.normcase(Path(raw).name)


def info_belongs_to_layout(bound_path: str, info_file: str) -> bool:
    """False when layout.info came from a different open GDS."""
    raw = (info_file or "").strip()
    if not raw:
        return True
    bound = normalize_layout_path(bound_path)
    if bound in ("", "unsaved"):
        return True
    return normalize_layout_path(raw) == bound


def usable_digest(layout_path: str, digest: Optional[dict]) -> dict:
    """Drop a summary whose file name is not this window's GDS."""
    if not digest or not digest.get("has_view"):
        return {}
    file_name = _layout_file_name(str(digest.get("file") or ""))
    if not file_name:
        return digest
    bound_name = _layout_file_name(layout_path)
    if not bound_name or file_name == bound_name:
        return digest
    return {}


_WHO_MARKERS = ("我是谁", "我叫什么", "我的名字", "刚才说我是谁", "我刚才说")
_JUNK_ASSISTANT = (
    "这是 DeepSeek 测试回复",
    "这是本机千问的测试回复",
    "没有 DeepSeek 开放平台密钥",
    "DeepSeek 密钥无效",
    "本机千问没接上",
    "连不上 DeepSeek",
    "连不上 Ollama",
)
_IDENTITY_ASSISTANT = re.compile(r"^你(?:叫|是)([\u4e00-\u9fffA-Za-z0-9]{1,20})。?$")
_IDENTITY_LEAK = re.compile(r"^你(?:叫|是)([\u4e00-\u9fffA-Za-z0-9]{1,20})。")

MEMORY_POLICY = (
    "【本图持久记忆】只属于当前这张 GDS，换图不会带过去。不要把坐标写进回复。"
    "这些记忆是背景，不是每轮的主题。只有用户问名字、身份、刚才说过什么时才用。"
    "那时只回「你叫某某。」一句，不要只回姓名，也不要夹带证明连通或其它内容。"
    "不要在打招呼、证明连通、查版图或闲聊时主动报出用户姓名，也不要把每句都做成「你叫某某」。"
)


def is_junk_assistant(text: str) -> bool:
    blob = text or ""
    return any(needle in blob for needle in _JUNK_ASSISTANT)


def is_identity_user(text: str) -> bool:
    blob = text or ""
    return any(marker in blob for marker in _WHO_MARKERS)


def is_identity_assistant(text: str, loose: bool = False) -> bool:
    blob = (text or "").strip()
    if _IDENTITY_ASSISTANT.match(blob):
        return True
    return bool(loose and _IDENTITY_LEAK.match(blob))


def strip_identity_prefix(text: str) -> str:
    """Keep a short name reply; drop a leading 「你叫X。」 leak from longer replies."""
    blob = (text or "").strip()
    if not blob or _IDENTITY_ASSISTANT.match(blob):
        return blob
    match = _IDENTITY_LEAK.match(blob)
    if not match:
        return text or ""
    rest = blob[match.end() :].strip()
    return rest if rest else blob


def is_bare_name_reply(text: str, name: str) -> bool:
    if not name:
        return False
    blob = (text or "").strip().strip("。.")
    return blob == name


def recall_name_reply(messages: list) -> str:
    last = ""
    if messages:
        last = str(messages[-1].get("content") or "")
    if not any(marker in last for marker in _WHO_MARKERS):
        return ""
    blob = "\n".join(str(m.get("content") or "") for m in messages[:-1])
    match = re.search(r"用户自称\s*([^\s。，,\n]+)", blob)
    if match:
        return "你叫%s。" % match.group(1)
    match = re.search(r"我(?:是|叫)\s*([^\s，。,!！？?\n]{1,20})", blob)
    if match:
        name = match.group(1).strip("的了吧呀啊")
        if name and name not in ("谁", "什么", "助手"):
            return "你叫%s。" % name
    return ""


def extract_user_facts(text: str) -> list[str]:
    src = (text or "").strip()
    if not src:
        return []
    facts = []
    for pat in _NAME_PATTERNS:
        match = pat.search(src)
        if not match:
            continue
        name = match.group(1).strip("的了吧呀啊")
        skip = ("助手", "嵌在", "KLayout", "klayout", "机器人", "AI", "谁", "什么")
        if not name or any(bit in name for bit in skip):
            continue
        facts.append("用户自称%s" % name)
        break
    return facts


def digest_from_info(info: Optional[dict]) -> dict:
    if not info or not info.get("has_view"):
        return {"has_view": False}
    layers = []
    for ly in (info.get("layers") or [])[:16]:
        if isinstance(ly, dict) and ly.get("layer") is not None:
            layers.append("%s/%s" % (ly.get("layer"), ly.get("datatype", 0)))
        elif ly is not None:
            layers.append(str(ly))
    raw_file = info.get("file") or ""
    file_name = Path(raw_file).name if raw_file else ""
    return {
        "has_view": True,
        "cell": info.get("cell") or "",
        "file": file_name,
        "n_layers": len(info.get("layers") or []),
        "n_top": len(info.get("top_cells") or []),
        "layers": layers,
    }


def format_digest(digest: Optional[dict]) -> str:
    if not digest or not digest.get("has_view"):
        return ""
    layers = "、".join(digest.get("layers") or []) or "无"
    return (
        "【当前版图摘要】单元 {cell}，文件 {file}，"
        "顶层 {n_top} 个，图层 {n_layers} 个：{layers}。"
        "没有多边形坐标。"
    ).format(
        cell=digest.get("cell") or "(无)",
        file=digest.get("file") or "(未保存)",
        n_top=digest.get("n_top") or 0,
        n_layers=digest.get("n_layers") or 0,
        layers=layers,
    )


def format_facts(facts: list[dict]) -> str:
    lines = [str(item.get("text") or "").strip() for item in facts if item.get("text")]
    lines = [line for line in lines if line]
    if not lines:
        return ""
    return "【本图持久记忆】（换一张 GDS 不会带过来）\n- " + "\n- ".join(lines[:12])


def _newest_cards(cards: list) -> list[dict]:
    clean = []
    for item in cards or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("intent") or "") in TRANSIENT_CARD_INTENTS:
            continue
        clean.append(item)
    return clean[-MAX_LAYOUT_CARDS:]


def _next_auto_card_id(cards: list) -> str:
    used = set()
    max_n = 0
    for item in cards or []:
        if not isinstance(item, dict):
            continue
        ident = str(item.get("id") or "")
        if not ident:
            continue
        used.add(ident)
        if ident.startswith("c") and ident[1:].isdigit():
            max_n = max(max_n, int(ident[1:]))
    n = max_n + 1
    while True:
        ident = "c%03d" % n
        if ident not in used:
            return ident
        n += 1


def format_cards(cards: list) -> str:
    chunks = []
    for card in _newest_cards(cards):
        if str(card.get("intent") or "") in TRANSIENT_CARD_INTENTS:
            continue
        blob = json.dumps(card, ensure_ascii=False, separators=(",", ":"))
        if len(blob) > CARD_INJECT_CHARS:
            blob = blob[:CARD_INJECT_CHARS] + "…"
        chunks.append(blob)
    if not chunks:
        return ""
    return "【本图作业卡】\n" + "\n".join(chunks)


def format_playbook(bullets: list) -> str:
    lines = []
    for item in bullets or []:
        if not isinstance(item, dict):
            continue
        try:
            strikes = int(item.get("strikes") or 0)
        except (TypeError, ValueError):
            strikes = 0
        if strikes < 3:
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        if len(text) > 200:
            text = text[:200] + "…"
        lines.append("- " + text)
        if len(lines) >= PLAYBOOK_INJECT_MAX:
            break
    if not lines:
        return ""
    return "【本图配方】\n" + "\n".join(lines)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class MemoryStore:
    def __init__(self, layout_path: str = "", root: Optional[Path] = None) -> None:
        self.root = Path(root) if root is not None else store_root()
        self.user = current_user()
        self.layout_path = normalize_layout_path(layout_path)
        self.project_id = project_id(self.layout_path, self.user)
        self.project_dir = self.root / "projects" / self.project_id
        self.session_path = self.project_dir / "session.jsonl"
        self.memory_path = self.project_dir / "memory.json"
        self.digest_path = self.project_dir / "layout_digest.json"
        self.cards_path = self.project_dir / "layout_cards.json"
        self.last_check_path = self.project_dir / "last_check.json"
        self.playbook_path = self.project_dir / "playbook.json"
        self.meta_path = self.project_dir / "meta.json"
        self.project_dir.mkdir(parents=True, exist_ok=True)
        self._write_meta()

    def rebind(self, layout_path: str) -> "MemoryStore":
        nxt = normalize_layout_path(layout_path)
        if nxt == self.layout_path:
            return self
        return MemoryStore(nxt, root=self.root)

    def apply_info(self, info: dict) -> "MemoryStore":
        """Keep digest on this window. Ignore layout.info from another KLayout."""
        if not isinstance(info, dict):
            return self
        raw_file = info.get("file") or ""
        if not info_belongs_to_layout(self.layout_path, raw_file):
            return self
        self.set_digest(digest_from_info(info))
        if raw_file:
            return self.rebind(raw_file)
        return self

    def _write_meta(self) -> None:
        payload = {
            "schema": SCHEMA,
            "project_id": self.project_id,
            "file": Path(self.layout_path).name if self.layout_path != "unsaved" else "unsaved",
            "updated": _now(),
        }
        try:
            _atomic_write(self.meta_path, json.dumps(payload, ensure_ascii=False, indent=2))
        except OSError:
            pass

    def append(self, role: str, content: str, extra: Optional[dict] = None) -> None:
        record = {
            "ts": _now(),
            "role": role,
            "content": sanitize_text(content),
        }
        if extra:
            for key, value in extra.items():
                if key in ("ts", "role", "content"):
                    continue
                if isinstance(value, str):
                    record[key] = sanitize_text(value, 500)
                elif isinstance(value, (int, float, bool)) or value is None:
                    record[key] = value
        try:
            self.project_dir.mkdir(parents=True, exist_ok=True)
            with self.session_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
        except OSError:
            pass
        if role == "user":
            for fact in extract_user_facts(content):
                self.upsert_fact(fact)

    def clear_transcript(self) -> None:
        """Wipe session.jsonl for a new chat. Facts stay."""
        try:
            _atomic_write(self.session_path, "")
        except OSError:
            pass

    def _raw_records(self) -> list[dict]:
        if not self.session_path.exists():
            return []
        try:
            lines = self.session_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            role = item.get("role")
            content = sanitize_text(item.get("content") or "")
            if role not in ("user", "assistant", "tool", "thought") or not content:
                continue
            out.append({"role": role, "content": content})
        return out

    def _self_name(self) -> str:
        for item in self.load_facts():
            text = str(item.get("text") or "")
            if text.startswith("用户自称"):
                return text[len("用户自称") :].strip()
        return ""

    def _assistant_is_identity(self, content: str, name: str = "", loose: bool = False) -> bool:
        return is_identity_assistant(content, loose=loose) or is_bare_name_reply(content, name)

    def _cleaned_records(self, strip_identity: bool, include_thought: bool = False) -> list[dict]:
        cleaned = []
        name = self._self_name() if strip_identity else ""
        for item in self._raw_records():
            role = item["role"]
            content = item["content"]
            if role == "thought":
                if include_thought and content:
                    cleaned.append({"role": "thought", "content": content, "kind": "thought"})
                continue
            if role == "assistant" and is_junk_assistant(content):
                continue
            if strip_identity and role == "user" and is_identity_user(content):
                continue
            if strip_identity and role == "assistant" and self._assistant_is_identity(content, name, loose=True):
                continue
            mapped = "user" if role == "tool" else role
            text = ("[工具摘要]\n" + content) if role == "tool" else content
            if cleaned and cleaned[-1]["role"] == mapped and cleaned[-1]["content"] == text:
                continue
            cleaned.append({"role": mapped, "content": text, "kind": role})
        return cleaned

    def load_recent(self, limit: int = RECENT_MESSAGES, budget: int = HISTORY_CHAR_BUDGET) -> list[dict]:
        facts = self.load_facts()
        has_name = any("用户自称" in (item.get("text") or "") for item in facts)
        out = [{"role": item["role"], "content": item["content"]} for item in self._cleaned_records(strip_identity=has_name)]
        if limit > 0:
            out = out[-limit:]
        return _trim_history(out, budget)

    def display_turns(self, limit: int = 12) -> list[dict]:
        rows = []
        for item in self._cleaned_records(strip_identity=False, include_thought=True):
            if item.get("role") == "assistant":
                rows.append(dict(item, content=strip_identity_prefix(item.get("content") or "")))
            else:
                rows.append(item)
        rows = self._drop_unpaired_users(
            self._keep_last_identity_pair(self._collapse_identity_runs(rows))
        )
        mapped = []
        for item in rows:
            kind = item.get("kind") or item.get("role")
            if kind == "assistant":
                mapped.append({"kind": "agent", "text": item["content"]})
            elif kind == "tool":
                mapped.append({"kind": "tool", "text": item["content"], "status": "completed", "title": item["content"][:40]})
            elif kind == "thought":
                mapped.append({"kind": "thought", "text": item["content"], "expanded": False})
            else:
                mapped.append({"kind": "user", "text": item["content"]})
        if limit > 0:
            mapped = mapped[-limit:]
        if mapped and mapped[0]["kind"] == "agent":
            mapped = mapped[1:]
        return mapped

    def _collapse_identity_runs(self, rows: list[dict]) -> list[dict]:
        name = self._self_name()
        out = []
        i = 0
        while i < len(rows):
            role = rows[i].get("role")
            text = rows[i].get("content") or ""
            if role == "user" and is_identity_user(text):
                j = i
                last_user = rows[i]
                last_asst = None
                while j < len(rows):
                    cur = rows[j]
                    if cur.get("role") == "user" and is_identity_user(cur.get("content") or ""):
                        last_user = cur
                        j += 1
                        continue
                    if cur.get("role") == "assistant" and self._assistant_is_identity(cur.get("content") or "", name):
                        last_asst = cur
                        j += 1
                        continue
                    break
                out.append(last_user)
                if last_asst is not None:
                    out.append(last_asst)
                i = j
                continue
            out.append(rows[i])
            i += 1
        return out

    def _keep_last_identity_pair(self, rows: list[dict]) -> list[dict]:
        name = self._self_name()
        last_user = last_asst = None
        for i, item in enumerate(rows):
            if item.get("role") == "user" and is_identity_user(item.get("content") or ""):
                last_user = i
            if item.get("role") == "assistant" and self._assistant_is_identity(item.get("content") or "", name):
                last_asst = i
        keep = set()
        if last_user is not None:
            keep.add(last_user)
        if last_asst is not None:
            keep.add(last_asst)
        out = []
        for i, item in enumerate(rows):
            if item.get("role") == "user" and is_identity_user(item.get("content") or "") and i not in keep:
                continue
            if item.get("role") == "assistant" and self._assistant_is_identity(item.get("content") or "", name) and i not in keep:
                continue
            out.append(item)
        return out

    def _drop_unpaired_users(self, rows: list[dict]) -> list[dict]:
        out = []
        n = len(rows)
        for i, item in enumerate(rows):
            if item.get("role") == "user":
                j = i + 1
                while j < n and rows[j].get("role") == "thought":
                    j += 1
                nxt = rows[j] if j < n else None
                if nxt is None or nxt.get("role") not in ("assistant", "tool"):
                    continue
            out.append(item)
        return out

    def load_facts(self) -> list[dict]:
        data = self._read_json(self.memory_path)
        facts = data.get("facts") if isinstance(data, dict) else None
        if not isinstance(facts, list):
            return []
        clean = []
        for item in facts:
            if not isinstance(item, dict):
                continue
            text = sanitize_text(str(item.get("text") or ""), 200)
            if text and text != "[已省略坐标]":
                clean.append({"id": item.get("id") or "", "text": text, "updated": item.get("updated")})
        return clean[:20]

    def upsert_fact(self, text: str) -> None:
        fact = sanitize_text(text, 200).strip()
        if not fact or fact == "[已省略坐标]":
            return
        facts = self.load_facts()
        for item in facts:
            if item.get("text") == fact:
                item["updated"] = _now()
                self._write_memory(facts)
                return
        if fact.startswith("用户自称"):
            facts = [item for item in facts if not str(item.get("text") or "").startswith("用户自称")]
        facts.append({"id": "f%s" % (len(facts) + 1), "text": fact, "updated": _now()})
        self._write_memory(facts[-20:])

    def load_digest(self) -> dict:
        data = self._read_json(self.digest_path)
        return data if isinstance(data, dict) else {}

    def set_digest(self, digest: dict) -> None:
        payload = dict(digest or {})
        payload["updated"] = _now()
        try:
            _atomic_write(self.digest_path, json.dumps(payload, ensure_ascii=False, indent=2))
        except OSError:
            pass

    def load_cards(self) -> list[dict]:
        data = self._read_json(self.cards_path)
        cards = data.get("cards") if isinstance(data, dict) else None
        if not isinstance(cards, list):
            return []
        return _newest_cards(cards)

    def save_cards(self, cards: list) -> None:
        payload = {
            "schema": SCHEMA,
            "project_id": self.project_id,
            "cards": _newest_cards(cards),
            "updated": _now(),
        }
        try:
            _atomic_write(self.cards_path, json.dumps(payload, ensure_ascii=False, indent=2))
        except OSError:
            pass

    def upsert_card(self, card: dict) -> Optional[dict]:
        if not isinstance(card, dict):
            return None
        if str(card.get("intent") or "") in TRANSIENT_CARD_INTENTS:
            return None
        payload = dict(card)
        ident = str(payload.get("id") or "").strip()
        cards = self.load_cards()
        if not ident:
            ident = _next_auto_card_id(cards)
        payload["id"] = ident
        for i, item in enumerate(cards):
            if str(item.get("id") or "") == ident:
                cards[i] = payload
                self.save_cards(cards)
                return payload
        cards.append(payload)
        self.save_cards(cards)
        return payload

    def load_last_check(self) -> Optional[dict]:
        data = self._read_json(self.last_check_path)
        if not isinstance(data, dict) or not data.get("card"):
            return None
        return data

    def save_last_check(self, card: dict, snap: Optional[dict] = None) -> Optional[dict]:
        if not isinstance(card, dict):
            return None
        payload = {
            "schema": SCHEMA,
            "project_id": self.project_id,
            "card": dict(card),
            "snap": dict(snap or {}),
            "updated": _now(),
        }
        try:
            _atomic_write(self.last_check_path, json.dumps(payload, ensure_ascii=False, indent=2))
        except OSError:
            return None
        return payload

    def load_playbook(self) -> list[dict]:
        data = self._read_json(self.playbook_path)
        bullets = data.get("bullets") if isinstance(data, dict) else None
        if not isinstance(bullets, list):
            return []
        return [item for item in bullets if isinstance(item, dict)]

    def save_playbook(self, bullets: list) -> None:
        clean = [item for item in (bullets or []) if isinstance(item, dict)]
        payload = {
            "schema": SCHEMA,
            "project_id": self.project_id,
            "bullets": clean[-PLAYBOOK_INJECT_MAX:],
            "updated": _now(),
        }
        try:
            _atomic_write(self.playbook_path, json.dumps(payload, ensure_ascii=False, indent=2))
        except OSError:
            pass

    def clear_playbook(self) -> None:
        self.save_playbook([])

    def assemble_messages(
        self,
        system: str,
        user_text: str,
        extra_user: str = "",
        *,
        loop_mode: str = "v1",
    ) -> list[dict]:
        # L0 is the caller's SYSTEM string; do not rewrite it.
        messages = [{"role": "system", "content": system}]
        try:
            from craft import format_craft

            craft = format_craft(user_text)
        except Exception:
            craft = ""
        if craft:
            messages.append({"role": "system", "content": craft})
        cards = format_cards(self.load_cards())
        if cards:
            messages.append({"role": "system", "content": cards})
        playbook = format_playbook(self.load_playbook())
        if playbook:
            messages.append({"role": "system", "content": playbook})
        facts = format_facts(self.load_facts())
        if facts:
            messages.append({"role": "system", "content": facts})
        digest = format_digest(usable_digest(self.layout_path, self.load_digest()))
        if digest:
            messages.append({"role": "system", "content": digest})
        if str(loop_mode or "").strip().lower() == "v2":
            messages.extend(self.load_recent(V2_RECENT_MESSAGES, V2_HISTORY_CHAR_BUDGET))
        else:
            messages.extend(self.load_recent())
        content = user_text
        if extra_user:
            content = user_text + "\n\n" + extra_user
        messages.append({"role": "user", "content": content})
        return messages

    def _write_memory(self, facts: list[dict]) -> None:
        payload = {"schema": SCHEMA, "project_id": self.project_id, "facts": facts, "updated": _now()}
        try:
            _atomic_write(self.memory_path, json.dumps(payload, ensure_ascii=False, indent=2))
        except OSError:
            pass

    def _read_json(self, path: Path) -> dict:
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}


def _trim_history(items: list[dict], budget: int) -> list[dict]:
    if not items:
        return []
    kept: list[dict] = []
    used = 0
    for item in reversed(items):
        size = len(item.get("content") or "")
        if kept and used + size > budget:
            break
        kept.append(item)
        used += size
    kept.reverse()
    if kept and kept[0]["role"] != "user":
        for i, item in enumerate(kept):
            if item["role"] == "user":
                kept = kept[i:]
                break
    return kept


def load_deepseek_settings() -> dict:
    """API key stays on this machine. Never called from pya."""
    profile = (os.environ.get("AGENT_CHANNEL_API_PROFILE") or "").strip()
    if profile and profile not in ("deepseek", "default"):
        try:
            from access_policy import load_custom_apis

            for item in load_custom_apis():
                if str(item.get("id") or "") != profile:
                    continue
                return {
                    "api_key": str(item.get("api_key") or "").strip(),
                    "model": str(item.get("model") or "").strip(),
                    "base_url": str(item.get("base_url") or "").rstrip("/"),
                    "profile": profile,
                }
        except Exception:
            pass
    settings = {
        "api_key": (os.environ.get("DEEPSEEK_API_KEY") or "").strip(),
        "model": (os.environ.get("DEEPSEEK_MODEL") or "deepseek-flash").strip() or "deepseek-flash",
        "base_url": (os.environ.get("DEEPSEEK_BASE_URL") or "https://api.deepseek.com").rstrip("/"),
        "profile": "deepseek",
    }
    data = {}
    path = config_path()
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded.get("deepseek") if isinstance(loaded.get("deepseek"), dict) else loaded
        except (OSError, json.JSONDecodeError):
            data = {}
    if isinstance(data, dict):
        if not settings["api_key"]:
            settings["api_key"] = str(data.get("api_key") or data.get("key") or "").strip()
        if data.get("model"):
            settings["model"] = str(data.get("model")).strip()
        if data.get("base_url"):
            settings["base_url"] = str(data.get("base_url")).rstrip("/")
    if not settings["api_key"]:
        settings["api_key"] = _read_windows_cred(
            ("DeepSeek API Key", "DEEPSEEK_API_KEY", "agent-for-klayout/deepseek")
        )
    if settings["model"] in ("deepseek-chat", "deepseek-reasoner"):
        settings["model"] = "deepseek-flash"
    return settings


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
    generic = 1
    for target in targets:
        ptr = ctypes.POINTER(CREDENTIAL)()
        if not cred_read(target, generic, 0, ctypes.byref(ptr)):
            continue
        try:
            blob_size = int(ptr.contents.CredentialBlobSize)
            blob_ptr = ptr.contents.CredentialBlob
            if not blob_ptr or blob_size <= 0:
                continue
            raw = ctypes.string_at(blob_ptr, blob_size)
            for encoding in ("utf-16-le", "utf-8"):
                try:
                    text = raw.decode(encoding).strip("\x00").strip()
                except UnicodeDecodeError:
                    continue
                if text:
                    return text
        finally:
            cred_free(ptr)
    return ""
