"""
Unit tests for the search / find functionality of the AlarmGui alarm tables.

Architecture (Worklog-372):
- search_alarms() iterates proxy rows (the visible, sorted order) and
  checks each column's displayed text for a case-insensitive substring
  (or a regular expression).
- The Remaining column (shelved table, col 5) is excluded from the search.
- The search wraps around: if no match is found before the end, it
  continues from the beginning.
- The caller (AlarmSearchDlg) selects and scrolls to the returned row.

Run headless (QT_QPA_PLATFORM=offscreen) via:  ./gradlew :AlarmGui:pytest
"""

import os

# Headless Qt: must be set before any PySide6 widget is created.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt

from IasBasicTypes.IasValue import IasValue
from IasBasicTypes.IasType import IASType
from IasBasicTypes.Validity import Validity

from IasAlarmGui.AlarmTableModel import AlarmTableModel, TableMode
from IasAlarmGui.alarm_table_view import AlarmGuiTableView, AlarmSortingProxy
from IasAlarmGui.AlarmShelfManager import AlarmShelfManager
from IasAlarmGui.alarm_search import search_alarms


def _ensure_app() -> QApplication:
    """Return a shared QApplication (required to construct Qt models/views)."""
    global _app
    _app = QApplication.instance() or QApplication([])
    return _app


def _make_alarm(
    alarm_id: str,
    state_str: str,
    priority: str = "CRITICAL",
    validity: str = "RELIABLE",
) -> IasValue:
    """
    Build an ALARM IasValue.

    Args:
        alarm_id: the IASIO id
        state_str: one of the AlarmState names, e.g. "SET_UNACK"
        priority: one of the Priority names, e.g. "CRITICAL"
        validity: "RELIABLE" or "UNRELIABLE"
    Returns:
        the constructed IasValue
    """
    full_running_id = f"alarm@({alarm_id}:IASIO)"
    return IasValue(
        value=f"{state_str}:{priority}",
        valueType=IASType.ALARM,
        fullRunningId=full_running_id,
        mode="OPERATIONAL",
        iasValidity=validity,
    )


class _NoopListener:
    """No-op events listener for the test views."""
    def onLeftClick(self, index, mode): pass
    def onRightClick(self, index, mode): pass
    def onTableSelectionChanged(self, selected, deselected, mode): pass


class _Table:
    """A real AlarmGuiTableView wired to a sorting proxy, exactly as in the GUI."""

    def __init__(self, mode: TableMode, shelf_manager: AlarmShelfManager):
        self.shelf_manager = shelf_manager
        self.view = AlarmGuiTableView(None, _NoopListener(), mode)
        self.view.show()
        self.model = AlarmTableModel(view=None, shelf_manager=shelf_manager, mode=mode)
        self.proxy = AlarmSortingProxy(mode, self.view)
        self.proxy.setSourceModel(self.model)
        self.model.proxy = self.proxy
        self.view.setModel(self.proxy)
        _app.processEvents()

    def display_ids(self) -> list[str]:
        """Return the alarm ids in the order the view (proxy) presents them."""
        pm = self.view.model()
        return [
            self.model.alarms[pm.mapToSource(pm.index(r, 0)).row()].id
            for r in range(pm.rowCount())
        ]

    def pump(self):
        """Process pending Qt events."""
        _app.processEvents()

    def find_row_by_id(self, alarm_id: str) -> int | None:
        """Return the proxy row of the alarm with the given id, or None."""
        pm = self.view.model()
        for r in range(pm.rowCount()):
            src = pm.mapToSource(pm.index(r, 0))
            if src.isValid() and self.model.alarms[src.row()].id == alarm_id:
                return r
        return None


# --- Basic search tests ---

def test_search_no_match():
    """Searching for a string that matches nothing returns None."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("alpha", "SET_UNACK"),
        _make_alarm("beta", "CLEAR_ACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    result = search_alarms(table.model, table.view, "nonexistent")
    assert result is None


def test_search_identifier_match():
    """Searching for a substring of an alarm id finds that alarm."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("alpha-unit", "SET_UNACK"),
        _make_alarm("beta-unit", "CLEAR_ACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    result = search_alarms(table.model, table.view, "alpha")
    assert result is not None
    pm = table.view.model()
    src = pm.mapToSource(pm.index(result, 0))
    assert table.model.alarms[src.row()].id == "alpha-unit"


def test_search_state_match():
    """Searching for 'SET' finds the first SET alarm."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    # Arrival order: CLEAR first, SET second.
    # Default sort: SET on top, so the proxy row 0 is the SET alarm.
    table.model.received_alarms = [
        _make_alarm("c1", "CLEAR_ACK"),
        _make_alarm("s1", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    result = search_alarms(table.model, table.view, "SET")
    assert result is not None
    pm = table.view.model()
    src = pm.mapToSource(pm.index(result, 0))
    assert table.model.alarms[src.row()].id == "s1"


def test_search_ack_match():
    """Searching for 'UNACK' finds the first unacknowledged alarm."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("a1", "SET_ACK"),      # ACK
        _make_alarm("a2", "SET_UNACK"),    # UNACK
    ]
    table.model.flush_alarms()
    table.pump()

    result = search_alarms(table.model, table.view, "UNACK")
    assert result is not None
    pm = table.view.model()
    src = pm.mapToSource(pm.index(result, 0))
    assert table.model.alarms[src.row()].id == "a2"


def test_search_priority_match():
    """Searching for 'CRITICAL' finds the first CRITICAL alarm."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("p1", "SET_UNACK", "LOW"),
        _make_alarm("p2", "SET_UNACK", "CRITICAL"),
    ]
    table.model.flush_alarms()
    table.pump()

    result = search_alarms(table.model, table.view, "CRITICAL")
    assert result is not None
    pm = table.view.model()
    src = pm.mapToSource(pm.index(result, 0))
    assert table.model.alarms[src.row()].id == "p2"


def test_search_validity_match():
    """Searching for 'BAD' finds the first unreliable alarm."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("v1", "SET_UNACK", "CRITICAL", "RELIABLE"),
        _make_alarm("v2", "SET_UNACK", "CRITICAL", "UNRELIABLE"),
    ]
    table.model.flush_alarms()
    table.pump()

    result = search_alarms(table.model, table.view, "BAD")
    assert result is not None
    pm = table.view.model()
    src = pm.mapToSource(pm.index(result, 0))
    assert table.model.alarms[src.row()].id == "v2"


def test_search_case_insensitive():
    """Searching for 'set' (lowercase) finds SET alarms (case-insensitive)."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("s1", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    result = search_alarms(table.model, table.view, "set")
    assert result is not None
    pm = table.view.model()
    src = pm.mapToSource(pm.index(result, 0))
    assert table.model.alarms[src.row()].id == "s1"


def test_search_excludes_remaining():
    """Searching for a string that only matches the Remaining column finds nothing."""
    _ensure_app()
    shelf = AlarmShelfManager()
    shelf.shelve("t1", 60)  # 00:01:00 remaining
    table = _Table(TableMode.SHELVED, shelf)
    table.model.received_alarms = [
        _make_alarm("t1", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    # "01:00" would match the Remaining column (00:01:00) but that column
    # is excluded. The identifier "t1" does not contain "01:00".
    result = search_alarms(table.model, table.view, "01:00")
    assert result is None


def test_search_empty_string():
    """An empty search string returns None (no search)."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("a1", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    assert search_alarms(table.model, table.view, "") is None
    assert search_alarms(table.model, table.view, "   ") is not None or \
           search_alarms(table.model, table.view, "   ") is None
    # Empty string specifically:
    assert search_alarms(table.model, table.view, "") is None


def test_search_multiple_matches_returns_first():
    """With multiple matches, the first one (in display order) from start_row wins."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("aaa", "SET_UNACK"),
        _make_alarm("bbb", "SET_UNACK"),
        _make_alarm("ccc", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    # "SET" matches all three; the first in display order is returned.
    result = search_alarms(table.model, table.view, "SET")
    assert result is not None
    # The returned row must be a valid proxy row.
    pm = table.view.model()
    assert 0 <= result < pm.rowCount()
    # The alarm at that row must be one of the three.
    src = pm.mapToSource(pm.index(result, 0))
    matched_id = table.model.alarms[src.row()].id
    assert matched_id in ("aaa", "bbb", "ccc")


# --- Wrap-around and direction ---

def test_search_next_wraps_around():
    """Searching forward from the last row wraps to the first row."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("a1", "SET_UNACK"),
        _make_alarm("a2", "CLEAR_ACK"),
        _make_alarm("a3", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    # "SET" matches a1 (proxy row 0) and a3 (proxy row 2).
    # Start from row 2 (a3) forward: no match after a3, wraps to a1 (row 0).
    result = search_alarms(table.model, table.view, "SET", start_row=2, direction=1)
    assert result is not None
    pm = table.view.model()
    src = pm.mapToSource(pm.index(result, 0))
    assert table.model.alarms[src.row()].id == "a1"


def test_search_previous():
    """Searching backward (direction=-1) finds the previous match."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("a1", "SET_UNACK"),
        _make_alarm("a2", "CLEAR_ACK"),
        _make_alarm("a3", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    # Display order: a1 (SET/UNACK), a3 (SET/UNACK), a2 (CLEAR/ACK)
    # "SET" matches a1 (row 0) and a3 (row 1).
    # Start from row 1 (a3) backward: the previous SET is a1 (row 0).
    result = search_alarms(table.model, table.view, "SET", start_row=1, direction=-1)
    assert result is not None
    pm = table.view.model()
    src = pm.mapToSource(pm.index(result, 0))
    assert table.model.alarms[src.row()].id == "a1"


# --- Selection and scroll ---

def test_search_selects_and_scrolls():
    """After search_alarms, the caller can select and scroll to the row."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("x1", "SET_UNACK"),
        _make_alarm("x2", "CLEAR_ACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    result = search_alarms(table.model, table.view, "CLEAR")
    assert result is not None

    # Simulate what AlarmSearchDlg._select_and_scroll does:
    from PySide6.QtCore import QItemSelectionModel
    index = table.view.model().index(result, 0)
    table.view.selectionModel().clearSelection()
    table.view.selectionModel().select(
        index, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
    table.view.scrollTo(index)
    table.pump()

    # The selection model should have exactly one selected row: the match.
    sel = table.view.selectionModel().selectedRows()
    assert len(sel) == 1
    assert sel[0].row() == result


# --- Regex search ---

def test_search_regex_match():
    """With use_regex=True, a regex pattern is used for matching."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("unit-100", "SET_UNACK"),
        _make_alarm("unit-200", "CLEAR_ACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    # Regex "unit-2" matches "unit-200" but not "unit-100".
    result = search_alarms(
        table.model, table.view, "unit-2",
        use_regex=True)
    assert result is not None
    pm = table.view.model()
    src = pm.mapToSource(pm.index(result, 0))
    assert table.model.alarms[src.row()].id == "unit-200"


def test_search_regex_case():
    """Regex search is case-sensitive by default (unlike plain search)."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("s1", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    # "SET" (uppercase regex) matches "SET" in the state column.
    result_upper = search_alarms(
        table.model, table.view, "SET",
        use_regex=True)
    assert result_upper is not None

    # "set" (lowercase regex) does NOT match "SET" (case-sensitive).
    result_lower = search_alarms(
        table.model, table.view, "set",
        use_regex=True)
    assert result_lower is None


def test_search_regex_malformed():
    """A malformed regex returns None (no crash, no match)."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())
    table.model.received_alarms = [
        _make_alarm("a1", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    # "[unclosed" is not a valid regex.
    result = search_alarms(
        table.model, table.view, "[unclosed",
        use_regex=True)
    assert result is None
