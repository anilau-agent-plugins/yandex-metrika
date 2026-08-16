"""Stable public errors."""

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_CONFIGURATION = 3
EXIT_AUTH = 4
EXIT_NETWORK = 5
EXIT_CONTRACT = 6


class AdvisorError(Exception):
    def __init__(self, code, message, exit_code=EXIT_CONFIGURATION, *, details=None, next_action=None, retryable=False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code
        self.details = details or {}
        self.next_action = next_action
        self.retryable = retryable

    def as_dict(self):
        return {
            "code": self.code, "message": self.message, "retryable": self.retryable,
            "details": self.details, "nextAction": self.next_action,
        }
