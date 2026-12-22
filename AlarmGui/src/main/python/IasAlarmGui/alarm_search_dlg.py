"""
Non-modal dialog to search the alarm tables for a string.

The dialog has a RegExp checkbox, a search field, and Prev / Next
buttons. Enter (in the search field) or Next finds the next match;
Prev finds the previous match. Both wrap around. The matched row is
selected and scrolled into view, which also updates the details panel.

The dialog operates on the currently visible tab (Active or Shelved).
"""

import logging

from PySide6.QtWidgets import QDialog
from PySide6.QtCore import Qt, QItemSelectionModel
from PySide6.QtGui import QShortcut, QCloseEvent

from IasAlarmGui.ui_search_dlg import Ui_SearchDialog
from IasAlarmGui.alarm_search import search_alarms
from IasAlarmGui.AlarmTableModel import AlarmTableModel, TableMode
from IasAlarmGui.alarm_table_view import AlarmGuiTableView


class AlarmSearchDlg(QDialog, Ui_SearchDialog):
    """
    Non-modal dialog to search the alarm tables for a string
    (plain case-insensitive substring or regular expression).

    Enter / Next find the next match after the current selection;
    Prev finds the previous match. Both wrap around. The matched row
    is selected and scrolled into view.
    """

    def __init__(self, parent):
        """
        Constructor.

        Args:
            parent: the MainWindow (provides access to the views,
                    models, and the tab widget)
        """
        super().__init__(parent)
        self._main = parent
        self.logger = logging.getLogger(__name__)
        self.ui = Ui_SearchDialog()
        self.ui.setupUi(self)

        # Show the keyboard shortcut on the button text.
        # setAutoDefault(False) prevents Qt from activating a button when
        # Enter is pressed in the search field (returnPressed already
        # handles the forward search; without this, Qt would also click
        # the auto-default button — prev_btn — causing a spurious
        # backward search).
        self.ui.next_btn.setText("Next (F3)")
        self.ui.prev_btn.setText("Prev (Shift+F3)")
        self.ui.next_btn.setAutoDefault(False)
        self.ui.prev_btn.setAutoDefault(False)

        self.ui.search_str_le.returnPressed.connect(lambda: self._do_search(1))
        self.ui.next_btn.clicked.connect(lambda: self._do_search(1))
        self.ui.prev_btn.clicked.connect(lambda: self._do_search(-1))

        # F3 / Shift+F3 shortcuts. ApplicationShortcut context so they
        # work even when the table (not the dialog) has focus. They are
        # disabled when the dialog is hidden (see closeEvent).
        self._next_sc = QShortcut(
            Qt.Key.Key_F3, self,
            activated=lambda: self._do_search(1),
            context=Qt.ShortcutContext.ApplicationShortcut,
        )
        self._prev_sc = QShortcut(
            Qt.SHIFT | Qt.Key.Key_F3, self,
            activated=lambda: self._do_search(-1),
            context=Qt.ShortcutContext.ApplicationShortcut,
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        """
        Disable the F3 / Shift+F3 shortcuts when the dialog is hidden,
        so they do not trigger a search while the dialog is closed.

        Args:
            event: the close event
        """
        self._next_sc.setEnabled(False)
        self._prev_sc.setEnabled(False)
        super().closeEvent(event)

    def showEvent(self, event) -> None:
        """
        Re-enable the F3 / Shift+F3 shortcuts when the dialog is shown
        again (it is a non-modal dialog that can be opened and closed
        multiple times).

        Args:
            event: the show event
        """
        self._next_sc.setEnabled(True)
        self._prev_sc.setEnabled(True)
        super().showEvent(event)

    def _get_current_view_and_model(self) -> tuple[AlarmGuiTableView, AlarmTableModel]:
        """
        Return the (view, model) pair for the currently visible tab.

        Returns:
            a tuple (AlarmGuiTableView, AlarmTableModel) for the
            Active or Shelved tab, depending on which tab is showing
        """
        tab_index = self._main.ui.tabWidget.currentIndex()
        if tab_index == 0:
            return self._main.ui.alarmTable, self._main.active_table_model
        return self._main.ui.shelvedTable, self._main.shelved_table_model

    def _current_selection_row(self) -> int:
        """
        Return the proxy row of the currently selected row in the
        active view, or -1 if nothing is selected.

        Returns:
            the proxy row index, or -1
        """
        view, _ = self._get_current_view_and_model()
        sel = view.selectionModel()
        if sel is None:
            return -1
        indexes = sel.selectedRows()
        if not indexes:
            return -1
        return indexes[0].row()

    def _do_search(self, direction: int) -> None:
        """
        Run the search in the given direction, select and scroll to
        the match.

        The search starts from the row after (direction=1) or before
        (direction=-1) the current selection. If nothing is selected,
        the search starts from row 0 (forward) or the last row
        (backward).

        Args:
            direction: 1 for forward (Next / Enter), -1 for backward
                       (Prev)
        """
        search_string = self.ui.search_str_le.text()
        if not search_string:
            return

        use_regex = self.ui.regex_cb.isChecked()
        view, model = self._get_current_view_and_model()
        sel_row = self._current_selection_row()

        # start_row is exclusive: search begins at start_row + direction
        if direction == 1:
            start_row = sel_row if sel_row >= 0 else -1
        else:
            start_row = sel_row if sel_row >= 0 else 0

        result = search_alarms(
            model, view, search_string,
            start_row=start_row,
            direction=direction,
            use_regex=use_regex,
        )

        if result is not None:
            self._select_and_scroll(view, result)
        else:
            self.logger.debug(
                "Search for '%s' (regex=%s, dir=%s): no match",
                search_string, use_regex, direction)

    def _select_and_scroll(self, view: AlarmGuiTableView, row: int) -> None:
        """
        Select the given proxy row in the view and scroll to make it
        visible. The selection change triggers onTableSelectionChanged
        which updates the details panel.

        setCurrentIndex (rather than clearSelection + select) is used
        because it also updates the view's *current item*, from which
        keyboard navigation (arrow keys) starts. With clearSelection +
        select the current item would remain on the old row, so pressing
        Down after a search would move from the old row, not the match.

        Args:
            view: the AlarmGuiTableView to select in
            row: the proxy row to select
        """
        index = view.model().index(row, 0)
        view.selectionModel().setCurrentIndex(
            index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows
            | QItemSelectionModel.SelectionFlag.Current,
        )
        view.scrollTo(index)
