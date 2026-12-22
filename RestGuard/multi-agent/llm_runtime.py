"""One runtime configuration for the independent RestGuard services.

The credential stays in the local Markdown file or process environment.  The
embedding client deliberately has a separate configuration and model.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

from openai import OpenAI

from backend_runtime import invoke_model, load_local_configuration


def generative_config() -> tuple[str, str, str]:
    return load_local_configuration()


def assurance_config() -> tuple[str, str, str]:
    """Quality scoring uses its own model when assurance_llm is configured."""
    return load_local_configuration(section="assurance_llm")


def generative_client() -> OpenAI:
    key, base_url, _ = generative_config()
    return OpenAI(api_key=key, base_url=base_url, timeout=90.0, max_retries=0)


def embedding_client() -> tuple[OpenAI, str]:
    key = os.environ.get("RESTGUARD_EMBEDDING_API_KEY", "").strip()
    base_url = os.environ.get("RESTGUARD_EMBEDDING_BASE_URL", "").strip()
    model = os.environ.get("RESTGUARD_EMBEDDING_MODEL", "text-embedding-ada-002").strip()
    if not key or not base_url or not model:
        raise RuntimeError("Embedding service requires separate key, base URL and model configuration")
    return OpenAI(api_key=key, base_url=base_url, timeout=30.0, max_retries=0), model


class StructuredClient:
    """Compatibility surface for the original Policy/MCP responses.parse calls."""

    def __init__(self, section: str = "public_llm"):
        self.section = section

    @property
    def responses(self):
        return self

    def parse(self, *, model: str, input: list[dict], text_format):
        if model != load_local_configuration(section=self.section)[2]:
            raise ValueError("Generative model does not match the configured LLM")
        prompt = {"Instruction": [message.get("content", "") for message in input]}
        return SimpleNamespace(output_parsed=invoke_model(prompt, text_format, section=self.section))
