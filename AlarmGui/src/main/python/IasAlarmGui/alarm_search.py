"""
Search / find functionality for the AlarmGui alarm tables.

Provides search_alarms(), which searches all rows and columns of the
alarm table for a string (plain case-insensitive substring or regular
expression) and returns the proxy row of the first match. The caller
(MainWindow / AlarmSearchDlg) selects and scrolls to that row.
"""

import logging
import re

from PySide6.QtCore import QModelIndex

from IasBasicTypes.IasValue import IasValue
from IasBasicTypes.Validity import Validity

from IasAlarmGui.AlarmTableModel import AlarmTableModel
from IasAlarmGui.alarm_table_view import AlarmGuiTableView


def _column_text(model: AlarmTableModel, alarm: IasValue, column: int) -> str:
    """
    Return the searchable text for the given column of the given alarm.

    The text corresponds to what the user sees (or would see in the
    tooltip) for that column, so searching for "SET" finds all SET
    alarms, "UNACK" finds all unacknowledged alarms, etc.

    The Priority column returns the priority name ("LOW", "MEDIUM",
    "HIGH", "CRITICAL") rather than the bar glyphs, since the name is
    what the user would type.

    The Remaining column (shelved table) is excluded from the search
    (returns an empty string) because it is a live-updating countdown
    and not a meaningful search target.

    Args:
        model: the AlarmTableModel (provides get_state, get_priority,
               display_tag, and the column indices)
        alarm: the IasValue (alarm) to extract the text from
        column: the column index
    Returns:
        the searchable text for that column (empty string for the
        Remaining column or an unknown column)
    """
    match column:
        case model.state_col:
            return "SET" if model.get_state(alarm).is_set() else "CLEAR"
        case model.ack_col:
            return "ACK" if model.get_state(alarm).is_acked() else "UNACK"
        case model.validity_col:
            return "GOOD" if alarm.iasValidity == Validity.RELIABLE else "BAD"
        case model.priority_col:
            return model.get_priority(alarm).name
        case model.identifier_col:
            return model.display_tag(alarm)
        case model.shelve_time_col:
            return ""  # excluded from search
        case _:
            return ""


def _row_matches(
    model: AlarmTableModel,
    alarm: IasValue,
    search_string: str,
    pattern: re.Pattern | None,
) -> bool:
    """
    Check if any column of the given alarm matches the search string.

    Args:
        model: the AlarmTableModel
        alarm: the IasValue (alarm) to check
        search_string: the search string (used for plain substring match)
        pattern: a compiled re.Pattern (used for regex match), or None
                 for a plain substring search
    Returns:
        True if any searchable column matches, False otherwise
    """
    needle = search_string.lower()
    for col in range(model.columnCount(QModelIndex())):
        if col == model.shelve_time_col:
            continue
        text = _column_text(model, alarm, col)
        if pattern is not None:
            if pattern.search(text):
                return True
        else:
            if needle in text.lower():
                return True
    return False


def search_alarms(
    model: AlarmTableModel,
    view: AlarmGuiTableView,
    search_string: str,
    start_row: int = 0,
    direction: int = 1,
    use_regex: bool = False,
) -> int | None:
    """
    Search all rows and columns of the table for a string.

    Iterates over the proxy rows (the visible, sorted order) and checks
    each column's displayed text for a match. The search wraps around:
    if no match is found before the end of the table, it continues from
    the beginning.

    Args:
        model: the AlarmTableModel (source model)
        view: the AlarmGuiTableView (bound to the sorting proxy)
        search_string: the string to search for. When use_regex is
            False this is a case-insensitive substring; when True it
            is a Python regular expression pattern.
        start_row: the proxy row to start the search from (exclusive;
            the search begins at start_row + direction). Use 0 for a
            fresh search, or the current selection row for "find next".
        direction: 1 for forward search, -1 for backward search
        use_regex: True if search_string is a regular expression,
            False for a plain case-insensitive substring
    Returns:
        the proxy row of the first match (>= 0), or None if no match
        or the search string is empty or the regex is malformed
    """
    logger = logging.getLogger(__name__)
    if not search_string:
        return None

    # Compile the regex once (before the row loop) if requested.
    pattern: re.Pattern | None = None
    if use_regex:
        try:
            pattern = re.compile(search_string)
        except re.error as e:
            logger.warning("Malformed regex '%s': %s", search_string, e)
            return None

    proxy = view.model()
    if proxy is None:
        return None
    total = proxy.rowCount()
    if total == 0:
        return None

    for offset in range(1, total + 1):
        r = (start_row + direction * offset) % total
        source_index = proxy.mapToSource(proxy.index(r, 0))
        if not source_index.isValid():
            continue
        alarm = model.alarms[source_index.row()]
        if _row_matches(model, alarm, search_string, pattern):
            return r
    return None
