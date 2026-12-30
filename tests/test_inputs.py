"""Designs and changes to existing blocks. Figma and the models are replaced by recorded-style fakes."""
import asyncio
import base64
import json

import httpx
import pytest

from app import config, design, generator, llm, scanner, validator
from tests.test_core import client, project  # noqa: F401

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
LINK = "https://www.figma.com/design/AbC123/Site?node-id=1-2&t=x"
FRAME = {
    "type": "FRAME", "name": "Quotes", "layoutMode": "HORIZONTAL", "itemSpacing": 24, "paddingTop": 40,
    "absoluteBoundingBox": {"width": 1200, "height": 400},
    "children": [
        {"type": "TEXT", "name": "Quote", "characters": "Great\nservice", "style": {"fontFamily": "Roboto", "fontSize": 18},
         "fills": [{"type": "SOLID", "color": {"r": 0, "g": 0, "b": 1, "a": 1}}]},
        {"type": "TEXT", "name": "Hidden", "visible": False, "characters": "secret"},
    ],
}


@pytest.fixture
def figma(monkeypatch, tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.host == "cdn.example":
            return httpx.Response(200, content=PNG)
        assert request.headers["X-Figma-Token"] == "token"
        if "/nodes" in request.url.path:
            return httpx.Response(200, json={"nodes": {"1:2": {"document": FRAME}}})
        return httpx.Response(200, json={"images": {"1:2": "https://cdn.example/a.png"}})

    monkeypatch.setattr(config, "FIGMA_TOKEN", "token")
    monkeypatch.setattr(design, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(design, "http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return calls


@pytest.mark.parametrize("url,expected", [
    (LINK, ("AbC123", "1:2")),
    ("https://figma.com/file/AbC123/Site?node-id=1%3A2", ("AbC123", "1:2")),
    ("https://www.figma.com/design/AbC123/branch/Br9/Site?node-id=1-2", ("Br9", "1:2")),
])
def test_figma_links(url, expected):
    assert design.parse_figma_url(url) == expected


@pytest.mark.parametrize("url", ["https://www.figma.com/design/AbC123/Site", "https://evil.example/design/A/B?node-id=1-2", "hello"])
def test_bad_figma_links(url):
    with pytest.raises(design.DesignError):
        design.parse_figma_url(url)


def test_figma_frame_is_read_once_then_cached(figma):
    item = asyncio.run(design.add_figma(LINK, {"--link-color": "#00f"}))
    assert "gap 24px" in item["spec"] and "padding 40px 0px 0px 0px" in item["spec"]
    assert '"Great service"' in item["spec"] and "#0000ff = var(--link-color)" in item["spec"]
    assert "secret" not in item["spec"]
    assert len(figma) == 3 and "X-Figma-Token" not in figma[2].headers
    assert asyncio.run(design.add_figma(LINK, {}))["cached"] and len(figma) == 3


def test_figma_limit_is_explained(monkeypatch, figma):
    reply = httpx.MockTransport(lambda r: httpx.Response(429, headers={"Retry-After": "360000"}))
    monkeypatch.setattr(design, "http", lambda: httpx.AsyncClient(transport=reply))
    with pytest.raises(design.DesignError, match="100 hours"):
        asyncio.run(design.add_figma(LINK, {}))


def test_screenshot_upload(client):  # noqa: F811
    ok = client.post("/api/design/screenshot", json={"name": "a.png", "data": base64.b64encode(PNG).decode()})
    assert client.get(f"/design/{ok.json()['id']}").content == PNG
    bad = client.post("/api/design/screenshot", json={"name": "a.svg", "data": base64.b64encode(b"<svg/>").decode()})
    assert bad.status_code == 400


@pytest.mark.parametrize("provider", ["ollama", "anthropic"])
def test_models_receive_the_image(monkeypatch, provider):
    sent = []

    def handler(request):
        body = json.loads(request.content)
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion", "vision"]})
        sent.append(body)
        return httpx.Response(200, json={"message": {"content": "ok"}, "content": [{"type": "text", "text": "ok"}]})

    monkeypatch.setattr(config, "PROVIDER", provider)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "key")
    monkeypatch.setattr(llm, "http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert asyncio.run(llm.complete("s", "p", "plan", images=[{"type": "image/png", "data": PNG}])) == "ok"
    data = base64.b64encode(PNG).decode()
    message = sent[0]["messages"][-1]
    if provider == "ollama":
        assert message["images"] == [data]
    else:
        assert message["content"][0]["source"] == {"type": "base64", "media_type": "image/png", "data": data}


def test_text_only_ollama_model_is_refused(monkeypatch):
    reply = httpx.MockTransport(lambda r: httpx.Response(200, json={"capabilities": ["completion"]}))
    monkeypatch.setattr(config, "PROVIDER", "ollama")
    monkeypatch.setattr(llm, "http", lambda: httpx.AsyncClient(transport=reply))
    with pytest.raises(llm.ModelError, match="cannot read images"):
        asyncio.run(llm.complete("s", "p", "plan", images=[{"type": "image/png", "data": PNG}]))


def test_change_keeps_target_and_variants(project):  # noqa: F811
    info = scanner.scan(project)
    plan = generator.clean_plan({"decision": "new", "name": "other", "rows": [{"cells": [{"label": "Text"}]}]}, info, "cards")
    assert (plan["decision"], plan["name"]) == ("change", "cards")
    assert validator.check_variants(".cards { gap: 0; }", "cards", info)["status"] == "fail"
    assert validator.check_variants(".cards.compact { gap: 0; }", "cards", info)["status"] == "pass"


def test_blocks_that_load_pages_are_refused(project):  # noqa: F811
    (project / "blocks/header").mkdir()
    (project / "blocks/header/header.js").write_text("export default function decorate() {}\n")
    with pytest.raises(llm.ModelError, match="cannot check"):
        generator.check_target("header", scanner.scan(project))


def test_old_problems_are_reported_but_not_blamed():
    old = {"scope": {"`p` does not include `.cards`."}}
    check = validator.check_scope("p { color: red; }", "cards")
    assert validator._forgive(check, old)["status"] == "warn"
    both = validator._forgive(validator.check_scope("p { color: red; } a { color: red; }", "cards"), old)
    assert both["status"] == "fail" and len(both["messages"]) == 1


def test_demo_says_it_cannot_change_blocks(client, project):  # noqa: F811
    res = client.post("/api/plan", json={"path": str(project), "requirement": "Make the cards clickable", "target": "cards"})
    assert res.status_code == 502 and "Demo mode" in res.json()["detail"]
