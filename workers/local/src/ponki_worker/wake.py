"""Local "check now" signal for a worker that is idling in eco mode.

``ponki worker poke`` (and ``ponki jobs create`` on the same PC) touches a file next to the
credentials; the running worker watches its mtime. It is purely local: no network traffic,
no PID files and no signals that could reach an unrelated process. The file holds no data.
"""

from pathlib import Path

WAKE_FILENAME = "worker.wake"


class WakeFile:
    def __init__(self, directory: Path) -> None:
        self.path = directory / WAKE_FILENAME

    def touch(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.touch(mode=0o600)

    def stamp(self) -> int:
        """Opaque value that changes on every :meth:`touch`; 0 if never touched."""
        try:
            return self.path.stat().st_mtime_ns
        except OSError:
            return 0
