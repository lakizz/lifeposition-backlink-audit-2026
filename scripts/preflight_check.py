#!/usr/bin/env python3
"""Standalone pre-flight checker for external backlinks (zero third-party dependencies).

Validates donor URLs before submitting them to paid backlink indexers:
- Exact HTTP status without silently masking redirect chains
- Full RFC 9309 robots.txt evaluation (* wildcards, $ end anchors, longest-match precedence)
- Multi-header X-Robots-Tag and HTML <meta name="robots|googlebot"> noindex detection
  (ignores non-blocking snippet controls such as max-image-preview:none)
- Actual clickable HTML <a href> target verification + rel attributes (dofollow vs nofollow/ugc/sponsored)
- Canonical mismatch detection

Usage:
    python scripts/preflight_check.py urls.txt --target lifeposition.ru --json
    python scripts/preflight_check.py --url https://example.org/post --target lifeposition.ru
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zlib
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Tuple

USER_AGENT = "Mozilla/5.0 (compatible; LifePositionPreflight/1.0; +https://lifeposition.ru/o-proekte.html)"
TIMEOUT_SECONDS = 12
MAX_BODY_BYTES = 1_500_000


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _RobotsRules:
    """Minimal RFC 9309 robots.txt evaluator supporting *, $, and longest-match precedence."""

    def __init__(self, text: str) -> None:
        self.groups: List[Tuple[List[str], List[Tuple[bool, str]]]] = []
        current_agents: List[str] = []
        current_rules: List[Tuple[bool, str]] = []
        seen_rule = False

        for raw_line in (text or "").splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            key, val = line.split(":", 1)
            key = key.strip().lower()
            val = val.strip()
            if key == "user-agent":
                if seen_rule and current_agents:
                    self.groups.append((current_agents, current_rules))
                    current_agents = []
                    current_rules = []
                    seen_rule = False
                if val:
                    current_agents.append(val.lower())
            elif key in ("allow", "disallow") and current_agents:
                seen_rule = True
                if key == "disallow" and val == "":
                    continue
                current_rules.append((key == "allow", val))
        if current_agents:
            self.groups.append((current_agents, current_rules))

    @staticmethod
    def _matches(pattern: str, path: str) -> bool:
        if not pattern:
            return False
        end_anchor = pattern.endswith("$")
        core = pattern[:-1] if end_anchor else pattern
        regex = "^" + ".*".join(re.escape(part) for part in core.split("*"))
        if end_anchor:
            regex += "$"
        return re.match(regex, path) is not None

    def is_blocked(self, path_and_query: str, agent: str = "googlebot") -> bool:
        agent_l = agent.lower()
        best_agent_len = -1
        matched_rules: List[Tuple[bool, str]] = []
        for agents, rules in self.groups:
            local_best = -1
            for a in agents:
                if a == "*":
                    local_best = max(local_best, 0)
                elif agent_l.startswith(a):
                    local_best = max(local_best, len(a))
            if local_best > best_agent_len:
                best_agent_len = local_best
                matched_rules = list(rules)
            elif local_best == best_agent_len and local_best >= 0:
                matched_rules.extend(rules)

        if best_agent_len < 0:
            return False

        best_len = -1
        best_allow = True
        for is_allow, pattern in matched_rules:
            if self._matches(pattern, path_and_query):
                plen = len(pattern)
                if plen > best_len or (plen == best_len and is_allow and not best_allow):
                    best_len = plen
                    best_allow = is_allow
        return not best_allow


def _parse_noindex_directives(values: List[str], *, is_http_header: bool) -> bool:
    for raw in values:
        if not raw:
            continue
        for chunk in raw.split(","):
            token = chunk.strip().lower()
            if not token:
                continue
            bot_scope = ""
            directive = token
            if is_http_header and ":" in token:
                left, right = token.split(":", 1)
                left_s = left.strip()
                if left_s in ("googlebot", "googlebot-news", "all", "*"):
                    bot_scope = left_s
                    directive = right.strip()
                elif not left_s.startswith(("max-", "unavailable_after")):
                    # Directive scoped to a different crawler (e.g. bingbot: noindex)
                    continue
            parts = re.split(r"[\s;]+", directive)
            if any(p in ("noindex", "none") for p in parts):
                if not bot_scope or bot_scope in ("googlebot", "all", "*"):
                    return True
    return False


class _PageParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.base_url = base_url
        self.meta_robots: List[str] = []
        self.canonical: Optional[str] = None
        self.links: List[Dict[str, object]] = []
        self._in_a = False
        self._cur_href = ""
        self._cur_rel: List[str] = []
        self._cur_text: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "meta":
            name = attr_map.get("name", "").strip().lower()
            if name in ("robots", "googlebot") and attr_map.get("content"):
                self.meta_robots.append(attr_map["content"].strip())
        elif t == "link":
            rels = {r.lower() for r in attr_map.get("rel", "").split()}
            if "canonical" in rels and attr_map.get("href") and not self.canonical:
                self.canonical = urllib.parse.urljoin(self.base_url, attr_map["href"].strip())
        elif t == "a" and attr_map.get("href"):
            self._in_a = True
            self._cur_href = urllib.parse.urljoin(self.base_url, attr_map["href"].strip())
            self._cur_rel = [r.lower() for r in attr_map.get("rel", "").split() if r.strip()]
            self._cur_text = []

    def handle_data(self, data: str) -> None:
        if self._in_a:
            self._cur_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._in_a:
            self.links.append({
                "href": self._cur_href,
                "anchor": " ".join("".join(self._cur_text).split())[:140],
                "rel": self._cur_rel,
            })
            self._in_a = False


_ROBOTS_CACHE: Dict[str, Optional[_RobotsRules]] = {}


def check_robots(url: str) -> Optional[bool]:
    parsed = urllib.parse.urlsplit(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    if origin not in _ROBOTS_CACHE:
        robots_url = f"{origin}/robots.txt"
        req = urllib.request.Request(robots_url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                if getattr(resp, "status", 200) == 200:
                    raw = resp.read(250_000).decode("utf-8", errors="replace")
                    _ROBOTS_CACHE[origin] = _RobotsRules(raw)
                else:
                    _ROBOTS_CACHE[origin] = None
        except urllib.error.HTTPError as e:
            _ROBOTS_CACHE[origin] = _RobotsRules("") if e.code in (404, 410) else None
        except Exception:
            _ROBOTS_CACHE[origin] = None
    rules = _ROBOTS_CACHE[origin]
    if rules is None:
        return None
    path_q = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    return rules.is_blocked(path_q, "googlebot")


def _decode_body(raw: bytes, encoding: str) -> str:
    enc = (encoding or "").lower()
    if "gzip" in enc:
        try:
            raw = gzip.decompress(raw)
        except Exception:
            pass
    elif "deflate" in enc:
        try:
            raw = zlib.decompress(raw)
        except Exception:
            try:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
            except Exception:
                pass
    return raw.decode("utf-8", errors="replace")


def check_url(donor_url: str, target_domain_or_url: str) -> Dict[str, object]:
    target_norm = target_domain_or_url.strip().lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")
    result: Dict[str, object] = {
        "url": donor_url,
        "http_status": None,
        "robots_blocked": check_robots(donor_url),
        "noindex": False,
        "canonical": None,
        "canonical_mismatch": False,
        "link_mode": "missing",
        "dofollow": False,
        "matching_links": [],
        "eligible_for_paid_indexer": False,
        "failure_class": None,
        "error": None,
    }

    opener = urllib.request.build_opener(_NoRedirect())
    req = urllib.request.Request(donor_url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip, deflate"})
    try:
        resp = opener.open(req, timeout=TIMEOUT_SECONDS)
        try:
            status = getattr(resp, "status", 200)
            headers = resp.headers
            raw = resp.read(MAX_BODY_BYTES)
        finally:
            resp.close()
    except urllib.error.HTTPError as e:
        status = e.code
        headers = e.headers
        raw = b""
        if status in (301, 302, 303, 307, 308):
            loc = (headers.get("Location") or "").strip() if headers else ""
            result["http_status"] = status
            if loc and target_norm in loc.lower():
                result["link_mode"] = "redirect"
                result["failure_class"] = "CLASS_C_NON_TRANSFERABLE_LINK"
            else:
                result["failure_class"] = "CLASS_C_NON_TRANSFERABLE_LINK"
            return result
        result["http_status"] = status
        result["error"] = f"HTTP {status}"
        result["failure_class"] = "CLASS_C_NON_TRANSFERABLE_LINK"
        return result
    except Exception as e:
        result["error"] = str(e)
        result["failure_class"] = "CLASS_C_NON_TRANSFERABLE_LINK"
        return result

    result["http_status"] = status
    x_robots = headers.get_all("X-Robots-Tag") if hasattr(headers, "get_all") else []
    body_text = _decode_body(raw, headers.get("Content-Encoding", "") if headers else "")

    parser = _PageParser(donor_url)
    try:
        parser.feed(body_text)
    except Exception:
        pass

    noindex = _parse_noindex_directives(x_robots or [], is_http_header=True) or _parse_noindex_directives(parser.meta_robots, is_http_header=False)
    result["noindex"] = noindex
    result["canonical"] = parser.canonical
    if parser.canonical:
        c_norm = parser.canonical.rstrip("/").lower()
        u_norm = donor_url.rstrip("/").lower()
        result["canonical_mismatch"] = c_norm != u_norm

    matches = []
    for lk in parser.links:
        href_norm = str(lk["href"]).lower().removeprefix("https://").removeprefix("http://").removeprefix("www.")
        if href_norm.startswith(target_norm):
            matches.append(lk)

    if matches:
        result["link_mode"] = "html_anchor"
        result["matching_links"] = matches
        result["dofollow"] = any(
            not any(r in ("nofollow", "ugc", "sponsored") for r in lk["rel"])
            for lk in matches
        )
    elif target_norm in body_text.lower():
        result["link_mode"] = "plaintext"
    else:
        result["link_mode"] = "missing"

    if result["robots_blocked"] is True:
        result["failure_class"] = "CLASS_A_ROBOTS_DISALLOW"
    elif noindex:
        result["failure_class"] = "CLASS_B_NOINDEX_DIRECTIVE"
    elif result["link_mode"] != "html_anchor" or result["canonical_mismatch"]:
        result["failure_class"] = "CLASS_C_NON_TRANSFERABLE_LINK"
    else:
        result["eligible_for_paid_indexer"] = True
        result["failure_class"] = "PASS_PREFLIGHT"

    return result


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Pre-flight technical check for external backlinks (RFC 9309 + X-Robots-Tag + HTML anchor).")
    ap.add_argument("file", nargs="?", help="Optional text file with one donor URL per line")
    ap.add_argument("--url", action="append", default=[], help="Single donor URL to inspect (repeatable)")
    ap.add_argument("--target", required=True, help="Target domain or URL prefix to verify (e.g. lifeposition.ru)")
    ap.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON")
    args = ap.parse_args(argv)

    urls: List[str] = list(args.url)
    if args.file:
        for line in Path(args.file).read_text(encoding="utf-8").splitlines():
            u = line.strip()
            if u and not u.startswith("#"):
                urls.append(u)
    if not urls:
        ap.error("Provide a URL file or at least one --url")

    results = [check_url(u, args.target) for u in urls]
    if args.as_json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for r in results:
            tag = "PASS" if r["eligible_for_paid_indexer"] else "SKIP"
            print(
                f"[{tag}] {r['http_status']} | mode={r['link_mode']} | dofollow={r['dofollow']} "
                f"| robots_blocked={r['robots_blocked']} | noindex={r['noindex']} "
                f"| class={r['failure_class']} | {r['url']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
