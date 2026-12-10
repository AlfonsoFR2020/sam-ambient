"""Identity for saved routes through Sam's configured local adapters."""

import re
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from sam_ambient.core.providers.endpoints import is_local_provider_url
from sam_ambient.core.providers.models import DataBoundary, LLMProvider


@dataclass(frozen=True, slots=True)
class ProfileCapabilities:
    """Supported Sam request mapping and available identity evidence for a saved route."""

    identity: Literal["ollama_digest", "lm_loaded_instance", "advertised_alias"]
    temperature_key: str | None = None
    output_tokens_key: str | None = None


@dataclass(frozen=True, slots=True)
class ProfileModelEvidence:
    model: str
    model_key: str | None = None
    loaded_context: int | None = None
    max_context: int | None = None
    trained_for_tools: bool | None = None


PROFILE_CAPABILITIES = {
    "ollama": ProfileCapabilities("ollama_digest", "temperature", "num_predict"),
    "lm-studio": ProfileCapabilities("lm_loaded_instance", "temperature", "max_tokens"),
    "openai-compatible": ProfileCapabilities("advertised_alias"),
}


def profile_ollama_origin(value: object) -> str:
    if (
        isinstance(value, str)
        and (match := re.fullmatch(r"http://(127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})/?", value))
        and int(match[2]) <= 65535
    ):
        return f"http://{match[1]}:{match[2]}"
    raise ValueError("Use a numeric loopback Ollama origin with an explicit port")


def profile_endpoint(provider: str, value: object) -> str:
    if provider == "ollama":
        return profile_ollama_origin(value)
    if (
        provider in {"lm-studio", "openai-compatible"}
        and isinstance(value, str)
        and (
            match := re.fullmatch(
                r"http://(127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})(?:/v1)?/?", value
            )
        )
        and int(match[2]) <= 65535
    ):
        return f"http://{match[1]}:{match[2]}/v1"
    raise ValueError("Use a numeric loopback HTTP origin with an explicit port and optional /v1")


@dataclass(frozen=True, slots=True)
class ProfileGeneration:
    temperature: float | None = None
    response_tokens: int | None = None

    def __post_init__(self) -> None:
        if self.temperature is not None and (
            type(self.temperature) not in (int, float) or not 0 <= self.temperature <= 2
        ):
            raise ValueError("Temperature must be between 0 and 2")
        if self.response_tokens is not None and (
            type(self.response_tokens) is not int or not 16 <= self.response_tokens <= 4096
        ):
            raise ValueError("Response token limit must be between 16 and 4096")

    def request_options(self, provider: str = "ollama") -> dict[str, int | float]:
        capabilities = PROFILE_CAPABILITIES.get(provider)
        options: dict[str, int | float] = {}
        if self.temperature is not None:
            if capabilities is None or capabilities.temperature_key is None:
                raise ValueError("Temperature overrides are unsupported for this profile adapter")
            options[capabilities.temperature_key] = self.temperature
        if self.response_tokens is not None:
            if capabilities is None or capabilities.output_tokens_key is None:
                raise ValueError(
                    "Response token overrides are unsupported for this profile adapter"
                )
            options[capabilities.output_tokens_key] = self.response_tokens
        return options


# Retain the S31 provider-specific constructor for callers importing it by name.
OllamaGeneration = ProfileGeneration


def local_endpoint_key(provider: LLMProvider) -> str | None:
    endpoint = getattr(provider, "base_url", None)
    if (
        provider.id not in PROFILE_CAPABILITIES
        or provider.data_boundary is not DataBoundary.LOCAL
        or not isinstance(endpoint, str)
        or not is_local_provider_url(endpoint)
    ):
        return None
    return sha256(endpoint.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ConnectionProfile:
    id: str
    name: str
    provider: str
    model: str
    endpoint_key: str
    endpoint: str | None = None
    generation: ProfileGeneration = ProfileGeneration()

    def __post_init__(self) -> None:
        if self.endpoint is not None and (
            self.endpoint != profile_endpoint(self.provider, self.endpoint)
            or self.endpoint_key != sha256(self.endpoint.encode()).hexdigest()
        ):
            raise ValueError("Invalid saved loopback endpoint identity")
        options = self.generation.request_options(self.provider)
        if self.endpoint is None and options:
            raise ValueError("Generation options require a configured local profile")

    def matches(self, provider: LLMProvider, model: str | None) -> bool:
        return (
            self.provider == provider.id
            and self.model == model
            and self.endpoint_key == local_endpoint_key(provider)
            and (self.endpoint is None or getattr(provider, "generation", None) == self.generation)
        )
