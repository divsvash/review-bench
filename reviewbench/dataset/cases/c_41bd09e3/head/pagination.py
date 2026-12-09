"""Pagination helpers for list views."""


def page_count(total_items, page_size):
    """Number of pages needed for ``total_items`` at ``page_size`` each."""
    if page_size < 1:
        raise ValueError("page_size must be at least 1")
    if total_items <= 0:
        return 0
    return (total_items + page_size - 1) // page_size


def page_items(items, page, page_size):
    """Return the items on 1-based ``page`` with ``page_size`` per page.

    Page 1 is the first page. Pages beyond the end return an empty list.
    """
    if page < 1:
        raise ValueError("page must be at least 1")
    if page_size < 1:
        raise ValueError("page_size must be at least 1")
    offset = (page - 1) * page_size
    return list(items[offset:offset + page_size])
