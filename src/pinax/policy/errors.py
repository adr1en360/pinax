from __future__ import annotations


class PolicyError(RuntimeError):
    """A guardrail refused the call."""


class KillSwitchTripped(PolicyError):
    pass


class TaintViolation(PolicyError):
    pass


class CostCapExceeded(PolicyError):
    pass


class LoopGuardTripped(PolicyError):
    pass


class PathViolation(PolicyError):
    pass


class URLViolation(PolicyError):
    pass
