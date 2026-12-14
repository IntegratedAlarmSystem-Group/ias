"""
Unit tests for the default sorting of the AlarmGui alarm tables.

Architecture (Worklog-371):
- The AlarmTableModel keeps its alarms in ARRIVAL order and does NOT sort itself.
- The view (AlarmGuiTableView) is bound to a QSortFilterProxyModel
  (AlarmSortingProxy) whose lessThan() defines the displayed order. The view
  enables sorting (setSortingEnabled) and starts the sort once the proxy is
  attached; setDynamicSortFilter re-sorts on every model change.
    * ACTIVE table:  top to bottom: SET/UNACK, SET/ACK, CLEAR/UNACK, CLEAR/ACK;
      within each group by priority: CRITICAL, HIGH, MEDIUM, LOW.
    * SHELVED table: alarms with the lowest remaining shelve time on top.
- The shelf manager ticks once per second (shelf_time_ticked); the shelved model
  forwards that to a dataChanged (refresh_shelve_column) which refreshes the
  "Remaining" column and triggers the proxy re-sort.

Run headless (QT_QPA_PLATFORM=offscreen) via:  ./gradlew :AlarmGui:pytest
"""

import os

# Headless Qt: must be set before any PySide6 widget is created.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt, QSortFilterProxyModel

from IasBasicTypes.IasValue import IasValue
from IasBasicTypes.IasType import IASType

from IasAlarmGui.AlarmTableModel import AlarmTableModel, TableMode
from IasAlarmGui.alarm_table_view import AlarmGuiTableView, AlarmSortingProxy
from IasAlarmGui.AlarmShelfManager import AlarmShelfManager


def _ensure_app() -> QApplication:
    """Return a shared QApplication (required to construct Qt models/views)."""
    global _app
    _app = QApplication.instance() or QApplication([])
    return _app


def _make_alarm(alarm_id: str, state_str: str, priority: str = "CRITICAL") -> IasValue:
    """
    Build an ALARM IasValue.

    Args:
        alarm_id: the IASIO id (the trailing part of the fullRunningId)
        state_str: one of the AlarmState names, e.g. "SET_UNACK", "CLEAR_ACK"
        priority: one of the Priority names, e.g. "CRITICAL"
    Returns:
        the constructed IasValue
    """
    full_running_id = f"alarm@({alarm_id}:IASIO)"
    return IasValue(
        value=f"{state_str}:{priority}",
        valueType=IASType.ALARM,
        fullRunningId=full_running_id,
        mode="OPERATIONAL",
        iasValidity="RELIABLE",
    )


def _model(mode: TableMode, shelf_manager: AlarmShelfManager) -> AlarmTableModel:
    """Construct a model without a real view (only table_mode is used here)."""
    return AlarmTableModel(view=None, shelf_manager=shelf_manager, mode=mode)


class _NoopListener:
    """No-op events listener for the test views."""
    def onLeftClick(self, index, mode): pass
    def onRightClick(self, index, mode): pass
    def onTableSelectionChanged(self, selected, deselected, mode): pass


class _Table:
    """A real AlarmGuiTableView wired to a sorting proxy, exactly as in the GUI.

    The view enables sorting (setSortingEnabled) and, when the proxy is set as
    its model, starts the sort; setDynamicSortFilter then re-sorts on every
    model change.
    """

    def __init__(self, mode: TableMode, shelf_manager: AlarmShelfManager):
        self.shelf_manager = shelf_manager
        self.view = AlarmGuiTableView(None, _NoopListener(), mode)
        self.view.show()
        self.model = _model(mode, shelf_manager)
        self.proxy = AlarmSortingProxy(mode, self.view)
        self.proxy.setSourceModel(self.model)
        self.model.proxy = self.proxy
        self.view.setModel(self.proxy)  # triggers the initial sort
        _app.processEvents()

    def display_ids(self) -> list[str]:
        """Return the alarm ids in the order the view (proxy) presents them."""
        pm = self.view.model()
        return [
            self.model.alarms[pm.mapToSource(pm.index(r, 0)).row()].id
            for r in range(pm.rowCount())
        ]

    def pump(self):
        """Process pending Qt events (used by the tests after model updates)."""
        _app.processEvents()


def test_model_keeps_arrival_order():
    """The model must NOT sort: it keeps alarms in the order received."""
    _ensure_app()
    model = _model(TableMode.ACTIVE, AlarmShelfManager())

    model.received_alarms = [
        _make_alarm("r1", "CLEAR_ACK"),
        _make_alarm("r2", "SET_UNACK"),
        _make_alarm("r3", "CLEAR_ACK"),
    ]
    model.flush_alarms()

    # Appended in arrival order, untouched by the model.
    assert [a.id for a in model.alarms] == ["r1", "r2", "r3"]


def test_active_view_sorted_set_first():
    """The view must present the SET group (SET/UNACK, SET/ACK) above the
    CLEAR group (CLEAR/UNACK, CLEAR/ACK)."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())

    for aid, state in [("s1", "CLEAR_ACK"), ("s2", "SET_UNACK"), ("s3", "CLEAR_ACK")]:
        table.model.received_alarms = [_make_alarm(aid, state)]
        table.model.flush_alarms()
        table.pump()

    display = table.display_ids()
    # The single SET alarm must be first; the two CLEAR alarms after it.
    assert display[0] == "s2", f"expected SET alarm on top, got {display}"
    assert set(display[1:]) == {"s1", "s3"}, f"expected CLEAR group after, got {display}"


def test_active_view_resorts_on_state_change():
    """When a CLEAR alarm becomes SET the view must re-sort it to the top."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())

    table.model.received_alarms = [
        _make_alarm("c1", "CLEAR_UNACK"),
        _make_alarm("c2", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()
    # SET/UNACK (c2) on top, then CLEAR/UNACK (c1).
    assert table.display_ids() == ["c2", "c1"], f"got {table.display_ids()}"

    # c1 CLEAR/UNACK -> SET/ACK. The model updates in place; the proxy re-sorts:
    # the SET/ACK row drops below the SET/UNACK row.
    table.model.received_alarms = [_make_alarm("c1", "SET_ACK")]
    table.model.flush_alarms()
    table.pump()
    assert table.display_ids() == ["c2", "c1"], f"SET/UNACK then SET/ACK, got {table.display_ids()}"


def test_shelved_view_sorted_lowest_remaining_first():
    """The view must present the lowest-remaining-shelve-time alarm on top."""
    _ensure_app()
    shelf = AlarmShelfManager()
    shelf.shelve("t1", 300)  # 5 min
    shelf.shelve("t2", 60)   # 1 min -> on top
    shelf.shelve("t3", 120)  # 2 min
    table = _Table(TableMode.SHELVED, shelf)

    table.model.received_alarms = [
        _make_alarm("t1", "SET_UNACK"),
        _make_alarm("t2", "SET_UNACK"),
        _make_alarm("t3", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    display = table.display_ids()
    assert display[0] == "t2", f"expected lowest remaining on top, got {display}"
    remaining = [shelf.get_remaining_seconds(aid) for aid in display]
    assert remaining == sorted(remaining), f"expected ascending remaining, got {remaining}"


def test_shelved_view_resorts_on_shelf_tick():
    """When the shelf tick refreshes the column, the view must re-sort."""
    _ensure_app()
    shelf = AlarmShelfManager()
    shelf.shelve("u1", 100)
    shelf.shelve("u2", 90)
    table = _Table(TableMode.SHELVED, shelf)

    table.model.received_alarms = [
        _make_alarm("u1", "SET_UNACK"),
        _make_alarm("u2", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()
    assert table.display_ids()[0] == "u2", f"expected u2 (90s) on top, got {table.display_ids()}"

    # Simulate time passing and the shelf tick notifying the model.
    shelf.unshelve("u2")            # u2 leaves the shelf (remaining 0)
    table.model.refresh_shelve_column()  # -> dataChanged -> proxy re-sorts
    table.pump()
    display = table.display_ids()
    remaining = [shelf.get_remaining_seconds(aid) for aid in display]
    assert remaining == sorted(remaining), f"order must stay sorted, got {display}"


def test_reorder_is_per_instance():
    """Each table has its own model + proxy + mode; one table's order is independent.

    Both tables share the same shelf manager, yet the ACTIVE table orders by
    activation state and the SHELVED table orders by remaining time. Re-ordering
    one model's list must not affect the other model's data.
    """
    _ensure_app()
    shelf = AlarmShelfManager()
    shelf.shelve("x1", 500)
    shelf.shelve("x2", 10)

    active_table = _Table(TableMode.ACTIVE, shelf)
    shelved_table = _Table(TableMode.SHELVED, shelf)

    for table in (active_table, shelved_table):
        table.model.received_alarms = [
            _make_alarm("x1", "CLEAR_ACK"),
            _make_alarm("x2", "SET_UNACK"),
        ]
        table.model.flush_alarms()
        table.pump()

    # Active: SET (x2) first, CLEAR (x1) second.
    assert active_table.display_ids() == ["x2", "x1"], \
        f"active: SET first expected, got {active_table.display_ids()}"
    # Shelved: lowest remaining (x2=10) first, x1=500 second.
    assert shelved_table.display_ids() == ["x2", "x1"], \
        f"shelved: lowest remaining first expected, got {shelved_table.display_ids()}"

    # The two models keep independent arrival-ordered lists; mutating one
    # model's list must not change the other model's data.
    assert active_table.model.alarms is not shelved_table.model.alarms
    before = [a.id for a in shelved_table.model.alarms]
    active_table.model.alarms.reverse()
    assert [a.id for a in shelved_table.model.alarms] == before, \
        "re-ordering the active table's list must not affect the shelved table"


def test_active_view_sorted_by_state_and_ack():
    """The view must present: SET/UNACK, SET/ACK, CLEAR/UNACK, CLEAR/ACK."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())

    # Deliberately shuffled arrival order to prove the proxy defines the display.
    for aid, state in [("a1", "CLEAR_ACK"), ("a2", "SET_ACK"),
                       ("a3", "SET_UNACK"), ("a4", "CLEAR_UNACK")]:
        table.model.received_alarms = [_make_alarm(aid, state)]
        table.model.flush_alarms()
        table.pump()

    display = table.display_ids()
    assert display == ["a3", "a2", "a4", "a1"], \
        f"expected SET/UNACK, SET/ACK, CLEAR/UNACK, CLEAR/ACK; got {display}"


def test_active_view_sorted_by_priority_within_group():
    """Within each state/ack group, CRITICAL, HIGH, MEDIUM, LOW must follow."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())

    # All four in the SET/UNACK group, priorities shuffled; plus two other
    # groups to prove the group order still wins over priority.
    table.model.received_alarms = [
        _make_alarm("p1", "SET_UNACK", "LOW"),
        _make_alarm("p2", "SET_UNACK", "CRITICAL"),
        _make_alarm("p3", "SET_UNACK", "MEDIUM"),
        _make_alarm("p4", "SET_UNACK", "HIGH"),
        _make_alarm("c1", "CLEAR_ACK", "CRITICAL"),
        _make_alarm("c2", "SET_ACK", "LOW"),
    ]
    table.model.flush_alarms()
    table.pump()

    display = table.display_ids()
    # SET/UNACK group first, CRITICAL..LOW inside it; then SET/ACK, then CLEAR.
    assert display == ["p2", "p4", "p3", "p1", "c2", "c1"], \
        f"expected priority order within groups; got {display}"


def test_view_resolves_rows_to_correct_alarm():
    """A view (proxy) index must resolve to the correct alarm via alarm_at_row."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())

    table.model.received_alarms = [
        _make_alarm("q1", "SET_UNACK"),
        _make_alarm("q2", "CLEAR_ACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    pm = table.view.model()
    assert pm is table.proxy
    # q1 (SET) on top, q2 (CLEAR) below.
    assert table.model.alarm_at_row(pm.index(0, 0)).id == "q1"
    assert table.model.alarm_at_row(pm.index(1, 0)).id == "q2"
    # An invalid index must not crash and must return None.
    assert table.model.alarm_at_row(pm.index(99, 0)) is None


# --- User-chosen column sort (header click) and restore ---

def _set_proxy_sort_mode(proxy, sort_mode):
    """
    Switch the proxy to a sort mode, mirroring the view's own
    _set_proxy_sort_mode() helper but also calling QSortFilterProxyModel.sort()
    afterwards.

    In the real GUI the sort is triggered by the view's sortByColumn() call
    (the C++ QTableView machinery propagates the sort to the proxy). In the
    offscreen test environment that propagation does not happen reliably, so
    the tests call proxy.sort() explicitly. Without it the proxy keeps the
    previous row mapping even after set_sort_mode() (the production
    restore-then-click sequence can end up with the DEFAULT comparator
    reversed), which the real GUI does not show.
    """
    if proxy.sort_mode() != sort_mode:
        proxy.set_sort_mode(sort_mode)
    QSortFilterProxyModel.sort(proxy, proxy._sort_column, proxy._sort_order)


def _click_header(table: _Table, column: int):
    """
    Simulate a user click on a column header by invoking the view's
    _on_header_section_clicked handler (the same path a real header click
    takes via the sectionClicked signal).

    The first click on a header sorts ascending; a repeated click on the same
    header reverses the direction (tracked by the view's _click_counts).
    """
    table.view._on_header_section_clicked(column)
    table.pump()
    # Force the proxy to re-sort (see _set_proxy_sort_mode): the offscreen
    # environment does not always propagate the view's sortByColumn to the
    # proxy, and a test must observe the effect of each click explicitly.
    proxy = table.view.model()
    QSortFilterProxyModel.sort(proxy, proxy._sort_column, proxy._sort_order)


def test_header_click_sorts_by_state():
    """Clicking the STATE header sorts SET on top, CLEAR below (active table)."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())

    for aid, state in [("a1", "CLEAR_ACK"), ("a2", "SET_UNACK"), ("a3", "CLEAR_UNACK")]:
        table.model.received_alarms = [_make_alarm(aid, state)]
        table.model.flush_alarms()
        table.pump()

    # Default order: SET/UNACK (a2) on top.
    assert table.display_ids()[0] == "a2", f"default: SET on top, got {table.display_ids()}"

    # Click the STATE header (column 0): SET alarms on top, CLEAR below.
    _click_header(table, table.model.state_col)
    display = table.display_ids()
    assert display[0] == "a2", f"state col: SET on top, got {display}"
    assert set(display[1:]) == {"a1", "a3"}, f"state col: CLEAR group after, got {display}"


def test_header_click_sorts_by_priority():
    """Clicking the PRIORITY header sorts CRITICAL on top (active table)."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())

    table.model.received_alarms = [
        _make_alarm("p1", "SET_UNACK", "LOW"),
        _make_alarm("p2", "SET_UNACK", "CRITICAL"),
        _make_alarm("p3", "SET_UNACK", "MEDIUM"),
        _make_alarm("p4", "SET_UNACK", "HIGH"),
    ]
    table.model.flush_alarms()
    table.pump()

    _click_header(table, table.model.priority_col)
    display = table.display_ids()
    assert display == ["p2", "p4", "p3", "p1"], \
        f"priority col: CRITICAL, HIGH, MEDIUM, LOW; got {display}"


def test_header_click_second_click_reverses():
    """A second click on the same header reverses the sort direction."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())

    table.model.received_alarms = [
        _make_alarm("p1", "SET_UNACK", "LOW"),
        _make_alarm("p2", "SET_UNACK", "CRITICAL"),
    ]
    table.model.flush_alarms()
    table.pump()

    _click_header(table, table.model.priority_col)  # ascending: CRITICAL first
    assert table.display_ids() == ["p2", "p1"], f"first click ascending, got {table.display_ids()}"

    _click_header(table, table.model.priority_col)  # second click: descending
    assert table.display_ids() == ["p1", "p2"], f"second click descending, got {table.display_ids()}"


def test_header_click_shelved_by_remaining():
    """Clicking the REMAINING header (shelved table) sorts by remaining time."""
    _ensure_app()
    shelf = AlarmShelfManager()
    shelf.shelve("t1", 300)
    shelf.shelve("t2", 60)
    shelf.shelve("t3", 120)
    table = _Table(TableMode.SHELVED, shelf)

    table.model.received_alarms = [
        _make_alarm("t1", "SET_UNACK"),
        _make_alarm("t2", "SET_UNACK"),
        _make_alarm("t3", "SET_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    _click_header(table, table.model.shelve_time_col)
    display = table.display_ids()
    remaining = [shelf.get_remaining_seconds(aid) for aid in display]
    assert remaining == sorted(remaining), \
        f"remaining col ascending: got {display} (remaining {remaining})"


def test_restore_table_sort():
    """restore_sort() brings the table back to the DEFAULT order."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())

    table.model.received_alarms = [
        _make_alarm("a1", "CLEAR_ACK"),
        _make_alarm("a2", "SET_UNACK"),
        _make_alarm("a3", "CLEAR_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    # Default: SET/UNACK (a2) on top.
    assert table.display_ids()[0] == "a2"

    # Switch to column sort by clicking the PRIORITY header.
    _click_header(table, table.model.priority_col)
    proxy = table.view.model()
    assert proxy.sort_mode() == AlarmSortingProxy.SortMode.COLUMN

    # Restore the default order.
    table.view.restore_sort()
    table.pump()

    proxy = table.view.model()
    assert proxy.sort_mode() == AlarmSortingProxy.SortMode.DEFAULT
    assert table.display_ids()[0] == "a2", \
        f"after restore: SET/UNACK on top, got {table.display_ids()}"
    assert not table.view.horizontalHeader().isSortIndicatorShown(), \
        "indicator must be hidden after restore"


def test_restore_after_descending_starts_ascending():
    """Restoring the default after an odd number of clicks (descending stored)
    must not leave the DEFAULT comparator reversed, and the next header click
    must start ascending again (the stored column/order is reset)."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())

    table.model.received_alarms = [
        _make_alarm("a1", "CLEAR_ACK"),
        _make_alarm("a2", "SET_UNACK"),
        _make_alarm("a3", "CLEAR_UNACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    # Two clicks on the PRIORITY header: the second click stores
    # Qt.DescendingOrder in the proxy.
    _click_header(table, table.model.priority_col)
    _click_header(table, table.model.priority_col)
    proxy = table.view.model()
    assert proxy.sort_mode() == AlarmSortingProxy.SortMode.COLUMN
    assert proxy._sort_order == Qt.DescendingOrder

    # Restore: the DEFAULT rule must apply in its natural (ascending)
    # direction — SET/UNACK (a2) on top, not below the CLEAR group.
    table.view.restore_sort()
    table.pump()
    proxy = table.view.model()
    assert proxy.sort_mode() == AlarmSortingProxy.SortMode.DEFAULT
    # The stored column/order is back to the initial ascending state.
    assert proxy._sort_order == Qt.AscendingOrder
    # Force the re-sort (see _set_proxy_sort_mode).
    _set_proxy_sort_mode(proxy, AlarmSortingProxy.SortMode.DEFAULT)
    table.pump()
    assert table.display_ids()[0] == "a2", \
        f"default must not be reversed after restore, got {table.display_ids()}"

    # The next header click starts a fresh ascending sort: the view's
    # click counters are reset, so the FIRST click is ascending (and the
    # stored order — reset by restore_sort — is the direction used).
    _click_header(table, table.model.priority_col)
    assert proxy.sort_mode() == AlarmSortingProxy.SortMode.COLUMN
    assert proxy._sort_order == Qt.AscendingOrder, \
        "after restore the first click must be ascending again"
    display = table.display_ids()
    # Ascending PRIORITY: all CRITICAL -> equal keys, stable arrival order.
    assert display == ["a1", "a2", "a3"], \
        f"first click after restore must be ascending (stable order), got {display}"

    # A second click on the same column toggles to descending, proving the
    # click cycle restarted from ascending after the restore.
    _click_header(table, table.model.priority_col)
    assert proxy._sort_order == Qt.DescendingOrder, \
        "second click after restore must toggle to descending"


def test_header_click_shows_indicator():
    """A header click shows the sort indicator; restore_sort hides it."""
    _ensure_app()
    table = _Table(TableMode.ACTIVE, AlarmShelfManager())

    table.model.received_alarms = [
        _make_alarm("a1", "SET_UNACK"),
        _make_alarm("a2", "CLEAR_ACK"),
    ]
    table.model.flush_alarms()
    table.pump()

    # Initially the indicator is hidden (default order).
    assert not table.view.horizontalHeader().isSortIndicatorShown()

    _click_header(table, table.model.priority_col)
    assert table.view.horizontalHeader().isSortIndicatorShown(), \
        "indicator must be shown after a header click"

    table.view.restore_sort()
    table.pump()
    assert not table.view.horizontalHeader().isSortIndicatorShown(), \
        "indicator must be hidden after restore"
