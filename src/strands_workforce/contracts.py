"""Shared host-side contract errors."""


class ContractViolation(ValueError):
    """Raised when a model proposal violates authoritative business state."""
