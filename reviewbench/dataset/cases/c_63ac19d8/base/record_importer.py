"""Counting records in ``name:quantity`` text lines."""


def total_quantity(counts):
    """Sum of all quantities in a counts mapping."""
    return sum(counts.values())


def count_records(text):
    """Count quantities per name from ``name:quantity`` lines.

    Malformed rows (not of the form ``name:integer``) are skipped, and
    processing continues with subsequent rows: a malformed row never
    discards valid rows that come after it.
    """
    counts = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            name, raw_quantity = line.split(":", 1)
            quantity = int(raw_quantity)
        except ValueError:
            continue
        counts[name] = counts.get(name, 0) + quantity
    return counts
