import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

PROVIDER = os.getenv("LLM_PROVIDER", "demo").strip().lower()
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:14b")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-6")
FIGMA_TOKEN = os.getenv("FIGMA_TOKEN", "").strip()
MAX_ATTEMPTS = max(1, min(5, int(os.getenv("MAX_ATTEMPTS", "3"))))
RULES = (ROOT / "rules" / "eds-rules.md").read_text(encoding="utf-8")
