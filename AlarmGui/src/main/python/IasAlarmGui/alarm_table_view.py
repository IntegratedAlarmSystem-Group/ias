import logging

from PySide6.QtWidgets import QTableView, QHeaderView
from PySide6.QtCore import Qt, QSortFilterProxyModel, QModelIndex, Signal

from IasAlarmGui.AlarmTableModel import AlarmTableModel, TableMode
from IasBasicTypes.IasValue import IasValue
from IasBasicTypes.Priority import Priority
from IasBasicTypes.Validity import Validity

class AlarmGuiTableView(QTableView):
    """"
    The QTableView subclass to handle the right and left click on the table rows
    for the active and shelved alarm tables.

    Sorting: the table starts with the DEFAULT order (the proxy's
    AlarmSortingProxy.SortMode.DEFAULT: state/ack/priority groups for the
    active table, lowest remaining shelve time for the shelved one). When the
    user clicks a column header the table switches to sorting by that column
    (AlarmSortingProxy.SortMode.COLUMN, ascending on the first click and
    toggling direction on repeated clicks of the same header). Calling
    restore_sort() (e.g. from the View > Restore table sort menu item) puts
    the table back to the default order.
    """

    # Emitted when the user changes the sort by clicking a column header.
    # The main window listens to keep both tables in the same user-chosen
    # column sort (a header click on one table applies to the other too).
    sort_changed = Signal(int, bool)  # (column, ascending)

    def __init__(self, parent, events_listener, mode: TableMode):
        super().__init__(parent)
        self.events_listener = events_listener
        if not self.events_listener:
            raise ValueError("The events_listener must not be None")

        self.logger = logging.getLogger(__name__)
        self.mode = mode
        # True while the user has not clicked a header: the table is ordered
        # by the proxy's DEFAULT rule; a header click switches it to the
        # COLUMN rule.
        self._default_sort = True
        # Per-column click counter for tracking the sort direction (see
        # _on_header_section_clicked). Reset on restore_sort().
        self._click_counts: dict[int, int] = {}

        self.setSelectionBehavior(QTableView.SelectRows)
        self.setSelectionMode(QTableView.SingleSelection)
        # The view's model is a QSortFilterProxyModel; let the view sort the
        # rows (the proxy's lessThan defines the order: SET/UNACK, SET/ACK,
        # CLEAR/UNACK, CLEAR/ACK for the active table, lowest remaining shelve
        # time first for the shelved one, until the user clicks a header).
        self.setSortingEnabled(True)
        # The sort indicator is hidden while the DEFAULT order is in effect
        # (no single column defines the order; showing it would misleadingly
        # imply the table is sorted by that column, e.g. "state"). It is shown
        # from the moment the user clicks a header (see setModel).
        self.horizontalHeader().setSortIndicatorShown(False)

    def setModel(self, model):
        super().setModel(model)
        # Start the sort once the (sorting) proxy model is attached. With
        # setSortingEnabled(True) the proxy only actually orders the rows once
        # a sort column has been set; sortByColumn(0) is only the trigger that
        # activates the proxy's lessThan for the whole table (it does not sort
        # by the State column). setDynamicSortFilter keeps the order current
        # after. Call QTableView.sortByColumn directly (bypassing our
        # override) so the initial sort does NOT switch the proxy to COLUMN
        # mode — that only happens on a user header click.
        if isinstance(model, QSortFilterProxyModel):
            QTableView.sortByColumn(self, 0, Qt.AscendingOrder)
            # From the moment the user clicks a header, the indicator shows
            # which column the table is sorted by (and its direction).
            if isinstance(model, AlarmSortingProxy):
                model.sortModeChanged.connect(self._on_proxy_sort_mode_changed)
        # reconnect selectionChanged every time model changes
        if self.selectionModel():
            self.selectionModel().selectionChanged.connect(
                self.onTableSelectionChanged)

        # Detect user header clicks via the header's sectionClicked signal.
        # The QTableView C++ machinery does NOT automatically call
        # sortByColumn on a header click when setSortingEnabled(True) is set
        # (at least not in this PySide6 version), so we handle the click
        # ourselves: _on_header_section_clicked computes the direction
        # (ascending on the first click of a column, toggling on repeated
        # clicks) and calls sortByColumn, which in our override switches the
        # proxy to the COLUMN sort mode.
        self.horizontalHeader().sectionClicked.connect(
            self._on_header_section_clicked)

        self.setup_columns()

    def _on_proxy_sort_mode_changed(self) -> None:
        """
        Slot for the proxy's sortModeChanged signal: show the sort indicator
        while the user-chosen column sort is in effect, hide it while the
        DEFAULT order is in effect.
        """
        proxy = self.model()
        self.horizontalHeader().setSortIndicatorShown(
            isinstance(proxy, AlarmSortingProxy)
            and proxy.sort_mode() == AlarmSortingProxy.SortMode.COLUMN)

    def _set_proxy_sort_mode(self, sort_mode: "AlarmSortingProxy.SortMode") -> None:
        """
        Switch the proxy to the given sort mode, re-sorting the table so the
        new order is applied immediately.

        Args:
            sort_mode: the AlarmSortingProxy.SortMode to switch to
        """
        proxy = self.model()
        if isinstance(proxy, AlarmSortingProxy) and proxy.sort_mode() != sort_mode:
            proxy.set_sort_mode(sort_mode)

    def _on_header_section_clicked(self, column: int) -> None:
        """
        Slot for the header's sectionClicked signal: the user clicked a column
        header. Compute the sort direction (ascending on the first click of a
        column, toggling on repeated clicks of the same column) and call
        sortByColumn, which in our override switches the proxy to the COLUMN
        sort mode.

        The direction is tracked per column in _click_counts (a dict mapping
        column -> number of clicks). The header's indicator cannot be used
        because it is hidden while the DEFAULT order is in effect.

        Args:
            column: the header column the user clicked
        """
        if not hasattr(self, "_click_counts"):
            self._click_counts = {}
        count = self._click_counts.get(column, 0)
        self._click_counts[column] = count + 1
        # If the user clicks a *different* column, reset all counters (a new
        # sort cycle starts). If the same column is clicked again, toggle.
        if count == 0:
            # First click on this column: check if any other column has been
            # clicked before (a previous sort cycle). If so, reset counters.
            other_counts = {c: n for c, n in self._click_counts.items()
                            if c != column and n > 0}
            if other_counts:
                self._click_counts = {column: 1}
            order = Qt.SortOrder.AscendingOrder
        else:
            order = (Qt.SortOrder.DescendingOrder if count % 2 == 1
                     else Qt.SortOrder.AscendingOrder)
        self.sortByColumn(column, order)

    def sortByColumn(self, column: int, order: "Qt.SortOrder") -> None:
        """
        Override to detect user clicks on a column header and to switch the
        proxy to the COLUMN sort mode, and to notify the main window so the
        other table can follow.

        User header clicks are routed here via _on_header_section_clicked
        (the header's sectionClicked signal). The programmatic initial sort in
        setModel() calls QTableView.sortByColumn directly (bypassing this
        override), so only genuine user clicks reach this method while
        _default_sort is True.
        """
        super().sortByColumn(column, order)
        direction = "ascending" if order == Qt.AscendingOrder else "descending"
        proxy = self.model()
        if isinstance(proxy, AlarmSortingProxy):
            proxy.set_sort_column(column, order)
        if self._default_sort:
            self.logger.debug(
                "User clicked header of column %s (%s) on the %s table: "
                "switching from the default sort to column sort",
                column, direction, self.mode.value)
            self._default_sort = False
            self._set_proxy_sort_mode(AlarmSortingProxy.SortMode.COLUMN)
            self.sort_changed.emit(column, order == Qt.AscendingOrder)
        else:
            self.logger.debug(
                "User clicked header of column %s (%s) on the %s table",
                column, direction, self.mode.value)

    def restore_sort(self) -> None:
        """
        Restore the DEFAULT sort order (undoes a user-chosen column sort).

        The indicator is hidden and the proxy re-sorts with the default rule,
        so the table is re-ordered immediately. The per-column click counters
        are reset so the next header click starts a fresh ascending sort.

        The proxy's stored column and order are also reset to the initial
        state (column 0, ascending) BEFORE the switch to DEFAULT mode:
        set_sort_mode() re-sorts with the stored order, so leaving a
        DescendingOrder behind (e.g. after an odd number of header clicks)
        would apply the default comparator in the reversed direction.
        """
        self.logger.debug(
            "Restoring the default sort order on the %s table", self.mode.value)
        self._default_sort = True
        self._click_counts = {}
        proxy = self.model()
        if isinstance(proxy, AlarmSortingProxy):
            proxy.set_sort_column(0, Qt.AscendingOrder)
        self._set_proxy_sort_mode(AlarmSortingProxy.SortMode.DEFAULT)
        self.horizontalHeader().setSortIndicatorShown(False)

    def mousePressEvent(self, event):
        index = self.indexAt(event.position().toPoint())

        if index.isValid():
            if event.button() == Qt.LeftButton:
                self.events_listener.onLeftClick(index, self.mode)

            elif event.button() == Qt.RightButton:
                self.events_listener.onRightClick(index, self.mode)

        super().mousePressEvent(event)

    def onTableSelectionChanged(self, selected, deselected):
        self.events_listener.onTableSelectionChanged( selected, deselected, self.mode)

    def setup_columns(self):
        """
        Setup the sizes of the columns
        """
        header = self.horizontalHeader()
        self.horizontalHeader().setStretchLastSection(False)

        header.setSectionResizeMode(0, QHeaderView.Fixed) # STATE
        header.setSectionResizeMode(1, QHeaderView.Fixed) # ACK
        header.setSectionResizeMode(2, QHeaderView.Fixed) # VALIDITY
        header.setSectionResizeMode(3, QHeaderView.Fixed) # PRIORITY
        header.setSectionResizeMode(4, QHeaderView.Stretch) # ID

        self.setColumnWidth(0, 24)
        self.setColumnWidth(1, 24)
        self.setColumnWidth(2, 24)
        self.setColumnWidth(3, 60)


class AlarmSortingProxy(QSortFilterProxyModel):
    """
    Sorting proxy for the alarm tables.

    The source model keeps its alarms in arrival order and does no sorting of
    its own. This proxy produces the displayed order by overriding lessThan,
    which is used to sort the proxy->source row mapping. It has two mutually
    exclusive sort modes (see SortMode):

    - DEFAULT: the built-in order of each table:
      * ACTIVE table:  top to bottom: SET/UNACK, SET/ACK, CLEAR/UNACK,
        CLEAR/ACK; within each of the four groups, by priority:
        CRITICAL, HIGH, MEDIUM, LOW.
      * SHELVED table: alarms with the lowest remaining shelve time on top.
    - COLUMN: sort by the column the user clicked in the header (the view's
      sort indicator column), with the indicator's direction (ascending =
      "worst" / most severe first, as defined per column; descending reverses
      it). The per-column rules are in _column_key.

    The view enables sorting (setSortingEnabled) and, once the proxy is set as
    its model, a single sortByColumn starts the sort; setDynamicSortFilter then
    keeps the order current on every model change (state updates, or the shelved
    "Remaining" column being refreshed each second).

    In DEFAULT mode the order is driven entirely by _key: lessThan returns
    `_key(left) < _key(right)`, i.e. rows are sorted by the natural ascending
    order of the integer key (smaller key = top row). To change the default
    sorting, only _key needs to change:
      - reverse an order by inverting the key (e.g. `-remaining` for "highest
        remaining on top", or remap the ACTIVE ranks);
      - for a multi-level sort, return a tuple (e.g. `(is_set_flag, -priority)`)
         which Python compares element-wise;
      - equal keys keep their current (stable) order.
    """

    class SortMode:
        """
        The two mutually exclusive sort modes of the proxy.

        Plain constants (not an enum) so they can be used without imports in
        the view.
        """
        DEFAULT = "default"  # the built-in per-table order (see class docstring)
        COLUMN = "column"    # sort by the user-clicked header column

    # Emitted when the sort mode changes (the view uses it to show/hide the
    # sort indicator).
    sortModeChanged = Signal()

    def __init__(self, mode: TableMode, parent=None):
        """
        Args:
            mode: the table mode (ACTIVE or SHELVED) selecting the sort rule
            parent: the parent QObject
        """
        super().__init__(parent)
        self._mode = mode
        self._sort_mode: str = self.SortMode.DEFAULT
        # The column and order of the user-chosen column sort. Set by the view
        # via set_sort_column() when the user clicks a header. The proxy's
        # parent() is the MainWindow (not the view), so the indicator column
        # cannot be read from parent(); it is stored here instead.
        self._sort_column: int = 0
        self._sort_order: "Qt.SortOrder" = Qt.AscendingOrder
        # Re-sort automatically whenever the source model emits dataChanged.
        self.setDynamicSortFilter(True)

    def sort_mode(self) -> str:
        """
        Returns:
            The current sort mode (SortMode.DEFAULT or SortMode.COLUMN)
        """
        return self._sort_mode

    def set_sort_column(self, column: int, order: "Qt.SortOrder") -> None:
        """
        Store the column and direction of the user-chosen column sort.

        Called by the view (AlarmGuiTableView.sortByColumn) before switching
        the proxy to the COLUMN sort mode.

        Args:
            column: the header column the user clicked
            order: Qt.AscendingOrder or Qt.DescendingOrder
        """
        self._sort_column = column
        self._sort_order = order

    def set_sort_mode(self, sort_mode: str) -> None:
        """
        Switch the sort mode, re-sorting the rows so the new order is applied
        immediately.

        Args:
            sort_mode: the SortMode to switch to
        """
        if sort_mode == self._sort_mode:
            return
        self._sort_mode = sort_mode
        self.sortModeChanged.emit()
        # invalidate() forces the proxy to re-compute lessThan for all
        # pairs; sort() then applies the new order. Without invalidate()
        # the proxy may consider the existing row mapping up-to-date and
        # skip the re-sort (the lessThan rule has changed but the proxy
        # does not know it).
        self.invalidate()
        self.sort(self._sort_column, self._sort_order)

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        """
        Compare two source rows to decide their order in the view.

        The proxy calls this with *source* indices (the source model is in
        arrival order and unsorted), so the proxy->source row mapping is what
        gets sorted. Returns True if the left row must appear above the right
        row.

        In DEFAULT mode the comparison is the per-table default rule (_key);
        in COLUMN mode it is the value of the user-clicked header column
        (_column_key), ordered so the "worst" / most severe value comes first
        (ascending indicator).

        Args:
            left: the source index of the left row
            right: the source index of the right row
        Returns:
            True if the left row sorts above the right row
        """
        if self._sort_mode == self.SortMode.COLUMN:
            return self._column_key(left) < self._column_key(right)
        return self._key(left) < self._key(right)

    def _column_key(self, source_index: QModelIndex) -> object:
        """
        Sort key for a source row when the table is in COLUMN mode (the user
        clicked a header).

        The key is compared ascending, so the "worst" / most severe value gets
        the smallest key (it appears on top while the indicator is ascending).
        Equal keys keep the stable (arrival) order.

        Column keys (the column number is the indicator column of the view):
          0 (STATE):     SET before CLEAR
          1 (ACK):       UNACK before ACK
          2 (VALIDITY):  BAD (unreliable) before GOOD (reliable)
          3 (PRIORITY):  CRITICAL, HIGH, MEDIUM, LOW (as in the default sort)
          4 (IDENTIFIER): the displayed tag/id, case-insensitive, alphabetical
          5 (REMAINING): the remaining shelve seconds (shelved table only)

        Args:
            source_index: the source index of the row
        Returns:
            the (comparable) sort key of the row for the sorted column
        """
        column = self._sort_column
        model = self.sourceModel()
        alarm = model.alarms[source_index.row()]
        match column:
            case model.state_col:
                return 0 if model.get_state(alarm).is_set() else 1
            case model.ack_col:
                return 0 if not model.get_state(alarm).is_acked() else 1
            case model.validity_col:
                return 0 if alarm.iasValidity == Validity.RELIABLE else 1
            case model.priority_col:
                return self._PRIORITY_RANK[model.get_priority(alarm)]
            case model.identifier_col:
                iasio = model.iasios.get(alarm.id) if model.iasios else None
                tag = iasio.get_tag_to_display() if iasio is not None else alarm.id
                return str(tag).lower()
            case model.shelve_time_col:
                return model.shelf_manager.get_remaining_seconds(alarm.id)
            case _:
                # Unknown column (should not happen): keep the stable order.
                return 0

    def _key(self, source_index: QModelIndex) -> int:
        """
        Sort key for a source row.

        The displayed order is the natural ascending order of this value
        (smaller key = top row). To change the sorting, change what this method
        returns (see the class docstring for direction and multi-level examples).

        ACTIVE: delegates to _default_active_key — ranks 0-11 giving top to
        bottom: SET/UNACK, SET/ACK, CLEAR/UNACK, CLEAR/ACK, and within each
        group by priority CRITICAL, HIGH, MEDIUM, LOW.
        SHELVED: the remaining shelve seconds (lowest on top).
        """
        model = self.sourceModel()
        alarm = model.alarms[source_index.row()]
        if self._mode == TableMode.SHELVED:
            return model.shelf_manager.get_remaining_seconds(alarm.id)
        return self._default_active_key(model, alarm)

    # Priority order within a state/ack group: CRITICAL, HIGH, MEDIUM, LOW.
    # The Priority value (LOW=0, MEDIUM=1, HIGH=2, CRITICAL=3) is inverted so
    # that CRITICAL (the most severe) sorts first (smallest rank).
    _PRIORITY_RANK = {
        Priority.CRITICAL: 0,
        Priority.HIGH: 1,
        Priority.MEDIUM: 2,
        Priority.LOW: 3,
    }

    @classmethod
    def _default_active_key(cls, model, alarm: IasValue) -> int:
        """
        Default sort key for a row of the ACTIVE table.

        _key delegates to this method so the default ordering can be changed in
        one place (and so a user-selectable ordering can be added later by
        branching in _key without touching the delegating code).

        Top to bottom, flat rank 0-15:
          SET/UNACK:  CRITICAL=0, HIGH=1, MEDIUM=2, LOW=3
          SET/ACK:    CRITICAL=4, HIGH=5, MEDIUM=6, LOW=7
          CLEAR/UNACK: CRITICAL=8, HIGH=9, MEDIUM=10, LOW=11
          CLEAR/ACK:   CRITICAL=12, HIGH=13, MEDIUM=14, LOW=15

        Returns:
            the rank of the (state, ack, priority) combination, compared ascending
        """
        state = model.get_state(alarm)
        state_rank = 0 if state.is_set() else 2
        state_rank += 0 if not state.is_acked() else 1
        return (state_rank * 4) + cls._PRIORITY_RANK[model.get_priority(alarm)]
