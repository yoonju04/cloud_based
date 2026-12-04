class PlatformError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class ImmutabilityError(PlatformError):
    def __init__(self, message: str):
        super().__init__("immutable", message, status=409)
