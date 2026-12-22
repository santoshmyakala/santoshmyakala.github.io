"""Build the site offline from a small fixture and check what a visitor would rely on."""

import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle r="4" cx="5" cy="5"/></svg>'


def fixture(tmp: Path, conclusion_for=lambda repo: "success") -> Path:
    cfg = yaml.safe_load((ROOT / "content/projects.yml").read_text())
    data = {"fetched_at": "2026-12-08T06:00:00Z",
            "user": {"created_at": "2019-08-01T00:00:00Z", "public_repos": 21, "followers": 3, "avatar_url": None},
            "languages": {"Python": 600, "HCL": 300, "Go": 100}, "repos": {}}
    for p in cfg["projects"]:
        c = conclusion_for(p["repo"])
        data["repos"][p["repo"]] = {
            "url": f"https://github.com/santoshmyakala/{p['repo']}", "description": "", "stars": 0,
            "pushed_at": "2026-12-01T00:00:00Z", "branch": "main", "languages": {"Python": 1},
            "ci": {"conclusion": c, "url": "https://example.invalid/run", "at": "2026-12-01T00:00:00Z"} if c else None,
            "diagrams": {"light": SVG, "dark": SVG} if p.get("diagram") else {}}
    f = tmp / "data.json"
    f.write_text(json.dumps(data))
    return f


def build(tmp: Path, data: Path) -> str:
    out = tmp / "_site"
    subprocess.run([sys.executable, str(ROOT / "scripts/build.py"), "--data", str(data), "--out", str(out)], check=True)
    return (out / "index.html").read_text()


def test_every_project_is_rendered_with_its_proof_and_link(tmp_path):
    page = build(tmp_path, fixture(tmp_path))
    for p in yaml.safe_load((ROOT / "content/projects.yml").read_text())["projects"]:
        assert f"https://github.com/santoshmyakala/{p['repo']}" in page
        assert p["title"].replace("'", "&#x27;") in page
    assert page.count('<article class="card ') == 18
    assert "18/18" in page


def test_diagrams_are_copied_next_to_the_page(tmp_path):
    build(tmp_path, fixture(tmp_path))
    assert (tmp_path / "_site/diagrams/ai-guardrails-stack-light.svg").exists()
    assert (tmp_path / "_site/diagrams/ai-guardrails-stack-dark.svg").exists()
    assert not (tmp_path / "_site/diagrams/ci-failure-triage-light.svg").exists()  # no diagram configured


def test_failing_ci_is_shown_honestly(tmp_path):
    page = build(tmp_path, fixture(tmp_path, lambda r: "failure" if r == "wine-quality-mlops" else "success"))
    assert "17/18" in page and "CI failure" in page


def test_missing_ci_run_does_not_break_the_build(tmp_path):
    page = build(tmp_path, fixture(tmp_path, lambda r: None if r == "ci-failure-triage" else "success"))
    assert "CI —" in page and "17/18" in page


def test_profile_text_is_escaped_and_links_are_https(tmp_path):
    page = build(tmp_path, fixture(tmp_path))
    assert "Play&#x27;n GO" in page
    links = re.findall(r'href="(https?://[^"]+)"', page)
    assert links and all(u.startswith("https://") for u in links)



def test_diagram_images_reserve_their_size(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import build as b
    assert b.svg_size(SVG) == ' width="10" height="10"'
    assert b.svg_size('<svg viewBox="0 0 960.4 540.6">') == ' width="960" height="541"'
    assert b.svg_size("<svg>") == ""


def test_share_preview_and_profile_data(tmp_path):
    page = build(tmp_path, fixture(tmp_path))
    assert (tmp_path / "_site/og.png").exists()
    assert 'property="og:image" content="https://santoshmyakala.github.io/og.png"' in page
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page, re.S).group(1))
    assert ld["@type"] == "Person" and ld["name"] == "Santoshkumar Myakala"
    assert page.count('class="area ') == 4 and 'class="card feature' in page


def test_contact_form_is_hidden_until_configured_and_never_leaks_an_address():
    sys.path.insert(0, str(ROOT / "scripts"))
    import build as b
    assert b.contact_form({"contact_form": ""}) == ""
    html = b.contact_form({"contact_form": "https://formspree.io/f/example"})
    assert 'action="https://formspree.io/f/example"' in html
    for field in ('name="name"', 'name="email"', 'name="phone"', 'name="reason"', 'name="message"', 'name="_gotcha"'):
        assert field in html
    assert "@" not in html.replace('name="email"', "")


def test_world_map_shows_every_location_from_the_profile():
    sys.path.insert(0, str(ROOT / "scripts"))
    import build as b
    profile = yaml.safe_load((ROOT / "content/profile.yml").read_text())
    html = b.places(profile)
    for g in profile["locations"]["worked"]:
        assert g["country"] in html
        for c in g["cities"]:
            assert b.e(c["name"]) in html
    for g in profile["locations"]["teams"]:
        assert b.e(g["country"]) in html
        for c in g["cities"]:
            assert b.e(c["name"]) in html
    # one arc per team country, drawn on whichever map shows it
    assert html.count('class="arc"') == len(profile["locations"]["teams"])


def test_day_to_day_chart_shows_every_foundation_and_lane():
    sys.path.insert(0, str(ROOT / "scripts"))
    import build as build_mod
    j = yaml.safe_load((ROOT / "content/journey.yml").read_text())
    html_ = build_mod.journey()
    for item in j["foundations"]:
        assert html_.count(f">{build_mod.e(item['name'])}</text>") == 2
        assert item["icon"] in build_mod.JICONS  # wide and phone layouts
    for lane in j["lanes"]:
        assert html_.count(f">{build_mod.e(lane['name'])}</text>") == 2


def test_day_to_day_logos_all_exist():
    brands = json.loads((ROOT / "content/brand-icons.json").read_text())
    j = yaml.safe_load((ROOT / "content/journey.yml").read_text())
    named = [s for f in j["foundations"] for s in f.get("logos", [])]
    named += [st[3] for lane in j["lanes"] for st in lane["steps"] if len(st) > 3]
    assert named and all(s in brands for s in named)
