from romarr.jobs import (  # noqa: F401
    backups,
    builtin,
    dats,
    downloads,
    exports,
    importing,
    library,
    patches,
    scans,
    sheets,
)  # registers job kinds
from romarr.jobs.queue import PRIORITY_SCHEDULED, PRIORITY_USER, enqueue
from romarr.jobs.registry import (
    JobCancelled,
    JobContext,
    Slot,
    all_kinds,
    current_slot,
    get_kind,
    job_kind,
    waiting,
)

__all__ = [
    "PRIORITY_SCHEDULED",
    "PRIORITY_USER",
    "JobCancelled",
    "JobContext",
    "Slot",
    "all_kinds",
    "current_slot",
    "enqueue",
    "get_kind",
    "job_kind",
    "waiting",
]
