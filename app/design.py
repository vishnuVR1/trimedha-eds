"""Design inputs: uploaded screenshots and Figma frames.

A Figma frame gives two things: a picture, and exact values (text, colors, spacing) from the
file. Both are cached on disk because Figma allows View and Collab seats only a few reads a month."""
import base64
import binascii
import hashlib
import json
import re
from collections import OrderedDict
from urllib.parse import parse_qs, urlparse

import httpx

from . import config

CACHE = config.ROOT / ".design-cache"
MAX_BYTES = 3_700_000  # about 5 MB once base64 encoded, the Claude API limit per image
MAX_SPEC_LINES = 150
STORE: OrderedDict[str, dict] = OrderedDict()


class DesignError(ValueError):
    pass


def http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=60, follow_redirects=True)


def image_type(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise DesignError("Use a PNG, JPEG or WebP image.")


def _keep(item: dict) -> dict:
    if len(item["data"]) > MAX_BYTES:
        raise DesignError("The image is too large. Crop it to the block, or select a smaller frame.")
    item["type"] = image_type(item["data"])
    item["id"] = hashlib.sha256(item["data"] + item["spec"].encode()).hexdigest()[:32]
    STORE[item["id"]] = item
    STORE.move_to_end(item["id"])
    while len(STORE) > 30:
        STORE.popitem(last=False)
    return item


def add_screenshot(name: str, encoded: str) -> dict:
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as err:
        raise DesignError("The image could not be read.") from err
    return _keep({"source": "screenshot", "name": name[:100] or "Screenshot", "data": data, "spec": ""})


def get(ids: list[str]) -> list[dict]:
    missing = [i for i in ids if i not in STORE]
    if missing:
        raise DesignError("A design has expired because the server restarted. Add it again.")
    return [STORE[i] for i in ids]


def parse_figma_url(url: str) -> tuple[str, str]:
    parts = urlparse(url.strip())
    path = re.match(r"^/(?:design|file)/(\w+)(?:/branch/(\w+))?", parts.path)
    if parts.scheme != "https" or parts.hostname not in ("figma.com", "www.figma.com") or not path:
        raise DesignError("Paste a Figma design link, starting with https://www.figma.com/design/")
    node = parse_qs(parts.query).get("node-id", [""])[0].replace("-", ":")
    if not re.fullmatch(r"I?\d+:\d+(;\d+:\d+)*", node):
        raise DesignError("The link does not point to a frame. In Figma, select the block's frame, then "
                          "right-click and choose Copy link to selection.")
    return path.group(2) or path.group(1), node


async def _figma(client, path: str, params: dict) -> dict:
    res = await client.get(f"https://api.figma.com/v1/{path}", params=params,
                           headers={"X-Figma-Token": config.FIGMA_TOKEN})
    if res.status_code == 429:
        try:
            wait = int(res.headers.get("retry-after", "0"))
        except ValueError:
            wait = 0
        when = f" Try again in about {wait / 3600:.0f} hours." if wait > 5400 else f" Try again in {wait} seconds." if wait else ""
        raise DesignError("Figma's request limit is used up. View and Collab seats get only a few reads a month."
                          f"{when} You can upload a screenshot of the frame instead.")
    if res.status_code == 403:
        raise DesignError("Figma refused the token. Check FIGMA_TOKEN, that it can read file content, and that "
                          "your Figma account can open this file.")
    if res.status_code == 404:
        raise DesignError("Figma could not find this file. Check the link and that your account can open it.")
    if res.status_code != 200:
        raise DesignError(f"Figma returned HTTP {res.status_code}.")
    return res.json()


async def add_figma(url: str, variables: dict, refresh: bool = False) -> dict:
    key, node = parse_figma_url(url)
    slug = CACHE / f"{key}-{re.sub(r'[^0-9A-Za-z]', '-', node)}"
    meta, picture = slug.with_suffix(".json"), slug.with_suffix(".img")
    cached = not refresh and meta.is_file() and picture.is_file()
    if cached:
        document, data = json.loads(meta.read_text(encoding="utf-8")), picture.read_bytes()
    else:
        if not config.FIGMA_TOKEN:
            raise DesignError("FIGMA_TOKEN is empty. Add it to .env and restart, or upload a screenshot instead.")
        try:
            async with http() as client:
                found = (await _figma(client, f"files/{key}/nodes", {"ids": node}))["nodes"].get(node)
                if not found:
                    raise DesignError("That frame no longer exists in the Figma file.")
                document = found["document"]
                box = document.get("absoluteBoundingBox") or {}
                longest = max(box.get("width") or 1, box.get("height") or 1)
                scale = round(max(0.01, min(2, 1568 / longest)), 2)
                links = await _figma(client, f"images/{key}", {"ids": node, "format": "png", "scale": scale})
                link = (links.get("images") or {}).get(node)
                if not link or not link.startswith("https://"):
                    raise DesignError("Figma could not render this frame. Check that it is visible and not empty.")
                res = await client.get(link)
                res.raise_for_status()
                data = res.content
        except httpx.HTTPError as err:
            raise DesignError(f"Could not reach Figma ({type(err).__name__}).") from err
        image_type(data)
        CACHE.mkdir(exist_ok=True)
        meta.write_text(json.dumps(document), encoding="utf-8")
        picture.write_bytes(data)
    item = _keep({"source": "figma", "name": str(document.get("name", "Figma frame"))[:100], "data": data,
                  "spec": describe(document, variables)})
    return {**item, "cached": cached}


def _hex(paint: dict) -> str:
    color = paint.get("color") or {}
    text = "#" + "".join(f"{round(color.get(c, 0) * 255):02x}" for c in "rgb")
    alpha = paint.get("opacity", 1) * color.get("a", 1)
    return text if alpha > 0.99 else f"{text} at {alpha:.0%}"


def _color_names(variables: dict) -> dict:
    names = {}
    for name, value in variables.items():
        value = {"white": "#ffffff", "black": "#000000"}.get(value.strip().lower(), value.strip().lower())
        if re.fullmatch(r"#[0-9a-f]{3}", value):
            value = "#" + "".join(c * 2 for c in value[1:])
        if re.fullmatch(r"#[0-9a-f]{6}", value):
            names.setdefault(value, name)
    return names


def describe(document: dict, variables: dict) -> str:
    """Flattens the Figma tree into short lines, naming the project's CSS variable when a color matches."""
    names, lines = _color_names(variables), []

    def paints(node, field):
        found = [_hex(p) for p in node.get(field) or [] if p.get("type") == "SOLID" and p.get("visible", True)]
        return ", ".join(f"{c} = var({names[c]})" if c in names else c for c in found)

    def walk(node, depth):
        if not node.get("visible", True) or len(lines) >= MAX_SPEC_LINES:
            return
        box, facts = node.get("absoluteBoundingBox") or {}, []
        if box.get("width"):
            facts.append(f"{box['width']:.0f}x{box.get('height') or 0:.0f}px")
        if node.get("layoutMode") in ("HORIZONTAL", "VERTICAL"):
            facts.append(f"{node['layoutMode'].lower()} stack, gap {node.get('itemSpacing', 0):g}px")
        pads = [node.get(f"padding{side}", 0) for side in ("Top", "Right", "Bottom", "Left")]
        if any(pads):
            facts.append("padding " + " ".join(f"{p:g}px" for p in pads))
        if node.get("cornerRadius"):
            facts.append(f"radius {node['cornerRadius']:g}px")
        if fill := paints(node, "fills"):
            facts.append(("text color " if node.get("type") == "TEXT" else "fill ") + fill)
        if stroke := paints(node, "strokes"):
            facts.append(f"border {node.get('strokeWeight', 1):g}px {stroke}")
        if any(p.get("type") == "IMAGE" for p in node.get("fills") or []):
            facts.append("image")
        if node.get("type") == "TEXT":
            style = node.get("style") or {}
            facts.append(f"{style.get('fontFamily', '')} {style.get('fontSize', 0):g}px weight "
                         f"{style.get('fontWeight', 400):g}, line height {style.get('lineHeightPx', 0):.0f}px")
            facts.append("text " + json.dumps(" ".join(node.get("characters", "").split())[:160], ensure_ascii=False))
        lines.append(f"{'  ' * depth}- {node.get('type', '')} \"{str(node.get('name', ''))[:40]}\": {'; '.join(facts)}")
        # Shapes inside icons and illustrations add noise, not layout.
        if node.get("type") not in ("VECTOR", "BOOLEAN_OPERATION"):
            for child in node.get("children") or []:
                walk(child, depth + 1)

    walk(document, 0)
    if len(lines) >= MAX_SPEC_LINES:
        lines.append("(shortened: the frame has more layers than this)")
    return "\n".join(lines)
