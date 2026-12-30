"""Runs a block with the content real authors produce: empty fields, brand-new blocks, long words,
many items. Also checks that the block stays editable in Universal Editor and does not jump when
images load. Needs a browser, but no AI model."""
import asyncio
import json

from . import preview
from .validator import _Tree, judge, result

LABELS = {
    "stress": "Survives real author content",
    "shown": "Shows everything the author typed",
    "shift": "Does not jump when images load",
    "editable": "Stays editable in Universal Editor",
}
MAX_CASES = 16
HOST = "http://localhost/"

# Runs before decorate(). `block` holds rows (children) of cells (grandchildren), as EDS delivers them.
MUTATIONS = """
const rows = [...block.children];
const cell = (r, c) => rows[r] && rows[r].children[c];
const longText = 'Geschwindigkeitsbegrenzung and a much longer sentence than the design expected here';
const act = {
  none() {},
  empty({ rows: at, col }) { at.forEach((r) => cell(r, col)?.replaceChildren()); },
  blank() { block.querySelectorAll(':scope > div > div').forEach((c) => c.replaceChildren()); },
  noItems({ rows: at }) { at.forEach((r) => rows[r].remove()); },
  shortRow({ rows: at }) { rows[at[0]].lastElementChild.remove(); },
  many({ rows: at }) { while (block.children.length < 12) block.append(rows[at[0]].cloneNode(true)); },
  long() {
    const walk = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) {
      const text = walk.currentNode;
      if (text.data.trim() && !text.parentElement.closest('[data-setting]')) text.data = longText;
    }
  },
};
act[test.type](test);
if (test.editor) {
  block.dataset.aueResource = 'urn:test:block';
  (test.items || []).forEach((r) => { if (rows[r]) rows[r].dataset.aueResource = `urn:test:item-${r}`; });
  block.querySelectorAll('img').forEach((img, i) => { img.dataset.aueProp = `image-${i}`; });
}
const clean = (text) => text.replace(/\\s+/g, ' ').trim();
window.before = {
  texts: [...block.querySelectorAll(':scope > div > div:not([data-setting])')].map((c) => clean(c.textContent)).filter(Boolean),
  items: block.querySelectorAll('[data-aue-resource^="urn:test:item"]').length,
  images: block.querySelectorAll('img[data-aue-prop]').length,
};
"""

PROBE = """() => {
  const main = document.querySelector('main');
  const all = main.textContent.replace(/\\s+/g, ' ');
  const squash = (t) => t.replace(/\\s/g, '');
  return {
    overflow: document.documentElement.scrollWidth - window.innerWidth,
    lost: window.before.texts.filter((t) => !squash(all).includes(squash(t))),
    items: [window.before.items, new Set([...main.querySelectorAll('[data-aue-resource^="urn:test:item"]')].map((e) => e.dataset.aueResource)).size],
    images: [window.before.images, new Set([...main.querySelectorAll('img[data-aue-prop]')].map((e) => e.dataset.aueProp)).size],
    height: main.getBoundingClientRect().height,
  };
}"""


def shape_of(html: str) -> dict:
    """Guesses the content model from sample content. Rows with several cells are treated as repeated items."""
    tree = _Tree()
    tree.feed(html)
    counts = tree.rows
    if len(counts) > 1 and counts[0] > 1 and len(set(counts)) == 1:
        rows = list(range(len(counts)))
        return {"items": rows, "fields": [{"rows": rows, "col": c, "label": f"column {c + 1}"} for c in range(counts[0])]}
    return {"items": [], "fields": [{"rows": [r], "col": c, "label": f"row {r + 1}" + (f", column {c + 1}" if n > 1 else "")}
                                    for r, n in enumerate(counts) for c in range(n)]}


def cases(shape: dict, editor: bool) -> list[dict]:
    found = [{"name": "normal content", "type": "none"}]
    found += [{"name": f"{f['label']} left empty", "type": "empty", "rows": f["rows"], "col": f["col"]} for f in shape["fields"]]
    found.append({"name": "every field empty", "type": "blank"})
    if shape["items"]:
        found += [{"name": "no items yet", "type": "noItems", "rows": shape["items"]},
                  {"name": "12 items", "type": "many", "rows": shape["items"]}]
        if not editor:  # an author can delete a table cell in a document, but not in Universal Editor
            found.append({"name": "a cell deleted from one row", "type": "shortRow", "rows": shape["items"]})
    found.append({"name": "very long words", "type": "long"})
    # Keep the fixed cases when a block has a lot of fields.
    extra = len(found) - MAX_CASES
    if extra > 0:
        del found[1 + len(shape["fields"]) - extra:1 + len(shape["fields"])]
    return [{**c, "editor": editor, "items": shape["items"]} for c in found]


async def check(root, plan: dict, files: dict, shape: dict | None = None, editor: bool = False, limit: int = 90,
                existing: bool = False) -> list[dict]:
    keys = [k for k in LABELS if editor or k != "editable"]

    def everywhere(status, text):
        return [result(k, LABELS[k], status, [text]) for k in keys]

    try:
        from playwright.async_api import Error
    except ImportError:
        return everywhere("skip", "Install Playwright to turn this on (see the README).")
    try:
        checks = await asyncio.wait_for(_check(root, plan, files, shape or shape_of(files["html"]), editor), limit)
        first = (checks[0]["messages"] or [""])[0]
        if existing and "with normal content" in first:
            # A block already in use usually fails here because it needs live data, not because it is broken.
            return [result("stress", LABELS["stress"], "skip", ["It does not start on a test page, so nothing can be said about it. It may need live data or "
                              f"site configuration. ({first.partition(': ')[2]})"])]
        return checks
    except asyncio.TimeoutError:
        return [result("stress", LABELS["stress"], "fail", ["The block froze the browser. Look for an endless loop."])]
    except Error as err:
        return everywhere("skip", f"The browser could not run: {str(err).splitlines()[0][:200]}")


async def _check(root, plan, files, shape, editor):
    from playwright.async_api import TimeoutError as Late
    from playwright.async_api import async_playwright

    async def open_page(browser, test, hold=None, width=375):
        page = await browser.new_page(viewport={"width": width, "height": 2400})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        prelude = f"const test = {json.dumps(test)};\n{MUTATIONS}"

        async def serve(route):
            path = route.request.url.removeprefix(HOST).split("?")[0]
            found = preview.resolve(root, plan, files, path, prelude) if route.request.url.startswith(HOST) else None
            if hold and path == "media_sample.svg":
                await hold.wait()
            if found:
                await route.fulfill(body=found[0], content_type=found[1], headers=preview.headers())
            else:
                await route.abort()

        await page.route("**/*", serve)
        await page.goto(HOST + "page.html", wait_until="commit")
        try:
            await page.wait_for_selector("html[data-draft]", state="attached", timeout=6000)
        except Late:
            return page, "it never finished loading"
        status = await page.evaluate("document.documentElement.dataset.draft")
        return page, status.removeprefix("error: ") if status != "ok" else (errors[0] if errors else "")

    broken, wide, lost, shift, editing = [], [], [], [], []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            normal_width = 0
            for test in cases(shape, editor):
                page, error = await open_page(browser, test)
                if error:
                    broken.append(f"Crashes with {test['name']}: {error[:200]}")
                else:
                    probe = await page.evaluate(PROBE)
                    if test["type"] == "none":
                        normal_width = probe["overflow"]
                        lost = [f"\"{t[:60]}\" is not on the page. Fine if it is a setting, otherwise authors lose it." for t in probe["lost"][:4]]
                        if probe["items"][1] < probe["items"][0]:
                            editing.append(f"Only {probe['items'][1]} of {probe['items'][0]} items can still be selected. "
                                           "Call moveInstrumentation(row, newElement) when replacing a row.")
                        if probe["images"][1] < probe["images"][0]:
                            editing.append(f"Only {probe['images'][1]} of {probe['images'][0]} images can still be edited. "
                                           "Call moveInstrumentation(img, newImg) when replacing an image.")
                    if probe["overflow"] > max(1, normal_width):
                        wide.append(f"Scrolls sideways by {probe['overflow']}px on mobile with {test['name']}.")
                await page.close()
                if test["type"] == "none" and error:
                    break  # nothing else is meaningful if normal content already fails
            if not (broken and "normal content" in broken[0]) and "<img" in files["html"]:
                hold = asyncio.Event()
                page, error = await open_page(browser, {"type": "none"}, hold)
                before = (await page.evaluate(PROBE))["height"]
                hold.set()
                for _ in range(40):
                    if await page.evaluate("[...document.images].every((i) => i.complete)"):
                        break
                    await asyncio.sleep(0.1)
                moved = (await page.evaluate(PROBE))["height"] - before
                if abs(moved) > 2:
                    shift.append(f"The page moves by {abs(moved):.0f}px when images arrive. Set an aspect-ratio in the CSS, "
                                 "or keep width and height on the images.")
                await page.close()
        finally:
            await browser.close()
    checks = [judge("stress", LABELS["stress"], broken + wide, "fail" if broken else "warn")]
    if broken and "normal content" in broken[0]:
        return checks
    checks += [judge("shown", LABELS["shown"], lost, "warn"), judge("shift", LABELS["shift"], shift, "warn")]
    if editor:
        checks.append(judge("editable", LABELS["editable"], editing))
    return checks
