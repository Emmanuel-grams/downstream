class DownloadError(Exception):
    """A problem that may go away if we try again (network drop, 5xx, timeout)."""

    retryable = True

    def __init__(self, message: str, *, retry_after: float | None = None, status: int | None = None,
                 problem: str = ""):
        super().__init__(message)
        self.retry_after = retry_after
        self.status = status
        # What kind of problem it is, where there's advice to give about it (see App.advice): "busy" (the site
        # turns downloads away for now), "reset" (it refused or dropped the connection), "cut" (it hung up
        # midway, and can't resume), "server" (it's failing), "network", "page" (it sent a web page instead of
        # the file), "certificate" (it's not valid), "hostkey" (an SFTP server's identity isn't agreed to), "route" (what hides this PC's address isn't there: it waits)
        # or "denied".
        self.problem = problem


class FatalDownloadError(DownloadError):
    """A problem retrying will not fix (404, disk full, checksum mismatch...)."""

    retryable = False


class RangeNotSatisfiable(FatalDownloadError):
    pass


class NeedsRestart(DownloadError):
    """Progress cannot be kept (server lost range support); the task retries from byte 0."""


class StopRequested(Exception):
    """Raised inside a task thread when the user paused or the app is closing."""
