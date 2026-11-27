from __future__ import annotations

from .audit import AuditMixin
from .items import ItemsMixin
from .llm import LLMMixin


class Store(ItemsMixin, AuditMixin, LLMMixin):
    """The SQLite store, split by domain behind one stable facade.

    ``from pinax.store import Store`` still works. Each mixin owns one concern:
    items and state transitions, the audit trail, and the AI meter.
    """


__all__ = ["Store"]
