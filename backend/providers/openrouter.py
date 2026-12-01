"""
OpenRouter provider implementation for ATHENA.
"""

from backend.providers.openai_base import OpenAICompatibleProvider
from backend.providers.base import ProviderCapabilities


class OpenRouterProvider(OpenAICompatibleProvider):
    """Provider for OpenRouter."""

    def __init__(self, api_key: str, model: str):
        super().__init__(
            api_key=api_key,
            model=model,
            base_url="https://openrouter.ai/api/v1"
        )

    def get_capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            supports_vision=True,
            supports_streaming=True,
            supports_function_calling=True,
            supports_audio=False
        )
