"""Checks on a draft. Each returns pass, fail, warn or skip. A skipped check is always
reported as skipped, never as passed. Only failures are sent back to the model."""
import asyncio
import json
import os
import re
import shutil
import tempfile
from html.parser import HTMLParser

from . import preview


def result(id_, label, status, messages=None):
    return {"id": id_, "label": label, "status": status, "messages": messages or []}


def judge(id_, label, problems, bad="fail"):
    return result(id_, label, bad if problems else "pass", problems)


async def _command(args, cwd=None, stdin="", timeout=60):
    proc = await asyncio.create_subprocess_exec(
        *args, cwd=cwd, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin.encode()), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, "", "timed out"
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")


async def check_syntax(js):
    label = "JavaScript parses"
    if not shutil.which("node"):
        return result("syntax", label, "skip", ["Node.js is not installed."])
    with tempfile.TemporaryDirectory() as folder:
        file = os.path.join(folder, "draft.mjs")
        with open(file, "w", encoding="utf-8") as handle:
            handle.write(js)
        code, _, err = await _command(["node", "--check", file])
    return judge("syntax", label, [err.replace(file, "block.js").strip()[:500]] if code else [])


def check_contract(js):
    ok = re.search(r"^export\s+default\s+(async\s+)?function\b", js, re.M)
    return judge("contract", "Exports a default decorate function",
                 [] if ok else ["Add `export default function decorate(block)`."])


def check_imports(js, info, folder=None):
    allowed = {"../../scripts/aem.js": "scripts/aem.js", "../../scripts/scripts.js": "scripts/scripts.js"}
    problems = []
    for names, source in re.findall(r"import\s+(?:([^'\"]*?)\s+from\s+)?['\"]([^'\"]+)['\"]", js):
        if source in allowed:
            group = re.search(r"\{([^}]*)\}", names)
            wanted = [n.split(" as ")[0].strip() for n in group.group(1).split(",") if n.strip()] if group else []
            problems += [f"`{n}` is not exported by {allowed[source]}." for n in wanted
                         if n not in info["helpers"][allowed[source]]]
        elif source.startswith("./") and folder and (folder / source).is_file():
            continue  # an existing helper file inside the block's own folder
        elif source != "../fragment/fragment.js":
            problems.append(f"Import from '{source}' is not allowed.")
    problems += [f"Dynamic import of {s} is not allowed." for s in re.findall(r"import\(\s*([^)]{1,80})\)", js)]
    return judge("imports", "Uses only project helpers that exist", problems)


def _selectors(css):
    """Yields top-level selectors, looking inside @media, @supports, @container and @layer."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    pos = 0
    while (start := css.find("{", pos)) != -1:
        prelude = css[pos:start].split(";")[-1].strip()
        depth, end = 1, start + 1
        while end < len(css) and depth:
            depth += {"{": 1, "}": -1}.get(css[end], 0)
            end += 1
        if re.match(r"@(media|supports|container|layer)\b", prelude):
            yield from _selectors(css[start + 1:end - 1])
        elif not prelude.startswith("@"):
            yield from (s.strip() for s in re.split(r",(?![^(]*\))", prelude) if s.strip())
        pos = end


def check_scope(css, name):
    own = re.compile(rf"\.{re.escape(name)}(?![\w-])")
    problems = [f"`{s}` does not include `.{name}`." for s in _selectors(css) if not own.search(s)]
    problems += [f"`.{name}-{s}` is reserved by EDS for the section."
                 for s in ("wrapper", "container") if re.search(rf"\.{re.escape(name)}-{s}(?![\w-])", css)]
    if re.search(r"@import|url\(\s*['\"]?(https?:)?//", css):
        problems.append("Remove external stylesheets and URLs.")
    return judge("scope", "CSS stays inside the block", list(dict.fromkeys(problems)))


def check_unsafe(js):
    problems = [f"Remove `{word}`." for word, rx in
                (("eval", r"\beval\s*\("), ("new Function", r"\bnew\s+Function\b"),
                 ("document.write", r"\bdocument\.write"))
                if re.search(rx, js)]
    if problems:
        return judge("unsafe", "No unsafe DOM writes", problems)
    risky = re.search(r"\.(innerHTML|outerHTML)\s*\+?=(?!=)|insertAdjacentHTML", js)
    return judge("unsafe", "No unsafe DOM writes",
                 ["The code writes HTML from a string. Confirm no authored text goes into it."] if risky else [], "warn")


class _Tree(HTMLParser):
    VOID = {"img", "br", "hr", "source", "input", "meta", "link", "wbr"}

    def __init__(self):
        super().__init__()
        self.depth, self.roots, self.rows, self.extra = 0, [], [], []

    def handle_starttag(self, tag, attrs):
        if self.depth == 0:
            self.roots.append(dict(attrs).get("class") or "")
        elif self.depth == 1:
            self.rows.append(0)
        elif self.depth == 2 and self.rows:
            self.rows[-1] += 1
        if tag in ("script", "style", "iframe") or any(k.startswith("on") for k, _ in attrs):
            self.extra.append(f"Sample content must not contain <{tag}> or event handlers.")
        if tag not in self.VOID:
            self.depth += 1

    def handle_endtag(self, tag):
        if tag not in self.VOID:
            self.depth -= 1


def check_content(html, plan):
    tree = _Tree()
    tree.feed(html)
    problems = list(dict.fromkeys(tree.extra))
    want = [plan["name"]] + ([plan["variant"]] if plan["variant"] else [])
    if len(tree.roots) != 1 or tree.roots[0].split() != want:
        problems.append(f"Sample content must be one <div class=\"{' '.join(want)}\">.")
    if plan.get("loose"):
        return judge("content", "Sample content", problems or ([] if tree.rows else ["Sample content has no rows."]))
    sizes = {len(r["cells"]) for r in plan["rows"]}
    if not tree.rows:
        problems.append("Sample content has no rows.")
    elif any(n not in sizes for n in tree.rows):
        problems.append(f"Rows have {tree.rows} cells, but the approved model allows {sorted(sizes)}.")
    return judge("content", "Sample content matches the approved model", problems)


async def check_eslint(root, name, js):
    label = "ESLint, project rules"
    tool = root / "node_modules/eslint/bin/eslint.js"
    if not tool.is_file() or not shutil.which("node"):
        return result("eslint", label, "skip", ["Run `npm install` in the EDS project to turn this on."])
    _, out, err = await _command(["node", str(tool), "--stdin", "--stdin-filename", f"blocks/{name}/{name}.js",
                                  "-f", "json"], root, js)
    try:
        found = json.loads(out)[0]["messages"]
    except (ValueError, IndexError, KeyError):
        return result("eslint", label, "skip", [f"ESLint could not run: {(err or out).strip()[:300]}"])
    return judge("eslint", label, [f"Line {m.get('line')}: {m['message']} ({m.get('ruleId')})" for m in found])


async def check_stylelint(root, name, css):
    label = "Stylelint, project rules"
    tool = root / "node_modules/stylelint/bin/stylelint.mjs"
    if not tool.is_file() or not shutil.which("node"):
        return result("stylelint", label, "skip", ["Run `npm install` in the EDS project to turn this on."])
    _, out, err = await _command(["node", str(tool), "--stdin", "--stdin-filename", f"blocks/{name}/{name}.css",
                                  "-f", "json"], root, css)
    raw = out.strip() or err.strip()  # Stylelint 16+ prints the report on stderr
    try:
        found = json.loads(raw)[0]["warnings"]
    except (ValueError, IndexError, KeyError):
        return result("stylelint", label, "skip", [f"Stylelint could not run: {raw[:300]}"])
    return judge("stylelint", label, [f"Line {m.get('line')}: {m['text']}" for m in found])


PAGE_PROBE = """() => {
  const block = document.querySelector('main .block') || document.querySelector('main .section > div > div');
  const named = (el) => (el.textContent.trim() || el.getAttribute('aria-label') || el.title
    || el.getAttribute('aria-labelledby') || el.querySelector('img[alt]:not([alt=""])'));
  return {
    height: block ? block.getBoundingClientRect().height : 0,
    overflow: document.documentElement.scrollWidth - window.innerWidth,
    noAlt: block ? block.querySelectorAll('img:not([alt])').length : 0,
    noName: block ? [...block.querySelectorAll('a, button, summary')].filter((el) => !named(el)).length : 0,
  };
}"""


async def check_browser(root, plan, files, limit=45):
    label = "Renders in a browser, mobile and desktop"
    try:
        return await asyncio.wait_for(_browser(root, plan, files, label), limit)
    except asyncio.TimeoutError:
        return result("browser", label, "fail", ["The block froze the browser. Look for an endless loop."])


async def _browser(root, plan, files, label):
    try:
        from playwright.async_api import Error, async_playwright
    except ImportError:
        return result("browser", label, "skip", ["Install Playwright to turn this on (see the README)."])
    problems = []

    async def serve(route):
        url = route.request.url
        found = None
        if url.startswith("http://localhost/"):
            found = preview.resolve(root, plan, files, url[len("http://localhost/"):].split("?")[0])
        if found:
            await route.fulfill(body=found[0], content_type=found[1], headers=preview.headers())
        else:
            await route.abort()

    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            try:
                for size, width in (("mobile", 375), ("desktop", 1280)):
                    page = await browser.new_page(viewport={"width": width, "height": 800})
                    page.on("pageerror", lambda e, s=size: problems.append(f"Script error on {s}: {e}"))
                    await page.route("**/*", serve)
                    await page.goto("http://localhost/page.html")
                    try:
                        await page.wait_for_selector("html[data-draft]", state="attached", timeout=8000)
                    except Error:
                        problems.append(f"The block did not finish loading within 8 seconds on {size}.")
                        await page.close()
                        continue
                    status = await page.evaluate("document.documentElement.dataset.draft")
                    if status != "ok":
                        problems.append(f"decorate() failed on {size}: {status}")
                    probe = await page.evaluate(PAGE_PROBE)
                    if probe["height"] < 1:
                        problems.append(f"The block renders with no height on {size}.")
                    if probe["overflow"] > 1:
                        problems.append(f"The page scrolls sideways by {probe['overflow']}px on {size}.")
                    if probe["noAlt"]:
                        problems.append(f"{probe['noAlt']} image(s) have no alt attribute.")
                    if probe["noName"]:
                        problems.append(f"{probe['noName']} link(s) or button(s) have no accessible name.")
                    await page.close()
            finally:
                await browser.close()
    except Error as err:
        return result("browser", label, "skip", [f"The browser could not start: {str(err).splitlines()[0][:200]}"])
    return judge("browser", label, list(dict.fromkeys(problems)))


def check_variants(css, name, info):
    before = next((b["variants"] for b in info["blocks"] if b["name"] == name), [])
    lost = [v for v in before if not re.search(rf"\.{re.escape(v)}(?![\w-])", css)]
    return judge("variants", "Existing variants are still there", [f"The `{v}` variant lost its styles." for v in lost])


def _plain(message):
    return re.sub(r"^Line \d+: ", "", message)


async def known_problems(root, info, name, source):
    """Problems the block had before the change, so the model is not asked to fix old code."""
    checks = [check_imports(source["js"], info, root / "blocks" / name), check_scope(source["css"], name),
              check_unsafe(source["js"]),
              *await asyncio.gather(check_eslint(root, name, source["js"]), check_stylelint(root, name, source["css"]))]
    return {c["id"]: {_plain(m) for m in c["messages"]} for c in checks if c["status"] in ("fail", "warn")}


def _forgive(check, baseline):
    old = baseline.get(check["id"], set())
    if check["status"] != "fail" or not old:
        return check
    fresh = [m for m in check["messages"] if _plain(m) not in old]
    if fresh:
        return {**check, "messages": fresh}
    return {**check, "status": "warn", "messages": [f"Already in the block before this change: {m}" for m in check["messages"]]}


async def run(root, info, plan, files, baseline=None):
    name = plan["name"]
    checks = [
        await check_syntax(files["js"]),
        check_contract(files["js"]),
        check_imports(files["js"], info, root / "blocks" / name),
        check_scope(files["css"], name),
        check_unsafe(files["js"]),
        check_content(files["html"], plan),
        *await asyncio.gather(check_eslint(root, name, files["js"]), check_stylelint(root, name, files["css"]),
                              check_browser(root, plan, files)),
    ]
    from . import doctor, stress  # imported here because both use this module
    if all(c["status"] != "fail" for c in checks if c["id"] in ("syntax", "contract", "content", "browser")):
        checks += await stress.check(root, plan, files, editor=doctor.is_editor_project(root))
    checks.append(doctor.check_weight(files["js"], files["css"]))
    if plan["decision"] in ("change", "variant"):
        checks.insert(6, check_variants(files["css"], name, info))
    return [_forgive(c, baseline or {}) for c in checks]
