import base64
import json
import re

import httpx

from . import config, demo


class ModelError(RuntimeError):
    pass


def label() -> str:
    return {
        "demo": "Demo (canned accordion, no model)",
        "ollama": f"Ollama, {config.OLLAMA_MODEL}",
        "anthropic": f"Claude API, {config.ANTHROPIC_MODEL}",
    }.get(config.PROVIDER, f"Unknown provider: {config.PROVIDER}")


def http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=300)


async def _require_vision(client) -> None:
    res = await client.post(f"{config.OLLAMA_URL}/api/show", json={"model": config.OLLAMA_MODEL})
    res.raise_for_status()
    if "vision" not in res.json().get("capabilities", []):
        raise ModelError(f"{config.OLLAMA_MODEL} cannot read images. Set OLLAMA_MODEL to a vision model, "
                         "such as qwen3-vl:8b, or use the Claude API.")


async def complete(system: str, prompt: str, task: str, attempt: int = 1, images: list[dict] | None = None) -> str:
    pictures = [(i["type"], base64.b64encode(i["data"]).decode()) for i in images or []]
    if config.PROVIDER == "demo":
        if pictures:
            raise ModelError("Demo mode cannot read designs. Set LLM_PROVIDER to ollama or anthropic in .env, then restart.")
        return demo.reply(task, attempt)
    try:
        async with http() as client:
            if config.PROVIDER == "ollama":
                if pictures:
                    await _require_vision(client)
                user = {"role": "user", "content": prompt}
                if pictures:
                    user["images"] = [data for _, data in pictures]
                body = {
                    "model": config.OLLAMA_MODEL,
                    "stream": False,
                    "options": {"temperature": 0.2, "num_ctx": 16384},
                    "messages": [{"role": "system", "content": system}, user],
                }
                if task == "plan":
                    body["format"] = "json"
                res = await client.post(f"{config.OLLAMA_URL}/api/chat", json=body)
                res.raise_for_status()
                return res.json()["message"]["content"]
            if config.PROVIDER == "anthropic":
                if not config.ANTHROPIC_API_KEY:
                    raise ModelError("ANTHROPIC_API_KEY is empty. Add it to .env and restart.")
                res = await client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={"x-api-key": config.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01"},
                    json={
                        "model": config.ANTHROPIC_MODEL,
                        "max_tokens": 16000,
                        "system": system,
                        "messages": [{"role": "user", "content": [
                            *({"type": "image", "source": {"type": "base64", "media_type": kind, "data": data}}
                              for kind, data in pictures),
                            {"type": "text", "text": prompt},
                        ]}],
                    },
                )
                res.raise_for_status()
                return "".join(b.get("text", "") for b in res.json()["content"])
    except httpx.HTTPStatusError as err:
        raise ModelError(f"The model returned HTTP {err.response.status_code}: {err.response.text[:300]}") from err
    except httpx.HTTPError as err:
        raise ModelError(f"Could not reach the model ({label()}). Is it running? {type(err).__name__}") from err
    raise ModelError(f"LLM_PROVIDER must be demo, ollama or anthropic, not '{config.PROVIDER}'.")


def parse_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.S)
    try:
        value = json.loads(match.group(0)) if match else None
    except json.JSONDecodeError:
        value = None
    if not isinstance(value, dict):
        raise ModelError("The model did not return a readable plan. Try again, or use a stronger model.")
    return value


def parse_files(text: str) -> dict:
    """Files come back between markers, because code inside JSON strings breaks on escaping."""
    files = {}
    for kind, body in re.findall(r"^=== (js|css|html) ===[ \t]*\n(.*?)(?=^=== |\Z)", text, re.S | re.M):
        body = re.sub(r"\A\s*```\w*\n|\n```\s*\Z", "", body)
        files[kind] = body.strip() + "\n"
    return files
