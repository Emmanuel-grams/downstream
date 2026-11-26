class DownloadError(Exception):
    """A problem that may go away if we try again (network drop, 5xx, timeout)."""

    retryable = True

    def __init__(self, message: str, *, retry_after: float | None = None, status: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after
        self.status = status


class FatalDownloadError(DownloadError):
    """A problem retrying will not fix (404, disk full, checksum mismatch...)."""

    retryable = False


class RangeNotSatisfiable(FatalDownloadError):
    pass


class NeedsRestart(DownloadError):
    """Progress cannot be kept (server lost range support); the task retries from byte 0."""


class StopRequested(Exception):
    """Raised inside a task thread when the user paused or the app is closing."""
