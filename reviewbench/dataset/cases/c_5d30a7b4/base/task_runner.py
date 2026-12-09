"""Running at most one matching task at a time under a shared lock."""

from threading import Lock


def summarize(results):
    """Return the number of non-None results."""
    return sum(1 for result in results if result is not None)


def run_first_matching(lock, items, predicate, operation):
    """Run ``operation`` on the first item matching ``predicate``.

    Ownership contract: this function acquires ``lock`` (which the
    caller passes unlocked) and releases it on every exit path --
    normal completion, an early match, or an exception. On return the
    lock is unlocked and ownership stays with the caller. Returns the
    operation result, or None when no item matches.
    """
    lock.acquire()
    try:
        for item in items:
            if predicate(item):
                return operation(item)
        return None
    finally:
        lock.release()
