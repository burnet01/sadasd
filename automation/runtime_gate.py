"""Local runtime gate.

The original build signed a short-lived runtime token with a secret fetched
from KeyAuth. Licensing has been removed, so the gate is now a no-op kept for
API compatibility with the runner.
"""


def verify_runtime_gate(emit=None) -> bool:
    return True


def _emit_fail(emit, message: str) -> None:
    if emit:
        emit("error", "SECURITY", message)
