# santoshmyakala.github.io

My portfolio site: **https://santoshmyakala.github.io**

It's a static page, built by [`scripts/build.py`](scripts/build.py) and published with GitHub Pages:
- **on every push**;
- **every morning**, so CI status, languages and diagrams stay current with no commits.

| Content | Source |
|---|---|
| Name, headline, about, experience, skills, certifications | [`content/profile.yml`](content/profile.yml), kept in step with my LinkedIn profile. LinkedIn has no public profile API, so this file is edited by hand |
| Featured projects: title, summary, proof, tags | [`content/projects.yml`](content/projects.yml) |
| CI status, last update, stars, languages, animated architecture diagrams | Fetched from the GitHub API at build time |

## Change something

- **New role or new LinkedIn headline:** edit `content/profile.yml` and push.
- **New project:** add an entry to `content/projects.yml` and push. If the repo has `docs/diagrams/<name>-light.svg` and `-dark.svg`, put `<name>` in its `diagram` field and the diagram appears too.
- **Rebuild now:** Actions → *pages* → *Run workflow*.

## Build locally

```bash
pip install pyyaml pytest
python -m pytest -q
GITHUB_TOKEN=$(gh auth token) python scripts/build.py && python -m http.server -d _site
```

No framework and no npm: plain HTML, CSS and about 40 lines of JavaScript, for the project filter and the dark-mode toggle.
