class HttpError(Exception):
    status = 400
    safe_message = "Invalid request"

    def __init__(self, message=None, status=None):
        super().__init__(message or self.safe_message)
        if status is not None:
            self.status = status
        self.safe_message = message or self.safe_message


class BadRequest(HttpError):
    status = 400
    safe_message = "Invalid request"


class Unauthorized(HttpError):
    status = 401
    safe_message = "Authentication required"


class NotFound(HttpError):
    status = 404
    safe_message = "Not found"


class Conflict(HttpError):
    status = 409
    safe_message = "Conflict"


class LengthRequired(HttpError):
    status = 411
    safe_message = "Content-Length required"


class PayloadTooLarge(HttpError):
    status = 413
    safe_message = "Payload too large"
