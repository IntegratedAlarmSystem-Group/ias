# This Python file uses the following encoding: utf-8

import threading, logging
from enum import Enum

from PySide6.QtCore import QAbstractTableModel, QTimer
from PySide6.QtCore import Qt, QModelIndex
from PySide6.QtWidgets import QTableView
from PySide6.QtGui import QColor, QIcon

from IasKafkaUtils.KafkaValueConsumer import IasValueListener
from IasBasicTypes.IasValue import IasValue
from IasBasicTypes.IasType import IASType
from IasBasicTypes.Priority import Priority
from IasBasicTypes.AlarmState import AlarmState
from IasBasicTypes.Alarm import Alarm
from IasBasicTypes.Validity import Validity

from IasCdb.Dao.IasioDao import IasioDao

from IasAlarmGui.AlarmShelfManager import AlarmShelfManager

class TableMode(Enum):
    ACTIVE = "active"
    SHELVED = "shelved"

class AlarmTableModel(QAbstractTableModel, IasValueListener):
    """
    The table model of active and shelved alarms

    Alarms are collected for 1 second then they are flushed in table
    to avoid refreshing too often.
    Flushing of alarms is done in flush_alarms that is run by a QTimer.
    """
    def __init__(self, view: QTableView, shelf_manager: AlarmShelfManager, mode: TableMode, iasios: dict[str, IasioDao] | None = None):
        """
        Constructor

        Args:
            view: The table view widget that displays the alarms
            shelf_manager: The shelf manager
            mode: The mode of the table model
            iasios: Optional mapping of IASIO id to IasioDao from the CDB.
                    When present the Identifier column uses the tag (or falls
                    back to the id) instead of the raw
        """
        super().__init__()

        self._logger = logging.getLogger(self.__class__.__name__)

        # The table view widget that display the alarms
        self.view = view

        # The shelf manager
        self.shelf_manager = shelf_manager

        # The mode of the table model
        self.table_mode = mode

        # Mapping of IASIO id to IasioDao for looking up display tags
        self.iasios: dict[str, IasioDao] | None = iasios

        # The proxy model (QSortFilterProxyModel) that fronts this model for
        # the view, or None if the view is bound directly. Set by the caller
        # once the proxy is constructed. Used to map view rows to source rows.
        self.proxy = None

        # The mutex to protect critical section
        self.lock = threading.RLock()

        # The alarms received from the BSDB but not yet added to the model
        # i.e. not yet displaied in the table
        self.received_alarms: list[IasValue] = []

        # Icons to show in table cells
        self.alarm_set_icon    = QIcon(":/icons/alarm_set.png")
        self.alarm_clear_icon  = QIcon(":/icons/alarm_clear.png")
        self.alarm_new_icon    = QIcon(":/icons/alarm_new.png")
        self.alarm_acked_icon  = QIcon(":/icons/tick.png")
        self.quality_good_icon = QIcon(":/icons/quality_good.png")
        self.quality_bad_icon  = QIcon(":/icons/quality_bad.png")

        # The alarms to display in the table
        # one alarm in one row
        #
        # The widget gets the value of the cells from this variable
        # in self.data
        self.alarms: list[IasValue] = []

        # The headers of the cols in the table
        # Use unicode chars for icons only cols. 
        # The headers of the cols no unicde would be "State", "Ack", "Validity", "Priority", "Identifier"
        self.header = [ "\u0021", "\u2713", "\u25C8", "\u2691", "Identifier" ]
        if self.table_mode == TableMode.SHELVED:
            self.header.append("Remaining")

        # Aliases for columns
        self.state_col       = 0
        self.ack_col         = 1
        self.validity_col    = 2
        self.priority_col    = 3
        self.identifier_col = 4
        self.shelve_time_col = 5

        # Pririty is given by bars
        self.priority_symbol = {
            Priority.LOW: "\u258D",
            Priority.MEDIUM: "\u258D\u258D",
            Priority.HIGH: "\u258D\u258D\u258D",
            Priority.CRITICAL: "\u258D\u258D\u258D\u258D",  
        }

        # Set to True when the GUI is paused i.e. the table must not be update
        # and the alarms saved in a temporary buffer until resumed
        self.paused = False

        # The temporary buffer to store alarms when paused
        self.paused_buffer: list[IasValue] = []

        # True if the model automatically removes cleared alarms the table
        self.autoremove_cleared=False

        # Start the timer to update the table
        
        self.timer = QTimer()
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.flush_alarms)
        self.timer.start()


    def display_tag(self, alarm: IasValue) -> str:
        """
        Return the CDB display tag for the alarm, or the raw IASIO id
        if no CDB entry is available.

        This is the same value shown in the Identifier column of the table.

        Args:
            alarm: the IasValue (alarm) to look up
        Returns:
            the display tag (CDB tag or raw id)
        """
        iasio = self.iasios.get(alarm.id) if self.iasios else None
        return iasio.get_tag_to_display() if iasio is not None else alarm.id

    def get_priority(self, ias_value: IasValue) -> Priority:
        """
        returns:
            The priority of the alarm
        """
        alarm=Alarm.fromString(ias_value.value)
        return alarm.priority

    def get_state(self, ias_value: IasValue) -> AlarmState:
        """
        returns:
            The priority of the alarm
        """
        alarm=Alarm.fromString(ias_value.value)
        return alarm.alarmState

    def headerData(self, section, orientation, role):
        if orientation != Qt.Horizontal:
            return None

        if role == Qt.ItemDataRole.DisplayRole and orientation==Qt.Orientation.Horizontal:
            return self.header[section]
        elif role == Qt.ToolTipRole:
            match section:
                case self.state_col:
                    return "Alarm state"
                case self.ack_col:
                    return "Acknowledgement state"
                case self.validity_col:
                    return "Quality"
                case self.priority_col:
                    return "Priority"
                case self.identifier_col:
                    return "Identifier"
                case self.shelve_time_col:
                    return "Remaining shelve time"

        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        # See below for the nested-list data structure.
        # .row() indexes into the outer list,
        # .column() indexes into the sub-list
        ias_value_in_row: IasValue = self.alarms[index.row()]
        alarmState: AlarmState = self.get_state(ias_value_in_row)
        validity: Validity = ias_value_in_row.iasValidity
        priority: Priority = self.get_priority(ias_value_in_row)

        if role == Qt.ItemDataRole.DisplayRole:
            if index.column() == self.state_col: # SET: set icon in DecorationRole
                return # "SET" if alarmState.is_set() else "UNSET"
            elif index.column()==self.ack_col: #ACK: set icon in DecorationRole
                return 
            elif index.column()==self.validity_col: # VALIDITY: set icon in DecorationRole
                return
            elif index.column()==self.priority_col: # PRIORITY
                return self.priority_symbol[priority]
            elif index.column()==self.identifier_col: # TAG/ID
                return self.display_tag(ias_value_in_row)
            else: # Remaining time for shelved mode
                    tot_seconds = self.shelf_manager.get_remaining_seconds(alarm_id=ias_value_in_row.id)
                    hours = tot_seconds // 3600
                    minutes = (tot_seconds % 3600) // 60
                    seconds = tot_seconds % 60
                    return f"{hours:02d}:{minutes:02d}:{seconds:02d}" 
        elif role == Qt.DecorationRole:
            if index.column()==self.state_col: # SET
                return self.alarm_set_icon if alarmState.is_set() else self.alarm_clear_icon
            elif index.column()==self.ack_col:
                return self.alarm_acked_icon if alarmState.is_acked() else self.alarm_new_icon
            elif index.column()==self.validity_col:
                return self.quality_good_icon if validity==Validity.RELIABLE else self.quality_bad_icon
        elif role == Qt.BackgroundRole:
            # Do not set background color when icon is shown
            if index.column()==self.state_col:
                return
            elif index.column()==self.ack_col:
                return
            elif index.column()==self.validity_col:
                return
            elif index.column()==self.priority_col:
                return
            # If the alarm is not set then colors do not depend on priority
            if not alarmState.is_set():
                if alarmState.is_acked():
                    # Acked and clear
                    return QColor.fromString('green')
                else:
                    # Clear but not yet acked
                    return QColor.fromString('darkseagreen')
            if priority == Priority.CRITICAL:
                return QColor.fromString('darkred')
            elif priority==Priority.HIGH:
                return QColor.fromString('red')
            elif priority==Priority.MEDIUM:
                return QColor.fromString('orange')
            elif priority==Priority.LOW:
                return QColor.fromString('yellow')
            else:
                return QColor('white')
        elif role == Qt.TextAlignmentRole:
            return Qt.AlignCenter
        elif role == Qt.ForegroundRole:
            return QColor.fromString('black')
        elif role == Qt.ToolTipRole:
            if index.column()==self.state_col: # SET
                return "SET" if alarmState.is_set() else "UNSET"
            if index.column()==self.ack_col: #ACK
                return "ACK" if alarmState.is_acked() else "UNACK"
            elif index.column()==self.validity_col: # VALIDITY
                return "GOOD" if validity==Validity.RELIABLE else "BAD"
            elif index.column()==self.priority_col: # PRIORITY
                return priority.name

    def rowCount(self, index):
        # The length of the outer list.
        return len(self.alarms)

    def columnCount(self, index):
        # The following takes the first sub-list, and returns
        # the length (only works if all rows are an equal length)
        return len(self.header)
        
    def iasValueFromBsdb(self, iasValue: IasValue):
        """
        Gets alarms from the BSDB and add them to the model
        """
        # Discard non alarms IasValues
        if not iasValue or iasValue.valueType!=IASType.ALARM:
            return
        alarm_shelved = self.shelf_manager.is_shelved(iasValue.id)
        if (alarm_shelved and self.table_mode == TableMode.ACTIVE) or \
           (not alarm_shelved and self.table_mode == TableMode.SHELVED):
           return
        # Add the alarm to the model
        with self.lock:
            if self.paused:
                self.add_received_alarm(iasValue, self.paused_buffer)
            else:
                self.add_received_alarm(iasValue, self.received_alarms)

    def add_received_alarm(self, alarm: IasValue, alarm_list: list[IasValue]) -> None:
        """
        Adds the alarm to the list, replacing an old alarm
        if it is already in the list.

        Depending on the passed list, this function adds the alarm to
        the alarm displayed by the view or to the list of alarms buffered when
        the view is paused

        Args:
            alarm: the alarm to add
            alarm_list: the list to add the alarm to
        """
        with self.lock:
            for index, ias_value in enumerate(alarm_list):
                if ias_value.id==alarm.id:
                    # alarm already in the list
                    alarm_list[index]=alarm
                    return
            alarm_list.append(alarm)

    def shelve(self, alarm_id: str):
        """
        Slot executed when the user shelves an alarm

        Remove the alarm from the table
        """
        self._logger.info("Shelving %s", alarm_id)
        self.remove_alarm_by_id(alarm_id=alarm_id)

    def unshelve(self, alarm_id: str):
        """
        Slot executed when the user or the time unshelve an alarm

        Remove the alarm from the table
        """
        self._logger.info("Unshelving %s", alarm_id)
        self.remove_alarm_by_id(alarm_id=alarm_id)

    def refresh_shelve_column(self):
        """
        Slot executed once per second when the shelf manager ticks.

        Emits dataChanged for the "Remaining" column so the view re-reads the
        decremented counter. The resulting signal also makes the sorting proxy
        re-evaluate the order (lowest remaining shelve time on top).
        """
        if self.table_mode == TableMode.SHELVED and self.alarms:
            with self.lock:
                top = self.createIndex(0, self.shelve_time_col)
                bottom = self.createIndex(len(self.alarms) - 1, self.shelve_time_col)
                self.dataChanged.emit(top, bottom)

    def setData(self,index, value, role=Qt.EditRole):
        if role==Qt.EditRole:
            if index.isValid() and 0 <= index.row() < len(self.alarms):
                self.dataChanged.emit(index,index)
                return True
        return False

    def get_index_of_alarm(self, alarm: IasValue) -> int:
        """
        Get and return the position of an alarm in the list.
        An alarm is in the list if the list contains an alarm with the
        same fullRunningID

        Args:
            alarm: the alarm to which we want to get the position in th elist
        Returns:
            the index of the alarm in the list or -1 if the alarm is not
            in the list
        """
        id = alarm.fullRunningId
        for index, ias_value in enumerate(self.alarms):
            if ias_value.fullRunningId==id:
                return index
        return -1

    def flush_alarms(self) -> None:
        """
        Flush the alarms received in the last period in self.alarms
        so that they are displayed in the table

        New alarms are appended (arrival order). This model does NOT sort its
        own list: the displayed order is produced by the QSortFilterProxyModel
        that fronts the view, which maps the rows by the mode-specific order
        (ACTIVE: SET before CLEAR; SHELVED: lowest remaining shelve time first).
        The list in self.alarms therefore always stays in the order the alarms
        were received.
        """
        self._logger.debug("Flushing alarms in table")
        with self.lock:
            for alarm in self.received_alarms:
                pos = self.get_index_of_alarm(alarm)
                if pos==-1:
                    # Alarm not already in the list: appended in arrival order
                    # (unless set and acked plus autoremove is set in the toolbar).
                    # The display order is the proxy's job, so we keep arrival order.
                    if not (self.autoremove_cleared and self.cleared_and_acked(alarm)):
                        self.beginInsertRows(QModelIndex(), len(self.alarms), len(self.alarms))
                        self.alarms.append(alarm)
                        self.endInsertRows()
                else:
                    # The alarm is already in the list so its state must be updated
                    # or removed if autoremove has been selected in the toolbar
                    # and the alarm is acked and clear
                    if self.autoremove_cleared and self.cleared_and_acked(alarm):
                        self.remove_rows([pos])
                    else:
                        self.alarms[pos]=alarm
                        self.setData(self.createIndex(pos, 0),alarm)
                        self.setData(self.createIndex(pos, 1),alarm)
                        self.setData(self.createIndex(pos, 2),alarm)
                        self.setData(self.createIndex(pos, 3),alarm)
                        self.setData(self.createIndex(pos, 4),alarm)
                        if self.table_mode == TableMode.SHELVED:
                            self.setData(self.createIndex(pos, 5), alarm)
            self.received_alarms.clear()
        self._logger.debug("Alarms flushed in the table")
        # Note: the shelved "Remaining" column is refreshed by
        # refresh_shelve_column, driven by the shelf manager's per-second tick
        # (see iasAlarmGui wiring), not here.

    def pause(self, enable: bool) -> None:
        """
        Pause resume the update of the table

        Args:
            enable: if True pause the update otherwise resume
        """
        with self.lock:
            self.paused=enable
            if not self.paused:
                for alarm in self.paused_buffer:
                    self.add_received_alarm(alarm, self.received_alarms)
                self.paused_buffer = []

    def cleared_and_acked(self, alarm: IasValue)-> bool:
        """
        Check if the alarm is cleared and acked.
        Cleared and acked alarms must be removed from the table
        if the auto-remove has been enabled in the tool bar
        Args:
            alarm the alarm whose state must be checked
        Returns:
            True if the alarm is acked and clear, False otherwise
        """
        state=self.get_state(alarm)
        return state.is_acked() and not state.is_set()

    def remove_cleared(self, enable: bool)-> None:
        """
        Set the property to auto remove cleared alarms
        Args:
            enable: if True auto-remove of cleared alarms is enabled
                    otherwise is disabled
        """
        with self.lock:
            self.autoremove_cleared=enable
            # index of the rows o remove
            rowsToRemove=[]
            if enable:
                for index, ias_value in enumerate(self.alarms):
                    if self.cleared_and_acked(ias_value):
                        rowsToRemove.insert(0,index)
                self.remove_rows(rowsToRemove)

    def remove_rows(self, rows: list[int])->None:
        """
        Removes the rows from the table
        Args:
            rows: the rows to remove
        """
        # Ensure the rows is a list ordered from highest index to lowest index
        rows.sort(reverse=True)
        for row in rows:
            index = QModelIndex()
            self.beginRemoveRows(index, row, row)
            del self.alarms[row]
            self.endRemoveRows()

    def remove_alarm_by_id(self, alarm_id: str) -> None:
        """
        Remove an alarm from the table by its ID.
        Does nothing if the alarm is not found.
        """
        with self.lock:
            self.paused_buffer = [alarm for alarm in self.paused_buffer if alarm.id != alarm_id]
            self.received_alarms = [alarm for alarm in self.received_alarms if alarm.id != alarm_id]
            for i, ias_value in enumerate(self.alarms):
                if ias_value.id == alarm_id:
                    self.beginRemoveRows(QModelIndex(), i, i)
                    del self.alarms[i]
                    self.endRemoveRows()
                    return

    def get_row_content(self, index: int)->IasValue:
        with self.lock:
            return self.alarms[index]

    def alarm_at_row(self, index) -> IasValue:
        """
        Return the alarm displayed at the given (view) index.

        The index is normally a *proxy* index obtained from the view (the view
        is bound to a pass-through proxy). It is mapped to the source (model)
        index so the right row is addressed; when no proxy is bound the index
        is already a source index and is used as-is.

        Args:
            index: the QModelIndex from the view (a proxy index if a proxy is
                   bound, otherwise a source index)
        Returns:
            the IasValue in that row, or None if the index is invalid or
            out of range
        """
        if self.proxy is not None and index.isValid():
            source_index = self.proxy.mapToSource(index)
            if source_index.isValid():
                index = source_index
        row = index.row()
        with self.lock:
            if 0 <= row < len(self.alarms):
                return self.alarms[row]
        return None

    def get_active_alarms(self):
        """
        Return the number of active (set) alarms i.e. the number of the alarms
               that are SET_ACK ad SET_UNACK                
        """
        with self.lock:
            return sum(
                self.get_state(alarm).is_set()
                for alarm in self.alarms
            )
