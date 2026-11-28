"""Registry connector interface and a mock registry for the demo.

Real registries (Verra, Gold Standard, Puro.earth, ICR ...) each get their own adapter that implements
RegistryConnector. The mock lets us test the failure cases a real registry will produce.
"""
import threading
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Protocol

from . import serials


class RegistryError(Exception):
    pass


class RegistryRejected(RegistryError):
    """Definitive: the registry refused and nothing was retired."""


class RegistryTimeout(RegistryError):
    """Indeterminate: we do not know if the retirement happened. Look before acting."""


@dataclass
class Retirement:
    ref: str
    client_ref: str
    serial_from: str
    serial_to: str
    quantity: int
    beneficiary: str
    reason: str
    status: str
    retired_at: str

    def as_dict(self) -> dict:
        return asdict(self)


class RegistryConnector(Protocol):
    name: str

    def retire(self, account_ref: str, serial_from: str, serial_to: str,
               beneficiary: str, reason: str, client_ref: str) -> Retirement: ...

    def find_by_client_ref(self, client_ref: str) -> Retirement | None: ...

    def get_retirement(self, ref: str) -> Retirement | None: ...

    def available(self, account_ref: str, serial_from: str, serial_to: str) -> int: ...


FAIL_MODES = {"reject", "timeout_before_retire", "timeout_after_retire", "wrong_beneficiary"}


class MockRegistry:
    """In-memory registry. retire() is idempotent on client_ref, like a well-behaved real API should be."""
    name = "mock-registry"

    def __init__(self):
        self._lock = threading.RLock()
        self._holdings: dict[str, list[tuple[str, int, int]]] = {}   # account -> [(prefix, start, end)]
        self._retired: dict[str, list[tuple[str, int, int]]] = {}
        self._by_ref: dict[str, Retirement] = {}
        self._by_client: dict[str, Retirement] = {}
        self._fail: list[str] = []

    # ---- test and demo controls ----
    def register_holding(self, account_ref: str, serial_from: str, serial_to: str) -> None:
        p, a, _ = serials.parse(serial_from)
        _, b, _ = serials.parse(serial_to)
        with self._lock:
            self._holdings.setdefault(account_ref, []).append((p, a, b))

    def fail_next(self, mode: str) -> None:
        if mode not in FAIL_MODES:
            raise ValueError(f"unknown failure mode {mode}; choose from {sorted(FAIL_MODES)}")
        with self._lock:
            self._fail.append(mode)

    # ---- connector API ----
    def available(self, account_ref, serial_from, serial_to) -> int:
        p, a, _ = serials.parse(serial_from)
        _, b, _ = serials.parse(serial_to)
        with self._lock:
            used = sum(self._overlap(r, p, a, b) for r in self._retired.get(account_ref, []))
        return (b - a + 1) - used

    def find_by_client_ref(self, client_ref):
        with self._lock:
            return self._by_client.get(client_ref)

    def get_retirement(self, ref):
        with self._lock:
            return self._by_ref.get(ref)

    def retire(self, account_ref, serial_from, serial_to, beneficiary, reason, client_ref) -> Retirement:
        with self._lock:
            if client_ref in self._by_client:                      # idempotent retry
                return self._by_client[client_ref]
            mode = self._fail.pop(0) if self._fail else None
            if mode == "reject":
                raise RegistryRejected("registry refused the retirement request")
            if mode == "timeout_before_retire":
                raise RegistryTimeout("no response from registry")

            p, a, _ = serials.parse(serial_from)
            _, b, w = serials.parse(serial_to)
            if not any(hp == p and hs <= a and b <= he for hp, hs, he in self._holdings.get(account_ref, [])):
                raise RegistryRejected("serials not held in this account")
            if any(self._overlap(r, p, a, b) for r in self._retired.get(account_ref, [])):
                raise RegistryRejected("some serials are already retired")

            self._retired.setdefault(account_ref, []).append((p, a, b))
            who = "UNKNOWN HOLDER" if mode == "wrong_beneficiary" else beneficiary
            ret = Retirement(
                ref=f"MOCK-RET-{uuid.uuid4().hex[:10].upper()}", client_ref=client_ref,
                serial_from=serial_from, serial_to=serial_to, quantity=b - a + 1,
                beneficiary=who, reason=reason, status="retired",
                retired_at=datetime.now(timezone.utc).isoformat())
            self._by_ref[ret.ref] = ret
            self._by_client[client_ref] = ret
            if mode == "timeout_after_retire":
                raise RegistryTimeout("response lost after the registry processed the request")
            return ret

    @staticmethod
    def _overlap(retired, prefix, a, b) -> int:
        rp, ra, rb = retired
        if rp != prefix:
            return 0
        return max(0, min(b, rb) - max(a, ra) + 1)
