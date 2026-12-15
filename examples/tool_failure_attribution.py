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
UNKNOWN = "unknown"

# Ordered: first match wins. Specific signatures must precede generic ones.
_RULES: tuple[tuple[str, re.Pattern[str], str, str], ...] = (
    (AUTH, re.compile(r"401|unauthori[sz]ed|invalid (token|api key)|403|forbidden", re.I),
     "credentials rejected", "Check the bearer token / trusted issuer; do not retry."),
    (QUOTA, re.compile(r"429|quota|rate.?limit|throttl", re.I),
     "rate or quota limit", "Honour Retry-After or reduce concurrency before retrying."),
    (PERMANENT, re.compile(r"400|422|invalid (argument|params|schema)|validation|not found|404|destructive", re.I),
     "invalid request or tool arguments", "Fix the arguments; a retry reproduces the same error."),
    (TRANSIENT, re.compile(r"timeout|timed out|connection reset|5\d{2}|unavailable|temporarily", re.I),
     "upstream or transport temporarily unavailable", "Bounded backoff with jitter is appropriate."),
)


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
    attempts: list[Attempt] = field(default_factory=list)
    total_wait_ms: int = 0
    retryable_failures: int = 0
    permanent_failures: int = 0

    @property
    def final_class(self) -> str | None:
        return self.attempts[-1].attribution.kind if self.attempts else None

    def render(self) -> str:
        lines = [
            f"ok={self.ok} calls={len(self.attempts)} waited={self.total_wait_ms}ms "
            f"final={self.final_class or '-'} transient={self.retryable_failures} "
            f"terminal={self.permanent_failures}"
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
            return Attribution(kind, kind == TRANSIENT, reason, hint)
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
    """Invoke tool callables, retry only transient failures, return an audit report."""
    report = ReconciliationReport(ok=True)
    for tool, invoke in calls:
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
        "422 validation: missing required argument 'query'",
        "504 Gateway Timeout",
        "mysterious control-plane hiccup",
    ]
    for s in signatures:
        a = attribute(s)
        print(f"{s}\n  -> {a.kind} retryable={a.retryable}: {a.reason}")

    def flaky() -> None:
        raise RuntimeError("503 Service Unavailable")

    demo = run_tools([("search", flaky)], rng=lambda: 0.5, sleeper=lambda _: None)
    print(f"\nReconciliation:\n{demo.render()}")
