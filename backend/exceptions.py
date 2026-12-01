"""
Custom exceptions for ATHENA backend.
"""


class AthenaException(Exception):
    """Base exception for all ATHENA errors."""

    pass


class ConfigError(AthenaException):
    """Raised when there's an error with configuration."""

    pass


class ConfigNotFoundError(ConfigError):
    """Raised when config.json is not found."""

    pass


class ConfigInvalidError(ConfigError):
    """Raised when config.json is invalid."""

    pass


class ConfigVersionError(ConfigError):
    """Raised when config version is incompatible."""

    pass


class SecretError(AthenaException):
    """Raised when there's an error with secrets."""

    pass


class SecretNotFoundError(SecretError):
    """Raised when a secret is not found."""

    pass


class ValidationError(AthenaException):
    """Raised when validation fails."""

    pass


class ProviderError(AthenaException):
    """Raised when there's an error with a provider."""

    pass


class ProviderAPIError(ProviderError):
    """A provider returned a structured API error (status code available)."""

    def __init__(self, message: str, provider: str = "", status_code: int = 0):
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code


class ProviderAuthError(ProviderAPIError):
    """API key is missing, invalid, expired, or lacks permission."""


class ProviderQuotaError(ProviderAPIError):
    """Account is out of credits or the model's token budget is exhausted."""


class ProviderRateLimitError(ProviderAPIError):
    """Provider is rate-limiting requests; retry later or route around it."""


class MessagingError(AthenaException):
    """Raised when there's an error with messaging."""

    pass
