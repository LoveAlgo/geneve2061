"""Build the Geneva 2061 website in French (at the root) and English (under /en/).

Reads content/ and data/, writes the complete static site into _site/.
Run:  python build.py   (add --strict to stop on problems)
"""
import copy
import html as htmllib
import json
import unicodedata
import re
import shutil
import subprocess
import sys
from pathlib import Path

import markdown
import yaml
from jinja2 import ChainableUndefined, Environment, FileSystemLoader
from markupsafe import Markup, escape

ROOT = Path(__file__).parent
OUT = ROOT / "_site"
SITE_URL = "https://geneve2061.ch"  # used for sitemap.xml and the tags read by search engines
LANGS = ("fr", "en")
PREFIX = {"fr": "", "en": "en/"}
SECTION = {"fr": {"ideas": "idees", "about": "a-propos", "disclaimer": "mentions-legales", "needs": "besoins",
                  "compare": "geneve-2050"},
           "en": {"ideas": "ideas", "about": "about", "disclaimer": "disclaimer", "needs": "needs",
                  "compare": "geneva-2050"}}
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".avif")
SHARED = ("theme", "readiness", "needs", "levers", "also_relevant", "sensitive")
problems = []


def load_yaml(path):
    p = ROOT / path
    if not p.exists():
        return {}
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_front_matter(path):
    p = ROOT / path
    if not p.exists():
        return {}, ""
    text = p.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if not m:
        return {}, text
    return yaml.safe_load(m.group(1)) or {}, m.group(2)


def md(text):
    return markdown.markdown(text or "", extensions=["extra", "smarty"])


def fr_typo(s):
    """French typography: non-breaking spaces before : ; ? ! and inside « »."""
    s = re.sub(r" ([:;?!»%])", lambda m: ("\u00a0" if m.group(1) in ":»%" else "\u202f") + m.group(1), s)
    s = s.replace("« ", "«\u00a0")
    s = re.sub(r"(\d) (\d{3})\b", "\\1\u202f\\2", s)
    return s


def typo_all(obj):
    if isinstance(obj, str):
        return fr_typo(obj)
    if isinstance(obj, list):
        return [typo_all(x) for x in obj]
    if isinstance(obj, dict):
        return {k: (v if k in ("url", "id", "code", "theme", "status", "readiness") else typo_all(v)) for k, v in obj.items()}
    return obj


def plain(text):
    """Text for the search index: no HTML tags, no [[CODE]] or [link](url) markup, single spaces."""
    s = re.sub(r"<[^>]+>", " ", str(text or ""))
    s = re.sub(r"\[\[([A-Za-z]{3}-\d{2})\]\]", r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1", s)
    s = s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'")
    return re.sub(r"\s+", " ", s).strip()


def idea_text(e):
    """All the readable text of an idea page, for the search index."""
    parts = [e.get("vision"), e.get("quote_text"), e.get("today_headline"), e.get("today_detail")]
    parts += list(e.get("today_facts") or [])
    parts += [f"{p.get('place', '')} {p.get('text', '')}" for p in e.get("precedents") or []]
    parts += [f"{p.get('number', '')} {p.get('name', '')} {p.get('text', '')}" for p in e.get("patterns") or []]
    parts += [f"{p.get('year', '')} {p.get('text', '')}" for p in e.get("path") or []]
    parts += list(e.get("questions") or [])
    parts += [e.get("view")]
    parts += [f"{x.get('title', '')} {x.get('text', '')}" for x in e.get("extras") or []]
    parts = [plain(x) for x in parts if x]
    return " ".join(x if x[-1] in ".!?…:;»”\"" else x + "." for x in parts if x)


def slug(text):
    """Anchor for a need: 'Respect / Self-respect' -> 'respect-self-respect'."""
    s = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def describe(*parts, limit=300):
    """Description for search engines and link previews: plain text, cut after a whole sentence."""
    parts = [re.sub(r"</?(?:em|strong|a)\b[^>]*>", "", str(p)) for p in parts if p]
    text = " ".join(htmllib.unescape(plain(p)) for p in parts).strip()
    sentences = re.split(r"(?<=[.?!])\s+", text)
    out = sentences[0]
    for x in sentences[1:]:
        if len(out) + 1 + len(x) > limit:
            break
        out += " " + x
    return out


def first_paragraph(body):
    """The first paragraph of a Markdown page, without headings."""
    m = re.search(r"<p>(.*?)</p>", md(body), re.S)
    return m.group(1) if m else ""


def label_tables(html):
    """Give every table cell the name of its column, shown on phones, where each row becomes a block."""
    def table(m):
        heads = [plain(h) for h in re.findall(r"<th[^>]*>(.*?)</th>", m.group(0), re.S)]
        def row(r):
            n = iter(heads)
            return re.sub(r"<td>", lambda _: f'<td data-l="{escape(next(n, ""))}">', r.group(0))
        return re.sub(r"<tr>.*?</tr>", row, m.group(0), flags=re.S)
    return re.sub(r"<table>.*?</table>", table, html, flags=re.S)


def git_dates():
    """Date of the last change of every file, from the Git history ({} if the full history is not there)."""
    def git(*args):
        return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout
    try:
        if git("rev-parse", "--is-shallow-repository").strip() != "false":
            return {}
        dates, day = {}, ""
        for line in git("log", "--format=@%cs", "--name-only").splitlines():
            if line.startswith("@"):
                day = line[1:]
            elif line:
                dates.setdefault(line, day)
        return dates
    except (OSError, subprocess.CalledProcessError):
        return {}


def human_size(n):
    return f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB".replace(".0 MB", " MB")


def resolve_asset(value, folder, where):
    """A file chosen in the editor is saved as '/assets/images/x.jpg'; a bare name is looked up in folder.
    Returns (path relative to the site root, or a full https link; True if it is an outside link)."""
    v = str(value or "").strip()
    if not v:
        return "", False
    if re.match(r"https?://", v):
        return v, True
    v = v.lstrip("/")
    if "/" not in v:
        v = f"{folder}/{v}"
    if not (ROOT / v).exists():
        problems.append(f"{where}: file not found ({v}); it is left out of the page")
        return "", False
    return v, False


def prepare_extras(idea, where):
    """Images and downloads at the end of an idea page."""
    out = []
    for x in idea.get("extras") or []:
        if not isinstance(x, dict):
            continue
        item = dict(title=x.get("title") or "", text=x.get("text") or "", alt=x.get("alt") or "")
        img, img_ext = resolve_asset(x.get("image"), "assets/images", where)
        f, f_ext = resolve_asset(x.get("file"), "assets/downloads", where)
        link = str(x.get("link") or "").strip()
        if img:
            item.update(kind="image", src=img, external=img_ext, href=link or None)
            if not item["alt"]:
                item["alt"] = item["title"]
        elif f or link:
            target, ext = (f, f_ext) if f else (link, True)
            meta = []
            suffix = Path(target.split("?")[0]).suffix.lower().lstrip(".")
            if f and suffix:
                meta.append(suffix.upper())
            if f and not f_ext and (ROOT / f).exists():
                meta.append(human_size((ROOT / f).stat().st_size))
            item.update(kind="file" if f else "link", src=target, external=ext, meta=" · ".join(meta),
                        is_image=suffix in [e.lstrip(".") for e in IMAGE_EXT])
            if not item["title"]:
                item["title"] = Path(target).name
        else:
            continue
        out.append(item)
    return out


def author_photo(meta, fallback, root, where):
    """The photo under 'About the author'. The French page uses the English photo unless it has its own."""
    src, external = resolve_asset(meta.get("photo"), "assets/images", where)
    if not src:
        src, external = resolve_asset(fallback.get("photo"), "assets/images", where)
    if not src:
        return ""
    alt = escape(str(meta.get("photo_alt") or "Henrik Hillerström"))
    caption = str(meta.get("photo_caption") or "").strip()
    cap = f"<figcaption>{escape(caption)}</figcaption>" if caption else ""
    url = escape(src if external else root + src)
    return f'<figure class="author-fig"><img src="{url}" alt="{alt}">{cap}</figure>'


def main():
    ui = load_yaml("data/ui.yml")
    ui["fr"] = typo_all(ui["fr"])
    site = {"en": load_yaml("data/site.yml"), "fr": typo_all(load_yaml("data/site_fr.yml"))}
    # The Google Analytics ID is set once, in data/site.yml, and used for both languages.
    site["fr"]["google_analytics_id"] = site["en"].get("google_analytics_id", "")
    walk = {"en": load_yaml("data/walk.yml"), "fr": typo_all(load_yaml("data/walk_fr.yml"))}
    themes_en = load_yaml("data/themes.yml")["themes"]
    themes_fr_extra = {t["code"]: t for t in typo_all(load_yaml("data/themes_fr.yml")).get("themes", [])}
    levels = load_yaml("data/readiness.yml")["levels"]
    needs = load_yaml("data/needs.yml")

    readiness = {"en": {}, "fr": {}}
    for l in levels:
        readiness["en"][l["code"]] = dict(code=l["code"], label=l["label"], short=l.get("short", ""),
                                          missing=l["missing"], text=l["text"])
        readiness["fr"][l["code"]] = typo_all(dict(code=l["code"], label=l.get("label_fr", l["label"]),
                                                   short=l.get("short_fr", ""), missing=l.get("missing_fr", ""),
                                                   text=l.get("text_fr", l["text"])))
    need_group = {n: g["name"] for g in needs["groups"] for n in g["needs"]}
    need_fr = needs.get("french", {})

    # Themes per language, keyed by the English code
    themes = {"en": [], "fr": []}
    for t in themes_en:
        c = t["code"]
        themes["en"].append(dict(key=c, code=c, name=t["name"], covers=t.get("covers", ""),
                                 heading=t.get("heading", ""), intro_html=md(t.get("intro", "")), ideas=[]))
        x = themes_fr_extra.get(c, {})
        themes["fr"].append(dict(key=c, code=t.get("code_fr", c), name=fr_typo(t.get("name_fr", t["name"])),
                                 covers=x.get("covers", ""), heading=x.get("heading", ""),
                                 intro_html=md(x.get("intro", "")), ideas=[]))
    for lang in LANGS:
        for t in themes[lang]:
            t["sortkey"] = unicodedata.normalize("NFKD", t["name"]).encode("ascii", "ignore").decode().lower()
    tkey = {lang: {t["key"]: t for t in themes[lang]} for lang in LANGS}

    # Ideas: English files hold the shared fields; French files hold the French text
    fr_files = {}
    for path in sorted((ROOT / "content/idees").glob("*.md")):
        e, _ = load_front_matter(path.relative_to(ROOT))
        if e.get("id"):
            fr_files[e["id"]] = typo_all(e)
    pairs = []
    for path in sorted((ROOT / "content/ideas").glob("*.md")):
        e, _ = load_front_matter(path.relative_to(ROOT))
        if not e.get("id"):
            problems.append(f"{path.name}: missing code (id)")
            continue
        e.setdefault("theme", e["id"][:3])
        for key in ("also_relevant", "needs", "today_facts", "precedents", "path", "levers", "questions", "sources"):
            e[key] = e.get(key) or []
        if e["theme"] not in tkey["en"]:
            problems.append(f"{e['id']}: unknown theme code {e['theme']}")
            continue
        if e.get("readiness") not in readiness["en"]:
            problems.append(f"{e['id']}: readiness must be one of {', '.join(readiness['en'])}")
            e["readiness"] = "front"
        for n in e["needs"]:
            if n not in need_group:
                problems.append(f"{e['id']}: '{n}' is not in the Universal Human Needs list")
        e["also_relevant"] = [c for c in e["also_relevant"] if c in tkey["en"]]
        fr_id = tkey["fr"][e["theme"]]["code"] + e["id"][3:]
        f = fr_files.pop(fr_id, None)
        if f is None:
            problems.append(f"{e['id']}: no French version (content/idees/{fr_id}.md)")
        else:
            f = copy.deepcopy(f)
            for k in SHARED:
                f[k] = e.get(k)
            for key in ("today_facts", "precedents", "path", "questions", "sources"):
                f[key] = f.get(key) or []
            f["id"] = fr_id
        pairs.append((e, f))
    for leftover in fr_files:
        problems.append(f"{leftover}: French idea without an English version")

    def visible(idea):
        return idea is not None and idea.get("status", "draft") != "hidden"

    for e, f in pairs:
        e["key"] = e["id"]
        if f:
            f["key"] = e["id"]
        if visible(e):
            tkey["en"][e["theme"]]["ideas"].append(e)
        if visible(f):
            tkey["fr"][e["theme"]]["ideas"].append(f)
    for lang in LANGS:
        for t in themes[lang]:
            t["ideas"].sort(key=lambda i: i["id"])

    # Figures for the right-hand column: ideas published, themes started, ideas per readiness level
    stats = {}
    for lang in LANGS:
        published = [i for t in themes[lang] for i in t["ideas"]]
        by = {l["code"]: 0 for l in levels}
        for i in published:
            by[i["readiness"]] = by.get(i["readiness"], 0) + 1
        stats[lang] = dict(ideas=len(published), themes=sum(1 for t in themes[lang] if t["ideas"]), by=by)
        for t in themes[lang]:
            t["by"] = {l["code"]: sum(1 for i in t["ideas"] if i["readiness"] == l["code"]) for l in levels}

    # Output
    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(ROOT / "assets", OUT / "assets")
    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=True,
                      undefined=ChainableUndefined, trim_blocks=True, lstrip_blocks=True)

    def page_path(lang, kind, key=None):
        p = PREFIX[lang]
        if kind == "home":
            return p
        if kind == "themes":
            return p + "themes/"
        if kind == "theme":
            return p + "themes/" + tkey[lang][key]["code"].lower() + "/"
        if kind == "idea":
            return p + SECTION[lang]["ideas"] + "/" + key.lower() + "/"
        if kind == "about":
            return p + SECTION[lang]["about"] + "/"
        if kind == "grooters":
            return p + "grooters/"
        if kind in ("disclaimer", "needs", "compare"):
            return p + SECTION[lang][kind] + "/"
        return p

    # The page comparing Geneva 2061 with the official plans
    compare_src = {"en": "content/geneva-2050.md", "fr": "content/fr/geneve-2050.md"}
    has_compare = all((ROOT / p).exists() for p in compare_src.values())

    written = []  # (page, source file used for its date in the sitemap)

    def write(lang, rel, template, alt, source=None, translated=True, **ctx):
        """translated=False: the other language has no version of this page, so the language button leads elsewhere."""
        depth = len([x for x in rel.split("/") if x])
        root = "../" * depth
        other = "en" if lang == "fr" else "fr"
        html = env.get_template(template).render(
            lang=lang, other=other, root=root, base=root + PREFIX[lang], alt=root + alt, t=ui[lang],
            site=site[lang], stats=stats[lang], themes=themes[lang], tkey=tkey[lang], readiness=readiness[lang],
            readiness_levels=[readiness[lang][l["code"]] for l in levels], walk=walk[lang],
            need_name=(lambda n: need_fr.get(n, n)) if lang == "fr" else (lambda n: n),
            need_group=(lambda n: need_fr.get(need_group.get(n, ""), need_group.get(n, ""))) if lang == "fr"
            else (lambda n: need_group.get(n, "")),
            lever=lambda l: ui[lang]["levers"].get(l, l),
            lk=make_linker(lang, root),
            theme_url=lambda key: root + page_path(lang, "theme", key),
            idea_url=lambda i: root + page_path(lang, "idea", i["id"]),
            needs_url=root + page_path(lang, "needs"),
            need_url=lambda n: root + page_path(lang, "needs") + "#" + slug(n),
            compare_url=root + page_path(lang, "compare") if has_compare else "",
            site_url=SITE_URL, page_url=f"{SITE_URL}/{rel}",
            alt_url=f"{SITE_URL}/{alt}" if translated else "",
            **ctx)
        written.append((rel, source))
        target = OUT / rel / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html, encoding="utf-8")

    for lang in LANGS:
        w = walk[lang]
        covered = set()
        for s in w.get("stops", []):
            s["all_themes"] = [c for c in [s.get("theme")] + list(s.get("more_themes") or []) if c in tkey[lang]]
            covered.update(s["all_themes"])
        w["remaining"] = [t["key"] for t in sorted(themes[lang], key=lambda t: t["sortkey"]) if t["key"] not in covered]

    # Index for [[CODE]] links: either language's code leads to the idea in the page's language
    link_index = {"en": {}, "fr": {}}
    for e, f in pairs:
        for lang, idea in (("en", e), ("fr", f)):
            if visible(idea):
                target = (page_path(lang, "idea", idea["id"]), idea.get("title", idea["id"]))
                for code in (e["id"], f["id"] if f else None):
                    if code:
                        link_index[lang][code.upper()] = target

    needs_src = {"en": "content/needs.md", "fr": "content/fr/needs.md"}
    needs_meta = {}
    for lang in LANGS:
        meta, body = load_front_matter(needs_src[lang])
        if lang == "fr":
            meta, body = typo_all(meta), fr_typo(body)
        needs_meta[lang] = (meta, body)
    needs_title = {lang: needs_meta[lang][0].get("title") or ui[lang]["needs_title"] for lang in LANGS}

    def make_linker(lang, root):
        def lk(text):
            if not text:
                return ""
            s = str(escape(text))
            def internal(m):
                code = m.group(1).upper()
                if code in link_index[lang]:
                    path, title = link_index[lang][code]
                    return f'<a href="{root}{path}">{title}</a>'
                problems.append(f"link [[{code}]] points to an idea that does not exist or is hidden")
                return code
            s = re.sub(r"\[\[([A-Za-z]{3}-\d{2})\]\]", internal, s)
            s = re.sub(r"\[\[(needs|besoins)\]\]",
                       lambda m: f'<a href="{root}{page_path(lang, "needs")}">{needs_title[lang]}</a>', s)
            s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
                       lambda m: f'<a href="{m.group(2)}" target="_blank" rel="noopener">{m.group(1)}</a>', s)
            return Markup(s)
        return lk

    for e, f in pairs:
        e["extras_list"] = prepare_extras(e, e["id"])
        if f:
            f["extras_list"] = prepare_extras(f, f["id"]) or e["extras_list"]

    pages = {"fr": {}, "en": {}}
    walk_src = {"en": "data/walk.yml", "fr": "data/walk_fr.yml"}
    for lang in LANGS:
        other = "en" if lang == "fr" else "fr"
        write(lang, page_path(lang, "home"), "home.html", page_path(other, "home"), nav="walk",
              source=walk_src[lang], page_title=site[lang].get("hero_title"), description=describe(walk[lang].get("intro")))
        write(lang, page_path(lang, "themes"), "themes.html", page_path(other, "themes"), nav="themes",
              page_title=ui[lang]["themes_title"],
              description=describe(ui[lang]["themes_lede"].replace("{n}", str(len(themes[lang])))))
        for t in themes[lang]:
            write(lang, page_path(lang, "theme", t["key"]), "theme.html", page_path(other, "theme", t["key"]),
                  nav="themes", page_title=t["heading"] or t["name"], th=t,
                  description=describe(t["covers"].rstrip(".") + ".", t["intro_html"]))
    # Two ideas with the same title: the theme is added, so that search engines can tell them apart
    title_count = {}
    for e, f in pairs:
        for lang, idea in (("en", e), ("fr", f)):
            if visible(idea):
                k = (lang, idea.get("title"))
                title_count[k] = title_count.get(k, 0) + 1

    def search_title(lang, idea, theme):
        if idea.get("search_title"):
            return idea["search_title"]
        title = idea.get("title") or idea["id"]
        return f"{title} ({tkey[lang][theme]['name']})" if title_count.get((lang, title), 0) > 1 else title

    for e, f in pairs:
        for lang, idea, counterpart in (("en", e, f), ("fr", f, e)):
            if not visible(idea):
                continue
            other = "en" if lang == "fr" else "fr"
            alt = (page_path(other, "idea", counterpart["id"]) if visible(counterpart)
                   else page_path(other, "theme", e["theme"]))
            write(lang, page_path(lang, "idea", idea["id"]), "idea.html", alt, nav="themes",
                  page_title=search_title(lang, idea, e["theme"]), share_title=idea.get("title"),
                  description=describe(idea.get("summary"), limit=1000),
                  source=f"content/{'ideas' if lang == 'en' else 'idees'}/{idea['id']}.md", translated=visible(counterpart),
                  e=idea, theme=tkey[lang][e["theme"]])

    about_src = {"en": "content/about.md", "fr": "content/fr/about.md"}
    grooters_src = {"en": "content/grooters.md", "fr": "content/fr/grooters.md"}
    for lang in LANGS:
        other = "en" if lang == "fr" else "fr"
        meta, body = load_front_matter(about_src[lang])
        if lang == "fr":
            meta, body = typo_all(meta), fr_typo(body)
        depth = len([x for x in page_path(lang, "about").split("/") if x])
        bridge = env.get_template("bridge.html").render(
            t=ui[lang], readiness_levels=[readiness[lang][l["code"]] for l in levels])
        html = re.sub(r"<p>\s*\[\[bridge-diagram\]\]\s*</p>|\[\[bridge-diagram\]\]", lambda m: bridge, md(body))
        photo = author_photo(meta, load_front_matter(about_src["en"])[0], "../" * depth, about_src[lang])
        anchor = "auteur" if lang == "fr" else "author"  # so that links can point to "About the author"
        html = re.sub(r"<h1>(.*?)</h1>", lambda m: f'<h1 id="{anchor}">{m.group(1)}</h1>' + photo, html, count=1)
        write(lang, page_path(lang, "about"), "about.html", page_path(other, "about"), nav="about",
              page_title=meta.get("title", ui[lang]["nav_about"]), source=about_src[lang],
              description=describe(first_paragraph(body)), about={"title": meta.get("title", ""), "html": html})
        meta, body = load_front_matter(grooters_src[lang])
        if lang == "fr":
            meta, body = typo_all(meta), fr_typo(body)
        meta["html"] = re.sub(r'<a href="(https?://[^"]+)"', r'<a href="\1" target="_blank" rel="noopener"', md(body))
        write(lang, page_path(lang, "grooters"), "grooters.html", page_path(other, "grooters"), nav="grooters",
              page_title=meta.get("title", "Grooters"), source=grooters_src[lang],
              description=describe(first_paragraph(body)), page=meta)

    disclaimer_src = {"en": "content/disclaimer.md", "fr": "content/fr/disclaimer.md"}
    for lang in LANGS:
        other = "en" if lang == "fr" else "fr"
        meta, body = load_front_matter(disclaimer_src[lang])
        if not meta and not body:
            problems.append(f"Disclaimer page missing ({disclaimer_src[lang]})")
            continue
        if lang == "fr":
            meta, body = typo_all(meta), fr_typo(body)
        meta["html"] = md(body)
        write(lang, page_path(lang, "disclaimer"), "disclaimer.html", page_path(other, "disclaimer"),
              nav="disclaimer", page_title=meta.get("title", ui[lang]["footer_disclaimer"]),
              source=disclaimer_src[lang], description=describe(first_paragraph(body)), page=meta)

    # Geneva 2061 and the official plans. In the text, [words](POP-07) links to an idea of this website.
    for lang in LANGS if has_compare else ():
        other = "en" if lang == "fr" else "fr"
        meta, body = load_front_matter(compare_src[lang])
        if lang == "fr":
            meta, body = typo_all(meta), fr_typo(body)
        rel = page_path(lang, "compare")
        root = "../" * len([x for x in rel.split("/") if x])

        def idea_link(m):
            code = m.group(1).upper()
            if code not in link_index[lang]:
                problems.append(f"{compare_src[lang]}: link to {code}, an idea that does not exist or is hidden")
                return "](#)"
            return f"]({root}{link_index[lang][code][0]})"

        html = label_tables(md(re.sub(r"\]\(([A-Za-z]{3}-\d{2})\)", idea_link, body)))
        # Links to other websites open in a new tab
        html = re.sub(r'<a href="(https?://[^"]+)"', r'<a href="\1" target="_blank" rel="noopener"', html)
        write(lang, rel, "compare.html", page_path(other, "compare"), nav="about", source=compare_src[lang],
              page_title=meta.get("title", ""), description=meta.get("description"),
              page=dict(title=meta.get("title", ""), html=html))

    # The Universal Human Needs page, with the ideas that serve each need
    for lang in LANGS:
        other = "en" if lang == "fr" else "fr"
        meta, body = needs_meta[lang]
        rel = page_path(lang, "needs")
        root = "../" * len([x for x in rel.split("/") if x])
        html = md(body)
        html = re.sub(r"\[\[([A-Za-z]{3}-\d{2})\]\]",
                      lambda m: (f'<a href="{root}{link_index[lang][m.group(1).upper()][0]}">'
                                 f'{link_index[lang][m.group(1).upper()][1]}</a>')
                      if m.group(1).upper() in link_index[lang] else m.group(1), html)
        serving = {}
        for t in themes[lang]:
            for i in t["ideas"]:
                for n in i.get("needs") or []:
                    serving.setdefault(n, []).append(i)
        groups = []
        for g in needs["groups"]:
            gname = need_fr.get(g["name"], g["name"]) if lang == "fr" else g["name"]
            items = [dict(key=n, name=need_fr.get(n, n) if lang == "fr" else n, anchor=slug(n),
                          ideas=sorted(serving.get(n, []), key=lambda i: i["id"])) for n in g["needs"]]
            groups.append(dict(name=gname, anchor="g-" + slug(g["name"]), needs=items))
        total = sum(len(g["needs"]) for g in groups)
        write(lang, rel, "needs.html", page_path(other, "needs"), nav="about",
              page_title=needs_title[lang], description=meta.get("description"), source=needs_src[lang],
              page=dict(title=needs_title[lang], html=html, credit=meta.get("credit", ""), groups=groups,
                        total=total))

    # Search index, one file per language, read by assets/search.js in the visitor's browser
    search = {"fr": [], "en": []}
    for lang in LANGS:
        for t in themes[lang]:
            search[lang].append(dict(k="theme", id=t["code"], t=t["name"], u=page_path(lang, "theme", t["key"]),
                                     s=plain(t.get("heading") or t.get("covers")),
                                     x=plain(" ".join([t.get("covers", ""), t.get("intro_html", "")]))))
    for e, f in pairs:
        for lang, idea in (("en", e), ("fr", f)):
            if not visible(idea):
                continue
            search[lang].append(dict(k="idea", id=idea["id"], t=idea.get("title", idea["id"]),
                                     th=tkey[lang][e["theme"]]["name"], u=page_path(lang, "idea", idea["id"]),
                                     s=plain(idea.get("summary")),
                                     x=idea_text(idea) if idea.get("status") == "ready" else ""))
    for lang in LANGS:
        for kind, src in (("about", about_src), ("grooters", grooters_src), ("needs", needs_src)) + ((("compare", compare_src),) if has_compare else ()):
            meta, body = load_front_matter(src[lang])
            body = re.sub(r"\[\[bridge-diagram\]\]", " ", body)
            body = re.sub(r"\]\(([A-Za-z]{3}-\d{2})\)", "](#)", body)
            search[lang].append(dict(k="page", id="", t=meta.get("title", ""), u=page_path(lang, kind),
                                     s="", x=plain(md(body))))
        (OUT / "assets" / f"search-{lang}.json").write_text(
            json.dumps(search[lang], ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # Sitemap and robots.txt, so search engines find every page
    # Dates only where they are reliable: pages that have a content file of their own
    dates = git_dates()
    urls = "".join(f"  <url><loc>{SITE_URL}/{rel}</loc>"
                   + (f"<lastmod>{dates[src]}</lastmod>" if src in dates else "") + "</url>\n"
                   for rel, src in written)
    (OUT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + "</urlset>\n",
        encoding="utf-8")
    (OUT / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n",
                                    encoding="utf-8")

    n_en = sum(1 for e, f in pairs if visible(e))
    n_fr = sum(1 for e, f in pairs if visible(f))
    print(f"Built {n_fr} French and {n_en} English ideas in {len(themes_en)} themes into {OUT.name}/")
    if problems:
        print("\nPlease check:")
        for p in problems:
            print("  -", p)
        if "--strict" in sys.argv:
            sys.exit(1)


if __name__ == "__main__":
    main()
