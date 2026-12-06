"""Read-only access to the owner's Moodle courses. Everything stays on this PC."""

from ponki_worker.academic.moodle import DEFAULT_SITE, MoodleClient, MoodleError
from ponki_worker.academic.session import (
    AcademicSession,
    SessionStore,
    login_url,
    new_passport,
    parse_launch_link,
)
from ponki_worker.academic.sync import (
    Course,
    Snapshot,
    SnapshotStore,
    SyncChange,
    collect_changes,
    describe_changes,
    download_materials,
    synchronize,
)

__all__ = [
    "DEFAULT_SITE",
    "AcademicSession",
    "Course",
    "MoodleClient",
    "MoodleError",
    "SessionStore",
    "Snapshot",
    "SnapshotStore",
    "SyncChange",
    "collect_changes",
    "describe_changes",
    "download_materials",
    "login_url",
    "new_passport",
    "parse_launch_link",
    "synchronize",
]
