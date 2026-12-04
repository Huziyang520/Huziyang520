#!/usr/bin/env python3
"""Refresh the stat badges inside README.md.

The badges are ordinary shields.io static badges (so they always render, even
before any hosting exists). This script recomputes each number from its source
and rewrites the number inside the badge URL, then README.md is committed by
the workflow. That gives "always visible" + "auto-updated" without depending on
raw.githubusercontent endpoint badges.

Sources (each independent; a failing source leaves its badge untouched):
  CurseForge  total downloads  (official API, needs CURSEFORGE_API_KEY)
  Modrinth    total downloads  (public API)
  MC百科      total views      (sum of every mod's 总浏览 on the author page)
  GitHub      release downloads(all public, non-fork repos)
"""
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

GH_USER = os.environ.get("GH_USER", "Huziyang520")
MR_USER = os.environ.get("MR_USER", "Huziyang520")
MC_AUTHOR = os.environ.get("MC_AUTHOR", "https://www.mcmod.cn/author/40895.html")
CF_USERNAME = os.environ.get("CF_USERNAME", "Huziyang520")
CF_KEY = os.environ.get("CURSEFORGE_API_KEY", "").strip()
GH_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
README = os.environ.get("README_PATH", "README.md")
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def http_text(url, headers=None, timeout=40):
    h = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def http_json(url, headers=None, timeout=40):
    return json.loads(http_text(url, headers=headers, timeout=timeout))


def compact(n):
    n = int(n)
    if n >= 1_000_000_000:
        return _trim(n / 1_000_000_000) + "B"
    if n >= 1_000_000:
        return _trim(n / 1_000_000) + "M"
    if n >= 1_000:
        return _trim(n / 1_000) + "K"
    return str(n)


def _trim(v):
    return f"{v:.1f}".rstrip("0").rstrip(".")


def gh_headers():
    h = {"Accept": "application/vnd.github+json"}
    if GH_TOKEN:
        h["Authorization"] = f"Bearer {GH_TOKEN}"
    return h


def github_total():
    headers = gh_headers()
    repos = []
    page = 1
    while True:
        batch = http_json(
            f"https://api.github.com/users/{GH_USER}/repos?per_page=100&page={page}",
            headers=headers,
        )
        if not batch:
            break
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    total = 0
    for repo in repos:
        if repo.get("fork"):
            continue
        fn = repo["full_name"]
        rel_page = 1
        while True:
            try:
                releases = http_json(
                    f"https://api.github.com/repos/{fn}/releases"
                    f"?per_page=100&page={rel_page}",
                    headers=headers,
                )
            except urllib.error.HTTPError as exc:
                if exc.code == 403:
                    raise
                releases = []
            if not releases:
                break
            for rel in releases:
                for asset in rel.get("assets", []):
                    total += int(asset.get("download_count", 0))
            if len(releases) < 100:
                break
            rel_page += 1
    return total


def modrinth_total():
    projects = http_json(
        f"https://api.modrinth.com/v2/user/{MR_USER}/projects",
        headers={"User-Agent": "huziyang520-profile-badges/1.0"},
    )
    return sum(int(p.get("downloads", 0)) for p in projects)


def curseforge_total():
    if not CF_KEY:
        raise RuntimeError("CURSEFORGE_API_KEY not set")
    base = "https://api.curseforge.com/v1"
    headers = {"x-api-key": CF_KEY, "Accept": "application/json"}

    def search(params):
        q = urllib.parse.urlencode(params)
        return http_json(f"{base}/mods/search?{q}", headers=headers)

    author_id = None
    for slug in ("only-tp", "practical-enchantments", "merlinlib"):
        try:
            data = search({"gameId": 432, "slug": slug}).get("data") or []
        except Exception:
            data = []
        if data:
            for a in data[0].get("authors", []):
                if str(a.get("name", "")).lower() == CF_USERNAME.lower():
                    author_id = a.get("id")
                    break
            if author_id is not None:
                break
    if author_id is None:
        raise RuntimeError("could not resolve CurseForge authorId")

    total = 0
    index = 0
    while True:
        resp = search(
            {"gameId": 432, "authorId": author_id, "index": index, "pageSize": 50}
        )
        data = resp.get("data") or []
        for mod in data:
            total += int(mod.get("downloadCount", 0))
        index += len(data)
        pag = resp.get("pagination") or {}
        if not data or index >= int(pag.get("totalCount", 0)):
            break
    return total


VIEW_RE = re.compile(r'<p class="n">([\d,]+)</p>\s*<p class="t">\s*总浏览\s*</p>')
LINK_RE = re.compile(r'href="(/class/\d+\.html)"')


def mcmod_total():
    author_html = http_text(MC_AUTHOR)
    links = list(dict.fromkeys(LINK_RE.findall(author_html)))
    if not links:
        raise RuntimeError("no mod links found on MC百科 author page")
    total = 0
    counted = 0
    for link in links:
        try:
            page = http_text("https://www.mcmod.cn" + link)
        except Exception as exc:  # noqa: BLE001
            print(f"  skip {link}: {exc}", file=sys.stderr)
            continue
        m = VIEW_RE.search(page)
        if m:
            total += int(m.group(1).replace(",", ""))
            counted += 1
    if counted == 0:
        raise RuntimeError("no 总浏览 values parsed")
    print(f"  MC百科: summed {counted}/{len(links)} mods")
    return total


# (regex around the badge message, source function, human name)
TARGETS = [
    (re.compile(r"(CurseForge-)([0-9.]+[KMB]?)(-F16436)"), curseforge_total, "CurseForge"),
    (re.compile(r"(Modrinth-)([0-9.]+[KMB]?)(-00AF5C)"), modrinth_total, "Modrinth"),
    (
        re.compile(
            r"(MC%E7%99%BE%E7%A7%91%20%E6%B5%8F%E8%A7%88%E9%87%8F-)"
            r"([0-9.]+[KMB]?)(-4B6773)"
        ),
        mcmod_total,
        "MC百科 浏览量",
    ),
    (
        re.compile(
            r"(GitHub%20%E4%B8%8B%E8%BD%BD-)([0-9.]+[KMB]?)(-181717)"
        ),
        github_total,
        "GitHub 下载",
    ),
]


def main():
    with open(README, encoding="utf-8") as f:
        text = f.read()
    original = text
    failures = 0
    for pattern, fn, name in TARGETS:
        if not pattern.search(text):
            print(f"WARN {name}: badge pattern not found in README", file=sys.stderr)
            failures += 1
            continue
        try:
            value = compact(fn())
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"FAIL {name}: {exc} (badge left unchanged)", file=sys.stderr)
            continue
        text = pattern.sub(lambda m: m.group(1) + value + m.group(3), text, count=1)
        print(f"OK   {name} = {value}")
    if text != original:
        with open(README, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print("README.md updated")
    else:
        print("README.md unchanged")
    if failures == len(TARGETS):
        sys.exit(1)


if __name__ == "__main__":
    main()
