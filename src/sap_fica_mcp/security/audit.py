import hashlib
from contextvars import ContextVar
import json
import logging
from sap_fica_mcp.security.authorization import Identity

correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)

logger = logging.getLogger("fica.audit")


SAFE_REASONS = frozenset(
    {
        "caller_identity_mismatch",
        "invalid_contract_account",
        "business_partner_required",
        "partner_resolution_unavailable",
        "multiple_business_partners_select_one",
        "no_visible_account_relationship",
        "invalid_business_partner",
        "business_partner_outside_grant",
        "sap_response_scope_mismatch",
    }
)


def audit(
    identity: Identity,
    account: str,
    action: str,
    outcome: str,
    correlation: str,
    reason: str | None = None,
) -> None:
    logger.info(
        json.dumps(
            {
                "subject": identity.subject,
                "tenant": identity.tenant,
                "object_sha256": hashlib.sha256(account.encode()).hexdigest(),
                "scope": "fica.read",
                "action": action,
                "outcome": outcome,
                "correlation_id": correlation,
                **({"reason": reason} if reason in SAFE_REASONS else {}),
            }
        )
    )
