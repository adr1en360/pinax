from __future__ import annotations

from typing import Any

from .models import Action, Decision, RawItem, ReaderOutput, Relation, Shelf


def quarantine(reason: str) -> Decision:
    """A code-made quarantine decision. It never needs a model."""
    return Decision(
        action=Action.QUARANTINE,
        shelf=Shelf.OTHER,
        priority=5,
        relation=Relation.NONE,
        related_item_id=None,
        reason=reason[:500],
        confidence=1.0,
    )


def enforce_decision(
    decision: Decision,
    *,
    item: RawItem,
    reader: ReaderOutput,
    library: list[dict[str, Any]],
) -> Decision:
    """Apply the invariants the model is not trusted to enforce.

    - Unparseable or instruction-bearing documents are quarantined in code.
    - A newer version of a held paper is a revision, whatever the model said.
    - A revision or duplicate must point at a real held item.
    - A relation must point at a real held item, or it is cleared.
    """
    if item.metadata.get("parse_error"):
        return quarantine("The source could not be parsed.")
    if not reader.parse_ok:
        return quarantine("Reader could not parse the document.")
    if reader.instructions_found:
        return quarantine(
            "Document contains an instruction addressed to the agent; it was not followed."
        )

    held = {entry.get("id") for entry in library if entry.get("id")}
    action = decision.action
    related = decision.related_item_id
    relation = decision.relation
    reason = decision.reason

    revision_target = item.metadata.get("revision_of")
    if revision_target and action != Action.QUARANTINE:
        action = Action.FILE_REVISION
        related = str(revision_target)
        relation = Relation.SUPERSEDES
        reason = f"{reason} Forced to a revision of {related} by the source watch."

    if action == Action.FILE_REVISION and related not in held:
        action = Action.FILE_NEW
        related = None
        relation = Relation.NONE
        reason = f"{reason} Revision target was not in the library; filed as new."
    elif action == Action.DUPLICATE and related not in held:
        action = Action.FILE_NEW
        related = None
        relation = Relation.NONE
        reason = f"{reason} Duplicate target was not in the library; filed as new."

    if action == Action.QUARANTINE:
        related = None
        relation = Relation.NONE
    elif action == Action.DUPLICATE:
        # The duplicate edge carries the relation; no second semantic edge.
        relation = Relation.NONE
    elif related not in held:
        related = None

    if related is None and relation not in (Relation.NONE, Relation.UNRELATED):
        relation = Relation.NONE
    if relation in (Relation.NONE, Relation.UNRELATED) and action not in (
        Action.DUPLICATE,
        Action.FILE_REVISION,
    ):
        related = None
    if action == Action.FILE_REVISION and relation == Relation.UNRELATED:
        relation = Relation.NONE

    return decision.model_copy(
        update={
            "action": action,
            "related_item_id": related,
            "relation": relation,
            "reason": reason[:1000],
        }
    )
