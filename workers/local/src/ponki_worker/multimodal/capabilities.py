"""Explicit provider & model capability declarations (no silent OCR fallback)."""

from pydantic import BaseModel, ConfigDict


class ProviderCapabilities(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: bool = True
    images: bool = False
    structured_output: bool = False
    cancellation: bool = False
    persistent_sessions: bool = False
    mcp_native: bool = False
    mcp_images: bool = False


_VISION_MODEL_HINTS = (
    "gpt-4o",
    "gpt-4.1",
    "gpt-5",
    "o1",
    "o3",
    "o4",
    "claude-3",
    "claude-4",
    "claude-sonnet",
    "claude-opus",
    "claude-haiku",
    "gemini-",
    "llava",
    "qwen2-vl",
    "qwen2.5-vl",
    "qwen3-vl",
    "llama3.2-vision",
    "pixtral",
    "minicpm-v",
    "gemma3",
    "vision",
)

_TEXT_ONLY_HINTS = (
    "gpt-3.5",
    "deepseek-r1",
    "deepseek-chat",
    "deepseek-coder",
    "llama3.1",
    "mistral-7b",
    "phi3",
    "codellama",
    "text-only",
)


def model_supports_images(provider: str, model: str) -> bool:
    """Conservatively determine whether a model accepts image inputs."""
    low = model.lower()
    if any(hint in low for hint in _TEXT_ONLY_HINTS):
        return False
    if any(hint in low for hint in _VISION_MODEL_HINTS):
        return True
    # OpenAI / Codex / OpenCode frontier models default to vision only when named explicitly.
    return provider in ("openai", "codex", "opencode") and ("-vl" in low or "multimodal" in low)


def resolve_capabilities(provider: str, model: str) -> ProviderCapabilities:
    """Return declared capabilities for a provider + model pair."""
    has_images = model_supports_images(provider, model)
    if provider == "openai":
        return ProviderCapabilities(
            text=True,
            images=has_images,
            structured_output=True,
            cancellation=True,
            persistent_sessions=False,
            mcp_native=False,
            mcp_images=False,
        )
    if provider == "ollama":
        return ProviderCapabilities(
            text=True,
            images=has_images,
            structured_output=True,
            cancellation=True,
            persistent_sessions=False,
            mcp_native=False,
            mcp_images=False,
        )
    if provider == "opencode":
        return ProviderCapabilities(
            text=True,
            images=has_images,
            structured_output=True,
            cancellation=True,
            persistent_sessions=True,
            mcp_native=True,
            mcp_images=has_images,
        )
    if provider == "codex":
        return ProviderCapabilities(
            text=True,
            images=has_images,
            structured_output=True,
            cancellation=True,
            persistent_sessions=True,
            mcp_native=True,
            mcp_images=has_images,
        )
    return ProviderCapabilities(text=True, images=False)
