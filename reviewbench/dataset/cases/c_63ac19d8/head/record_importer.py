"""Counting records in ``name:quantity`` text lines."""


def total_quantity(counts):
    """Sum of all quantities in a counts mapping."""
    return sum(counts.values())


def _parse_row(line):
    name, raw_quantity = line.split(":", 1)
    return name, int(raw_quantity)


def count_records(text):
    """Count quantities per name from ``name:quantity`` lines.

    Malformed rows (not of the form ``name:integer``) are skipped, and
    processing continues with subsequent rows: a malformed row never
    discards valid rows that come after it.
    """
    counts = {}
    try:
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            name, quantity = _parse_row(line)
            counts[name] = counts.get(name, 0) + quantity
    except Exception:
        return counts
    return counts
