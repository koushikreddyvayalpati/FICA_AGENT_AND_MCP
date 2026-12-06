import json


class FICAError(Exception):
    """Public errors contain stable classification and safe identifiers, not SAP messages."""

    def __init__(self, diagnostics: dict[str, str] | None = None) -> None:
        self.diagnostics = diagnostics or {}
        super().__init__(
            type(self).__name__ + (" " + json.dumps(self.diagnostics) if self.diagnostics else "")
        )


class SAPAuthenticationError(FICAError):
    pass


class SAPAuthorizationError(FICAError):
    pass


class SAPConnectionError(FICAError):
    pass


class SAPTimeoutError(FICAError):
    pass


class SAPServiceUnavailable(FICAError):
    pass


class SAPBusinessError(FICAError):
    pass


class SAPDataValidationError(FICAError):
    pass


class AccountAccessDenied(FICAError):
    pass


class UnsupportedOperation(FICAError):
    pass


class IncompleteResultError(FICAError):
    pass


class MixedCurrencyError(FICAError):
    pass


class SAPRateLimited(FICAError):
    pass
