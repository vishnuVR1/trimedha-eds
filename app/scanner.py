"""Reads an EDS project directly from disk. No embeddings: a block library is small
enough to list completely, and a full list cannot miss a block the way a search can."""
import re
from pathlib import Path


class ProjectError(ValueError):
    pass


def open_project(path: str) -> Path:
    root = Path(path.strip()).expanduser().resolve()
    if not root.is_dir():
        raise ProjectError(f"No folder at {root}. Check the path.")
    missing = [p for p in ("blocks", "scripts/aem.js", "styles/styles.css") if not (root / p).exists()]
    if missing:
        raise ProjectError(f"This is not an EDS project: {', '.join(missing)} is missing.")
    return root


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def exported_names(js: str) -> list[str]:
    names = set(re.findall(r"^export\s+(?:async\s+)?(?:function|const|let|class)\s+(\w+)", js, re.M))
    for group in re.findall(r"^export\s*\{([^}]*)\}", js, re.M):
        for item in group.split(","):
            if item.strip():
                names.add(item.split(" as ")[-1].strip())
    return sorted(names)


def scan(root: Path) -> dict:
    blocks = []
    for folder in sorted(p for p in (root / "blocks").iterdir() if p.is_dir()):
        js, css = _read(folder / f"{folder.name}.js"), _read(folder / f"{folder.name}.css")
        if not js and not css:
            continue
        variants = set(re.findall(rf"\.{re.escape(folder.name)}\.([a-z][\w-]*)", css)) - {"block"}
        blocks.append({
            "name": folder.name,
            "editable": is_editable(folder.name),
            "variants": sorted(variants),
            "classes": sorted(set(re.findall(rf"\.({re.escape(folder.name)}-[\w-]+)", css))),
            "lines": js.count("\n") + css.count("\n"),
        })
    css_vars = dict(re.findall(r"^\s*(--[\w-]+)\s*:\s*([^;]+);", _read(root / "styles/styles.css"), re.M))
    return {
        "path": str(root),
        "blocks": blocks,
        "variables": css_vars,
        "helpers": {
            "scripts/aem.js": exported_names(_read(root / "scripts/aem.js")),
            "scripts/scripts.js": exported_names(_read(root / "scripts/scripts.js")),
        },
        "project_rules": _read(root / "AGENTS.md")[:6000],
        "tools": {
            "eslint": (root / "node_modules/eslint/bin/eslint.js").is_file(),
            "stylelint": (root / "node_modules/stylelint/bin/stylelint.mjs").is_file(),
        },
    }


def block_source(root: Path, name: str) -> dict:
    folder = root / "blocks" / name
    return {"js": _read(folder / f"{name}.js"), "css": _read(folder / f"{name}.css")}


def is_editable(name: str) -> bool:
    """These blocks load other pages when they run, so a draft cannot be checked on its own."""
    return name not in ("header", "footer", "fragment", "widget")


def pick_examples(root: Path, info: dict, text: str, limit: int = 2) -> dict:
    """Existing blocks to show the model as style references: name matches first, then short ones."""
    words = set(re.findall(r"[a-z]+", text.lower()))
    usable = [b for b in info["blocks"] if is_editable(b["name"])]
    usable.sort(key=lambda b: (-len(words & set(b["name"].split("-"))), b["lines"] < 15, b["lines"]))
    return {b["name"]: block_source(root, b["name"]) for b in usable[:limit]}
