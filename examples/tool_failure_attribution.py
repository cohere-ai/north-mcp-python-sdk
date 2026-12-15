"""MCP tool-call failure attribution and reconciliation (example).

Root cause: an MCP server returns a tool error as an opaque message. Callers
cannot tell a transient upstream failure from a permanent validation error, so
agent loops either retry everything (burning quota, hiding the real bug) or
retry nothing (dropping recoverable work). There is also no record of *which*
call failed, which makes replaying a tool trace hard to audit.

This module is standard-library only and transport agnostic: ``invoke`` is an
injected callable, so the same classifier works with the North SDK, a stdio
client or a test double.

Run:
    python examples/tool_failure_attribution.py
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

TRANSIENT = "transient"
PERMANENT = "permanent"
AUTH = "auth"
QUOTA = "quota"
RATE_LIMIT = "rate-limit"
UNKNOWN = "unknown"

# Status codes are anchored on digit boundaries: an unanchored `401` would
# also match digits inside durations, sizes, ports or request ids.
_CODE = r"(?<!\d)(?:401|403)(?!\d)"
_5XX = r"(?<!\d)5\d{2}(?!\d)"
_4XX = r"(?<!\d)(?:400|422)(?!\d)"

# Ordered: first match wins. Specific signatures must precede generic ones.
_RULES: tuple[tuple[str, re.Pattern[str], str, str], ...] = (
    (AUTH, re.compile(rf"{_CODE}|unauthori[sz]ed|invalid (token|api key)|forbidden", re.I),
     "credentials rejected", "Check the bearer token / trusted issuer; do not retry."),
    (RATE_LIMIT, re.compile(r"(?<!\d)429(?!\d)|rate.?limit|throttl", re.I),
     "rate limited", "Honour Retry-After / reset window before the next attempt."),
    (QUOTA, re.compile(r"quota|credit exhausted", re.I),
     "account quota exhausted", "Free capacity or raise the quota; blind retries cannot help."),
    (TRANSIENT, re.compile(rf"timeout|timed out|connection reset|{_5XX}|unavailable|temporarily", re.I),
     "upstream or transport temporarily unavailable", "Bounded backoff with jitter is appropriate."),
    (PERMANENT, re.compile(rf"{_4XX}|invalid (argument|params|schema)|validation|not found|(?<!\d)404(?!\d)", re.I),
     "invalid request or tool arguments", "Fix the arguments; a retry reproduces the same error."),
)

# Rate limits are recoverable after the reset window; exhausted quota is not.
_RETRYABLE = frozenset({TRANSIENT, RATE_LIMIT})


@dataclass(frozen=True)
class Attribution:
    kind: str
    retryable: bool
    reason: str
    hint: str


@dataclass(frozen=True)
class Attempt:
    tool: str
    attempt: int
    error: str
    attribution: Attribution
    waited_ms: int = 0


@dataclass
class ReconciliationReport:
    ok: bool
    calls: int = 0
    attempts: list[Attempt] = field(default_factory=list)
    total_wait_ms: int = 0
    retryable_failures: int = 0
    permanent_failures: int = 0

    @property
    def final_class(self) -> str | None:
        return self.attempts[-1].attribution.kind if self.attempts else None

    def render(self) -> str:
        lines = [
            f"ok={self.ok} calls={self.calls} failed_attempts={len(self.attempts)} "
            f"waited={self.total_wait_ms}ms final={self.final_class or '-'} "
            f"retryable={self.retryable_failures} terminal={self.permanent_failures}"
        ]
        for a in self.attempts:
            lines.append(
                f"  {a.tool}#{a.attempt} [{a.attribution.kind}] "
                f"retryable={a.attribution.retryable} wait={a.waited_ms}ms"
            )
            lines.append(f"     reason: {a.attribution.reason}")
            if a is self.attempts[-1]:
                lines.append(f"     hint: {a.attribution.hint}")
        return "\n".join(lines)


def attribute(error: BaseException | str) -> Attribution:
    """Classify a tool failure without inspecting the transport."""
    msg = str(error)
    for kind, pattern, reason, hint in _RULES:
        if pattern.search(msg):
            return Attribution(kind, kind in _RETRYABLE, reason, hint)
    return Attribution(
        UNKNOWN, False, "unrecognised error signature",
        "Treat as terminal, log the raw error, add a rule once the signature is known.",
    )


def backoff_ms(attempt: int, rng: Callable[[], float] = random.random) -> int:
    """Full jitter, capped so a flaky tool cannot stall an agent turn."""
    ceiling = min(8_000, 400 * 2 ** max(0, attempt - 1))
    return int(rng() * ceiling)


def run_tools(
    calls: Iterable[tuple[str, Callable[[], object]]],
    *,
    max_attempts: int = 3,
    rng: Callable[[], float] = random.random,
    sleeper: Callable[[float], None] = time.sleep,
) -> ReconciliationReport:
    """Invoke tool callables, retry only recoverable failures, return an audit report."""
    report = ReconciliationReport(ok=True)
    for tool, invoke in calls:
        report.calls += 1
        for n in range(1, max_attempts + 1):
            try:
                invoke()
                break
            except Exception as exc:  # noqa: BLE001 - classification is the point
                a = attribute(exc)
                waited = backoff_ms(n, rng) if a.retryable and n < max_attempts else 0
                report.attempts.append(Attempt(tool, n, str(exc), a, waited))
                if a.retryable:
                    report.retryable_failures += 1
                else:
                    report.permanent_failures += 1
                report.total_wait_ms += waited
                if not a.retryable or n == max_attempts:
                    report.ok = False
                    break
                sleeper(waited / 1000)
    return report


if __name__ == "__main__":
    signatures = [
        "401 Unauthorized: invalid token",
        "429 rate limit exceeded",
        "request id 50412345 timed out",
        "422 validation: missing required argument 'query'",
        "504 Gateway Timeout",
        "quota exhausted for project",
        "mysterious control-plane hiccup",
    ]
    for s in signatures:
        a = attribute(s)
        print(f"{s}\n  -> {a.kind} retryable={a.retryable}: {a.reason}")

    def flaky() -> None:
        raise RuntimeError("503 Service Unavailable")

    demo = run_tools([("search", flaky)], rng=lambda: 0.5, sleeper=lambda _: None)
    print(f"\nReconciliation:\n{demo.render()}")
