"""Each test plants a mistake that EDS developers report, and expects the block check to find it."""
import asyncio
import json

import pytest

from app import doctor, stress
from tests.test_core import client, project  # noqa: F401

BLOCK = "core/franklin/components/block/v1/block"
AEM = "export function decorateBlock(block) { block.classList.add('block'); }\n"
SCRIPTS = """export function moveInstrumentation(from, to) {
  [...from.attributes].filter((a) => a.name.startsWith('data-aue-')).forEach((a) => {
    to.setAttribute(a.name, a.value);
    from.removeAttribute(a.name);
  });
}
document.body.dataset.loaded = 'yes';
function loadPage() { throw new Error('the page must not load in a preview'); }
loadPage();
"""
GOOD = """import { moveInstrumentation } from '../../scripts/scripts.js';

export default function decorate(block) {
  const ul = document.createElement('ul');
  [...block.children].forEach((row) => {
    const li = document.createElement('li');
    moveInstrumentation(row, li);
    li.append(...row.children);
    ul.append(li);
  });
  block.replaceChildren(ul);
}
"""


def definition(id_, title, resource=BLOCK, **template):
    return {"title": title, "id": id_, "plugins": {"xwalk": {"page": {"resourceType": resource, "template": {"name": title, **template}}}}}


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))


@pytest.fixture
def editor(project):  # noqa: F811
    partial = {
        "definitions": [definition("quotes", "Quotes", filter="quotes"), definition("quote", "Quote", BLOCK + "/item", model="quote")],
        "models": [{"id": "quote", "fields": [
            {"component": "reference", "name": "photo", "label": "Photo"}, {"component": "text", "name": "photoAlt", "label": "Alt"},
            {"component": "richtext", "name": "text", "label": "Quote text"}]}],
        "filters": [{"id": "quotes", "components": ["quote"]}],
    }
    section = {"filters": [{"id": "section", "components": ["text", "quotes"]}]}
    write(project / "scripts/aem.js", AEM)
    write(project / "scripts/scripts.js", SCRIPTS)
    write(project / "blocks/quotes/quotes.js", GOOD)
    write(project / "blocks/quotes/quotes.css", ".quotes img { width: 100%; aspect-ratio: 4 / 3; }\n")
    write(project / "models/_section.json", section)
    write(project / "blocks/quotes/_quotes.json", partial)
    build(project, partial, section)
    return project


def build(root, partial, section):
    write(root / "component-definition.json", {"groups": [{"components": partial["definitions"]}]})
    write(root / "component-models.json", partial["models"])
    write(root / "component-filters.json", partial["filters"] + section["filters"])


def models(root):
    return doctor.check_models("quotes", doctor.Models(root))


def run(root, sample=""):
    found = asyncio.run(doctor.examine(root, "quotes", sample))["checks"]
    checks = {c["id"]: c for c in found}
    if checks["stress"]["status"] == "skip":
        pytest.skip(checks["stress"]["messages"][0])
    return checks


def edit(root, change):
    file = root / "blocks/quotes/_quotes.json"
    data = json.loads(file.read_text())
    change(data)
    write(file, data)
    return data


def test_good_block_passes(editor):
    checks = run(editor)
    assert {i: checks[i]["status"] for i in ("models", "stress", "shown", "shift", "editable")} == dict.fromkeys(
        ("models", "stress", "shown", "shift", "editable"), "pass"), checks


def test_block_missing_from_add_menu(editor):
    write(editor / "models/_section.json", {"filters": [{"id": "section", "components": ["text"]}]})
    assert "add menu" in " ".join(models(editor)["messages"])


def test_forgotten_build(editor):
    edit(editor, lambda d: d["models"][0]["fields"].append({"component": "text", "name": "role", "label": "Role"}))
    assert "npm run build:json" in " ".join(models(editor)["messages"])


def test_name_that_loads_another_folder(editor):
    edit(editor, lambda d: d["definitions"][0]["plugins"]["xwalk"]["page"]["template"].update(name="Customer Quotes"))
    assert "blocks/customer-quotes" in " ".join(models(editor)["messages"])


def test_missing_model_and_broken_json(editor):
    edit(editor, lambda d: d["models"].clear())
    write(editor / "component-models.json", [])
    assert 'model "quote", which does not exist' in " ".join(models(editor)["messages"])
    write(editor / "blocks/quotes/_quotes.json", "{oops")
    assert "not valid JSON" in models(editor)["messages"][0]


def test_multi_value_field_without_the_switch(editor):
    data = edit(editor, lambda d: d["models"][0]["fields"].append({"component": "text", "name": "tags", "multi": True}))
    build(editor, data, {"filters": [{"id": "section", "components": ["quotes"]}]})
    assert models(editor)["status"] == "warn"
    write(editor / "xwalk.json", {"public": {"xwalk": {"multi-field": {"enabled": True}}}})
    assert models(editor)["status"] == "pass"


def test_crash_on_empty_field_names_the_field(editor):
    write(editor / "blocks/quotes/quotes.js", "export default function decorate(block) {\n"
          "  [...block.children].forEach((row) => { row.children[1].firstElementChild.className = 'text'; });\n}\n")
    check = run(editor)["stress"]
    assert check["status"] == "fail" and any('"Quote text" left empty' in m for m in check["messages"])
    assert not any('"Photo" left empty' in m for m in check["messages"])


def test_crash_on_brand_new_block(editor):
    write(editor / "blocks/quotes/quotes.js", "export default function decorate(block) {\n  block.children[0].className = 'first';\n}\n")
    assert run(editor)["stress"]["messages"][0].startswith("Crashes with no items yet")


def test_items_lose_editor_selection(editor):
    write(editor / "blocks/quotes/quotes.js", GOOD.replace("    moveInstrumentation(row, li);\n", ""))
    check = run(editor)["editable"]
    assert check["status"] == "fail" and "0 of 3 items" in check["messages"][0]


def test_lost_text_and_jumping_images(editor):
    write(editor / "blocks/quotes/quotes.js", GOOD.replace("li.append(...row.children)", "li.append(row.children[0])"))
    write(editor / "blocks/quotes/quotes.css", ".quotes img { width: 100%; height: auto; aspect-ratio: auto; }\n")
    write(editor / "blocks/quotes/quotes.js", (editor / "blocks/quotes/quotes.js").read_text().replace(
        "  block.replaceChildren(ul);", "  ul.querySelectorAll('img').forEach((i) => { i.removeAttribute('width'); i.removeAttribute('height'); });\n  block.replaceChildren(ul);"))
    checks = run(editor)
    assert checks["shown"]["status"] == "warn" and checks["shift"]["status"] == "warn", checks


def test_field_collapse_and_grouping():
    fields = ["image", "imageAlt", "imageMimeType", "teaser_title", "teaser_titleType", "teaser_cta", "classes", "classes_dark"]
    cells = doctor._cells({"fields": [{"component": "text", "name": n} for n in fields]})
    assert [c["label"] for c in cells] == ["image", "teaser_title and teaser_cta"]


def test_document_project_needs_a_sample(client, project):  # noqa: F811
    body = {"path": str(project), "block": "cards"}
    checks = {c["id"]: c for c in client.post("/api/check", json=body).json()["checks"]}
    assert checks["stress"]["status"] == "skip" and "Paste sample content" in checks["stress"]["messages"][0]
    bad = client.post("/api/check", json={**body, "sample": "<div class='other'></div>"})
    assert bad.status_code == 400
    assert client.post("/api/check", json={**body, "block": "../x"}).status_code == 400


def test_shape_from_sample():
    items = stress.shape_of("<div class='a'><div><div>1</div><div>2</div></div><div><div>3</div><div>4</div></div></div>")
    assert items["items"] == [0, 1] and len(items["fields"]) == 2
    single = stress.shape_of("<div class='a'><div><div>1</div></div><div><div>2</div></div></div>")
    assert single["items"] == [] and len(single["fields"]) == 2


def test_weight_reports_other_sites():
    check = doctor.check_weight("// see https://docs.example.org\nfetch('https://api.example.com/x');", "")
    assert check["status"] == "warn" and "docs.example.org" not in check["messages"][0] and "api.example.com" in check["messages"][0]


def test_shared_lists_are_followed(editor):
    """Adobe's Commerce boilerplate keeps common blocks in their own file."""
    write(editor / "models/_common.json", ["text", "quotes"])
    write(editor / "models/_section.json", {"filters": [{"id": "section", "components": [{"...": "./_common.json"}]}]})
    assert models(editor)["status"] == "pass"


def test_block_that_needs_live_data_is_not_called_broken(editor):
    write(editor / "blocks/quotes/quotes.js", "export default async function decorate() { await fetch('/api/none').then((r) => r.json()); }\n")
    check = {c["id"]: c for c in asyncio.run(doctor.examine(editor, "quotes"))["checks"]}["stress"]
    assert check["status"] == "skip"


def test_import_map_from_head(editor):
    write(editor / "scripts/lib/tool.js", "export const add = (a, b) => a + b;\n")
    write(editor / "head.html", '<script nonce="aem" type="importmap">{"imports": {"@tools/": "/scripts/lib/"}}</script>')
    write(editor / "blocks/quotes/quotes.js", "import { add } from '@tools/tool.js';\n" + GOOD.replace("  block.replace", "  add(1, 2);\n  block.replace"))
    assert run(editor)["stress"]["status"] == "pass"
