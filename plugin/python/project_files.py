"""Read-only sandbox for the current GDS project's text files.

Not a shell. No cmd/powershell, no exec.python, no GDS/OAS bytes,
no polygon dumps. Paths stay under the inferred project root.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

TEXT_EXTS = {
    ".md",
    ".txt",
    ".py",
    ".drc",
    ".lydrc",
    ".lyp",
    ".lyt",
    ".lym",
    ".sp",
    ".spice",
    ".cir",
    ".cdl",
    ".xml",
    ".json",
    ".yml",
    ".yaml",
    ".toml",
    ".ini",
    ".cfg",
    ".html",
    ".css",
    ".js",
    ".ts",
    ".ps1",
    ".bat",
    ".csv",
    ".rst",
    ".gitignore",
}
IMAGE_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".bmp",
}
SKIP_EXTS = {
    ".gds",
    ".oas",
    ".gds2",
    ".lyrdb",
    ".mp4",
    ".avi",
    ".pyc",
    ".pyo",
    ".dll",
    ".exe",
    ".bin",
}
SKIP_DIR_NAMES = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
}
SKIP_RECURSE = SKIP_DIR_NAMES | {"demo-frames", "live-check", "week-1124", "slides"}
MAX_LIST = 80
MAX_FILE_BYTES = 24_000
MAX_TOTAL_BYTES = 72_000
MAX_READS = 6
MAX_DEPTH = 3
_LONG_NUMS = re.compile(r"(-?\d+\s*,\s*){8,}")


def _norm(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def _score_root(folder: Path) -> int:
    if not folder.is_dir():
        return 0
    score = 0
    try:
        names = {p.name for p in folder.iterdir()}
    except OSError:
        return 0
    lower = {n.lower() for n in names}
    if ".git" in lower:
        score += 4
    if "readme.md" in lower or "readme.txt" in lower:
        score += 3
    if "grain.xml" in lower:
        score += 2
    if any(n.startswith("说明") and n.lower().endswith((".md", ".txt")) for n in names):
        score += 4
    if any(n.lower().endswith(".drc") for n in names):
        score += 2
    py_count = sum(1 for n in names if n.lower().endswith(".py"))
    if py_count >= 2:
        score += 2
    elif py_count:
        score += 1
    return score


_GENERIC_DIR_NAMES = {
    "downloads", "desktop", "documents", "onedrive", "tmp", "temp",
    "下载", "桌面", "文档",
}
_LAYOUT_SIDE_EXTS = {".drc", ".lydrc", ".lyp", ".lyt", ".lym", ".lef", ".def", ".lvs", ".lylvs"}
_LAYOUT_EXACT_NAMES = {
    "klayout_tech.json", "tech_profile.json", "klayout_agent.md",
    "layermap.txt", "layermap.json", "layers.json", "layers.txt",
}
_LAYOUT_DOC_KEYWORDS = (
    "drc", "lvs", "pdk", "layermap", "layer_map", "klayout", "gds", "oas",
    "mask", "panel", "pad", "via", "版图", "工艺", "图层", "层定义", "线宽", "间距",
)
_SENSITIVE_OR_NOISE = (
    "desktop.ini", "thumbs.db", ".ds_store",
    "recovery", "secret", "password", "passwd", "credential", "api_key", "apikey",
    "private_key", "id_rsa", "id_ed25519", "cookie", "proxy_list",
)


def _is_sensitive_or_noise_file(name: str) -> bool:
    low = (name or "").strip().lower()
    if not low:
        return True
    if low == ".env" or low.startswith(".env.") or low.endswith((".pem", ".key", ".p12", ".pfx")):
        return True
    return any(tok in low for tok in _SENSITIVE_OR_NOISE)


def _is_generic_user_dir(folder: Path) -> bool:
    try:
        resolved = _norm(folder)
        if resolved.parent == resolved:
            return True
        home = _norm(Path.home())
        if resolved == home:
            return True
        if resolved.name.lower() in _GENERIC_DIR_NAMES:
            return True
    except Exception:
        return False
    return False


_PROJECT_ROOT_MARKERS = {".git", ".klayout-agent", "grain.xml", "klayout_tech.json", "tech_profile.json", "klayout_agent.md"}


def _is_recognized_project(folder: Path) -> bool:
    if _is_generic_user_dir(folder):
        return False
    try:
        names = {p.name for p in folder.iterdir()}
    except OSError:
        return False
    lower = {n.lower() for n in names}
    if lower & _PROJECT_ROOT_MARKERS:
        return True
    return _score_root(folder) >= 3


def _matches_layout_sidecar(rel: str, gds_stem: str = "") -> bool:
    p = Path(rel)
    ext = p.suffix.lower()
    low = p.name.lower()
    if _is_sensitive_or_noise_file(p.name):
        return False
    if ext in _LAYOUT_SIDE_EXTS:
        return True
    if low in _LAYOUT_EXACT_NAMES:
        return True
    if gds_stem and len(gds_stem) >= 4 and gds_stem.lower() in low:
        return True
    if ext in (".md", ".txt", ".json", ".yml", ".yaml", ".csv", ".py") and any(k in low for k in _LAYOUT_DOC_KEYWORDS):
        return True
    return False


def find_project_root(layout_path: str) -> Optional[Path]:
    raw = (layout_path or "").strip()
    if not raw or raw.lower() in ("unsaved",):
        return None
    try:
        start = _norm(Path(raw))
    except (OSError, ValueError):
        return None
    if start.is_file():
        start = start.parent
    if not start.exists():
        return None
    if _is_generic_user_dir(start):
        return start
    cur = start
    best = (start, _score_root(start))
    for _ in range(4):
        if _is_generic_user_dir(cur):
            break
        score = _score_root(cur)
        if score >= 3:
            return cur
        if score > best[1]:
            best = (cur, score)
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    return best[0]


def _is_within(root: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


def _rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.name


def list_project_files(root: Path, limit: int = MAX_LIST, *, gds_stem: str = "") -> list[str]:
    root = _norm(root)
    out: list[str] = []
    if not root.is_dir():
        return out
    strict_sidecar = not _is_recognized_project(root)

    def walk(folder: Path, depth: int) -> None:
        if len(out) >= limit:
            return
        try:
            entries = sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return
        for item in entries:
            if len(out) >= limit:
                return
            name = item.name
            if name in SKIP_DIR_NAMES or name.startswith("."):
                if name not in (".gitignore",):
                    continue
            if item.is_dir():
                if strict_sidecar:
                    continue
                rel = _rel(root, item) + "/"
                if rel not in out:
                    out.append(rel)
                if name in SKIP_RECURSE or depth >= MAX_DEPTH:
                    if name == "out":
                        try:
                            nested = sorted(item.iterdir(), key=lambda p: p.name.lower())
                        except OSError:
                            nested = []
                        added = 0
                        for child in nested:
                            if added >= 8 or len(out) >= limit:
                                break
                            if child.is_file() and child.suffix.lower() not in SKIP_EXTS and not _is_sensitive_or_noise_file(child.name):
                                out.append(_rel(root, child))
                                added += 1
                    continue
                walk(item, depth + 1)
                continue
            ext = item.suffix.lower()
            if ext in SKIP_EXTS or _is_sensitive_or_noise_file(name):
                continue
            if ext in TEXT_EXTS or item.name.lower() in ("makefile", "license"):
                rel = _rel(root, item)
                if strict_sidecar and not _matches_layout_sidecar(rel, gds_stem=gds_stem):
                    continue
                out.append(rel)

    walk(root, 0)
    return out[:limit]


def _looks_binary(raw: bytes) -> bool:
    if b"\x00" in raw[:512]:
        return True
    head = raw[:24].lstrip()
    if head.startswith(b"HEADER") or head.startswith(b"GDS"):
        return True
    return False


def _sanitize_body(text: str, limit: int = MAX_FILE_BYTES) -> str:
    if _LONG_NUMS.search(text) or "points_dbu" in text or "polygon_points" in text:
        return "[已省略坐标]"
    lowered = text.lower()
    if "data:image" in lowered or "base64," in lowered[:200]:
        return "[已省略截图]"
    if len(text) > limit:
        return text[:limit] + "\n…（已截断）"
    return text


def resolve_under_root(root: Path, rel: str) -> Optional[Path]:
    if not rel or rel.strip() != rel.strip().replace("\x00", ""):
        return None
    raw = rel.replace("\\", "/").strip()
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return None
    if ".." in Path(raw).parts:
        return None
    root = _norm(root)
    candidate = _norm(root / raw)
    if not _is_within(root, candidate):
        return None
    return candidate


def read_project_file(root: Path, rel: str, limit: int = MAX_FILE_BYTES) -> tuple[str, str]:
    path = resolve_under_root(root, rel)
    if path is None:
        return rel, "[拒绝：路径不在当前工程内]"
    if not path.is_file():
        return rel, "[不是文件]"
    if _is_sensitive_or_noise_file(path.name):
        return rel, "[拒绝：敏感或系统噪声文件，不予读取]"
    ext = path.suffix.lower()
    if ext in SKIP_EXTS:
        return rel, "[跳过二进制或版图文件]"
    if ext not in TEXT_EXTS and path.name.lower() not in ("makefile", "license"):
        return rel, "[跳过非文本扩展名]"
    try:
        size = path.stat().st_size
    except OSError as exc:
        return rel, "[读失败：%s]" % exc
    if size > 400_000:
        return rel, "[文件过大，未读]"
    try:
        raw = path.read_bytes()[: limit + 8]
    except OSError as exc:
        return rel, "[读失败：%s]" % exc
    if _looks_binary(raw):
        return rel, "[跳过二进制]"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    return rel, _sanitize_body(text, limit)


def _pick_key_files(listed: list[str], user_text: str = "") -> list[str]:
    wanted: list[str] = []
    blob = user_text or ""
    for rel in listed:
        name = Path(rel).name
        if name and name in blob and rel not in wanted and not rel.endswith("/"):
            wanted.append(rel)
    ranked: list[tuple[int, str]] = []
    for rel in listed:
        if rel.endswith("/"):
            continue
        name = Path(rel).name
        lower = name.lower()
        parent = Path(rel).parent.as_posix()
        score = 0
        if name.startswith("说明") and lower.endswith((".md", ".txt")):
            score = 100
        elif lower.startswith("readme"):
            score = 90
        elif lower == "grain.xml":
            score = 70
        elif lower.endswith(".drc") and parent in (".", ""):
            score = 60
        elif lower.endswith(".md") and parent in (".", ""):
            score = 50
        elif lower.endswith(".py") and parent in (".", ""):
            score = 30
        if score:
            ranked.append((score, rel))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    for _score, rel in ranked:
        if rel not in wanted:
            wanted.append(rel)
        if len(wanted) >= MAX_READS:
            break
    return wanted[:MAX_READS]


def inspect_project(layout_path: str, user_text: str = "") -> tuple[dict, str]:
    root = find_project_root(layout_path)
    if root is None:
        payload = {"ok": False, "reason": "no-root"}
        spoken = (
            "当前没有打开的 GDS，或找不到工程目录。"
            "打开一张版图后再说「读一下当前工程源码」。"
            "不会跑终端，也不会读 GDS 坐标。"
        )
        return payload, spoken
    gds_stem = Path(layout_path).stem if layout_path else ""
    strict_sidecar = not _is_recognized_project(root)
    listed = list_project_files(root, gds_stem=gds_stem)
    picks = _pick_key_files(listed, user_text)
    reads = []
    used = 0
    for rel in picks:
        remain = MAX_TOTAL_BYTES - used
        if remain < 800:
            break
        name, body = read_project_file(root, rel, limit=min(MAX_FILE_BYTES, remain))
        reads.append({"path": name, "text": body})
        used += len(body)

    info_spoken = ""
    info_ok = False
    if not os.environ.get("AGENT_CHANNEL_SKIP_KLINK"):
        try:
            from klink_bridge import call_klink, summarize_layout_info

            info = call_klink("layout.info", {"verbosity": "normal"}, timeout=4.0)
            if isinstance(info, dict):
                info_spoken = summarize_layout_info(info)
                info_ok = True
        except Exception:
            info_spoken = ""

    gds_name = Path(layout_path).name if layout_path else ""
    lines = [
        "**工程文本（主依据）**",
        "- 工程根：`%s`%s" % (root.name, "（非独立版图工程目录，已启用严格过滤，仅检索与本 GDS 相关的 .drc / 图层表 / 版图文档）" if strict_sidecar else ""),
        "- 当前 GDS：`%s`" % (gds_name or "（未保存）"),
        "- 只读文本，没有多边形坐标，没有跑终端。",
        "",
        "**目录（节选）**",
    ]
    if not listed:
        lines.append("- （该目录下未发现与本 GDS 配套的 .drc / 图层表 / 版图说明文档）")
    for rel in listed[:40]:
        lines.append("- `%s`" % rel)
    if len(listed) > 40:
        lines.append("- …共 %s 条" % len(listed))
    for item in reads:
        lines.append("")
        lines.append("### `%s`" % item["path"])
        lines.append("")
        lines.append(item["text"])
    if info_spoken:
        lines.append("")
        lines.append("**版图摘要（layout.info，辅助）**")
        lines.append(info_spoken)
    lines.append("")
    lines.append("视口截图不是认项目的主依据。若要对照当前视口像素，再说「截图」。")
    spoken = "\n".join(lines)
    payload = {
        "ok": True,
        "root": root.name,
        "gds": gds_name,
        "files": listed,
        "read": [item["path"] for item in reads],
        "layout_info": info_ok,
    }
    return payload, spoken


def summarize_listing(layout_path: str) -> str:
    root = find_project_root(layout_path)
    if root is None:
        return "没有工程根。"
    listed = list_project_files(root)
    return "`%s`：%s" % (root.name, "、".join("`%s`" % x for x in listed[:20]))


def load_user_attachment(path: str, limit: int = MAX_FILE_BYTES) -> dict:
    """User-picked or pasted file. GDS/OAS still refused. Images are tagged, not dumped as bytes."""
    raw_path = (path or "").strip().strip('"')
    if not raw_path:
        return {"ok": False, "kind": "", "name": "", "path": "", "text": "", "error": "空路径"}
    try:
        target = Path(raw_path).expanduser()
        try:
            target = target.resolve()
        except OSError:
            pass
    except (OSError, ValueError):
        return {"ok": False, "kind": "", "name": Path(raw_path).name, "path": raw_path, "text": "", "error": "路径无效"}
    name = target.name or raw_path
    if not target.is_file():
        return {"ok": False, "kind": "", "name": name, "path": str(target), "text": "", "error": "不是文件"}
    ext = target.suffix.lower()
    try:
        size = target.stat().st_size
    except OSError as exc:
        return {"ok": False, "kind": "", "name": name, "path": str(target), "text": "", "error": str(exc)}
    if ext in SKIP_EXTS:
        return {
            "ok": False,
            "kind": "",
            "name": name,
            "path": str(target),
            "text": "",
            "error": "不导入版图或可执行文件",
        }
    if ext in IMAGE_EXTS or name.lower().endswith(tuple(IMAGE_EXTS)):
        if size > 8_000_000:
            return {"ok": False, "kind": "image", "name": name, "path": str(target), "text": "", "error": "图片过大"}
        return {
            "ok": True,
            "kind": "image",
            "name": name,
            "path": str(target),
            "text": "",
            "error": "",
        }
    if size > 400_000:
        return {"ok": False, "kind": "file", "name": name, "path": str(target), "text": "", "error": "文件过大"}
    try:
        raw = target.read_bytes()[: limit + 8]
    except OSError as exc:
        return {"ok": False, "kind": "file", "name": name, "path": str(target), "text": "", "error": str(exc)}
    if _looks_binary(raw) or (ext not in TEXT_EXTS and target.name.lower() not in ("makefile", "license") and (b"\x00" in raw or raw[:2] in (b"PK", b"\x89P"))):
        return {
            "ok": True,
            "kind": "file",
            "name": name,
            "path": str(target),
            "text": "[二进制附件 %s，%s 字节，未把字节送进对话]" % (name, size),
            "error": "",
        }
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    return {
        "ok": True,
        "kind": "text",
        "name": name,
        "path": str(target),
        "text": _sanitize_body(text, limit),
        "error": "",
    }


def format_attachments_for_prompt(user_text: str, attachments: list) -> str:
    files = [item for item in (attachments or []) if item.get("ok")]
    question = (user_text or "").strip() or "请阅读我导入的文件或图片，用简体中文说明要点。"
    if not files:
        return question
    parts = [question, "", "[用户导入的附件；不读 GDS 点列、不跑命令]"]
    used = 0
    for item in files:
        name = item.get("name") or "file"
        kind = item.get("kind") or "text"
        parts.append("")
        if kind == "image":
            parts.append("### 图片 `%s`（本轮会作为图像发给模型）" % name)
            continue
        remain = MAX_TOTAL_BYTES - used
        if remain < 400:
            break
        body = str(item.get("text") or "")
        if len(body) > remain:
            body = body[:remain] + "\n…（已截断）"
        p_str = str(item.get("path") or "").strip()
        ext = Path(name).suffix.lower()
        if p_str and ext in (".lyp", ".lyt", ".drc", ".lydrc", ".sp", ".spice", ".cir", ".cdl"):
            parts.append("### `%s`（本地路径：`%s`）" % (name, p_str))
        else:
            parts.append("### `%s`" % name)
        parts.append(body)
        used += len(body)
    return "\n".join(parts)
