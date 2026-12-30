"""Serves a draft block on a page that uses the project's real scripts and styles.
Used by both the UI's preview frame and the browser check."""
import json
import mimetypes
import re

SAMPLE_IMAGE = ('<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600" viewBox="0 0 800 600">'
                '<path fill="#c9d3df" d="M0 0h800v600H0z"/><circle cx="590" cy="170" r="60" fill="#f4f6f9"/>'
                '<path fill="#8fa1b5" d="m0 600 270-330 190 230 110-120 230 220z"/></svg>')
SERVED = {"blocks", "scripts", "styles", "fonts", "icons"}


def headers() -> dict:
    # Sandboxed: generated code gets no access to this app and no network beyond the preview itself.
    return {
        "Access-Control-Allow-Origin": "*",
        "Cache-Control": "no-store",
        "Content-Security-Policy": ("sandbox allow-scripts; default-src 'self' data:; "
                                    "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                                    "form-action 'none'"),
    }


def import_map(root) -> str:
    """Projects such as Adobe's Commerce boilerplate name their modules in head.html."""
    head = root / "head.html"
    text = head.read_text(encoding="utf-8", errors="replace") if head.is_file() else ""
    match = re.search(r"<script[^>]*type=\"importmap\"[^>]*>(.*?)</script>", text, re.S)
    if not match:
        return ""
    try:
        names = json.loads(match.group(1)).get("imports", {})
    except (ValueError, AttributeError):
        return ""
    local = {k: f".{v}" if str(v).startswith("/") else v for k, v in names.items()}
    return '<script type="importmap">' + json.dumps({"imports": local}).replace("<", "\\u003c") + "</script>"


def page(plan: dict, files: dict, prelude: str = "", modules: str = "") -> str:
    name = plan["name"]
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{name} preview</title>
<meta name="viewport" content="width=device-width, initial-scale=1">{modules}
<link rel="stylesheet" href="styles/styles.css"><link rel="stylesheet" href="blocks/{name}/{name}.css"></head>
<body class="appear"><script>
// aem.js needs a real origin, which the sandbox hides. The second line turns off Adobe's analytics.
window.origin = window.location.origin;
window.SAMPLE_PAGEVIEWS_AT_RATE = 'off';
// The sandbox also blocks browser storage. This stand-in lasts only as long as the page.
['sessionStorage', 'localStorage'].forEach((name) => {{
  const data = new Map();
  Object.defineProperty(window, name, {{ value: {{
    getItem: (key) => data.get(String(key)) ?? null,
    setItem: (key, value) => {{ data.set(String(key), String(value)); }},
    removeItem: (key) => {{ data.delete(String(key)); }},
    clear: () => data.clear(),
    key: (index) => [...data.keys()][index] ?? null,
    get length() {{ return data.size; }},
  }} }});
}});
</script><main><div class="section"><div>
{files['html']}
</div></div></main>
<script type="module">
try {{
  const block = document.querySelector('main .section > div > div');
  {{
{prelude}
  }}
  const aem = await import('./scripts/aem.js');
  if (aem.decorateBlock) aem.decorateBlock(block);
  const mod = await import('./blocks/{name}/{name}.js');
  await mod.default(block);
  block.dataset.blockStatus = 'loaded';
  document.documentElement.dataset.draft = 'ok';
}} catch (err) {{
  document.documentElement.dataset.draft = `error: ${{err.message}}`;
  const note = document.createElement('pre');
  note.textContent = `The block failed to run: ${{err.message}}`;
  document.body.prepend(note);
}}
</script></body></html>"""


def resolve(root, plan: dict, files: dict, path: str, prelude: str = ""):
    """Returns (body, content type), or None when the file must not or cannot be served."""
    name = plan["name"]
    if path == "page.html":
        return page(plan, files, prelude, import_map(root)).encode(), "text/html; charset=utf-8"
    if path == "media_sample.svg":
        return SAMPLE_IMAGE.encode(), "image/svg+xml"
    if path == f"blocks/{name}/{name}.js":
        return files["js"].encode(), "text/javascript"
    if path == f"blocks/{name}/{name}.css":
        return files["css"].encode(), "text/css"
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        return None
    parts = target.relative_to(root).parts
    if parts[0] not in SERVED or any(p.startswith(".") for p in parts):
        return None
    if parts == ("scripts", "scripts.js"):
        # Importing this file normally starts loading a whole page, which would decorate the block twice.
        text = target.read_text(encoding="utf-8", errors="replace")
        return re.sub(r"^loadPage\(\);?[ \t]*$", "", text, flags=re.M).encode(), "text/javascript"
    kind = "text/javascript" if target.suffix == ".js" else mimetypes.guess_type(target.name)[0]
    return target.read_bytes(), kind or "application/octet-stream"
