"""import_entire_evidence: Import an approved Entire evidence export into project records."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
from ...action_defs.shared_dispatch import evidence_import
from ...action_defs.shared_preflight import evidence_file


CONTRACT = {"path": "approved JSON export"}


ACTION = ActionDef(
    name="import_entire_evidence",
    effect_class="project-setup",
    never_auto=("imports external evidence into project records"),
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=evidence_file,
    dispatch=evidence_import,
    params=Params(required=("path",)),
)
