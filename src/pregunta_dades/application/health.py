"""Application use cases for system liveness and component readiness."""

from __future__ import annotations

from pregunta_dades.application.ports import ReadinessProbe
from pregunta_dades.domain.models import ComponentHealth, SystemHealthReport


class SystemHealthService:
    """Evaluates registered readiness probes without coupling to HTTP or CLI transports."""

    def __init__(
        self,
        *,
        service_name: str,
        version: str,
        environment: str,
        phase: str,
        probes: tuple[ReadinessProbe, ...],
    ) -> None:
        self._service_name = service_name
        self._version = version
        self._environment = environment
        self._phase = phase
        self._probes = probes

    def liveness(self) -> dict[str, str]:
        return {
            "status": "ok",
            "service": self._service_name,
            "version": self._version,
            "environment": self._environment,
            "phase": self._phase,
        }

    async def readiness(self) -> SystemHealthReport:
        results: list[ComponentHealth] = []
        for probe in self._probes:
            try:
                verdict = await probe.check()
            except Exception as exc:
                verdict = ComponentHealth(
                    name=probe.component_name,
                    healthy=False,
                    latency_ms=0.0,
                    detail=f"probe exception: {type(exc).__name__}",
                )
            results.append(verdict)

        return SystemHealthReport(
            service=self._service_name,
            version=self._version,
            environment=self._environment,
            phase=self._phase,
            components=tuple(results),
        )
