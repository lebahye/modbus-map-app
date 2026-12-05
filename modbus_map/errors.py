"""Errors raised while talking to a Modbus device."""


class ReadFailure(Exception):
    """A read did not return usable data.

    kind is one of: timeout, connection, exception, gateway, protocol.
    code is the Modbus exception code when kind is exception or gateway.
    """

    def __init__(self, kind: str, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.code = code
        self.message = message


class DecodeError(ValueError):
    """Register bytes could not be turned into an engineering value."""
