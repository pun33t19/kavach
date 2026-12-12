"""Build the Kavach documentation site into docs/site/dist/ (standard library only).

    python3 docs/site/build.py          # writes dist/public/ plus the Dockerfile and nginx.conf
    python3 -m http.server -d docs/site/dist/public 8090   # preview at http://localhost:8090

Hand-written pages live in pages/*.html. Everything else is rendered from the repository's own
Markdown: every learning note, every ADR, the eval reports, the glossary and the manual test plan,
so the site never drifts from the code's documentation. scripts/deploy-docs.sh deploys dist/ to
Cloud Run (nginx).
"""

import html
import re
import shutil
from pathlib import Path

SITE = Path(__file__).resolve().parent
ROOT = SITE.parents[1]
DIST = SITE / "dist"
OUT = DIST / "public"
REPO = "https://github.com/pun33t19/kavach"
BLOB = f"{REPO}/blob/main/"
APP = "https://kavach-app-286953050063.asia-south1.run.app"
VIDEO = "https://youtu.be/G81CzwWp6wo"
DESCRIPTION = (
    "Kavach: a bank-side voice agent that stops digital-arrest scams before the money leaves. "
    "Gemini Live, ADK, A2A and Agent Runtime on Google Cloud."
)

# (slug, nav title, source). Source "pages/x.html" is hand-written; "md:path" is rendered.
GUIDE = [
    ("index", "Overview", "pages/index.html"),
    ("problem", "The problem", "pages/problem.html"),
    ("research", "Research", "pages/research.html"),
    ("how-it-works", "How Kavach works", "pages/how-it-works.html"),
    ("architecture", "Architecture on Google Cloud", "pages/architecture.html"),
    ("voice-agent", "The voice agent", "pages/voice-agent.html"),
    ("risk-specialist", "The Risk Specialist", "pages/risk-specialist.html"),
    ("safety", "Safety and trust", "pages/safety.html"),
    ("features", "Features by role", "pages/features.html"),
    ("evaluation", "Evaluation", "pages/evaluation.html"),
    ("cost", "Cost and scale", "pages/cost.html"),
    ("decisions", "Design decisions", "pages/decisions.html"),
    ("run", "Run it yourself", "pages/run.html"),
    ("roadmap", "Limits and next steps", "pages/roadmap.html"),
]
LEARN = sorted((ROOT / "docs/learn").glob("*.md"))
ADRS = sorted((ROOT / "docs/adr").glob("*.md"))
REPORTS = [
    (
        "report-risk-text",
        "Risk Specialist, text eval (2 Dec)",
        "eval/results/risk_text_2026-12-02.md",
    ),
    ("report-voice-1", "Voice eval, first run (5 Dec)", "eval/results/voice_2026-12-05.md"),
    ("report-voice-2", "Voice eval, after the fixes (6 Dec)", "eval/results/voice_2026-12-06.md"),
]
EXTRA = [
    ("glossary", "Glossary", "GLOSSARY.md"),
    ("test-plan", "Manual test plan", "docs/testing/manual-test-plan.md"),
]


def learn_slug(p: Path) -> str:
    return "build/" + p.stem


def adr_slug(p: Path) -> str:
    return "decisions/" + p.stem


# Repository paths that have their own page on this site.
PATH_TO_SLUG = {f"docs/learn/{p.name}": learn_slug(p) for p in LEARN}
PATH_TO_SLUG |= {f"docs/adr/{p.name}": adr_slug(p) for p in ADRS}
PATH_TO_SLUG |= {src: slug for slug, _, src in REPORTS + EXTRA}


# --------------------------------------------------------------------------------- markdown


def slugify(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text).lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-") or "section"


def link_target(href: str, src_dir: str, depth: int) -> str:
    """Point repository links at this site's pages, or at GitHub for everything else."""
    if re.match(r"^[a-z]+:|^#", href):
        return href
    path, _, frag = href.partition("#")
    full = str(Path(src_dir, path)).replace("\\", "/")
    parts = []
    for part in full.split("/"):
        if part == "..":
            parts and parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    full = "/".join(parts)
    up = "../" * depth
    if full in PATH_TO_SLUG:
        return f"{up}{PATH_TO_SLUG[full]}.html" + (f"#{frag}" if frag else "")
    if full.startswith("docs/images/"):
        return f"{up}images/{full.removeprefix('docs/images/')}"
    return BLOB + full + (f"#{frag}" if frag else "")


def inline(text: str, src_dir: str, depth: int) -> str:
    codes: list[str] = []

    def keep_code(m):
        codes.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x00{len(codes) - 1}\x00"

    text = re.sub(r"`([^`]+)`", keep_code, text)
    text = html.escape(text, quote=False)
    text = re.sub(
        r"!\[([^\]]*)\]\(([^)\s]+)\)",
        lambda m: f'<img src="{link_target(m.group(2), src_dir, depth)}" alt="{m.group(1)}">',
        text,
    )

    def link(m):
        href = link_target(html.unescape(m.group(2)), src_dir, depth)
        ext = ' target="_blank" rel="noopener"' if href.startswith("http") else ""
        return f'<a href="{html.escape(href)}"{ext}>{m.group(1)}</a>'

    text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, text)
    text = re.sub(
        r"&lt;(https?://[^\s&]+)&gt;",
        r'<a href="\1" target="_blank" rel="noopener">\1</a>',
        text,
    )
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"<em>\1</em>", text)
    text = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"<em>\1</em>", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], text)


def split_row(line: str) -> list[str]:
    line = line.strip().strip("|")
    cells, cur, in_code = [], "", False
    for ch in line:
        if ch == "`":
            in_code = not in_code
        if ch == "|" and not in_code:
            cells.append(cur.strip())
            cur = ""
        else:
            cur += ch
    cells.append(cur.strip())
    return cells


LIST_RE = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")


def render_list(lines: list[str], src_dir: str, depth: int) -> str:
    """Nested lists by indentation. Continuation lines join the item above."""
    out: list[str] = []
    stack: list[tuple[int, str]] = []  # (indent, tag) of each open list
    items: list[list] = []  # [indent, tag, text]
    for line in lines:
        m = LIST_RE.match(line)
        if m:
            tag = "ol" if m.group(2)[0].isdigit() else "ul"
            items.append([len(m.group(1).expandtabs(4)), tag, m.group(3)])
        elif items and line.strip():
            items[-1][2] += " " + line.strip()
    for indent, tag, text in items:
        if not stack or indent > stack[-1][0]:
            out.append(f"<{tag}>")  # a new list, nested inside the open item if any
            stack.append((indent, tag))
        else:
            while len(stack) > 1 and indent < stack[-1][0]:
                out.append(f"</li></{stack.pop()[1]}>")
            out.append("</li>")
        out.append(f"<li>{inline(text, src_dir, depth)}")
    while stack:
        out.append("</li>")
        out.append(f"</{stack.pop()[1]}>")
    return "".join(out)


def markdown(text: str, src_dir: str, depth: int) -> tuple[str, str]:
    """Return (title, html). The first level-1 heading is the title, not the body."""
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    title = ""
    i = 0
    used: set[str] = set()

    def heading_id(t: str) -> str:
        base = slugify(t)
        hid, n = base, 2
        while hid in used:
            hid, n = f"{base}-{n}", n + 1
        used.add(hid)
        return hid

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("```"):
            lang = stripped[3:].strip()
            body = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                body.append(lines[i])
                i += 1
            i += 1
            code = html.escape("\n".join(body))
            if lang == "mermaid":
                out.append(f'<pre class="mermaid">{code}</pre>')
            else:
                label = f'<span class="lang">{lang}</span>' if lang else ""
                out.append(f'<div class="code">{label}<pre><code>{code}</code></pre></div>')
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            level, t = len(m.group(1)), m.group(2).strip()
            if level == 1 and not title:
                title = t
            else:
                level = max(level, 2)
                out.append(f'<h{level} id="{heading_id(t)}">{inline(t, src_dir, depth)}</h{level}>')
            i += 1
            continue
        if re.match(r"^(-{3,}|\*{3,})$", stripped):
            out.append("<hr>")
            i += 1
            continue
        if (
            stripped.startswith("|")
            and i + 1 < len(lines)
            and re.match(r"^\|?\s*:?-{2,}", lines[i + 1].strip())
        ):
            head = split_row(stripped)
            aligns = [
                "right" if c.strip().endswith(":") and not c.strip().startswith(":") else ""
                for c in split_row(lines[i + 1])
            ]
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1

            def cell(tag, c, k, aligns=aligns):
                a = f' style="text-align:{aligns[k]}"' if k < len(aligns) and aligns[k] else ""
                return f"<{tag}{a}>{inline(c, src_dir, depth)}</{tag}>"

            th = "".join(cell("th", c, k) for k, c in enumerate(head))
            trs = "".join(
                "<tr>" + "".join(cell("td", c, k) for k, c in enumerate(r)) + "</tr>" for r in rows
            )
            out.append(
                f'<div class="table"><table><thead><tr>{th}</tr></thead>'
                f"<tbody>{trs}</tbody></table></div>"
            )
            continue
        if stripped.startswith(">"):
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].lstrip())
                i += 1
            _, body = markdown("\n".join(quote), src_dir, depth)
            out.append(f"<blockquote>{body}</blockquote>")
            continue
        if LIST_RE.match(line):
            block = []
            while i < len(lines):
                cur = lines[i]
                if not cur.strip():
                    # A blank line ends the list unless the next line continues it.
                    nxt = lines[i + 1] if i + 1 < len(lines) else ""
                    if LIST_RE.match(nxt) or (nxt.startswith("  ") and nxt.strip()):
                        i += 1
                        continue
                    break
                if not LIST_RE.match(cur) and not cur.startswith((" ", "\t")):
                    if block and not cur.lstrip().startswith(("#", "|", "```", ">")):
                        block.append(cur)
                        i += 1
                        continue
                    break
                if cur.strip().startswith("```"):
                    break
                block.append(cur)
                i += 1
            out.append(render_list(block, src_dir, depth))
            continue
        para = []
        while i < len(lines):
            cur = lines[i]
            s = cur.strip()
            if (
                not s
                or s.startswith(("#", "```", "|", ">"))
                or LIST_RE.match(cur)
                or re.match(r"^(-{3,}|\*{3,})$", s)
            ):
                break
            para.append(s)
            i += 1
        out.append(f"<p>{inline(' '.join(para), src_dir, depth)}</p>")
    return title, "\n".join(out)


# --------------------------------------------------------------------------------- layout

LOGO = (
    '<svg viewBox="0 0 120 124" aria-hidden="true"><path d="M60 6 L106 22 V58 C106 88 86 108 60 '
    '118 C34 108 14 88 14 58 V22 Z" fill="none" stroke="currentColor" stroke-width="10" '
    'stroke-linejoin="round"/><path d="M38 62 L54 78 L84 46" fill="none" stroke="#2FB383" '
    'stroke-width="11" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)


def nav_html(current: str, depth: int) -> str:
    up = "../" * depth

    def item(slug, title, n=None):
        cls = ' class="active" aria-current="page"' if slug == current else ""
        num = f'<span class="n">{n}</span>' if n is not None else ""
        return f'<li><a href="{up}{slug}.html"{cls}>{num}{html.escape(title)}</a></li>'

    guide = "".join(item(s, t, f"{k:02d}") for k, (s, t, _) in enumerate(GUIDE))
    build = "".join(item(learn_slug(p), md_title(p), p.stem[:2]) for p in LEARN)
    adrs = "".join(item(adr_slug(p), md_title(p).split(". ", 1)[-1], p.stem[:4]) for p in ADRS)
    reports = "".join(item(s, t) for s, t, _ in REPORTS)
    extra = "".join(item(s, t) for s, t, _ in EXTRA) + item("about", "About the builder")

    def group(label, body, open_=False):
        o = " open" if open_ else ""
        return f'<details class="grp"{o}><summary>{label}</summary><ol>{body}</ol></details>'

    in_build = current.startswith("build/")
    in_adr = current.startswith("decisions/")
    in_rep = current.startswith("report-")
    return (
        f'<div class="nav-label">Guide</div><ol>{guide}</ol>'
        + group(f"Build log: {len(LEARN)} learning notes", build, in_build)
        + group("Architecture decisions", adrs, in_adr)
        + group("Eval reports", reports, in_rep)
        + f'<div class="nav-label">Reference</div><ol>{extra}</ol>'
    )


def md_title(p: Path) -> str:
    first = p.read_text().split("\n", 1)[0]
    t = first.lstrip("# ").strip()
    return re.sub(r"^\d+\s*·\s*", "", t)


def page(
    slug: str,
    title: str,
    body: str,
    *,
    lede: str = "",
    eyebrow: str = "",
    order: list[str],
    titles: dict[str, str],
    hero: bool = False,
) -> str:
    depth = slug.count("/")
    up = "../" * depth
    k = order.index(slug) if slug in order else -1
    prev_ = order[k - 1] if k > 0 else None
    next_ = order[k + 1] if 0 <= k < len(order) - 1 else None
    pager = '<nav class="pager" aria-label="Previous and next">'
    if prev_:
        pager += (
            f'<a class="prev" href="{up}{prev_}.html"><span>Previous</span>'
            f"{html.escape(titles[prev_])}</a>"
        )
    else:
        pager += "<span></span>"
    if next_:
        pager += (
            f'<a class="next" href="{up}{next_}.html"><span>Next</span>'
            f"{html.escape(titles[next_])}</a>"
        )
    pager += "</nav>"
    head = ""
    if not hero:
        eb = f'<div class="eyebrow">{eyebrow}</div>' if eyebrow else ""
        ld = f'<p class="lede">{lede}</p>' if lede else ""
        head = f'<header class="page-head">{eb}<h1>{title}</h1>{ld}</header>'
    mermaid = (
        '<script type="module">import m from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/'
        'mermaid.esm.min.mjs";m.initialize({startOnLoad:true,theme:"neutral",'
        'fontFamily:"Google Sans Flex, system-ui, sans-serif"});</script>'
        if 'class="mermaid"' in body
        else ""
    )
    doc_title = "Kavach documentation" if slug == "index" else f"{title} · Kavach documentation"
    plain_title = re.sub(r"<[^>]+>", "", doc_title)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(plain_title)}</title>
<meta name="description" content="{DESCRIPTION}">
<meta property="og:title" content="Kavach: stop digital-arrest scams before the money leaves">
<meta property="og:description"
  content="The model proposes. Code decides. A person owns the money.">
<meta property="og:image" content="{up}images/banner.png">
<meta name="theme-color" content="#07111F">
<link rel="icon" href="{up}favicon.svg" type="image/svg+xml">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Google+Sans+Flex:wght@400;500;600;700&display=swap">
<link rel="stylesheet" href="{up}site.css">
<script>document.documentElement.classList.add("js")</script>
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<aside class="side" id="side">
  <a class="brand" href="{up}index.html">{LOGO}
    <span><b>Kavach</b><small>Documentation</small></span></a>
  <nav class="nav" aria-label="Documentation">{nav_html(slug, depth)}</nav>
  <div class="side-foot">
    <a href="{APP}" target="_blank" rel="noopener">Live app ↗</a>
    <a href="{VIDEO}" target="_blank" rel="noopener">Demo video ↗</a>
    <a href="{REPO}" target="_blank" rel="noopener">Code on GitHub ↗</a>
  </div>
</aside>
<button class="menu" aria-controls="side" aria-expanded="false"><span></span>Menu</button>
<div class="scrim" hidden></div>
<main id="main" class="main{" main-hero" if hero else ""}">
  <div class="wrap">
    {head}
    <article class="doc">{body}</article>
    {pager}
    <footer class="foot">Kavach · built by Puneet Shetty for Build with Google Gemini
      (PS03: Customer &amp; Frontline Voice Agents) ·
      <a href="{REPO}" target="_blank" rel="noopener">source</a></footer>
  </div>
</main>
<aside class="toc" aria-label="On this page"></aside>
<script src="{up}site.js" defer></script>
{mermaid}
</body>
</html>
"""


def read_page(path: Path) -> tuple[dict, str]:
    """A hand-written page: <!-- key: value --> lines, then the body."""
    text = path.read_text()
    meta = dict(re.findall(r"<!--\s*(\w+):\s*(.*?)\s*-->", text.split("\n\n", 1)[0]))
    body = re.sub(r"^(<!--.*?-->\s*)+", "", text, flags=re.S)
    return meta, body


def main() -> None:
    if DIST.exists():
        shutil.rmtree(DIST)
    OUT.mkdir(parents=True)
    shutil.copytree(ROOT / "docs/images", OUT / "images")
    shutil.copytree(ROOT / "docs/demo-video", OUT / "scenes")
    for f in ("site.css", "site.js", "favicon.svg"):
        shutil.copy(SITE / f, OUT / f)
    for f in ("Dockerfile", "nginx.conf"):
        shutil.copy(SITE / f, DIST / f)

    titles: dict[str, str] = {}
    order: list[str] = []
    jobs = []
    for slug, nav_title, src in GUIDE:
        meta, body = read_page(SITE / src)
        titles[slug] = nav_title
        order.append(slug)
        jobs.append((slug, meta.get("title", nav_title), body, meta))
    for p in LEARN:
        slug = learn_slug(p)
        title, body = markdown(p.read_text(), "docs/learn", 1)
        titles[slug] = md_title(p)
        order.append(slug)
        meta = {"eyebrow": f"Build log · note {p.stem[:2]}", "lede": ""}
        jobs.append((slug, re.sub(r"^\d+\s*·\s*", "", title), body, meta))
    for p in ADRS:
        slug = adr_slug(p)
        title, body = markdown(p.read_text(), "docs/adr", 1)
        titles[slug] = md_title(p)
        order.append(slug)
        jobs.append((slug, title, body, {"eyebrow": f"Architecture decision {p.stem[:4]}"}))
    for slug, nav_title, src in REPORTS + EXTRA:
        title, body = markdown((ROOT / src).read_text(), str(Path(src).parent), 0)
        titles[slug] = nav_title
        order.append(slug)
        src_link = (
            f'<p class="src">Source: <a href="{BLOB}{src}" target="_blank" rel="noopener">'
            f"<code>{src}</code></a></p>"
        )
        jobs.append((slug, title or nav_title, src_link + body, {"eyebrow": "Reference"}))
    meta, body = read_page(SITE / "pages/about.html")
    titles["about"] = "About the builder"
    order.append("about")
    jobs.append(("about", meta.get("title", "About"), body, meta))

    for slug, title, body, meta in jobs:
        out = OUT / f"{slug}.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            page(
                slug,
                title,
                body,
                lede=meta.get("lede", ""),
                eyebrow=meta.get("eyebrow", ""),
                order=order,
                titles=titles,
                hero=meta.get("hero") == "yes",
            )
        )
    (OUT / "404.html").write_text(
        page(
            "404",
            "Page not found",
            '<p>That page does not exist. <a href="/index.html">Back to the overview</a>.</p>',
            order=order,
            titles=titles,
        )
    )
    print(f"{len(jobs)} pages written to {OUT}")


if __name__ == "__main__":
    main()
