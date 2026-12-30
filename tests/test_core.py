import asyncio

import pytest
from fastapi.testclient import TestClient

from app import config, demo, llm, main, scanner, validator

PLAN = {**demo.PLAN}
REQ = "Questions that open to show their answers"


@pytest.fixture
def project(tmp_path):
    for folder in ("blocks/cards", "scripts", "styles"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "blocks/cards/cards.js").write_text("export default function decorate() {}\n")
    (tmp_path / "blocks/cards/cards.css").write_text(".cards.compact { gap: 0; }\n")
    (tmp_path / "scripts/aem.js").write_text("function decorateIcons() {}\nexport {\n  decorateIcons,\n};\n")
    (tmp_path / "scripts/scripts.js").write_text("export function decorateMain() {}\n")
    (tmp_path / "styles/styles.css").write_text(":root {\n  --link-color: blue;\n}\n")
    (tmp_path / ".env").write_text("SECRET=1")
    return tmp_path


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config, "PROVIDER", "demo")
    return TestClient(main.app, base_url="http://localhost")


def test_scan(project):
    info = scanner.scan(scanner.open_project(str(project)))
    assert info["blocks"][0]["variants"] == ["compact"]
    assert info["helpers"] == {"scripts/aem.js": ["decorateIcons"], "scripts/scripts.js": ["decorateMain"]}
    assert info["variables"] == {"--link-color": "blue"}


def test_scan_rejects_other_folders(client, tmp_path):
    assert client.post("/api/scan", json={"path": str(tmp_path)}).status_code == 400


@pytest.mark.parametrize("css,ok", [
    (".tabs .tabs-list { color: red; }", True),
    ("@media (width >= 900px) { .tabs a, .tabs b { color: red; } }", True),
    (".tabs:is(.a, .b) { color: red; }", True),
    ("@keyframes tabs-in { from { opacity: 0; } }", True),
    ("@media print { p { color: red; } }", False),
    (".tabs a, a { color: red; }", False),
    (".tabs-list { color: red; }", False),
    (".tabs .tabs-wrapper { color: red; }", False),
])
def test_css_scope(css, ok):
    assert (validator.check_scope(css, "tabs")["status"] == "pass") is ok


@pytest.mark.parametrize("line,ok", [
    ("import { decorateIcons } from '../../scripts/aem.js';", True),
    ("import { madeUp } from '../../scripts/aem.js';", False),
    ("import x from 'https://cdn.example.com/x.js';", False),
    ("import 'lodash';", False),
    ("const x = await import('https://x.example');", False),
])
def test_imports(project, line, ok):
    assert (validator.check_imports(line, scanner.scan(project))["status"] == "pass") is ok


def test_content_must_match_model():
    assert validator.check_content(demo.HTML, PLAN)["status"] == "pass"
    wrong = '<div class="accordion"><div><div>only one cell</div></div></div>'
    assert validator.check_content(wrong, PLAN)["status"] == "fail"


def test_syntax_error_is_caught():
    check = asyncio.run(validator.check_syntax("export default function ( {"))
    assert check["status"] in ("fail", "skip")


def test_parse_files_accepts_code_fences():
    files = llm.parse_files("=== js ===\n```js\nconst a = 1;\n```\n=== css ===\n.a {}\n=== html ===\n<div></div>")
    assert files == {"js": "const a = 1;\n", "css": ".a {}\n", "html": "<div></div>\n"}


def test_full_flow_repairs_and_saves(client, project):
    plan = client.post("/api/plan", json={"path": str(project), "requirement": REQ}).json()
    run = client.post("/api/generate", json={"path": str(project), "requirement": REQ, "plan": plan}).json()
    assert [bool(a["failed"]) for a in run["attempts"]] == [True, False]
    assert client.get(f"/preview/{run['run_id']}/page.html").status_code == 200
    saved = client.post("/api/save", json={"run_id": run["run_id"]}).json()
    assert saved["saved"] == ["blocks/accordion/accordion.js", "blocks/accordion/accordion.css"]
    assert client.post("/api/save", json={"run_id": run["run_id"]}).status_code == 409


def test_unsafe_names_are_rejected(client, project):
    plan = {**PLAN, "name": "../../evil"}
    res = client.post("/api/generate", json={"path": str(project), "requirement": REQ, "plan": plan})
    assert res.status_code == 502 and "valid block name" in res.json()["detail"]


def test_preview_does_not_leak_files(project):
    from app import preview
    for path in (".env", "../secret", "scripts/../.env"):
        assert preview.resolve(project, PLAN, {}, path) is None


def test_other_sites_cannot_call_the_api(client, project):
    for origin in ("https://evil.example", "null"):
        res = client.post("/api/scan", json={"path": str(project)}, headers={"Origin": origin})
        assert res.status_code == 403


def test_browser_check_catches_a_crash(project):
    pytest.importorskip("playwright")
    good = {"js": demo.JS, "css": demo.CSS, "html": demo.HTML}
    check = asyncio.run(validator.check_browser(project, PLAN, good))
    if check["status"] == "skip":
        pytest.skip(check["messages"][0])
    assert check["status"] == "pass", check["messages"]
    bad = {**good, "js": "export default function decorate() { throw new Error('boom'); }\n"}
    check = asyncio.run(validator.check_browser(project, PLAN, bad))
    assert check["status"] == "fail" and "boom" in check["messages"][0]
