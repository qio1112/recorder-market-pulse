"""Internal access diagnostics. MCP clients receive only the stable error category."""


class AccessBlocked(ValueError):
    def __init__(self, detail: str):
        super().__init__("access_blocked")
        self.detail = detail
