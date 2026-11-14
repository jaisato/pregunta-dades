"""Pure domain error hierarchy without external framework dependencies."""

from __future__ import annotations


class DomainError(Exception):
    """Base error for business and governance rule violations."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class MetricNotFoundError(DomainError):
    """Raised when a requested metric does not exist in the governed catalog."""

    def __init__(self, metric_name: str) -> None:
        super().__init__(
            code="metric_not_found",
            message=f"Governed metric '{metric_name}' is not registered in the semantic catalog.",
        )
        self.metric_name = metric_name


class UnauthorizedMetricAccessError(DomainError):
    """Raised when CLS blocks access to a restricted metric."""

    def __init__(self, metric_name: str, missing_scopes: tuple[str, ...]) -> None:
        scopes_str = ", ".join(missing_scopes)
        super().__init__(
            code="unauthorized_metric_access",
            message=f"Principal lacks required scopes ({scopes_str}) for metric '{metric_name}'.",
        )
        self.metric_name = metric_name
        self.missing_scopes = missing_scopes


class UnauthorizedRegionAccessError(DomainError):
    """Raised when RLS blocks access to a territorial region outside principal claims."""

    def __init__(self, requested_region: str) -> None:
        super().__init__(
            code="unauthorized_region_access",
            message=f"Principal is not authorized to query region '{requested_region}'.",
        )
        self.requested_region = requested_region


class MetricValueOutOfBoundsError(DomainError):
    """Raised when deterministic post-execution verification detects an implausible metric value."""

    def __init__(self, metric_name: str, value: float, reason: str) -> None:
        super().__init__(
            code="metric_value_out_of_bounds",
            message=f"Metric '{metric_name}' produced value {value}: {reason}",
        )
        self.metric_name = metric_name
        self.value = value


class InvalidMetricQueryError(DomainError):
    """Raised when dimensions, granularities, or filters violate semantic catalog rules."""

    def __init__(self, message: str) -> None:
        super().__init__(code="invalid_metric_query", message=message)


class UnauthorizedSandboxAccessError(DomainError):
    """Raised when a caller without `sql:sandbox` attempts exploratory SQL execution."""

    def __init__(self) -> None:
        super().__init__(
            code="unauthorized_sandbox_access",
            message="Principal lacks required scope 'sql:sandbox' for exploratory SQL execution.",
        )


class SandboxSqlViolationError(DomainError):
    """Raised when an exploratory SQL query violates AST safety, allowlist, or timeout rules."""

    def __init__(self, reason: str) -> None:
        super().__init__(code="sandbox_sql_violation", message=reason)
        self.reason = reason
