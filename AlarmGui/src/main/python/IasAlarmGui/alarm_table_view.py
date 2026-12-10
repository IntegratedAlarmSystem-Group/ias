from PySide6.QtWidgets import QTableView, QHeaderView
from PySide6.QtCore import Qt, QSortFilterProxyModel, QModelIndex

from IasAlarmGui.AlarmTableModel import TableMode
from IasBasicTypes.IasValue import IasValue
from IasBasicTypes.Priority import Priority

class AlarmGuiTableView(QTableView):
    """"
    The QTableView subclass to handle the right and left click on the table rows
    for the active and shelved alarm tables.
    """

    def __init__(self, parent, events_listener, mode: TableMode):
        super().__init__(parent)
        self.events_listener = events_listener
        if not self.events_listener:
            raise ValueError("The events_listener must not be None")

        self.mode = mode

        self.setSelectionBehavior(QTableView.SelectRows)
        self.setSelectionMode(QTableView.SingleSelection)
        # The view's model is a QSortFilterProxyModel; let the view sort the
        # rows (the proxy's lessThan defines the order: SET/UNACK, SET/ACK,
        # CLEAR/UNACK, CLEAR/ACK for the active table, lowest remaining shelve
        # time first for the shelved one).
        self.setSortingEnabled(True)
        # The order is defined by the proxy's lessThan, not by any single
        # column, so do not show a per-column sort indicator (it would
        # misleadingly imply the table is sorted by that column, e.g. "state").
        self.horizontalHeader().setSortIndicatorShown(False)

    def setModel(self, model):
        super().setModel(model)
        # Start the sort once the (sorting) proxy model is attached. With
        # setSortingEnabled(True) the proxy only actually orders the rows once
        # a sort column has been set; sortByColumn(0) is only the trigger that
        # activates the proxy's lessThan for the whole table (it does not sort
        # by the State column). setDynamicSortFilter keeps the order current
        # after.
        if isinstance(model, QSortFilterProxyModel):
            self.sortByColumn(0, Qt.AscendingOrder)
        # reconnect selectionChanged every time model changes
        if self.selectionModel():
            self.selectionModel().selectionChanged.connect(
                self.onTableSelectionChanged)

        self.setup_columns()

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
    Minimal sorting proxy for the alarm tables.

    The source model keeps its alarms in arrival order and does no sorting of
    its own. This proxy produces the displayed order by overriding lessThan,
    which is used to sort the proxy->source row mapping:

    - ACTIVE table:  top to bottom: SET/UNACK, SET/ACK, CLEAR/UNACK, CLEAR/ACK;
      within each of the four groups, by priority: CRITICAL, HIGH, MEDIUM, LOW.
    - SHELVED table: alarms with the lowest remaining shelve time on top.

    The view enables sorting (setSortingEnabled) and, once the proxy is set as
    its model, a single sortByColumn starts the sort; setDynamicSortFilter then
    keeps the order current on every model change (state updates, or the shelved
    "Remaining" column being refreshed each second).

    The order is driven entirely by _key: lessThan returns
    `_key(left) < _key(right)`, i.e. rows are sorted by the natural ascending
    order of the integer key (smaller key = top row). To change the sorting,
    only _key needs to change:
      - reverse an order by inverting the key (e.g. `-remaining` for "highest
        remaining on top", or remap the ACTIVE ranks);
      - for a multi-level sort, return a tuple (e.g. `(is_set_flag, -priority)`)
         which Python compares element-wise;
      - equal keys keep their current (stable) order.
    """

    def __init__(self, mode: TableMode, parent=None):
        """
        Args:
            mode: the table mode (ACTIVE or SHELVED) selecting the sort rule
            parent: the parent QObject
        """
        super().__init__(parent)
        self._mode = mode
        # Re-sort automatically whenever the source model emits dataChanged.
        self.setDynamicSortFilter(True)

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        """
        Compare two source rows to decide their order in the view.

        The proxy calls this with *source* indices (the source model is in
        arrival order and unsorted), so the proxy->source row mapping is what
        gets sorted. Returns True if the left row must appear above the right
        row.

        Args:
            left: the source index of the left row
            right: the source index of the right row
        Returns:
            True if the left row sorts above the right row
        """
        return self._key(left) < self._key(right)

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
