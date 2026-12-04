"""Permission-gated web search for the Agent subprocess. Not loaded in pya."""

from __future__ import annotations

import base64
import html as html_lib
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import List

BING = "https://www.bing.com/search"
PROXY = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or "http://127.0.0.1:7897"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AgentChannel/0.1"


def _opener(use_proxy: bool):
    if use_proxy:
        proxy = urllib.request.ProxyHandler({"http": PROXY, "https": PROXY})
        return urllib.request.build_opener(proxy)
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def decode_bing_url(href: str) -> str:
    raw = html_lib.unescape(href or "")
    match = re.search(r"[?&]u=a1([^&]+)", raw)
    if not match:
        return raw
    payload = match.group(1) + ("=" * ((-len(match.group(1))) % 4))
    try:
        return base64.b64decode(payload).decode("utf-8")
    except Exception:
        return raw


def parse_bing_html(page: str, limit: int = 5) -> List[dict]:
    hits = []
    for href, title in re.findall(
        r'<h2>\s*<a[^>]+href="([^"]+)"[^>]*>([\s\S]*?)</a>',
        page or "",
        flags=re.I,
    ):
        title = html_lib.unescape(re.sub(r"<[^>]+>", "", title)).strip()
        url = decode_bing_url(href)
        if not title or not url:
            continue
        if "bing.com/ck/" in url or url.startswith("/"):
            continue
        hits.append({"title": title[:160], "url": url[:300]})
        if len(hits) >= limit:
            break
    return hits


def search_web(query: str, limit: int = 5) -> List[dict]:
    fake = os.environ.get("AGENT_CHANNEL_WEB_FAKE")
    if fake is not None and fake != "":
        return [{"title": fake, "url": "https://example.com"}]
    q = (query or "").strip()
    if not q:
        return []
    q = q[:80]
    url = BING + "?" + urllib.parse.urlencode({"q": q})
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    last_err = None
    page = ""
    for use_proxy in (True, False):
        try:
            opener = _opener(use_proxy)
            with opener.open(request, timeout=15) as response:
                page = response.read().decode("utf-8", "replace")
            last_err = None
            break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = exc
            page = ""
    if last_err and not page:
        raise RuntimeError("上网搜索失败：%s" % last_err)
    hits = parse_bing_html(page, limit=limit)
    if not hits:
        raise RuntimeError("搜索没有解析到结果。")
    return hits


def format_hits(query: str, hits: List[dict]) -> str:
    lines = ["**网上搜索** `%s`" % query]
    for i, hit in enumerate(hits, start=1):
        lines.append("%s. [%s](%s)" % (i, hit.get("title") or "(无标题)", hit.get("url") or ""))
    lines.append("\n只给了标题和链接，没有打开页面正文。")
    return "\n".join(lines)
