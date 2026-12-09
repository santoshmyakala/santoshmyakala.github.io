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


def project_card(p: dict, gd: dict, cats: dict, now: dt.datetime, site: Path) -> str:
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
<article class="card reveal" data-cat="{e(p['category'])}" style="--c:{CAT_COLOURS.get(p['category'], '#64748b')}">
  {pic}
  <div class="card-body">
    <p class="cat">{e(cats[p['category']])}</p>
    <h3>{f'<span class="emoji" aria-hidden="true">{e(p["emoji"])}</span> ' if p.get('emoji') else ''}<a href="{e(gd['url'])}">{e(p['title'])}</a></h3>
    {f'<p class="hook">{e(p["hook"])}</p>' if p.get('hook') else ''}
    <p class="repo"><code>{e(repo)}</code></p>
    <p>{e(p['summary'])}</p>
    <p class="proof"><span aria-hidden="true">✓</span> {e(p['proof'])}</p>
    <ul class="tags">{tags}</ul>
  </div>
  <footer class="card-foot">{ci_badge(gd.get('ci'))}<span>Updated {ago(gd['pushed_at'], now)}</span>{stars}
    <a class="gh" href="{e(gd['url'])}">Code →</a></footer>
</article>'''


CAT_COLOURS = {"ai": "#8b5cf6", "platform": "#0ea5e9", "devsecops": "#10b981", "cloud": "#f59e0b", "ml": "#ec4899"}
SKILL_ICONS = {"Cloud": "☁️", "Platform & delivery": "🚀", "Security": "🔐", "Observability & SRE": "📈",
               "AI & MLOps": "🧠", "Languages": "⌨️"}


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


def render(profile: dict, cfg: dict, data: dict, site: Path) -> str:
    now = dt.datetime.fromisoformat(data["fetched_at"].replace("Z", "+00:00"))
    cats = cfg["categories"]
    shown = [p for p in cfg["projects"] if p["repo"] in data["repos"]]
    passing = sum(1 for p in shown if (data["repos"][p["repo"]].get("ci") or {}).get("conclusion") == "success")
    since = data["user"]["created_at"][:4]

    stats = list(profile.get("highlights", [])) + [
        {"value": str(len(shown)), "label": "featured projects"},
        {"value": f"{passing}/{len(shown)}", "label": "with CI passing right now"},
        {"value": str(data["user"]["public_repos"]), "label": "public repositories"},
    ]
    stats_html = "".join(f'<li><b>{e(s["value"])}</b><span>{e(s["label"])}</span></li>' for s in stats)
    chips = '<button class="chip on" data-filter="all">All</button>' + "".join(
        f'<button class="chip" data-filter="{e(k)}" style="--c:{CAT_COLOURS.get(k, "#64748b")}">{e(v)}</button>'
        for k, v in cats.items() if any(p["category"] == k for p in shown))
    cards = "".join(project_card(p, data["repos"][p["repo"]], cats, now, site) for p in shown)
    exp = "".join(f'''<li class="reveal{" now" if i == 0 else ""}"><div class="when">{e(x["period"])}{" <em>Now</em>" if i == 0 else ""}</div>
      <div class="role"><h3>{e(x["role"])}</h3><p class="org">{e(x["org"])}</p>
      <ul>{"".join(f"<li>{e(pt)}</li>" for pt in x["points"])}</ul></div></li>''' for i, x in enumerate(profile["experience"]))
    skills = "".join(f'<div class="skill reveal"><h3><span aria-hidden="true">{SKILL_ICONS.get(k, "◆")}</span> {e(k)}</h3>'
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
    roles = [r.strip() for r in profile["headline"].split("·")]

    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(profile["name"])} · Portfolio</title>
<meta name="description" content="{e(desc)}">
<meta name="theme-color" content="#0b1020">
<meta property="og:title" content="{e(profile["name"])} · {e(profile["headline"])}">
<meta property="og:description" content="{e(profile["tagline"])}">
<meta property="og:type" content="website">
<link rel="icon" href="favicon.svg" type="image/svg+xml">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;600&display=swap">
<link rel="stylesheet" href="style.css">
<script>try{{var t=localStorage.getItem("theme");if(t)document.documentElement.dataset.theme=t}}catch(_){{}}document.documentElement.classList.add("js")</script>
</head>
<body>
<a class="skip" href="#projects">Skip to projects</a>
<div class="progress" aria-hidden="true"></div>
<header class="nav">
  <a class="brand" href="#top" aria-label="Back to top">SM</a>
  <nav aria-label="Sections"><a href="#projects">Projects</a><a href="#experience">Experience</a><a href="#skills">Skills</a><a href="#about">About</a></nav>
  <div class="nav-actions">
    <a class="icon" href="{e(gh)}">GitHub</a>
    <a class="icon" href="{e(li)}">LinkedIn</a>
    <button class="theme" type="button" aria-label="Toggle dark mode"><svg class="sun" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><circle cx="12" cy="12" r="4.5" fill="currentColor"/><g stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></g></svg><svg class="moon" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="currentColor" d="M20.5 14.6A8.5 8.5 0 0 1 9.4 3.5a8.5 8.5 0 1 0 11.1 11.1z"/></svg></button>
  </div>
</header>

<div class="hero-wrap">
  <div class="aurora" aria-hidden="true"><i></i><i></i><i></i></div>
  <section class="hero" id="top">
    <div class="hero-text">
      <p class="pill"><span class="dot"></span>Open to {e(profile["open_to"])}</p>
      <h1>{e(first)} <span class="grad">{e(last)}</span></h1>
      <p class="headline"><span class="roles" data-roles="{e("|".join(roles))}">{e(profile["headline"])}</span></p>
      <p class="tagline">{e(profile["tagline"])}</p>
      <div class="cta"><a class="btn primary" href="#projects">See the projects <span aria-hidden="true">→</span></a><a class="btn ghost" href="{e(li)}">Connect on LinkedIn</a></div>
      <p class="loc">📍 {e(profile["location"])}</p>
    </div>
    {terminal(shown, data, passing, now)}
  </section>
  <ul class="stats">{stats_html}</ul>
</div>

<div class="marquee" aria-label="Technologies I work with"><ul>{marquee}</ul><ul aria-hidden="true">{marquee}</ul></div>

<main>
<section id="projects">
  <div class="section-head reveal"><p class="kicker">01 · Projects</p><h2>Shipped &amp; Proven</h2>
  <p>Anyone can list skills; these are proof. Every project below has code, tests and a CI pipeline you can open. The status, languages and diagrams are pulled live from GitHub on every build.</p></div>
  <div class="chips" role="toolbar" aria-label="Filter projects">{chips}</div>
  <div class="grid">{cards}</div>
</section>

<section id="languages">
  <div class="section-head reveal"><p class="kicker">02 · Code</p><h2>What the code is written in</h2><p>Bytes of code across my {data["user"]["public_repos"]} public repositories, from the GitHub API.</p></div>
  <div class="reveal">{lang_bar(data["languages"])}</div>
</section>

<section id="experience">
  <div class="section-head reveal"><p class="kicker">03 · Experience</p><h2>Where I've built platforms</h2><p>Full history on <a href="{e(li)}">LinkedIn</a>.</p></div>
  <ol class="timeline">{exp}</ol>
</section>

<section id="skills">
  <div class="section-head reveal"><p class="kicker">04 · Skills</p><h2>The toolbox</h2></div>
  <div class="skills">{skills}</div>
</section>

<section id="about" class="about">
  <div class="reveal"><p class="kicker">05 · About</p><h2>About me</h2>{about}</div>
  <div class="cards2">
    <div class="reveal"><h3>🎓 Certifications</h3><ul>{certs}</ul></div>
    <div class="reveal"><h3>📚 Education</h3><ul>{edu}</ul></div>
  </div>
</section>

<section class="contact reveal">
  <div class="contact-box">
    <h2>Let's build something reliable</h2>
    <p>Open to conversations about platform engineering, AI infrastructure and cloud architecture.</p>
    <div class="cta"><a class="btn light" href="{e(li)}">Message me on LinkedIn</a><a class="btn outline" href="{e(gh)}">Follow on GitHub</a></div>
  </div>
</section>
</main>

<footer class="foot">
  <p>Built from GitHub data on {built} and rebuilt every day · on GitHub since {since} ·
  <a href="{e(gh)}/{USER}.github.io">source of this site</a></p>
</footer>
<script src="site.js"></script>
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
