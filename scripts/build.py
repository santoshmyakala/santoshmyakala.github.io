"""Build the portfolio site.

Profile text comes from content/profile.yml (kept in step with LinkedIn by hand, because LinkedIn
has no public profile API). Projects come from content/projects.yml, and everything that changes on
its own is read from GitHub at build time: CI status, languages, stars, last push, and the
architecture diagrams themselves.

    python scripts/build.py                         # fetch from GitHub (GITHUB_TOKEN recommended)
    python scripts/build.py --save-data data.json   # ... and keep what was fetched
    python scripts/build.py --data data.json        # build offline from saved data (tests, previews)
"""

from __future__ import annotations

import argparse
import re
import base64
import hashlib
import datetime as dt
import html
import json
import os
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.github.com"
USER = "santoshmyakala"

LANG_COLOURS = {
    "Python": "#3572A5", "HCL": "#844FBA", "Go": "#00ADD8", "Rust": "#dea584", "Java": "#b07219",
    "Shell": "#89e051", "Jinja": "#a52a22", "Open Policy Agent": "#7d9199", "Dockerfile": "#384d54",
    "JavaScript": "#f1e05a", "HTML": "#e34c26", "CSS": "#663399", "Jupyter Notebook": "#DA5B0B",
    "Smarty": "#f0c040", "Makefile": "#427819", "Groovy": "#4298b8",
}


# ---------------------------------------------------------------------------- GitHub
class GitHub:
    def __init__(self, token: str | None):
        self.headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                        "User-Agent": "portfolio-site-build"}
        if token:
            self.headers["Authorization"] = f"Bearer {token}"

    def get(self, path: str):
        req = urllib.request.Request(API + path, headers=self.headers)
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)

    def try_get(self, path: str):
        try:
            return self.get(path)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            print(f"  ! {path}: {e}", file=sys.stderr)
            return None


def fetch(gh: GitHub, projects: list[dict]) -> dict:
    """Everything the page shows that comes from GitHub, as one JSON-able dict."""
    user = gh.get(f"/users/{USER}")
    repos = [r for r in gh.get(f"/users/{USER}/repos?per_page=100&type=owner&sort=pushed")
             if not r["fork"] and not r["archived"]]
    by_name = {r["name"]: r for r in repos}

    languages: dict[str, int] = {}
    for r in repos:
        for lang, n in (gh.try_get(f"/repos/{USER}/{r['name']}/languages") or {}).items():
            languages[lang] = languages.get(lang, 0) + n

    out = {"fetched_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "user": {k: user.get(k) for k in ("created_at", "public_repos", "followers", "avatar_url")},
           "languages": languages, "repos": {}}
    for p in projects:
        r = by_name.get(p["repo"])
        if r is None:
            print(f"  ! {p['repo']} is not a public repository of {USER}; skipped", file=sys.stderr)
            continue
        branch = r["default_branch"]
        runs = gh.try_get(f"/repos/{USER}/{p['repo']}/actions/workflows/{p['ci']}/runs"
                          f"?branch={branch}&status=completed&per_page=1&exclude_pull_requests=true")
        run = (runs or {}).get("workflow_runs", [None])[0] if runs else None
        langs = gh.try_get(f"/repos/{USER}/{p['repo']}/languages") or {}
        diagrams = {}
        for variant in ("light", "dark"):
            if p.get("diagram"):
                c = gh.try_get(f"/repos/{USER}/{p['repo']}/contents/{p['diagram']}-{variant}.svg?ref={branch}")
                if c and c.get("encoding") == "base64":
                    diagrams[variant] = base64.b64decode(c["content"]).decode("utf-8")
        out["repos"][p["repo"]] = {
            "url": r["html_url"], "description": r["description"], "stars": r["stargazers_count"],
            "pushed_at": r["pushed_at"], "branch": branch, "languages": langs,
            "ci": {"conclusion": run["conclusion"], "url": run["html_url"], "at": run["updated_at"]} if run else None,
            "diagrams": diagrams,
        }
    return out


# ---------------------------------------------------------------------------- rendering
e = html.escape


def ago(iso: str, now: dt.datetime) -> str:
    days = (now - dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))).days
    if days < 1:
        return "today"
    if days < 2:
        return "yesterday"
    if days < 31:
        return f"{days} days ago"
    months = days // 30
    return f"{months} month{'s' if months > 1 else ''} ago" if months < 12 else f"{days // 365} yr ago"


def ci_badge(ci: dict | None) -> str:
    if not ci:
        return '<span class="ci ci-none" title="No completed CI run found">CI —</span>'
    ok = ci["conclusion"] == "success"
    label = "CI passing" if ok else f"CI {ci['conclusion']}"
    return f'<a class="ci {"ci-ok" if ok else "ci-bad"}" href="{e(ci["url"])}" title="Latest run on the default branch">{e(label)}</a>'


def lang_bar(langs: dict[str, int], limit: int = 8, cls: str = "langbar") -> str:
    total = sum(langs.values()) or 1
    items = sorted(langs.items(), key=lambda kv: -kv[1])
    top, rest = items[:limit], sum(n for _, n in items[limit:])
    if rest:
        top.append(("Other", rest))
    segs = "".join(f'<span style="flex:{n};background:{LANG_COLOURS.get(lang, "#8b949e")}" title="{e(lang)} {n / total:.1%}"></span>'
                   for lang, n in top)
    legend = "".join(f'<li><i style="background:{LANG_COLOURS.get(lang, "#8b949e")}"></i>{e(lang)} <b>{n / total:.1%}</b></li>'
                     for lang, n in top)
    return f'<div class="{cls}" role="img" aria-label="Languages by bytes of code">{segs}</div><ul class="legend">{legend}</ul>'


def svg_size(svg: str) -> str:
    """width/height attributes from the SVG viewBox, so the browser reserves space before it loads."""
    m = re.search(r'viewBox="\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)', svg)
    return f' width="{round(float(m[1]))}" height="{round(float(m[2]))}"' if m else ""


def project_card(p: dict, gd: dict, cats: dict, now: dt.datetime, site: Path, feature: bool = False) -> str:
    repo = p["repo"]
    pic = ""
    if gd.get("diagrams", {}).get("light"):
        ddir = site / "diagrams"
        ddir.mkdir(exist_ok=True)
        (ddir / f"{repo}-light.svg").write_text(gd["diagrams"]["light"])
        dark = gd["diagrams"].get("dark")
        if dark:
            (ddir / f"{repo}-dark.svg").write_text(dark)
        src_dark = f'<source media="(prefers-color-scheme: dark)" srcset="diagrams/{repo}-dark.svg">' if dark else ""
        pic = (f'<a class="diagram" href="{e(gd["url"])}#readme" aria-label="Open {e(repo)} on GitHub">'
               f'<picture data-light="diagrams/{repo}-light.svg" data-dark="diagrams/{repo}-dark.svg">{src_dark}'
               f'<img src="diagrams/{repo}-light.svg" alt="Animated architecture diagram of {e(repo)}"{svg_size(gd["diagrams"]["light"])} loading="lazy"></picture></a>')
    tags = "".join(f"<li>{e(t)}</li>" for t in p["tags"])
    stars = f'<span title="Stars">★ {gd["stars"]}</span>' if gd["stars"] else ""
    return f'''
<article class="card{' feature' if feature else ''} reveal" data-cat="{e(p['category'])}" style="--c:{CAT_COLOURS.get(p['category'], '#64748b')}">
  {pic}
  <div class="card-body">
    <p class="cat">{e(cats[p['category']])}{'<span class="badge">Featured</span>' if feature else ''}</p>
    <h3>{f'<span class="emoji" aria-hidden="true">{e(p["emoji"])}</span> ' if p.get('emoji') else ''}<a href="{e(gd['url'])}">{e(p['title'])}</a></h3>
    {f'<p class="hook">{e(p["hook"])}</p>' if p.get('hook') else ''}
    <p class="repo"><code>{e(repo)}</code></p>
    <p class="sum">{e(p['summary'])}</p>
    <p class="proof"><span aria-hidden="true">✓</span> {e(p['proof'])}</p>
    <ul class="tags">{tags}</ul>
  </div>
  <footer class="card-foot">{ci_badge(gd.get('ci'))}<span>Updated {ago(gd['pushed_at'], now)}</span>{stars}
    <a class="gh" href="{e(gd['url'])}">Code →</a></footer>
</article>'''


CAT_COLOURS = {"ai": "#8b5cf6", "platform": "#0ea5e9", "devsecops": "#10b981", "cloud": "#f59e0b", "ml": "#ec4899"}

# Line icons (24×24, stroke = currentColor).
ICONS = {
    "layers": '<path d="M12 3 2 8l10 5 10-5-10-5z"/><path d="m2 13 10 5 10-5"/><path d="m2 18 10 5 10-5" opacity=".5"/>',
    "cloud": '<path d="M7 18h10a4.5 4.5 0 0 0 .6-8.96A6 6 0 0 0 6.1 10.1 4 4 0 0 0 7 18z"/>',
    "shield": '<path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6l-8-3z"/><path d="m9 12 2 2 4-4"/>',
    "cpu": '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
    "rocket": '<path d="M5 15c-1.5 1.5-2 5-2 5s3.5-.5 5-2"/><path d="M9 15 6 12l3-6c2-4 7-5 12-4 1 5 0 10-4 12l-6 3-3-3"/><circle cx="15" cy="9" r="1.6"/>',
    "lock": '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    "activity": '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    "code": '<path d="m8 6-6 6 6 6M16 6l6 6-6 6M14 4l-4 16"/>',
    "arrow-up": '<path d="M12 19V5M5 12l7-7 7 7"/>',
    "arrow-right": '<path d="M5 12h14M13 5l7 7-7 7"/>',
    "pin": '<path d="M12 21s-7-6.2-7-12a7 7 0 0 1 14 0c0 5.8-7 12-7 12z"/><circle cx="12" cy="9" r="2.5"/>',
}
BRAND = {  # filled marks
    "github": '<path d="M12 .5a11.5 11.5 0 0 0-3.64 22.41c.58.1.79-.25.79-.56v-2c-3.2.7-3.88-1.37-3.88-1.37-.52-1.33-1.28-1.69-1.28-1.69-1.05-.71.08-.7.08-.7 1.16.08 1.77 1.19 1.77 1.19 1.03 1.77 2.71 1.26 3.37.96.1-.75.4-1.26.73-1.55-2.55-.29-5.24-1.28-5.24-5.68 0-1.26.45-2.28 1.19-3.08-.12-.29-.52-1.46.11-3.05 0 0 .97-.31 3.17 1.18a11 11 0 0 1 5.77 0c2.2-1.49 3.17-1.18 3.17-1.18.63 1.59.23 2.76.11 3.05.74.8 1.19 1.82 1.19 3.08 0 4.41-2.69 5.38-5.26 5.67.41.36.78 1.06.78 2.14v3.17c0 .31.21.67.8.56A11.5 11.5 0 0 0 12 .5z"/>',
    "linkedin": '<path d="M20.45 20.45h-3.56v-5.57c0-1.33-.02-3.04-1.85-3.04-1.85 0-2.14 1.45-2.14 2.94v5.67H9.35V9h3.41v1.56h.05c.48-.9 1.64-1.85 3.37-1.85 3.6 0 4.27 2.37 4.27 5.46v6.28zM5.34 7.43a2.06 2.06 0 1 1 0-4.13 2.06 2.06 0 0 1 0 4.13zM7.12 20.45H3.56V9h3.56v11.45zM22.22 0H1.77C.79 0 0 .77 0 1.73v20.54C0 23.23.79 24 1.77 24h20.45c.98 0 1.78-.77 1.78-1.73V1.73C24 .77 23.2 0 22.22 0z"/>',
}
SKILL_ICONS = {"Cloud": "cloud", "Platform & delivery": "rocket", "Security": "lock", "Observability & SRE": "activity",
               "AI & MLOps": "cpu", "Languages": "code"}


def icon(name: str, size: int = 22) -> str:
    return (f'<svg class="ic" viewBox="0 0 24 24" width="{size}" height="{size}" fill="none" stroke="currentColor" '
            f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICONS[name]}</svg>')


def brand(name: str, size: int = 18) -> str:
    return f'<svg class="ic" viewBox="0 0 24 24" width="{size}" height="{size}" fill="currentColor" aria-hidden="true">{BRAND[name]}</svg>'


def terminal(shown: list, data: dict, passing: int, now: dt.datetime) -> str:
    """A terminal-style card listing real CI results for the first projects."""
    rows = []
    for p in shown[:6]:
        ci = data["repos"][p["repo"]].get("ci") or {}
        ok = ci.get("conclusion") == "success"
        state = "passing" if ok else (ci.get("conclusion") or "no run")
        rows.append(f'<li><span class="{"t-ok" if ok else "t-bad"}">{"✓" if ok else "✗"}</span> '
                    f'<span class="t-repo">{e(p["repo"])}</span><span class="t-state">{e(state)}</span></li>')
    return f'''<div class="term" aria-label="Latest CI results from GitHub">
    <div class="term-bar"><i></i><i></i><i></i><span>~/portfolio — ci status</span></div>
    <div class="term-body">
      <p class="t-cmd t-comment"># latest CI run on main, per repo · GitHub API</p>
      <ul>{"".join(rows)}</ul>
      <p class="t-more">… and {len(shown) - min(6, len(shown))} more</p>
      <p class="t-sum"><span class="t-ok">●</span> {passing}/{len(shown)} pipelines green · checked {now.strftime("%d %b %Y")}</p>
      <p class="t-cmd"><span class="t-prompt">$</span> <span class="t-caret"></span></p>
    </div>
  </div>'''


def json_ld(profile: dict) -> str:
    person = {"@context": "https://schema.org", "@type": "Person", "name": profile["name"],
              "jobTitle": profile["headline"].split("·")[0].strip(), "url": f"https://{USER}.github.io/",
              "address": {"@type": "PostalAddress", "addressLocality": profile["location"].split(",")[0].strip(),
                          "addressCountry": profile["location"].split(",")[-1].strip()},
              "sameAs": [profile["links"]["github"], profile["links"]["linkedin"]],
              "knowsAbout": [t for v in profile["skills"].values() for t in v][:20]}
    return json.dumps(person, ensure_ascii=False).replace("</", "<\\/")


def monogram(name: str) -> str:
    """Two-letter badge text: initials of the first two words, or the first two letters of one word."""
    words = name.split()
    return (words[0][0] + words[1][0]).upper() if len(words) > 1 else name[:2].upper()


def company_hue(i: int, n: int) -> int:
    """Colours spread evenly around the wheel, starting from the site's indigo."""
    return (245 + i * 360 // max(n, 1)) % 360


def asset_version(name: str) -> str:
    """Short content hash, so browsers fetch the new file as soon as it changes."""
    return hashlib.sha1((ROOT / "static" / name).read_bytes()).hexdigest()[:10]


def pipeline_bg() -> str:
    """Faint animated watermark behind the page: three linked loops (CI, CD, CT) with the delivery stages and security gates."""
    import math
    rx, ry, cy = 230.0, 170.0, 300.0
    cs = [300.0, 300.0 + 2 * rx, 300.0 + 4 * rx]
    p1, p2 = cs[0] + rx, cs[1] + rx
    loop = (f"M{p1},{cy} A{rx},{ry} 0 1 1 {cs[0] - rx},{cy} A{rx},{ry} 0 1 1 {p1},{cy} "
            f"A{rx},{ry} 0 0 0 {p2},{cy} A{rx},{ry} 0 1 1 {cs[2] + rx},{cy} A{rx},{ry} 0 1 1 {p2},{cy} "
            f"A{rx},{ry} 0 0 0 {p1},{cy} Z")
    stages = [(0, "Plan", -55), (0, "Code", -120), (0, "Build", 180), (0, "Test", 120), (0, "Scan", 55),
              (1, "Sign", -125), (1, "Release", -55), (1, "Deploy", 55), (1, "Operate", 125),
              (2, "Monitor", -125), (2, "Drift", -55), (2, "Retrain", 125), (2, "Evaluate", 55)]
    words = []
    for k, w, deg in stages:
        a = math.radians(deg)
        x, y = cs[k] + rx * math.cos(a), cy + ry * math.sin(a)
        rot = math.degrees(math.atan2(ry * math.cos(a), -rx * math.sin(a)))
        rot = (rot + 90) % 180 - 90
        words.append(f'<text x="{x:.0f}" y="{y:.0f}" transform="rotate({rot:.0f} {x:.0f} {y:.0f})">{w}</text>')
    hubs = "".join(f'<text class="hub" x="{c:.0f}" y="{cy:.0f}">{n}</text>' for c, n in zip(cs, ("CI", "CD", "CT")))
    dots = "".join(f'<circle r="9" class="pk"><animateMotion dur="24s" begin="-{i * 8}s" repeatCount="indefinite" path="{loop}"/></circle>'
                   for i in range(3))
    gates = "".join(f'''<g class="gate" transform="translate({x:.0f} {cy:.0f})"><circle r="46"/>
      <path d="M0-30l24 9v15c0 16-10 27-24 33-14-6-24-17-24-33v-15z"/><rect x="-9" y="-4" width="18" height="14" rx="2"/>
      <path d="M-5-4v-5a5 5 0 0 1 10 0v5"/></g>''' for x in (p1, p2))
    return f'''<div class="bgfx" aria-hidden="true">
  <svg viewBox="30 90 1460 420" preserveAspectRatio="xMidYMid meet">
    <defs><linearGradient id="bgfx-g" gradientUnits="userSpaceOnUse" x1="40" x2="1480" y1="0" y2="0">
      <stop offset="0" stop-color="#0ea5e9"/><stop offset=".5" stop-color="#8b5cf6"/><stop offset="1" stop-color="#ec4899"/></linearGradient></defs>
    <path class="band" d="{loop}"/>
    <path class="flow" d="{loop}"/>
    <g class="words">{"".join(words)}</g>
    {hubs}{dots}{gates}
  </svg>
</div>'''


MOTIF_SVG = {
    "bot": '<rect x="14" y="20" width="36" height="28" rx="8"/><circle class="eye" cx="26" cy="34" r="4"/><circle class="eye" cx="38" cy="34" r="4"/><path d="M32 20v-8M28 10h8M10 30v8M54 30v8M26 42h12"/>',
    "chip": '<rect x="18" y="18" width="28" height="28" rx="4"/><path d="M26 10v8M32 10v8M38 10v8M26 46v8M32 46v8M38 46v8M10 26h8M10 32h8M10 38h8M46 26h8M46 32h8M46 38h8"/><text x="32" y="33">AI</text>',
    "plane": '<path d="M6 32q0-4 6-4h38q10 0 10 4t-10 4H12q-6 0-6-4zM30 28l-8-14h6l14 14M30 36l-8 14h6l14-14M12 28 8 18h5l7 10"/>',
    "truck": '<rect x="4" y="18" width="34" height="24" rx="2"/><path d="M38 26h12l8 9v7H38z"/><circle cx="16" cy="46" r="5"/><circle cx="48" cy="46" r="5"/>',
    "car": '<path d="M6 40v-8l6-2 8-10h22l10 10 8 2v8zM22 30l5-7h12l7 7"/><circle cx="18" cy="42" r="5"/><circle cx="48" cy="42" r="5"/>',
    "pad": '<path d="M18 22h28c8 0 12 6 13 14l2 10c1 6-6 9-10 4l-6-7H19l-6 7c-4 5-11 2-10-4l2-10c1-8 5-14 13-14zM18 30v10M13 35h10"/><circle cx="43" cy="32" r="2.5"/><circle cx="49" cy="38" r="2.5"/>',
    "gear": '<circle cx="32" cy="32" r="16"/><circle cx="32" cy="32" r="6"/><path class="teeth" d="M32 8v8M32 48v8M8 32h8M48 32h8M15 15l6 6M43 43l6 6M15 49l6-6M43 21l6-6"/>',
    "shield": '<path d="M32 6l20 8v14c0 14-9 24-20 30C21 52 12 42 12 28V14z"/><rect x="24" y="28" width="16" height="12" rx="2"/><path d="M27 28v-4a5 5 0 0 1 10 0v4"/>',
    "cloud": '<path d="M18 46h30a10 10 0 0 0 0-20 14 14 0 0 0-27-3 10 10 0 0 0-3 23z"/>',
    "cube": '<path d="M32 6l22 12v28L32 58 10 46V18zM10 18l22 12 22-12M32 30v28"/>',
    "scatter": '<path d="M8 6v50h50M12 50 56 12"/><circle cx="18" cy="40" r="2.5"/><circle cx="26" cy="38" r="2.5"/><circle cx="30" cy="28" r="2.5"/><circle cx="40" cy="26" r="2.5"/><circle cx="46" cy="16" r="2.5"/><circle cx="22" cy="46" r="2.5"/>',
    "tree": '<rect x="24" y="4" width="16" height="10" rx="3"/><rect x="6" y="28" width="16" height="10" rx="3"/><rect x="42" y="28" width="16" height="10" rx="3"/><rect x="34" y="50" width="12" height="9" rx="3"/><rect x="50" y="50" width="12" height="9" rx="3"/><path d="M32 14 14 28M32 14l18 14M50 38l-10 12M50 38l6 12"/>',
    "gpu": '<rect x="4" y="16" width="56" height="30" rx="3"/><circle class="fan" cx="20" cy="31" r="9"/><circle class="fan" cx="44" cy="31" r="9"/><path d="M20 22v18M11 31h18M44 22v18M35 31h18M10 46v6M16 46v6M22 46v6M28 46v6M34 46v6"/>',
    "rack": '<rect x="14" y="4" width="36" height="56" rx="3"/><path d="M14 16h36M14 28h36M14 40h36M14 52h36M30 10h14M30 22h14M30 34h14M30 46h14"/><circle class="led" cx="20" cy="10" r="2"/><circle class="led" style="--d:.5s" cx="20" cy="22" r="2"/><circle class="led" style="--d:1s" cx="20" cy="34" r="2"/><circle class="led" style="--d:1.5s" cx="20" cy="46" r="2"/>',
    "dc": '<path d="M2 58h60"/><rect x="6" y="22" width="14" height="36"/><rect x="25" y="12" width="14" height="46"/><rect x="44" y="22" width="14" height="36"/><path d="M9 30h8M9 38h8M9 46h8M28 20h8M28 28h8M28 36h8M28 44h8M47 30h8M47 38h8M47 46h8"/><circle class="led" cx="32" cy="52" r="2"/>',
    "cluster": '<circle cx="32" cy="32" r="8"/><circle cx="10" cy="12" r="5"/><circle cx="54" cy="12" r="5"/><circle cx="10" cy="52" r="5"/><circle cx="54" cy="52" r="5"/><circle cx="32" cy="6" r="4"/><path d="M26 26 14 16M38 26l12-10M26 38 14 48M38 38l12 10M32 24V10"/>',
    "term": '<rect x="6" y="12" width="52" height="40" rx="5"/><path d="M6 20h52M14 30l6 5-6 5M24 42h12"/>',
}


def _net() -> str:
    cols = [(10, (16, 32, 48)), (32, (10, 24, 40, 54)), (54, (24, 40))]
    lines = "".join(f"M{x1} {a}L{x2} {b}" for (x1, ys1), (x2, ys2) in zip(cols, cols[1:]) for a in ys1 for b in ys2)
    nodes = "".join(f'<circle class="node" style="--d:{i * .25}s" cx="{x}" cy="{y}" r="4"/>'
                    for i, (x, ys) in enumerate(cols) for y in ys)
    return f'<path class="wire" d="{lines}"/>{nodes}'


MOTIF_SVG["net"] = _net()
_CLOUD = '<path d="M14 48h36a11 11 0 0 0 1-22 16 16 0 0 0-30-4 12 12 0 0 0-7 26z"/>'
MOTIF_SVG["aws"] = _CLOUD + '<text x="33" y="38">AWS</text>'
MOTIF_SVG["azure"] = _CLOUD + '<text x="33" y="38" style="font-size:12px">Azure</text>'
MOTIF_SVG["gcp"] = _CLOUD + '<text x="33" y="34" style="font-size:9.5px">Google</text><text x="33" y="43" style="font-size:9.5px">Cloud</text>'

MOTIF_TEXT = ["θ ← θ − η∇L(θ)", "σ(z) = 1/(1+e⁻ᶻ)", "Σ wᵢxᵢ + b", "∂L/∂w", "P(y | x)", "softmax(QKᵀ/√d)·V",
              "</>", "{ }", "git push", "kubectl apply -f", "terraform plan", "if drift: retrain()", "ŷ = f(x)", "argmin L",
              "srun --gres=gpu:8", "8 × GPU · 640 GB", "helm upgrade --install", "∇·Σ", "tokens/s ↑", "p99 < 200 ms",
              "aws eks update-kubeconfig", "az aks get-credentials", "gcloud config set project", "S3 · Lambda · ECS", "AKS · Azure Firewall"]


def _laptop() -> str:
    widths = [30, 44, 24, 38, 18, 34]
    lines = "".join(f'<path class="type" pathLength="1" style="--d:{i * .6}s" d="M{20 + (4 if 0 < i < 5 else 0)} {14 + i * 6}h{w}"/>'
                    for i, w in enumerate(widths))
    return f'<rect x="12" y="6" width="72" height="44" rx="3"/><path d="M4 56h88l-6-6H10z"/>{lines}'


MOTIF_SVG["laptop"] = _laptop()
MOTIF_SVG["rocket"] = ('<path d="M32 4c8 8 12 18 12 30v12H20V34c0-12 4-22 12-30zM20 36l-8 10v6l8-4M44 36l8 10v6l-8-4"/>'
                       '<circle cx="32" cy="24" r="5"/><path class="flame" d="M25 48q7 18 7 18t7-18"/>')
MOTIF_SVG["missile"] = ('<path d="M10 32l6-5h34l12 5-12 5H16zM18 27l-6-9h7l9 9M18 37l-6 9h7l9-9M50 27v10"/>'
                        '<path class="flame" d="M10 29q-10 3 0 6"/>')
MOTIF_SVG["astro"] = ('<circle cx="32" cy="17" r="11"/><rect x="25" y="12" width="14" height="9" rx="4"/>'
                      '<rect x="22" y="29" width="20" height="19" rx="5"/><rect x="15" y="31" width="7" height="14" rx="2"/>'
                      '<path d="M42 34l9-7M22 36l-8 8M27 48v10M37 48v10M15 44q-10 10-3 18"/><circle cx="32" cy="37" r="2.5"/>')
MOTIF_VB = {"laptop": "0 0 96 64"}
CODE_TEXT = ["def train(model, data):", "func main() {", "fn main() -> Result<()> {", "public class OrderService {",
             'resource "aws_vpc" "main" {', "apiVersion: apps/v1", "for x, y in loader:", "loss.backward()",
             "kubectl rollout status", "SELECT * FROM events;", "docker build -t app .", "go test ./..."]


def motifs_bg() -> str:
    """Full-page layer of faint, moving line-art: AI, ML maths, cloud, infra, code and traffic on roads."""
    import itertools
    import random
    rnd = random.Random(42)
    icons = itertools.cycle(["bot", "aws", "gpu", "laptop", "net", "azure", "rack", "chip", "gcp", "dc", "gear", "shield",
                             "laptop", "cluster", "scatter", "pad", "cube", "tree", "term", "aws", "gpu", "azure", "bot",
                             "laptop", "gcp", "rack"])
    colours = ["#0ea5e9", "#8b5cf6", "#ec4899", "#10b981", "#f59e0b"]
    bands = [(0, 10), (18, 30), (40, 54), (62, 74), (82, 92)]
    out, rows, n = [], 24, 0

    def svg(k, cls, style):
        vb = MOTIF_VB.get(k, "0 0 64 64")
        return f'<svg class="m {cls}" viewBox="{vb}" style="{style}">{MOTIF_SVG[k]}</svg>'

    # floating icons spread over the whole page
    for i in range(rows):
        top = .5 + i * (98 / rows)
        for b in ((0, 2, 4) if i % 2 == 0 else (1, 3)):
            lo, hi = bands[b]
            k = next(icons)
            c = colours[n % len(colours)]
            n += 1
            w = rnd.randint(96, 140) if k != "laptop" else rnd.randint(150, 190)
            out.append(svg(k, "float spin" if k == "gear" else "float",
                           f"top:{top + rnd.uniform(0, 2):.1f}%;left:{rnd.uniform(lo, hi):.1f}%;width:{w}px;--c:{c};"
                           f"--t:{rnd.uniform(7, 12):.1f}s;--dl:-{rnd.uniform(0, 8):.1f}s"))
    # maths and code sliding across the page, alternating direction
    texts = MOTIF_TEXT + CODE_TEXT
    rnd.shuffle(texts)
    for i, t in enumerate(texts):
        c = colours[i % len(colours)]
        d = "ltr" if i % 2 == 0 else "rtl"
        out.append(f'<span class="m mt {d}" style="top:{1 + i * 97 / len(texts):.1f}%;--c:{c};'
                   f'--t:{rnd.uniform(45, 80):.0f}s;--dl:-{rnd.uniform(0, 60):.0f}s">{e(t)}</span>')
    # traffic: cars and trucks on roads, planes flying across
    lanes = [("plane", 3, "ltr"), ("car", 11, "rtl"), ("truck", 19, "ltr"), ("plane", 27, "rtl"), ("car", 35, "ltr"),
             ("truck", 43, "rtl"), ("plane", 51, "ltr"), ("car", 59, "ltr"), ("truck", 67, "rtl"), ("plane", 75, "rtl"),
             ("car", 83, "rtl"), ("truck", 91, "ltr")]
    for j, (k, top, d) in enumerate(lanes):
        c = colours[(j + 2) % len(colours)]
        w = 150 if k == "plane" else 120
        dur = rnd.uniform(22, 34) if k == "car" else rnd.uniform(32, 46)
        if k != "plane":
            out.append(f'<i class="road {d}" style="top:{top}%;margin-top:{w * 52 // 64}px;--c:{c}"></i>')
        cls = f"lane {d}" + (" fly" if k == "plane" else "")
        out.append(svg(k, cls, f"top:{top}%;width:{w}px;--c:{c};--t:{dur:.0f}s;--dl:-{rnd.uniform(0, dur):.0f}s"))
    # space: rockets launching, missiles streaking across, astronauts tumbling through
    for j, top in enumerate((6, 22, 38, 54, 70, 86)):
        c = colours[j % len(colours)]
        out.append(svg("rocket", "launch", f"top:{top}%;left:{8 + (j * 37) % 80}%;width:110px;--c:{c};"
                                            f"--t:{rnd.uniform(14, 20):.0f}s;--dl:-{rnd.uniform(0, 14):.0f}s"))
    for j, top in enumerate((14, 47, 79)):
        d = "ltr" if j % 2 == 0 else "rtl"
        out.append(svg("missile", f"lane {d}", f"top:{top}%;width:130px;--c:{colours[(j + 3) % 5]};"
                                               f"--t:{rnd.uniform(9, 13):.0f}s;--dl:-{rnd.uniform(0, 9):.0f}s"))
    for j, top in enumerate((10, 33, 62, 90)):
        d = "ltr" if j % 2 == 0 else "rtl"
        out.append(svg("astro", f"walk {d}", f"top:{top}%;width:{rnd.randint(120, 150)}px;--c:{colours[(j + 1) % 5]};"
                                             f"--t:{rnd.uniform(55, 80):.0f}s;--dl:-{rnd.uniform(0, 50):.0f}s"))
    return f'<div class="motifs" aria-hidden="true">{"".join(out)}</div>'

def contact_form(profile: dict) -> str:
    """Message form posted to a form service (Formspree) that emails the owner; hidden until configured."""
    action = (profile.get("contact_form") or "").strip()
    if not action:
        return ""
    reasons = ["A job opportunity", "Consulting or contract work", "Speaking or collaboration",
               "A question about a project", "Something else"]
    opts = "".join(f"<option>{e(r)}</option>" for r in reasons)
    return f'''<form class="cform reveal" action="{e(action)}" method="POST">
    <div class="cform-head"><h3>Send me a message</h3><p>Tell me a little about why you're getting in touch and I'll reply by email.</p></div>
    <div class="cgrid">
      <label>Name<input name="name" autocomplete="name" required maxlength="100"></label>
      <label>Email<input name="email" type="email" autocomplete="email" required maxlength="200"></label>
      <label><span>Phone <small>(optional)</small></span><input name="phone" type="tel" autocomplete="tel" maxlength="40"></label>
      <label>Reason<select name="reason" required><option value="" disabled selected>Choose one</option>{opts}</select></label>
      <label class="wide">Message<textarea name="message" rows="5" required minlength="20" maxlength="4000" placeholder="A few lines about the role, project or question"></textarea></label>
    </div>
    <input type="hidden" name="_subject" value="Portfolio contact from santoshmyakala.github.io">
    <input class="hp" type="text" name="_gotcha" tabindex="-1" autocomplete="off" aria-hidden="true">
    <div class="cform-foot"><p class="cnote">Your details are only used to reply to you.</p>
      <button class="btn primary" type="submit">Send message {icon("arrow-right", 16)}</button></div>
    <p class="cstatus" role="status" aria-live="polite"></p>
  </form>'''


# Framings must match scripts/make_worldmap.py.
MAPS = {
    "world": {"lon0": -130.0, "lat1": 68.0, "sx": 4.5, "sy": 4.5, "w": 1260, "h": 486, "dots": "worldmap.txt"},
    "europe": {"lon0": -11.0, "lat1": 62.0, "sx": 20.0, "sy": 30.0, "w": 840, "h": 750, "dots": "europemap.txt"},
}
EUROPE = (-11.0, 31.0, 37.0, 62.0)  # lon0, lon1, lat0, lat1
HUB = (59.3, 17.9)  # Stockholm, where the arcs start
# label offsets (dx, dy, anchor) so neighbouring pins stay readable
NUDGE = {
    "world": {"Pune": (-12, 4, "end"), "Hyderabad": (12, -4, "start"), "Bangalore": (12, 12, "start"),
              "California": (0, 24, "middle"), "Las Vegas": (12, 5, "start"), "Washington": (12, -2, "start"),
              "Lisle, Illinois": (-4, 24, "start"), "Toronto": (12, -4, "start"), "Japan": (-12, 5, "end")},
    "europe": {"Gothenburg": (-16, 6, "end"), "Toulouse": (-16, 7, "end"), "Birmingham": (-16, 4, "end"),
               "Dublin": (0, -20, "middle"), "Madrid": (-16, 7, "end"), "Bulgaria": (16, 10, "start")},
}


def _xy(m: dict, lat: float, lon: float) -> tuple[float, float]:
    return (lon - m["lon0"]) * m["sx"], (m["lat1"] - lat) * m["sy"]


def _in_europe(c: dict) -> bool:
    return EUROPE[0] <= c["lon"] <= EUROPE[1] and EUROPE[2] <= c["lat"] <= EUROPE[3]


def _join(items: list) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _map(kind: str, worked: list, teams: list, label) -> str:
    """One dotted map: pins for on-site cities and team places, arcs from Stockholm to each team country."""
    m = MAPS[kind]
    dots = (ROOT / "content" / m["dots"]).read_text().strip()
    hx, hy = _xy(m, *HUB)
    pins, arcs, labels = [], [], []
    for i, c in enumerate(worked):
        x, y = _xy(m, c["lat"], c["lon"])
        pins.append(f'<g class="pin" style="--d:{i * .35:.2f}s" transform="translate({x:.0f} {y:.0f})"><circle class="ping" r="7"/><circle r="6"/></g>')
        if label(c):
            dx, dy, anchor = NUDGE[kind].get(c["name"], (14, 6, "start"))
            labels.append(f'<text x="{x + dx:.0f}" y="{y + dy:.0f}" text-anchor="{anchor}">{e(c["name"])}</text>')
    for i, (first, c) in enumerate(teams):
        x, y = _xy(m, c["lat"], c["lon"])
        if first:
            lift = max(30.0, ((hx - x) ** 2 + (hy - y) ** 2) ** .5 * .3)
            arcs.append(f'<path class="arc" style="--d:{i * .4:.1f}s" d="M{hx:.0f} {hy:.0f}Q{(hx + x) / 2:.0f} {min(hy, y) - lift:.0f} {x:.0f} {y:.0f}"/>')
        pins.append(f'<g class="pin team" transform="translate({x:.0f} {y:.0f})"><circle class="ping" r="7"/><circle r="6"/></g>')
        if label(c):
            dx, dy, anchor = NUDGE[kind].get(c["name"], (14, 6, "start"))
            labels.append(f'<text x="{x + dx:.0f}" y="{y + dy:.0f}" text-anchor="{anchor}">{e(c["name"])}</text>')
    extra = ""
    if kind == "world":
        x0, y0 = _xy(m, EUROPE[3], EUROPE[0])
        x1, y1 = _xy(m, EUROPE[2], EUROPE[1])
        extra = (f'<rect class="zoom" x="{x0:.0f}" y="{y0:.0f}" width="{x1 - x0:.0f}" height="{y1 - y0:.0f}" rx="10"/>'
                 f'<text class="zoom-t" x="{x1 - 6:.0f}" y="{y1 + 18:.0f}" text-anchor="end">Europe close-up ↓</text>')
    aria = "World map of where I have worked and the teams I worked with" if kind == "world" else "Close-up map of Europe"
    return (f'<div class="map {kind}"><svg viewBox="0 0 {m["w"]} {m["h"]}" role="img" aria-label="{aria}">'
            f'<path class="land" d="{dots}"/>{extra}{"".join(arcs)}{"".join(pins)}<g class="labels">{"".join(labels)}</g></svg></div>')


def places(profile: dict) -> str:
    """World map plus a Europe close-up: pins where I worked on site, arcs to the teams I worked with."""
    loc = profile.get("locations")
    if not loc:
        return ""
    worked = [c for g in loc.get("worked", []) for c in g["cities"]]
    teams = [(i == 0, c) for g in loc.get("teams", []) for i, c in enumerate(g["cities"])]
    world = _map("world", worked, [(f and not _in_europe(c), c) for f, c in teams], lambda c: not _in_europe(c))
    europe = _map("europe", [c for c in worked if _in_europe(c)],
                  [(f, c) for f, c in teams if _in_europe(c)], lambda c: True)

    def card(g: dict, team: bool) -> str:
        names = [c["name"] for c in g["cities"] if c["name"] != g["country"]]
        detail = " · ".join(names) if names else "Remote teams"
        return f'<li{" class=team" if team else ""}><b>{e(g["country"])}</b><span>{e(detail)}</span></li>'

    cards = "".join(card(g, False) for g in loc.get("worked", [])) + "".join(card(g, True) for g in loc.get("teams", []))
    n_countries = len(loc.get("worked", []))
    n_cities = sum(len(c["name"].split(" · ")) for c in worked)
    team_countries = [g["country"] for g in loc.get("teams", [])]
    return f"""<div class="places reveal">
    <div class="places-head"><p>On site in {n_countries} countries and {n_cities} cities, and working day to day with teams in
      {len(team_countries)} more: {e(_join(team_countries))}.</p></div>
    {world}
    <div class="places-grid">{europe}<div><ul class="place-list">{cards}</ul>
      <p class="legend"><span class="lg on"></span>Worked on site <span class="lg tm"></span>Worked with teams there</p></div></div>
  </div>"""


CLOUD_ICON = ('<svg viewBox="0 0 64 64" width="18" height="18" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="4" '
              'stroke-linejoin="round" d="M14 48h36a11 11 0 0 0 1-22 16 16 0 0 0-30-4 12 12 0 0 0-7 26z"/></svg>')



# ---------------------------------------------------------------------------- day to day
# Small line icons for the Day to day chart (24x24, stroked): our own drawings, no vendor logos.
JICONS = {
    "terminal": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 9l3 3-3 3M12 15h5"/>',
    "code": '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5M14 4l-4 16"/>',
    "branch": '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="7" r="2"/><path d="M6 7v10M18 9c0 5-7 4-11 8"/>',
    "container": '<path d="M3 8l9-4 9 4v8l-9 4-9-4z"/><path d="M3 8l9 4 9-4M12 12v8"/>',
    "pipeline": '<circle cx="4.5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19.5" cy="12" r="2"/><path d="M6.5 12h3.5M14 12h3.5"/>',
    "blocks": '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><path d="M17.5 14v7M14 17.5h7"/>',
    "cloud": '<path d="M7 18h10a4 4 0 0 0 .6-8A6 6 0 0 0 6.2 9 4.5 4.5 0 0 0 7 18z"/>',
    "wheel": '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="2.4"/><path d="M12 4v5.6M12 14.4V20M4 12h5.6M14.4 12H20M6.3 6.3l4 4M13.7 13.7l4 4M17.7 6.3l-4 4M10.3 13.7l-4 4"/>',
    "chart": '<path d="M3 20h18M5 16l4-5 4 3 6-8"/>',
    "shield": '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M8.5 12l2.5 2.5 4.5-5"/>',
    "template": '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>',
    "sync": '<path d="M20 12a8 8 0 0 1-14 5.3M4 12a8 8 0 0 1 14-5.3"/><path d="M18 3v4h-4M6 21v-4h4"/>',
    "cluster": '<circle cx="12" cy="5" r="2.5"/><circle cx="5" cy="18" r="2.5"/><circle cx="19" cy="18" r="2.5"/><path d="M11 7.2l-4.6 8.4M13 7.2l4.6 8.4M7.5 18h9"/>',
    "cpu": '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "server": '<rect x="4" y="3" width="16" height="7" rx="1.5"/><rect x="4" y="14" width="16" height="7" rx="1.5"/><path d="M8 6.5h.01M8 17.5h.01"/>',
    "flask": '<path d="M9 3h6M10 3v6L4.5 19a1.5 1.5 0 0 0 1.3 2h12.4a1.5 1.5 0 0 0 1.3-2L14 9V3"/><path d="M7 15h10"/>',
    "database": '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    "zap": '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
    "chat": '<path d="M4 5h16v11H9l-5 4z"/><path d="M8 9h8M8 12h5"/>',
    "lock": '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "approve": '<circle cx="9" cy="8" r="4"/><path d="M2 21c0-4 3-6 7-6s7 2 7 6M16 11l2 2 4-4"/>',
    "bug": '<rect x="7" y="7" width="10" height="13" rx="5"/><path d="M12 7V4M3 12h4M17 12h4M4 18l3-2M20 18l-3-2M4 7l3 2M20 7l-3 2"/>',
    "activity": '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    "robot": '<rect x="5" y="8" width="14" height="11" rx="3"/><path d="M12 4v4M9.5 13h.01M14.5 13h.01M9 16.5h6"/><circle cx="12" cy="3" r="1"/>',
}

J_BEGIN, J_CYCLE, J_TRUNK, J_LANE0, J_LANE1 = 4.6, 9.0, 3.2, 3.4, 7.8  # seconds


def _jicon(name: str, x: float, y: float, size: float) -> str:
    k = size / 24
    return (f'<g class="ji" transform="translate({x - size / 2:.1f} {y - size / 2:.1f}) scale({k:.3f})" fill="none" '
            f'stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">'
            f'{JICONS.get(name, JICONS["code"])}</g>')


def _jpulse(x: float, y: float, r: float, t: float) -> str:
    """A glow ring that lights up when the runner reaches this step, once per cycle."""
    a = max(t - .05, 0) / J_CYCLE
    k = lambda v: f"{min(v, .999):.4f}"
    times = f"0;{k(a)};{k(a + .015)};{k(a + .11)};1"
    run = f'dur="{J_CYCLE}s" begin="{J_BEGIN}s" repeatCount="indefinite"'
    return (f'<circle class="jg" cx="{x}" cy="{y}" r="{r}" opacity="0">'
            f'<animate attributeName="opacity" values="0;0;.6;0;0" keyTimes="{times}" {run}/>'
            f'<animate attributeName="r" values="{r};{r};{r};{r + 12};{r + 12}" keyTimes="{times}" {run}/></circle>')


def _jrunner(d: str, t0: float, t1: float) -> str:
    """A bright dot that travels the path between t0 and t1 seconds of each cycle."""
    a, b = t0 / J_CYCLE, t1 / J_CYCLE
    run = f'dur="{J_CYCLE}s" begin="{J_BEGIN}s" repeatCount="indefinite"'
    return (f'<circle class="jr" r="6" opacity="0">'
            f'<animateMotion path="{d}" keyPoints="0;0;1;1" keyTimes="0;{a:.4f};{b:.4f};1" calcMode="linear" {run}/>'
            f'<animate attributeName="opacity" values="0;0;1;1;0;0" keyTimes="0;{a:.4f};{a + .005:.4f};{b:.4f};{b + .01:.4f};1" {run}/></circle>')


def _brands() -> dict:
    path = ROOT / "content/brand-icons.json"
    return json.loads(path.read_text()) if path.exists() else {}


def _jbrand(b: dict, x: float, y: float, size: float) -> str:
    """A real tool logo (Simple Icons, 24x24 filled path) centred on x, y; very dark marks follow the theme."""
    h = b["hex"]
    lum = (0.2126 * int(h[0:2], 16) + 0.7152 * int(h[2:4], 16) + 0.0722 * int(h[4:6], 16)) / 255
    fill = ' class="jb mono"' if lum < 0.22 else f' class="jb" fill="#{h}"'
    return (f'<g{fill} transform="translate({x - size / 2:.1f} {y - size / 2:.1f}) scale({size / 24:.3f})">'
            f'<title>{e(b["title"])}</title><path d="{b["path"]}"/></g>')


def _journey_svg(j: dict, wide: bool) -> str:
    """One animated chart: foundations climb to a fork, then one lane per specialism."""
    import math
    found, lanes = j["foundations"], j["lanes"]
    out = []
    if wide:
        W, H, R, RS = 920, 1000, 14, 16
        pts = [(100 + i * 22, 916 - i * 40) for i in range(len(found))]
        hub = (pts[-1][0] + 54, pts[-1][1] - 56)
        ys = [88 + k * 108 for k in range(len(lanes))]
        xs, x0, xend = (585, 715, 840), 480, 898
        lane_d = [f"M{hub[0]},{hub[1]} C{hub[0] + 70},{hub[1]} {x0 - 70},{y} {x0},{y} H{xend}" for y in ys]
        pill = lambda y: (x0 + 4, y - 46)
        axes = ('<path class="ax" d="M50,962 V30 M42,42 50,30 58,42 M50,962 H908 M896,954 908,962 896,970"/>'
                '<text class="axl axx" transform="translate(34 800) rotate(-90)" text-anchor="middle">Learning path</text>'
                '<text class="axl axx" x="900" y="944" text-anchor="end">The AI era</text>')
    else:
        W, R, RS = 384, 11, 13
        ys = [58 + k * 108 for k in range(len(lanes))]
        hub = (46, ys[-1] + 82)
        pts = [(46, hub[1] + 44 + (len(found) - 1 - i) * 32) for i in range(len(found))]
        H = pts[0][1] + 52
        xs, x0, xend = (110, 216, 320), 80, 376
        lane_d = [f"M{hub[0]},{hub[1]} V{y + 30} Q{hub[0]},{y} {hub[0] + 30},{y} H{xend}" for y in ys]
        pill = lambda y: (64, y - 42)
        axes = (f'<path class="ax" d="M20,{H - 14} V14 M13,25 20,13 27,25 M20,{H - 14} H378 M367,{H - 21} 379,{H - 14} 367,{H - 7}"/>'
                f'<text class="axl axx" transform="translate(13 {H - 150}) rotate(-90)" text-anchor="middle">Learning path</text>'
                f'<text class="axl axx" x="376" y="{H - 24}" text-anchor="end">The AI era</text>')
    brands = _brands()

    def label(x, y, f):
        lx, logos = x + R + 9, ""
        for slug in f.get("logos", []):
            if slug in brands:
                logos += _jbrand(brands[slug], lx + 8, y, 16)
                lx += 21
        return f'{logos}<text x="{lx + (2 if logos else 0)}" y="{y + 5}">{e(f["name"])}</text>'

    trunk = "M" + " L".join(f"{x},{y}" for x, y in pts) + f" L{hub[0]},{hub[1]}"
    seg = [math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1)] + [math.dist(pts[-1], hub)]
    total, acc, when = sum(seg), 0.0, []
    for i in range(len(pts)):
        when.append(J_TRUNK * acc / total)
        if i < len(seg):
            acc += seg[i]
    out.append(axes)
    out.append(f'<path class="trunk" pathLength="1" d="{trunk}"/>')
    for i, ((x, y), f) in enumerate(zip(pts, found)):
        out.append(f'<g class="jn" style="--i:{i}">{_jpulse(x, y, R, when[i])}<circle class="jc" cx="{x}" cy="{y}" r="{R}"/>'
                   f'{_jicon(f["icon"], x, y, R * 1.15)}{label(x, y, f)}</g>')
    out.append(_jrunner(trunk, 0, J_TRUNK))
    n = len(found)
    for k, (lane, y, d) in enumerate(zip(lanes, ys, lane_d)):
        px, py = pill(y)
        w = 24 + 7.6 * len(lane["name"])
        if wide:
            bend = math.dist(hub, (x0, y)) * 1.15
        else:
            bend = abs(hub[1] - y) + 20
        span = bend + (xend - x0)
        at = lambda x: J_LANE0 + (J_LANE1 - J_LANE0) * (bend + x - x0) / span
        steps = "".join(
            f'<g class="ls" style="--s:{s_}">{_jpulse(x, y, RS, at(x))}<circle class="jc" cx="{x}" cy="{y}" r="{RS}"/>'
            f'{_jbrand(brands[st[3]], x, y, RS * 1.1) if len(st) > 3 and st[3] in brands else _jicon(st[2], x, y, RS * 1.15)}'
            f'<text x="{x}" y="{y + RS + 17}" text-anchor="middle"><tspan class="sn">{e(a)}</tspan>'
            f'<tspan x="{x}" dy="15">{e(b)}</tspan></text></g>'
            for s_, (x, st) in enumerate(zip(xs, lane["steps"])) for a, b in [st[:2]])
        out.append(
            f'<g class="jl" style="--c:{e(lane["colour"])};--l:{k}">'
            f'<path class="lp" pathLength="1" d="{d}"/><path class="lf" d="{d}"/>'
            f'<path class="la" d="M{xend - 10},{y - 6} {xend},{y} {xend - 10},{y + 6}"/>'
            f'<g class="lt"><rect x="{px}" y="{py}" width="{w:.0f}" height="24" rx="12"/>'
            f'<text x="{px + 12}" y="{py + 16}">{e(lane["name"])}</text></g>{steps}'
            f'{_jrunner(d, J_LANE0, J_LANE1)}</g>')
    hx, hy = hub
    hub_label = (f'<text class="hl" x="{hx - 28}" y="{hy + 5}" text-anchor="end">{e(j["hub"])}</text>' if wide
                 else f'<text class="hl" x="{hx + 32}" y="{hy + 5}">{e(j["hub"])}</text>')
    out.append(f'<g class="hub" style="--n:{n}">{_jpulse(hx, hy, 18, J_TRUNK)}<circle class="hr" cx="{hx}" cy="{hy}" r="18"/>'
               f'<circle cx="{hx}" cy="{hy}" r="18"/><path d="M{hx},{hy + 9} V{hy} M{hx},{hy} {hx - 7},{hy - 8} '
               f'M{hx},{hy} {hx + 7},{hy - 8}"/>{hub_label}</g>')
    kind = "wide" if wide else "tall"
    return (f'<svg class="jsvg {kind}" viewBox="0 0 {W} {H}" role="img" aria-label="{e(j["title"])}">'
            + "".join(out) + "</svg>")


def journey() -> str:
    path = ROOT / "content/journey.yml"
    if not path.exists():
        return ""
    j = yaml.safe_load(path.read_text())
    lanes = "".join(f'<li><b>{e(l["name"])}</b>: ' + ", ".join(f"{e(st[0])} ({e(st[1])})" for st in l["steps"]) + "</li>"
                    for l in j["lanes"])
    return f"""
<section id="daytoday">
  <div class="section-head reveal"><p class="kicker">{e(j["kicker"])}</p><h2>{e(j["title"])}</h2><p>{e(j["text"])}</p></div>
  <figure class="journey reveal" style="--n:{len(j["foundations"])}">{_journey_svg(j, True)}
    <figcaption class="sr-only">Foundations: {e(", ".join(f["name"] for f in j["foundations"]))}.<ul>{lanes}</ul></figcaption></figure>
</section>
"""

def approach() -> str:
    """The default 'My approach' view: CI/CD, platform and infrastructure reference architectures."""
    f = ROOT / "content/approach.yml"
    if not f.exists():
        return ""
    colours = {"cicd": CAT_COLOURS["devsecops"], "platform": CAT_COLOURS["platform"], "infra": CAT_COLOURS["cloud"],
               "delivery": CAT_COLOURS["ai"]}
    out = []
    for a in yaml.safe_load(f.read_text()):
        diagram = ""
        if a.get("diagram"):
            base = e(a["diagram"])
            light = ROOT / "static" / f'{a["diagram"]}-light.svg'
            size = svg_size(light.read_text()) if light.exists() else ""
            diagram = (f'<div class="arch-diagram"><picture data-light="{base}-light.svg" data-dark="{base}-dark.svg">'
                       f'<source media="(prefers-color-scheme: dark)" srcset="{base}-dark.svg">'
                       f'<img src="{base}-light.svg" alt="{e(a.get("diagram_alt", a["title"]))}"{size} loading="lazy"></picture></div>')
        stages = "".join(
            f'<li class="st" style="--i:{i}"><span class="st-n">{i + 1:02d}</span><b>{e(s["name"])}</b><p>{e(s["text"])}</p>'
            f'<ul class="tl">{"".join(f"<li>{e(t)}</li>" for t in s.get("tools", []))}</ul></li>'
            for i, s in enumerate(a.get("stages", [])))
        clouds = "".join(
            f'<div class="cl">{CLOUD_ICON}<b>{e(name)}</b><span>{e(" · ".join(items))}</span></div>'
            for name, items in a.get("clouds", {}).items())
        rails = "".join(
            f'<div class="rail {k}"><p>{icon(ic, 16)}{e(label)}</p><ul>{"".join(f"<li>{e(t)}</li>" for t in a[k])}</ul></div>'
            for k, ic, label in (("security", "shield", "Security across every stage"), ("ai", "cpu", "AI across every stage"))
            if a.get(k))
        out.append(f"""<article class="arch reveal" id="arch-{e(a["id"])}" style="--c:{colours.get(a["id"], "#8b5cf6")}">
      <header><p class="arch-k">{e(a["kicker"])}</p><h3>{e(a["title"])}</h3><p>{e(a["text"])}</p></header>
      {diagram}
      {f'<ol class="flow">{stages}</ol>' if stages else ""}
      {rails}
      {f'<div class="clouds"><p>{e(a.get("clouds_label", "Per cloud"))}</p>{clouds}</div>' if clouds else ""}
      <button class="arch-go" type="button" data-goto="{e(a["goto"])}">{e(a["goto_label"])} {icon("arrow-right", 16)}</button>
    </article>""")
    return f'<div class="arch-set">{"".join(out)}</div>'


def render(profile: dict, cfg: dict, data: dict, site: Path) -> str:
    now = dt.datetime.fromisoformat(data["fetched_at"].replace("Z", "+00:00"))
    cats = cfg["categories"]
    shown = [p for p in cfg["projects"] if p["repo"] in data["repos"]]
    passing = sum(1 for p in shown if (data["repos"][p["repo"]].get("ci") or {}).get("conclusion") == "success")
    since = data["user"]["created_at"][:4]
    count = {k: sum(1 for p in shown if p["category"] == k) for k in cats}

    stats = list(profile.get("highlights", [])) + [
        {"value": str(len(shown)), "label": "featured projects"},
        {"value": f"{passing}/{len(shown)}", "label": "with CI passing right now"},
        {"value": str(data["user"]["public_repos"]), "label": "public repositories"},
    ]
    stats_html = "".join(f'<li><b>{e(s["value"])}</b><span>{e(s["label"])}</span></li>' for s in stats)
    comps = [c if isinstance(c, dict) else {"name": c} for c in profile.get("companies", [])]
    company_names = "".join(f"<li>{e(c['name'])}</li>" for c in comps if c.get("line", True))
    with_logo = [c for c in comps if c.get("logo")]
    companies = "".join(f'<li style="--i:{i}{";--bg:" + e(c["logo_bg"]) if c.get("logo_bg") else ""}"{" class=dark" if c.get("logo_bg") else ""}><img src="{e(c["logo"])}" alt="{e(c["name"])}" decoding="async"></li>'
                        for i, c in enumerate(with_logo))
    chips = ('<button class="chip on" data-filter="overview">My approach</button>'
             f'<button class="chip" data-filter="all">All <small>{len(shown)}</small></button>') + "".join(
        f'<button class="chip" data-filter="{e(k)}" style="--c:{CAT_COLOURS.get(k, "#64748b")}">{e(v)} <small>{count[k]}</small></button>'
        for k, v in cats.items() if count[k])
    cards = "".join(project_card(p, data["repos"][p["repo"]], cats, now, site, feature=(i == 0)) for i, p in enumerate(shown))
    expertise = "".join(f'''<a class="area reveal" href="#projects" data-goto="{e(x["category"])}" style="--c:{CAT_COLOURS.get(x["category"], "#64748b")}">
      <span class="area-ic">{icon(x.get("icon", "layers"), 24)}</span><h3>{e(x["title"])}</h3><p>{e(x["text"])}</p>
      <span class="area-link">{count.get(x["category"], 0)} projects {icon("arrow-right", 16)}</span></a>'''
                        for x in profile.get("expertise", []))
    process = "".join(f'<li class="reveal"><span class="step">{i:02d}</span><h3>{e(x["title"])}</h3><p>{e(x["text"])}</p></li>'
                      for i, x in enumerate(profile.get("process", []), 1))
    exp = "".join(f'''<li class="reveal{" now" if i == 0 else ""}"><div class="when">{e(x["period"])}{" <em>Now</em>" if i == 0 else ""}</div>
      <div class="role"><h3>{e(x["role"])}</h3><p class="org">{e(x["org"])}</p>
      <ul>{"".join(f"<li>{e(pt)}</li>" for pt in x["points"])}</ul></div></li>''' for i, x in enumerate(profile["experience"]))
    skills = "".join(f'<div class="skill reveal"><h3><span>{icon(SKILL_ICONS.get(k, "layers"), 20)}</span> {e(k)}</h3>'
                     f'<ul class="tags">{"".join(f"<li>{e(s)}</li>" for s in v)}</ul></div>'
                     for k, v in profile["skills"].items())
    tech = [t for v in profile["skills"].values() for t in v]
    marquee = "".join(f"<li>{e(t)}</li>" for t in tech)
    about = "".join(f"<p>{e(a)}</p>" for a in profile["about"])
    certs = "".join(f"<li>{e(c)}</li>" for c in profile["certifications"])
    edu = "".join(f"<li>{e(c)}</li>" for c in profile["education"])
    li, gh = profile["links"]["linkedin"], profile["links"]["github"]
    built = now.strftime("%d %b %Y, %H:%M UTC")
    desc = f'{profile["name"]} — {profile["headline"]}. {profile["tagline"]}'
    first, _, last = profile["name"].rpartition(" ")
    roles = profile.get("roles") or [r.strip() for r in profile["headline"].split("·")]
    initials = "".join(w[0] for w in profile["name"].split()[:2])
    photo = profile.get("photo")
    avatar = (f'<img src="{e(photo)}" alt="{e(profile["name"])}" width="320" height="320" fetchpriority="high">' if photo
              else f'<span>{e(initials)}</span>')
    site_url = f"https://{USER}.github.io/"

    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(profile["name"])} · {e(roles[0])}</title>
<meta name="description" content="{e(desc)}">
<meta name="theme-color" content="#0b1020">
<link rel="canonical" href="{site_url}">
<meta property="og:title" content="{e(profile["name"])} · {e(profile["headline"])}">
<meta property="og:description" content="{e(profile["tagline"])}">
<meta property="og:type" content="profile">
<meta property="og:url" content="{site_url}">
<meta property="og:image" content="{site_url}og.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="favicon.svg" type="image/svg+xml">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;600&display=swap">
<link rel="stylesheet" href="style.css?v={asset_version('style.css')}">
<script type="application/ld+json">{json_ld(profile)}</script>
<script>try{{var t=localStorage.getItem("theme");if(t)document.documentElement.dataset.theme=t}}catch(_){{}}document.documentElement.classList.add("js")</script>
</head>
<body>
{pipeline_bg() if profile.get("background_pipeline", True) else ""}{motifs_bg()}
<a class="skip" href="#projects">Skip to projects</a>
<div class="progress" aria-hidden="true"></div>
<header class="nav">
  <a class="brand" href="#top" aria-label="Back to top">SM</a>
  <nav aria-label="Sections"><a href="#expertise">Expertise</a><a href="#projects">Projects</a><a href="#experience">Experience</a><a href="#skills">Skills</a><a href="#about">About</a><a href="#locations">Locations</a></nav>
  <div class="nav-actions">
    <a class="icon-btn" href="{e(gh)}" aria-label="GitHub">{brand("github")}</a>
    <a class="icon-btn" href="{e(li)}" aria-label="LinkedIn">{brand("linkedin")}</a>
    <button class="theme" type="button" aria-label="Toggle dark mode"><svg class="sun" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><circle cx="12" cy="12" r="4.5" fill="currentColor"/><g stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></g></svg><svg class="moon" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="currentColor" d="M20.5 14.6A8.5 8.5 0 0 1 9.4 3.5a8.5 8.5 0 1 0 11.1 11.1z"/></svg></button>
    <a class="btn primary sm nav-cta" href="{"#contact" if profile.get("contact_form") else e(li)}">Let's talk</a>
  </div>
</header>

<div class="hero-wrap">
  <div class="aurora" aria-hidden="true"><i></i><i></i><i></i></div>
  <section class="hero" id="top">
    <div class="hero-text">
      <div class="hero-id">{f'<div class="avatar">{avatar}</div>' if photo else ''}</div>
      <h1>{e(first)} <span class="grad">{e(last)}</span></h1>
      <p class="headline"><span class="roles" data-roles="{e(" ;; ".join(roles))}">{e(profile["headline"])}</span></p>
      <p class="tagline">{e(profile["tagline"])}</p>
      <div class="cta"><a class="btn primary" href="#projects">See the projects {icon("arrow-right", 18)}</a><a class="btn ghost" href="{e(li)}">{brand("linkedin", 16)} Connect on LinkedIn</a></div>
      <p class="loc">{icon("pin", 16)} {e(profile["location"])}</p>
    </div>
    {terminal(shown, data, passing, now)}
  </section>
  <ul class="stats">{stats_html}</ul>
  {f'''<div class="companies"><div class="company-line"><p>Experience at</p><ul>{company_names}</ul></div>
    {f'<p class="logo-cap">Employers, clients &amp; OEMs I\'ve worked with</p><div class="logo-track"><ul class="logo-row">{companies}</ul><ul class="logo-row" aria-hidden="true">{companies}</ul></div>' if companies else ''}</div>''' if comps else ''}
</div>

<div class="marquee" aria-label="Technologies I work with"><ul>{marquee}</ul><ul aria-hidden="true">{marquee}</ul></div>

<main>
<section id="expertise">
  <div class="section-head reveal"><p class="kicker">01 · Expertise</p><h2>What I do</h2>
  <p>Four areas I design, build and run, each backed by public projects you can open.</p></div>
  <div class="areas">{expertise}</div>
</section>

<section id="projects">
  <div class="section-head reveal"><p class="kicker">02 · Projects</p><h2>Shipped &amp; Proven</h2>
  <p>Anyone can list skills; these are proof. Every project below has code, tests and a CI pipeline you can open. The status, languages and diagrams are pulled live from GitHub on every build.</p></div>
  <div class="chips" role="toolbar" aria-label="Filter projects">{chips}</div>
  {approach()}
  <div class="grid">{cards}</div>
</section>

<section id="process" class="band">
  <div class="section-head reveal"><p class="kicker">03 · Approach</p><h2>How I work</h2>
  <p>From architecture to production, with every decision written down and every change tested.</p></div>
  <ol class="process">{process}</ol>
</section>

{journey()}
<section id="languages">
  <div class="section-head reveal"><p class="kicker">05 · Code</p><h2>What the code is written in</h2><p>Bytes of code across my {data["user"]["public_repos"]} public repositories, from the GitHub API.</p></div>
  <div class="reveal">{lang_bar(data["languages"])}</div>
</section>

<section id="experience">
  <div class="section-head reveal"><p class="kicker">06 · Experience</p><h2>Where I've built platforms</h2><p>Full history on <a href="{e(li)}">LinkedIn</a>.</p></div>
  <ol class="timeline">{exp}</ol>
</section>

<section id="skills">
  <div class="section-head reveal"><p class="kicker">07 · Skills</p><h2>The toolbox</h2></div>
  <div class="skills">{skills}</div>
</section>

<section id="about" class="about">
  <div class="reveal"><p class="kicker">08 · About</p><h2>About me</h2><p class="pill"><span class="dot"></span>Open to {e(profile["open_to"])}</p>{about}</div>
  <div class="cards2">
    <div class="reveal"><h3>Certifications</h3><ul>{certs}</ul></div>
    <div class="reveal"><h3>Education</h3><ul>{edu}</ul></div>
  </div>
</section>

<section id="locations">
  <div class="section-head reveal"><p class="kicker">09 · Locations</p><h2>Where I've delivered</h2></div>
  {places(profile)}
</section>

<section class="contact reveal" id="contact">
  <div class="contact-box">
    <h2>Let's build something reliable</h2>
    <p>Open to conversations about platform engineering, AI infrastructure and cloud architecture.</p>
    <div class="cta"><a class="btn light" href="{e(li)}">{brand("linkedin", 16)} Message me on LinkedIn</a><a class="btn outline" href="{e(gh)}">{brand("github", 16)} Follow on GitHub</a></div>
  </div>
  {contact_form(profile)}
</section>
</main>

<footer class="foot">
  <div class="foot-grid">
    <div><a class="brand" href="#top">SM</a><p class="foot-name">{e(profile["name"])}</p><p>{e(profile["headline"])}<br>{e(profile["location"])}</p></div>
    <div><h4>Sections</h4><ul><li><a href="#expertise">Expertise</a></li><li><a href="#projects">Projects</a></li><li><a href="#experience">Experience</a></li><li><a href="#skills">Skills</a></li><li><a href="#locations">Locations</a></li></ul></div>
    <div><h4>Elsewhere</h4><ul><li><a href="{e(li)}">LinkedIn</a></li><li><a href="{e(gh)}">GitHub</a></li><li><a href="{e(gh)}/{USER}.github.io">Source of this site</a></li></ul></div>
  </div>
  <p class="foot-note">© {now.year} {e(profile["name"])} · Built from GitHub data on {built}, rebuilt daily · on GitHub since {since}</p>
</footer>
<a class="totop" href="#top" aria-label="Back to top">{icon("arrow-up", 20)}</a>
<script src="site.js?v={asset_version('site.js')}"></script>
</body>
</html>
'''


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", help="build from saved GitHub data instead of calling the API")
    ap.add_argument("--save-data", help="write the fetched GitHub data here")
    ap.add_argument("--out", default=str(ROOT / "_site"))
    args = ap.parse_args()

    profile = yaml.safe_load((ROOT / "content/profile.yml").read_text())
    cfg = yaml.safe_load((ROOT / "content/projects.yml").read_text())
    if args.data:
        data = json.loads(Path(args.data).read_text())
    else:
        data = fetch(GitHub(os.environ.get("GITHUB_TOKEN")), cfg["projects"])
    if args.save_data:
        Path(args.save_data).write_text(json.dumps(data, indent=1))

    site = Path(args.out)
    if site.exists():
        shutil.rmtree(site)
    shutil.copytree(ROOT / "static", site)
    (site / "index.html").write_text(render(profile, cfg, data, site))
    missing = [p["repo"] for p in cfg["projects"] if p["repo"] not in data["repos"]]
    print(f"built {site}/index.html: {len(cfg['projects']) - len(missing)} projects"
          + (f", missing {missing}" if missing else ""))


if __name__ == "__main__":
    main()
