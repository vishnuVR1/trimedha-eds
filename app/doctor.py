"""Checks blocks that already exist in a project. Uses no AI model.

For Universal Editor projects the test content is built from the block's own component model, using
the mapping rules at https://www.aem.live/developer/component-model-definitions"""
import json
import re
from html import escape

from . import scanner, stress, validator

SUFFIXES = ("MimeType", "Title", "Type", "Alt", "Text")
IMAGE = '<picture><img src="./media_sample.svg" alt="Sample" width="800" height="600"></picture>'
SETTINGS = ("select", "multiselect", "boolean", "number", "radio-group", "checkbox-group", "date-time")
BUDGET = 100_000  # aem.live: everything loaded before the largest image or text should stay under 100 KB
HEAVY = 30_000  # our own line for "worth a look": one block using about a third of that budget


def is_editor_project(root) -> bool:
    return (root / "component-definition.json").is_file()


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _entries(value):
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def expand(entries, folder, depth: int = 0) -> list:
    """Follows {"...": "./file.json#/path"} references, which build:json merges in the same way."""
    found = []
    for entry in entries if isinstance(entries, list) else []:
        ref = entry.get("...") if isinstance(entry, dict) else None
        if not isinstance(ref, str) or "*" in ref or depth > 5:
            found.append(entry)
            continue
        file, _, pointer = ref.partition("#")
        try:
            value = _load(folder / file)
            for key in filter(None, pointer.split("/")):
                value = value[int(key)] if isinstance(value, list) else value[key]
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            continue
        found += expand(value if isinstance(value, list) else [value], (folder / file).parent, depth + 1)
    return found


def class_name(name: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^0-9a-z]", "-", name.lower())).strip("-")


class Models:
    """All definitions, models and filters: `source` from the partials, `built` from the root files."""

    def __init__(self, root):
        self.errors, self.partials = {}, {}
        self.source = {"definitions": {}, "models": {}, "filters": {}}
        files = sorted((root / "models").glob("_*.json")) + sorted((root / "blocks").glob("*/_*.json"))
        for file in files:
            try:
                data = _load(file)
            except ValueError as err:
                self.errors[file.parent.name] = f"{file.name} is not valid JSON: {err}"
                continue
            if isinstance(data, dict):
                self.partials[file.parent.name if file.parent.parent.name == "blocks" else file.stem] = data
                for kind, known in self.source.items():
                    known.update({e["id"]: e for e in _entries(data.get(kind)) if "id" in e})
                for item in _entries(data.get("filters")):
                    if "id" in item:
                        components = [c for c in expand(item.get("components"), file.parent) if isinstance(c, str)]
                        self.source["filters"][item["id"]] = {**item, "components": components}
        self.built = {"definitions": {}, "models": {}, "filters": {}}
        for kind, name in (("definitions", "definition"), ("models", "models"), ("filters", "filters")):
            try:
                data = _load(root / f"component-{name}.json")
            except (OSError, ValueError):
                continue
            entries = [d for g in _entries(data.get("groups")) for d in _entries(g.get("components"))] if isinstance(data, dict) else _entries(data)
            self.built[kind] = {e["id"]: e for e in entries if "id" in e}
        self.has_partials = bool(self.partials)
        if not self.has_partials:
            self.source = self.built
        try:
            self.multi = bool(_load(root / "xwalk.json")["public"]["xwalk"]["multi-field"]["enabled"])
        except (OSError, ValueError, KeyError, TypeError):
            self.multi = False

    def page(self, definition):
        return ((definition.get("plugins") or {}).get("xwalk") or {}).get("page") or {}

    def definition_for(self, block):
        for item in self.source["definitions"].values():
            page = self.page(item)
            name = (page.get("template") or {}).get("name") or ""
            if "/block/item" not in page.get("resourceType", "") and block in (item["id"], class_name(name)):
                return item
        return None


def check_models(block: str, models: Models) -> dict:
    label, problems, notes = "Set up correctly for Universal Editor", [], []
    if block in models.errors:
        return validator.result("models", label, "fail", [models.errors[block]])
    definition = models.definition_for(block)
    if not definition:
        return validator.result("models", label, "warn", [f"No definition found, so authors cannot add it. Fine if only code uses it, otherwise create blocks/{block}/_{block}.json."])
    page = models.page(definition)
    template = page.get("template") or {}
    if "/columns/" not in page.get("resourceType", ""):
        if not template.get("name"):
            problems.append("The definition's template has no name, so the block does not render.")
        elif class_name(template["name"]) != block:
            problems.append(f"The template name \"{template['name']}\" loads blocks/{class_name(template['name'])}, not blocks/{block}.")
    if template.get("filter") and template["filter"] not in models.source["filters"]:
        problems.append(f"The definition points to the filter \"{template['filter']}\", which does not exist.")
    if template.get("model") and template["model"] not in models.source["models"] and (models.partials.get(block) or {}).get("models"):
        notes.append(f"The definition points to the model \"{template['model']}\", which does not exist, so authors see no fields. Fine if it has none.")
    children = (models.source["filters"].get(template.get("filter")) or {}).get("components") or []
    problems += [f"The filter allows \"{c}\", which has no definition." for c in children if c not in models.source["definitions"]]
    own = template.get("filter")
    if not any(definition["id"] in (f.get("components") or []) for i, f in models.source["filters"].items() if i != own):
        problems.append(f"No filter lists \"{definition['id']}\", so it is missing from the editor's add menu. Add it to the section filter in models/_section.json.")
    for child in children:
        model = (models.page(models.source["definitions"].get(child) or {}).get("template") or {}).get("model")
        if model and model not in models.source["models"]:
            problems.append(f"The item \"{child}\" points to the model \"{model}\", which does not exist.")
    for model in {template.get("model"), *[(models.page(models.source["definitions"].get(c) or {}).get("template") or {}).get("model") for c in children]} - {None}:
        for field in _entries((models.source["models"].get(model) or {}).get("fields")):
            if field.get("multi") and not models.multi and field.get("component") in ("container", "text", "richtext", "reference", "aem-content"):
                notes.append(f"\"{field.get('name')}\" takes several values, but multi-field is off in xwalk.json, so they arrive as one comma-separated text.")
    if models.has_partials:
        partial = models.partials.get(block) or {}
        stale = [e["id"] for kind in models.built for e in _entries(partial.get(kind))
                 if "id" in e and '"..."' not in json.dumps(e) and models.built[kind].get(e["id"]) != e]
        section, built = models.source["filters"].get("section"), models.built["filters"].get("section")
        if section and built and definition["id"] in section.get("components", []) and definition["id"] not in built.get("components", []):
            stale.append("section")
        if stale:
            problems.append(f"The root component files are out of date for {', '.join(dict.fromkeys(stale))}, so the editor uses the old version. Run npm run build:json.")
    if problems:
        return validator.result("models", label, "fail", problems + notes)
    return validator.judge("models", label, notes, "warn")


def _cells(model: dict) -> list[dict]:
    """Applies field collapse and element grouping: which fields end up together in one cell."""
    fields = [f for f in _entries(model.get("fields")) if f.get("name") and f.get("component") != "tab"]
    names, cells = {f["name"] for f in fields}, {}
    for field in fields:
        name = field["name"]
        if name == "classes" or name.startswith("classes_"):
            continue
        base = next((name[:-len(s)] for s in SUFFIXES if name.endswith(s) and name[:-len(s)] in names), None)
        if base:
            continue
        cells.setdefault(name.split("_")[0], []).append({**field, "heading": f"{name}Type" in names})
    return [{"label": " and ".join(f.get("label") or f["name"] for f in group), "fields": group} for group in cells.values()]


def _value(field: dict, number: int) -> str:
    kind, label = field.get("component"), escape(str(field.get("label") or field["name"]))
    if kind == "reference":
        return IMAGE
    if kind == "aem-content":
        return f'<p><a href="/sample">{label} {number}</a></p>'
    if kind == "richtext":
        return f"<p>{label} {number}, a sentence with <strong>bold</strong> text.</p>"
    if kind in ("select", "multiselect", "radio-group", "checkbox-group"):
        options = _entries(field.get("options"))
        return escape(str(options[0].get("value", ""))) if options else ""
    if kind == "boolean":
        return "true"
    if kind == "number" or field.get("valueType") == "number":
        return "3"
    if kind == "date-time":
        return "2026-01-15"
    return f"<h3>{label} {number}</h3>" if field["heading"] else f"<p>{label} {number}</p>"


def _cell(cell: dict, number: int) -> str:
    setting = all(f.get("component") in SETTINGS or f.get("valueType") == "number" for f in cell["fields"])
    return f"<div{' data-setting' if setting else ''}>{''.join(_value(f, number) for f in cell['fields'])}</div>"


def sample_from_model(block: str, models: Models):
    """Returns (html, shape), or a sentence saying why no test content could be built."""
    definition = models.definition_for(block)
    if not definition:
        return "The block has no definition to build test content from."
    page = models.page(definition)
    template = page.get("template") or {}
    if "/columns/" in page.get("resourceType", ""):
        html = f'<div class="{block}"><div><div><h3>Left</h3><p>Some text.</p></div><div>{IMAGE}</div></div></div>'
        return html, {"items": [], "fields": [{"rows": [0], "col": 0, "label": "the left column"}, {"rows": [0], "col": 1, "label": "the right column"}]}
    own = _cells(models.source["models"].get(template.get("model")) or {})
    children = (models.source["filters"].get(template.get("filter")) or {}).get("components") or []
    child = models.page(models.source["definitions"].get(children[0]) or {}).get("template") or {} if children else {}
    item = _cells(models.source["models"].get(child.get("model")) or {})
    if any(f.get("multi") or f.get("component") == "container" for c in own + item for f in c["fields"]):
        return "Its model has multi-value fields, which Trimedha cannot build test content for yet."
    if not own and not item:
        return "Its model has no fields to build test content from."
    if (template.get("key-value") or template.get("keyValue")) and not item:
        rows = [f"<div><div data-setting>{escape(c['fields'][0]['name'])}</div>{_cell(c, 1)}</div>" for c in own]
        fields = [{"rows": [i], "col": 1, "label": f"\"{c['label']}\""} for i, c in enumerate(own)]
        return f'<div class="{block}">{"".join(rows)}</div>', {"items": [], "fields": fields}
    rows = [f"<div>{_cell(c, 1)}</div>" for c in own]
    fields = [{"rows": [i], "col": 0, "label": f"\"{c['label']}\""} for i, c in enumerate(own)]
    items = list(range(len(own), len(own) + 3)) if item else []
    rows += [f"<div>{''.join(_cell(c, n + 1) for c in item)}</div>" for n in range(len(items))]
    fields += [{"rows": items, "col": i, "label": f"\"{c['label']}\""} for i, c in enumerate(item)]
    return f'<div class="{block}">{"".join(rows)}</div>', {"items": items, "fields": fields}


def check_weight(js: str, css: str) -> dict:
    size = len(js.encode()) + len(css.encode())
    text = f"{size / 1000:.1f} KB of code. aem.live suggests keeping everything that loads before the main content under {BUDGET // 1000} KB."
    code = re.sub(r"/\*.*?\*/|(?<!:)//[^\n]*", "", js, flags=re.S)
    hosts = sorted(set(re.findall(r"https?://([\w.-]+\.\w+)", code)) - {"www.w3.org", "schema.org"})
    problems = [f"Uses another site: {', '.join(hosts[:5])}. If this block is at the top of a page, that slows the first load."] if hosts else []
    if size > HEAVY:
        problems.append(text)
    if problems:
        return validator.result("weight", "Light enough for a fast page", "warn", problems)
    return validator.result("weight", "Light enough for a fast page", "pass", [text])


async def examine(root, block: str, sample: str = "") -> dict:
    info = scanner.scan(root)
    if block not in {b["name"] for b in info["blocks"]}:
        raise scanner.ProjectError(f"There is no block called '{block[:60]}' in this project.")
    source, editor = scanner.block_source(root, block), is_editor_project(root)
    checks = []
    models = Models(root) if editor else None
    if editor and scanner.is_editable(block):
        checks.append(check_models(block, models))
    shape = None
    if not scanner.is_editable(block):
        reason = "This block loads other pages, so it cannot be tested on its own."
    elif sample:
        problems = validator.check_content(sample, {"name": block, "variant": "", "rows": [], "loose": True})["messages"]
        if problems:
            raise scanner.ProjectError(" ".join(problems))
        reason = ""
    elif editor:
        built = sample_from_model(block, models)
        reason, (sample, shape) = (built, ("", None)) if isinstance(built, str) else ("", built)
    else:
        reason = "This project uses document authoring, so there is no model to build test content from. Paste sample content to run this."
    if reason:
        checks.append(validator.result("stress", stress.LABELS["stress"], "skip", [reason]))
    else:
        plan = {"name": block, "variant": ""}
        files = {"js": source["js"] or "export default function decorate() {}\n", "css": source["css"], "html": sample}
        checks += await stress.check(root, plan, files, shape, editor, existing=True)
    checks.append(check_weight(source["js"], source["css"]))
    if source["js"]:
        checks.append(await validator.check_eslint(root, block, source["js"]))
    checks.append(await validator.check_stylelint(root, block, source["css"]))
    return {"block": block, "checks": checks, "sample": sample}
