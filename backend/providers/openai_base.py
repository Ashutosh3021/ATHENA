"""
Base provider for OpenAI-compatible APIs (OpenAI, OpenRouter, Groq, etc.).
"""

import httpx
import json as _json
from typing import AsyncGenerator, List, Optional
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from backend.providers.base import (
    BaseProvider, ChatCompletion, ChatCompletionChunk, Message, ProviderCapabilities
)
from backend.logger import get_ai_requests_logger, get_errors_logger
from backend.exceptions import (
    ProviderAuthError,
    ProviderError,
    ProviderQuotaError,
    ProviderRateLimitError,
)

logger = get_ai_requests_logger(__name__)
error_logger = get_errors_logger(__name__)

# Token budget fractions used for the 402 retry:
#   First attempt: use the provider's safe limit.
#   Retry attempt: halve it once more.
_OPENROUTER_SAFE_MAX_TOKENS = 4096  # conservative default when no explicit limit set
_TOKEN_RETRY_FRACTION = 0.5          # reduce to 50 % on retry


def _is_token_limit_error(status_code: int, body: str) -> bool:
    """Return True when the API response indicates a token-budget 402 error."""
    if status_code != 402:
        return False
    body_lower = body.lower()
    return "token" in body_lower or "credit" in body_lower or "quota" in body_lower


def _body_excerpt(body: str, limit: int = 300) -> str:
    """One-line, length-capped excerpt of a provider response body."""
    text = " ".join((body or "").split())
    return text[:limit] + ("..." if len(text) > limit else "")


def _raise_for_provider_status(response, provider: str) -> None:
    """Map an HTTP error response to a typed, user-safe ProviderError."""
    status = response.status_code
    body = getattr(response, "text", "") or ""
    excerpt = _body_excerpt(body)

    if status in (401, 403):
        raise ProviderAuthError(
            f"Authentication failed ({status}) for {provider}. "
            "The API key is invalid, expired, or lacks permission.",
            provider=provider,
            status_code=status,
        )
    if status == 402:
        raise ProviderQuotaError(
            f"Quota exhausted ({status}) for {provider}. "
            "The account is out of credits or the request exceeds the token budget.",
            provider=provider,
            status_code=status,
        )
    if status == 429:
        raise ProviderRateLimitError(
            f"Rate limit or quota reached ({status}) for {provider}. "
            "Wait a moment, switch provider, or enable auto mode.",
            provider=provider,
            status_code=status,
        )
    if status == 404:
        raise ProviderError(
            f"Model or endpoint not found (404) for {provider}. "
            f"Check the model id with /model. Response: {excerpt or 'no details'}",
        )
    if 500 <= status < 600:
        raise ProviderError(
            f"Provider outage ({status}) for {provider}. "
            "Try again shortly or switch provider.",
        )
    raise ProviderError(
        f"Provider request failed ({status}) for {provider}: "
        f"{excerpt or 'no details'}",
    )


class OpenAICompatibleProvider(BaseProvider):
    """
    Base class for providers that implement OpenAI's API (compatible) format.
    """

    def __init__(self, api_key: str, model: str, base_url: str):
        super().__init__(api_key, model)
        self.base_url = base_url.rstrip("/")
        self._client = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                timeout=60.0
            )
        return self._client

    async def close(self):
        if self._client:
            await self._client.aclose()
            self._client = None

    def _build_messages_payload(self, messages: List[Message]) -> List[dict]:
        return [{"role": m.role, "content": m.content} for m in messages]

    def get_capabilities(self) -> ProviderCapabilities:
        # Default capabilities, should be overridden by subclasses if needed
        return ProviderCapabilities(
            supports_vision=False,
            supports_streaming=True,
            supports_function_calling=True,
            supports_audio=False
        )

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException))
    )
    async def chat_completion(
        self,
        messages: List[Message],
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **kwargs
    ) -> ChatCompletion:
        client = await self._get_client()

        payload = {
            "model": self.model,
            "messages": self._build_messages_payload(messages),
            "temperature": temperature,
            "stream": False
        }

        if max_tokens:
            payload["max_tokens"] = max_tokens

        payload.update(kwargs)

        try:
            logger.info(f"Requesting chat completion from {self.__class__.__name__}", extra={"model": self.model})
            response = await client.post("/chat/completions", json=payload)

            # ── 402 token-limit retry (Phase 6) ──────────────────────────────
            # OpenRouter returns 402 when the requested token count exceeds the
            # account's remaining credits.  We detect it, lower max_tokens to a
            # safe conservative value, and retry ONCE before surfacing the error.
            if _is_token_limit_error(response.status_code, response.text):
                error_logger.warning(
                    f"[{self.__class__.__name__}] 402 token-limit hit — "
                    f"retrying with reduced max_tokens={_OPENROUTER_SAFE_MAX_TOKENS}"
                )
                retry_payload = dict(payload)
                retry_payload["max_tokens"] = _OPENROUTER_SAFE_MAX_TOKENS
                response = await client.post("/chat/completions", json=retry_payload)

            response.raise_for_status()

            data = response.json()
            choice = data["choices"][0]

            completion = ChatCompletion(
                content=choice["message"]["content"],
                model=data["model"],
                provider=self.__class__.__name__,
                usage=data.get("usage"),
                finish_reason=choice.get("finish_reason")
            )

            logger.info(f"Received chat completion", extra={"model": data["model"]})
            return completion

        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            body = getattr(e.response, "text", "") or ""
            if _is_token_limit_error(status, body):
                error_logger.error(
                    f"[{self.__class__.__name__}] quota/token budget still "
                    f"exhausted after retry ({status})"
                )
                raise ProviderQuotaError(
                    f"Quota exhausted ({status}) for {self.__class__.__name__}. "
                    "The account is out of credits or the request exceeds the "
                    "token budget.",
                    provider=self.__class__.__name__,
                    status_code=status,
                ) from e
            error_logger.error(
                f"HTTP error in {self.__class__.__name__} ({status})"
            )
            _raise_for_provider_status(e.response, self.__class__.__name__)
        except ProviderError:
            raise
        except Exception as e:
            error_logger.error(f"Error in {self.__class__.__name__}", exc_info=True)
            raise ProviderError(f"Provider error: {str(e)}") from e

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException))
    )
    async def chat_completion_stream(
        self,
        messages: List[Message],
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **kwargs
    ) -> AsyncGenerator[ChatCompletionChunk, None]:
        client = await self._get_client()
        
        payload = {
            "model": self.model,
            "messages": self._build_messages_payload(messages),
            "temperature": temperature,
            "stream": True
        }
        
        if max_tokens:
            payload["max_tokens"] = max_tokens
        
        payload.update(kwargs)
        
        try:
            logger.info(f"Requesting streaming chat completion from {self.__class__.__name__}", extra={"model": self.model})
            async with client.stream("POST", "/chat/completions", json=payload) as response:
                response.raise_for_status()
                
                async for line in response.aiter_lines():
                    line = line.strip()
                    if line.startswith("data: "):
                        data_str = line[6:]
                        
                        if data_str == "[DONE]":
                            break
                            
                        try:
                            data = _json.loads(data_str)
                            if data.get("choices"):
                                choice = data["choices"][0]
                                delta = choice.get("delta", {})
                                
                                yield ChatCompletionChunk(
                                    content=delta.get("content"),
                                    model=data.get("model"),
                                    finish_reason=choice.get("finish_reason")
                                )
                        except _json.JSONDecodeError:
                            continue
                            
        except httpx.HTTPStatusError as e:
            try:
                await e.response.aread()
            except Exception:
                pass
            status = e.response.status_code
            body = getattr(e.response, "text", "") or ""
            error_logger.error(
                f"HTTP error in {self.__class__.__name__} ({status})"
            )
            _raise_for_provider_status(e.response, self.__class__.__name__)
        except ProviderError:
            raise
        except Exception as e:
            error_logger.error(f"Error in {self.__class__.__name__}", exc_info=True)
            raise ProviderError(f"Provider error: {str(e)}") from e

    async def validate_credentials(self) -> bool:
        try:
            client = await self._get_client()
            response = await client.get("/models")
            return response.status_code == 200
        except Exception:
            return False
