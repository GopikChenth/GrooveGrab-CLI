"""
Explicit state machines for GroveGrab.

Every status string GroveGrab writes to disk or prints comes from this module,
and every status change goes through the transition tables below. The values
are plain strings (StrEnum), so task files stay ordinary JSON and
``task["status"] == "running"`` keeps working.

Task lifecycle - one task per URL, saved in <config dir>/tasks/<id>.json
------------------------------------------------------------------------

    (new) ──► queued ──► running ──► completed ──┐
                │          │                     │ retry (only when some
                │          ├──► failed ──────────┤        tracks failed)
                │          │                     │
                └──────────┴──► cancelled ───────┴──► running
                     cancel                    retry

  queued     Waiting for a free worker (batch downloads only).
  running    spotdl is running. ``owner_pid`` is the GroveGrab process that
             watches it and ``spotdl_pid`` the spotdl process itself.
  completed  spotdl finished. Some tracks may still have failed; see
             ``failed_tracks`` and ``failed_track_list``.
  failed     The download could not finish. ``error`` says why. Tasks whose
             owner process died (crash, closed terminal) end up here too.
  cancelled  Stopped by the user.

Track lifecycle - one track per song inside a task, parsed from spotdl output
------------------------------------------------------------------------------

    queued ──► searching ──► downloading ──► completed
       │           │              │
       └───────────┴──────────────┴────────► failed

  Tracks only move forward; completed and failed are final. Retrying a task
  puts its failed tracks back to queued.

Exit codes (``grovegrab dl``, ``retry``, ``batch``)
---------------------------------------------------

  0  every task completed with no failed tracks
  1  a task failed or was cancelled, or some tracks failed
  130  interrupted with Ctrl+C (the running download is cancelled)
"""
from enum import StrEnum
from typing import Mapping, Optional


class TaskStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_active(self) -> bool:
        """Queued or running: the task may still change on its own."""
        return self in ACTIVE_TASK_STATUSES

    @property
    def is_terminal(self) -> bool:
        """Completed, failed or cancelled: only a retry can change it."""
        return not self.is_active


ACTIVE_TASK_STATUSES = frozenset({TaskStatus.QUEUED, TaskStatus.RUNNING})

# None is the "task does not exist yet" state.
TASK_TRANSITIONS: Mapping[Optional[TaskStatus], frozenset] = {
    None: frozenset({TaskStatus.QUEUED, TaskStatus.RUNNING}),
    TaskStatus.QUEUED: frozenset({TaskStatus.RUNNING, TaskStatus.FAILED, TaskStatus.CANCELLED}),
    TaskStatus.RUNNING: frozenset({TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}),
    TaskStatus.COMPLETED: frozenset({TaskStatus.RUNNING}),
    TaskStatus.FAILED: frozenset({TaskStatus.RUNNING}),
    TaskStatus.CANCELLED: frozenset({TaskStatus.RUNNING}),
}


class InvalidTransition(ValueError):
    """Raised when code asks for a status change the tables don't allow."""

    def __init__(self, kind: str, current, new):
        super().__init__(f"Cannot move {kind} from '{current or 'new'}' to '{new}'")
        self.current = current
        self.new = new


def task_status(value) -> Optional[TaskStatus]:
    """Parse a stored status; None for missing or unknown values."""
    try:
        return TaskStatus(value)
    except ValueError:
        return None


def can_transition_task(current, new) -> bool:
    """Check the table. An unknown stored status (e.g. written by a newer
    GroveGrab) allows nothing, rather than being mistaken for a new task."""
    if current is not None and task_status(current) is None:
        return False
    return task_status(new) in TASK_TRANSITIONS[task_status(current)]


def is_retryable(task: dict) -> bool:
    """Guard for retry: failed, cancelled, or completed with failed tracks."""
    status = task_status(task.get("status"))
    if status in (TaskStatus.FAILED, TaskStatus.CANCELLED):
        return True
    return status == TaskStatus.COMPLETED and task.get("failed_tracks", 0) > 0


class TrackStatus(StrEnum):
    QUEUED = "queued"
    SEARCHING = "searching"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    FAILED = "failed"

    @property
    def is_terminal(self) -> bool:
        return self in (TrackStatus.COMPLETED, TrackStatus.FAILED)


_TRACK_ORDER = {
    TrackStatus.QUEUED: 0,
    TrackStatus.SEARCHING: 1,
    TrackStatus.DOWNLOADING: 2,
    TrackStatus.COMPLETED: 3,
    TrackStatus.FAILED: 3,
}


def track_status(value) -> TrackStatus:
    try:
        return TrackStatus(value)
    except ValueError:
        return TrackStatus.QUEUED


def can_transition_track(current, new) -> bool:
    """Tracks move forward only, and never leave completed or failed."""
    current, new = track_status(current), track_status(new)
    if current.is_terminal:
        return False
    return _TRACK_ORDER[new] >= _TRACK_ORDER[current]
