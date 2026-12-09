from __future__ import annotations

import httpx


class PlannerError(Exception):
    """Base class. `status` is the HTTP status (None for network errors), `error_type` the server's type."""

    retryable = False

    def __init__(self, message: str, status: int | None = None, error_type: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.error_type = error_type


class InvalidRequestError(PlannerError):
    """422: the request body was rejected."""


class BudgetExceededError(PlannerError):
    """402: the server's total budget would be exceeded."""


class RequestCapExceededError(PlannerError):
    """402: this request would cost more than its cap."""


class RateLimitedError(PlannerError):
    """429: every model was rate limited."""
    retryable = True


class UpstreamError(PlannerError):
    """502: every model failed for a reason other than rate limits or timeouts."""
    retryable = True


class PlanningFailedError(PlannerError):
    """502: the model output could not be used, or no passages were found."""


class PlannerTimeoutError(PlannerError):
    """504 from the server, or no response within the client timeout. Not retried: plans are slow."""


class ServiceUnavailableError(PlannerError):
    """503: the server is temporarily unavailable."""
    retryable = True


class NotFoundError(PlannerError):
    """404: wrong path or base URL."""


class ServerError(PlannerError):
    """500 or any other unexpected server response."""


class ConnectionFailedError(PlannerError):
    """The server could not be reached."""
    retryable = True


BY_TYPE: dict[str, type[PlannerError]] = {
    "invalid_request": InvalidRequestError,
    "method_not_allowed": InvalidRequestError,
    "budget_exceeded": BudgetExceededError,
    "request_cap_exceeded": RequestCapExceededError,
    "rate_limited": RateLimitedError,
    "upstream_error": UpstreamError,
    "planning_error": PlanningFailedError,
    "timeout": PlannerTimeoutError,
    "not_found": NotFoundError,
    "internal_error": ServerError,
}

BY_STATUS: dict[int, type[PlannerError]] = {
    400: InvalidRequestError,
    402: BudgetExceededError,
    404: NotFoundError,
    422: InvalidRequestError,
    429: RateLimitedError,
    502: UpstreamError,
    503: ServiceUnavailableError,
    504: PlannerTimeoutError,
}


def error_from_response(response: httpx.Response) -> PlannerError:
    error_type = message = None
    try:
        body = response.json()
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict):
            error_type, message = error.get("type"), error.get("message")
    except ValueError:
        pass
    cls = BY_TYPE.get(error_type or "") or BY_STATUS.get(response.status_code) or ServerError
    text = message or response.text[:300] or f"HTTP {response.status_code}"
    return cls(text, status=response.status_code, error_type=error_type)