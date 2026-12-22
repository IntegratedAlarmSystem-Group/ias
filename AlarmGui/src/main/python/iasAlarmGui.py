#! /usr/bin/env python3
import sys, string, random, threading, typing, logging, socket
from threading import Lock, Event

from PySide6.QtCore import Slot, QCommandLineOption, QCommandLineParser, QTimer, Signal, Qt
from PySide6.QtWidgets import QApplication, QMainWindow, QLabel,  QMenu, QDialog, QProgressDialog
from PySide6.QtGui import QPixmap, QCursor, QCloseEvent

from IasKafkaUtils.KafkaValueConsumer import KafkaValueConsumer, IasValueListener
from IasKafkaUtils.IaskafkaHelper import IasKafkaHelper

from IasCmdReply.IasCommandSender import IasCommandSender

from IasBasicTypes.IasValue import IasValue
from IasBasicTypes.Identifier import Identifier
from IasBasicTypes.IdentifierType import IdentifierType
from IasBasicTypes.Alarm import Alarm
from IasBasicTypes.IasType import IASType

from IasExtras.AlarmAck import AlarmAck
from IasTools.DefaultPaths import DefaultPaths
from IasLogging.log import Log
from IasHeartbeat.HbEngine import HbEngine
from IasHeartbeat.HbKafkaProducer import HbKafkaProducer
from IasHeartbeat.Heartbeat import Heartbeat
from IasHeartbeat.HeartbeatProducerType import HeartbeatProducerType
from IasHeartbeat.HeartbeatStatus import HeartbeatStatus
from IasHeartbeat.HeartbeatHelper import get_hb_frequency, HB_FREQUENCY_DEFAULT

from IasAlarmGui.ui_alarm_gui import Ui_AlarmGui
from IasAlarmGui.AlarmTableModel import AlarmTableModel, TableMode
from IasAlarmGui.connect_to_ias_dlg import ConnectToIasDlg
from IasAlarmGui.about_dlg import AboutDlg
from IasAlarmGui.AlarmDetailsHelper import AlarmDetailsHelper
from IasAlarmGui.AlarmShelfManager import AlarmShelfManager
from IasAlarmGui.alarm_ack_dlg import AckAlarmDlg
from IasAlarmGui.alarm_shelve_dlg import AlarmShelveDlg
from IasAlarmGui.alarm_table_view import AlarmGuiTableView, AlarmSortingProxy
from IasAlarmGui.alarm_search_dlg import AlarmSearchDlg

from IasCdb.CdbReader import CdbReader
from IasCdb.Dao.IasioDao import IasioDao

class MainWindow(QMainWindow, Ui_AlarmGui, IasValueListener):
    # Signal to update the UI from other threads
    signal_update_connected_ui = Signal(bool)
    signal_disconnected = Signal()

    def __init__(self, bsdb_url: str|None, hb_frequency: int, jCdb: str|None, parent=None):
        """
        Constructor

        Params:
            bsdb_url: The URL of the kafka brokers in format server:port, server:port...
                      or None if not available
            hb_frequency: Heartbeat frequency in seconds (>0 to enable heartbeat, 0 to disable)
            jCdb: Parent folder of the IAS CDB (or None)
        """
        super().__init__(parent)
        self.ui = Ui_AlarmGui()
        self.ui.setupUi(self)
        self.bsdb_url = bsdb_url
        self.hb_frequency = hb_frequency
        self.jCdb = jCdb
        self.hb_engine: HbEngine | None = None
        self.hb_producer: HbKafkaProducer | None = None

        # The logger
        self.logger = logging.getLogger(self.__class__.__name__)

        # Protect critical sections
        self._lock = Lock()

        # Replace the default alarm table with the AlarmGuiTableView to handle the clicks
        splitter = self.ui.active_splitter # The splitter contans the alarmTable in the left side
        old_active_table_view = self.ui.alarmTable
        active_table_view = AlarmGuiTableView(splitter, self, TableMode.ACTIVE)
        i = splitter.indexOf(old_active_table_view)
        splitter.insertWidget(i, active_table_view)
        self.ui.alarmTable = active_table_view
        old_active_table_view.setParent(None)
        old_active_table_view.deleteLater()

        self.alarm_shelve_manager = AlarmShelfManager()

        self.iasios = self._build_iasio_lookup()

        self.active_alarm_details = AlarmDetailsHelper(self.ui.alarmDetailsTE, self.iasios)
        self.shelved_alarm_details = AlarmDetailsHelper(self.ui.shelvedDetailsTE, self.iasios)

        # Buttons in the active details panel:
        # - "Ack" opens the same AckAlarmDlg the same "Acknowledge" popup menu item
        #   opens, for the alarm currently shown in the details panel.
        # - "Clear" empties the active details editor
        
        # The "Ack" button is enabled only when the alarm displayed in the
        # details panel is UNACK (see _update_ack_btn_state, called from
        # fill_details); start disabled since no alarm is shown yet.
        self.ui.ack_btn.setEnabled(False)
        self.ui.ack_btn.clicked.connect(self.on_ack_btn_clicked)
        
        # The "Clear" button is enabled only when the details editor is not
        # empty (see _update_clear_btn_state); it is kept in sync with the
        # editor's textChanged signal and starts disabled since the editor
        # starts empty.
        self.ui.clear_btn.setEnabled(False)
        self.ui.alarmDetailsTE.textChanged.connect(self._update_clear_btn_state)
        self.ui.clear_btn.clicked.connect(self.active_alarm_details.clear_details)

        self.active_table_model = AlarmTableModel(self.ui.alarmTable, self.alarm_shelve_manager, TableMode.ACTIVE, self.iasios)
        # The view is bound to a sorting proxy, not the model directly. The
        # model keeps alarms in arrival order; the proxy produces the displayed
        # order (SET/UNACK, SET/ACK, CLEAR/UNACK, CLEAR/ACK for the active
        # table) by sorting its row mapping.
        self.active_table_proxy = AlarmSortingProxy(TableMode.ACTIVE, self)
        self.active_table_proxy.setSourceModel(self.active_table_model)
        self.active_table_model.proxy = self.active_table_proxy
        self.ui.alarmTable.setModel(self.active_table_proxy)
        self.ui.alarmTable.horizontalHeader().setStretchLastSection(True)

        # Replace the default alarm table with the AlarmGuiTableView to handle the clicks
        splitter = self.ui.shelved_splitter # The splitter contans the alarmTable in the left side
        old_shelved_table_view = self.ui.shelvedTable
        shelved_table_view = AlarmGuiTableView(splitter, self, TableMode.SHELVED)
        i = splitter.indexOf(old_shelved_table_view)
        splitter.insertWidget(i, shelved_table_view)
        self.ui.shelvedTable = shelved_table_view
        old_shelved_table_view.setParent(None)
        old_shelved_table_view.deleteLater()

        self.shelved_table_model = AlarmTableModel(self.ui.shelvedTable, self.alarm_shelve_manager, TableMode.SHELVED, self.iasios)
        # The view is bound to a sorting proxy, not the model directly. The
        # model keeps alarms in arrival order; the proxy orders them by the
        # lowest remaining shelve time on top.
        self.shelved_table_proxy = AlarmSortingProxy(TableMode.SHELVED, self)
        self.shelved_table_proxy.setSourceModel(self.shelved_table_model)
        self.shelved_table_model.proxy = self.shelved_table_proxy
        self.ui.shelvedTable.setModel(self.shelved_table_proxy)
        self.ui.shelvedTable.horizontalHeader().setStretchLastSection(True)

        # A header click on one table applies the same column sort to the
        # other table (the two tables stay in sync). Each view's sortByColumn
        # override emits sort_changed with the clicked column and direction;
        # applying it to the other table goes through its sortByColumn, which
        # switches that proxy to the COLUMN sort mode (a second emit is
        # suppressed because that table has left the DEFAULT mode).
        self.ui.alarmTable.sort_changed.connect(self._apply_table_sort)
        self.ui.shelvedTable.sort_changed.connect(self._apply_table_sort)

        self.alarm_shelve_manager.alarm_shelved.connect(self.active_table_model.shelve)
        self.alarm_shelve_manager.alarm_unshelved.connect(self.shelved_table_model.unshelve)

        # The shelf manager ticks once per second to decrement the remaining
        # shelve counters. That change is not visible to the model by itself, so
        # forward it to the shelved model: the resulting dataChanged refreshes
        # the "Remaining" column AND triggers the proxy to re-sort (lowest
        # remaining on top).
        self.alarm_shelve_manager.shelf_time_ticked.connect(self.shelved_table_model.refresh_shelve_column)

        self.ui.active_splitter.setSizes([250,100])
        self.ui.alarmDetailsTE.clear()

        self.ui.shelved_splitter.setSizes([250,100])
        self.ui.shelvedDetailsTE.clear()

        # The consumer of alarms. The listener is the table model
        self.value_consumer: KafkaValueConsumer = None
        # The group must be unique to get all the alarms so we append a random part
        chars=string.ascii_uppercase + string.digits
        self.group_id: str = "iasAlarmGui-" + "".join(random.choice(chars) for _ in range(5))
        self.client_id: str = "iasAlarmGui"

        self.identifier = Identifier(self.group_id, IdentifierType.CLIENT)
        self.frid = self.identifier.build_full_running_id()
        self.logger.info(f"AlarmGui ID {self.frid}")

        # The object to ACK alarms initialized when connecting to the BSDB
        self.command_sender: IasCommandSender|None = None
        self.alarm_ack: AlarmAck|None = None

        # the dialog to connect to the IAS
        self.connectDlg = None

        # Adds the label with the active alarms
        # The alarm currently displayed in the active details panel (or None):
        # used by the "Ack" button in the details panel.
        self._details_ias_value: IasValue | None = None

        # Adds the label with the active alarms
        self.active_alarms_lbl = QLabel(text="Active: 0")
        self.ui.statusbar.addPermanentWidget(self.active_alarms_lbl)

        # Adds the label with the active alarms
        self.shelved_alarms_lbl = QLabel(text="Shelved: 0")
        self.ui.statusbar.addPermanentWidget(self.shelved_alarms_lbl)

        # Adds the icon with the beating heart in the status bar
        self.status_icon_lbl = QLabel()
        self.heart_ok = QPixmap(":/icons/heart.png").scaled(16, 16)  
        self.heart_nop = QPixmap(":/icons/heart-empty.png").scaled(16, 16)
        self.status_icon_lbl.setPixmap(self.heart_nop)
        self.showing_ok_icon = False # To blink the icon
        self.ui.statusbar.addPermanentWidget(self.status_icon_lbl)

        # Cached subscription state, updated by signal rather than calling
        # isSubscribed() from the Qt timer (which blocks on the consumer lock).
        self._consumer_subscribed = False

        # Create the popup menu for the active alarms table
        self.active_popup_menu = QMenu(self)
        self.ack_action = self.active_popup_menu.addAction("Acknowledge")
        self.shelve_action = self.active_popup_menu.addAction("Shelve")

        # Create the popup menu for the shelved alarms table
        self.shelved_popup_menu = QMenu(self)
        self.unshelve_action = self.shelved_popup_menu.addAction("Unshelve")

        # The dialog to shelve an alarm
        self.shelve_dlg: AlarmShelveDlg = AlarmShelveDlg(parent=self)
        self.shelve_dlg.finished.connect(self.shelveAlarmActionFinished)

        # The non-modal search dialog (opened from the toolbar or View menu)
        self.search_dlg: AlarmSearchDlg = AlarmSearchDlg(parent=self)
        
        # The timer to change icon and the content of the status bar
        # every second
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_statusbar_content)
        self.timer.start(1000)

        # Signals to update the UI from other threads
        self.signal_update_connected_ui.connect(self._set_connected_ui)
        self.signal_disconnected.connect(self._on_disconnected, Qt.QueuedConnection)

    def _build_iasio_lookup(self) -> dict[str, IasioDao]:
        """
        Build a lookup dictionary from IASIO id to IasioDao from the CDB.

        Returns:
            A dictionary mapping IASIO id to IasioDao, or an empty dict if the
            CDB is unavailable
        """
        if self.jCdb is None:
            self.logger.info("No CDB path provided, alarm tags will not be available")
            return {}
        try:
            reader = CdbReader(self.jCdb)
            result: dict[str, IasioDao] = {}
            for iasio in reader.get_iasios():
                result[iasio.id] = iasio
            self.logger.info("Loaded %s IASIOs from CDB", len(result))
            return result
        except Exception as e:
            self.logger.warning("Could not read IASIOs from CDB: %s", e)
            return {}

    def onRightClick(self, index, mode: TableMode):
        """
        The user preseed the right mouse button over a row of an alarm of
        the active or shelved table

        Shjows the popup menu for the active or shelved table
        """
        # get the alarm for the model and check if it can acknowledged
        # (index is a proxy row; alarm_at_row maps it to the source row)
        if mode==TableMode.ACTIVE:
            ias_value = self.active_table_model.alarm_at_row(index)
            alarm_id = ias_value.id
            alarm = Alarm.fromString(ias_value.value)

            self.ack_action.setEnabled(not alarm.is_acked() and self.alarm_ack is not None)
            self.shelve_action.setEnabled(True)
            # Show the menu at the global cursor position
            action = self.active_popup_menu.exec(QCursor.pos())
            if action == self.ack_action:
                self.logger.info("Showing dialog to ACK %s", alarm_id)
                al_ack_dlg = AckAlarmDlg(
                    ias_value=ias_value, 
                    alarm_ack=self.alarm_ack,
                    parent=self)
                al_ack_dlg.open()
            elif action == self.shelve_action:
                self.logger.info("Showing dialog to shelve/ACK %s", alarm_id)
                self.shelve_dlg.setAlarmId(alarm_id=ias_value.id)
                self.shelve_dlg.open()
            else:
                self.logger.error("Unknown action", action)
        else:
            ias_value = self.shelved_table_model.alarm_at_row(index)
            alarm_id = ias_value.id

            self.unshelve_action.setEnabled(True)
            # Show the menu at the global cursor position
            action = self.shelved_popup_menu.exec(QCursor.pos())
            if action == self.unshelve_action:
                self.logger.info(f"Unhelving {alarm_id}")
                self.alarm_shelve_manager.unshelve(alarm_id=alarm_id)
            else:
                self.logger.error("Unknown action", action)

    def closeEvent(self, event: QCloseEvent) -> None:
        """
        Event invoked when the main window is closed

        Hides the main window, shows a progress dialog while disconnectFromIas()
        runs in a background thread. The dialog closes when the thread terminates,
        then the main window is destroyed.
        """
        self.logger.info("Closing on user request...")
        event.ignore()
        self.hide()

        self._closing_dialog = QProgressDialog("Disconnecting from IAS...", None, 0, 0)
        self._closing_dialog.setWindowTitle("Closing")
        self._closing_dialog.setWindowFlags(self._closing_dialog.windowFlags() & ~Qt.WindowCloseButtonHint)
        self._closing_dialog.setWindowModality(Qt.ApplicationModal)

        self.logger.debug("Starting the thread to disconnect from IAS")
        disconnect_thread = threading.Thread(target=self._disconnect_and_close, daemon=True)
        disconnect_thread.start()

        self._closing_dialog.exec()

        self.deleteLater()
        self.logger.info("Deleting Main Window and calling QApplication.quit")
        QApplication.quit()

    def _disconnect_and_close(self) -> None:
        """
        Runs in a background thread: disconnects from IAS and then
        emits signal_disconnected to close the progress dialog via queued connection.
        """
        if self.hb_engine is not None:
            self.hb_engine.update_hb_state(HeartbeatStatus.EXITING)
        self.disconnectFromIas()
        self.logger.debug("Emitting disconnected signal")
        self.signal_disconnected.emit()
        self.logger.info("Disconnected signal emitted")

    def _on_disconnected(self) -> None:
        """
        Slot called in the Qt thread when disconnect completes.
        Closes the progress dialog so exec() returns.
        """
        self.logger.info("Inside _on_disconnected, closing dialog")
        self._closing_dialog.close()



    def shelveAlarmActionFinished(self, result):
        if result == QDialog.DialogCode.Accepted:
            time_to_shelve = self.shelve_dlg.getShelveTime()
            seconds_to_shelve = (time_to_shelve.hour() * 3600 + time_to_shelve.minute() * 60 + time_to_shelve.second()
)
            if seconds_to_shelve <= 0:
                self.logger.info("Shelve time is zero, ignoring")
                return
            alarm_id = self.shelve_dlg.getAlarmId()
            self.logger.info(f"Shelving {alarm_id} for {time_to_shelve} ({seconds_to_shelve} secs)")
            self.alarm_shelve_manager.shelve(alarm_id=alarm_id, seconds=seconds_to_shelve)
        else:
            self.logger.info("Shelve rejected by user")

    def onLeftClick(self, index: int, mode: TableMode):
        """
        Triggered when the user presses the mouse button over a row
        """
        if mode==TableMode.ACTIVE:
            ias_value = self.active_table_model.alarm_at_row(index)
        else:
            ias_value = self.shelved_table_model.alarm_at_row(index)
        self.fill_details(ias_value, mode)

    def _set_connected_ui(self, connected: bool) -> None:
        """
        Set the UI according to the connection status
        """
        self._consumer_subscribed = connected
        self.ui.action_Connect.setEnabled(not connected)
        self.ui.action_Disconnect.setEnabled(connected)

    def update_statusbar_content(self):
        """
        Update the content of the status bar:
        - the icon in the status bar according to the
          status of the kafka consumer
        - the number of active alarms
        - the number of shelved alarms
        """
        if self.value_consumer is not None and self.value_consumer.isSubscribed():
            # Getting events
            if self.showing_ok_icon:
                self.status_icon_lbl.setPixmap( self.heart_nop)
                self.showing_ok_icon = False
            else:
                self.status_icon_lbl.setPixmap( self.heart_ok)
                self.showing_ok_icon = True
            self.status_icon_lbl.setToolTip("Connected to BSDB")
        else:
            # Not getting events
            self.status_icon_lbl.setPixmap( self.heart_nop)
            self.status_icon_lbl.setToolTip("Not connected to BSDB")
            self.showing_ok_icon = False

        self.active_alarms_lbl.setText(f"Active: {self.active_table_model.get_active_alarms()}")
        self.shelved_alarms_lbl.setText(f"Shelved: {self.alarm_shelve_manager.get_shelved_count()}")

    @Slot()
    def on_action_Disconnect_triggered(self):
        # Start the thread to connect
        disconnect_thread = threading.Thread(target=self.disconnectFromIas, daemon=True)
        disconnect_thread.start()

    @Slot()
    def on_action_Connect_triggered(self):
        self.connectDlg = ConnectToIasDlg(self.bsdb_url, self)
        self.connectDlg.open()
        self.connectDlg.finished.connect(self.on_ConnectDialog_finished)

    @Slot()
    def on_action_About_triggered(self):
        self.aboutDlg = AboutDlg(self)
        self.aboutDlg.open()

    def _apply_table_sort(self, column: int, ascending: bool) -> None:
        """
        Applies a user-chosen column sort (clicked on one table's header) to
        the other alarm table, so both tables stay sorted the same way.

        The receiving table's sortByColumn override switches its proxy to the
        COLUMN sort mode; its own sort_changed signal is not re-emitted because
        that table is already in the COLUMN mode (see
        AlarmGuiTableView.sortByColumn).

        Args:
            column: the header column the user clicked
            ascending: True for the ascending indicator (first click), False
                       for the reversed (descending) one
        """
        view = self.ui.shelvedTable if self.sender() is self.ui.alarmTable else self.ui.alarmTable
        order = Qt.SortOrder.AscendingOrder if ascending else Qt.SortOrder.DescendingOrder
        view.sortByColumn(column, order)

    @Slot()
    def on_action_Restore_table_sort_triggered(self):
        """
        Restores the DEFAULT sort order of both alarm tables (undoes a
        user-chosen column sort started by clicking a column header).
        """
        self.logger.debug("View > Restore table sort: restoring the default "
                          "sort order of both tables")
        self.ui.alarmTable.restore_sort()
        self.ui.shelvedTable.restore_sort()

    @Slot()
    def on_action_Clear_alarm_details_triggered(self):
        """
        Clears the content of both the active and the shelved alarm details
        text editors.
        """
        self.active_alarm_details.clear_details()
        self.shelved_alarm_details.clear_details()

    @Slot()
    def on_action_Search_triggered(self):
        """
        Open (or raise) the non-modal search dialog.

        The dialog is created once in __init__ and kept alive; if it is
        already visible it is raised and given focus instead of creating
        a new one.
        """
        if not self.search_dlg.isVisible():
            self.search_dlg.show()
        else:
            self.search_dlg.raise_()
            self.search_dlg.activateWindow()

    # @Slot()
    def on_ConnectDialog_finished(self):
        if self.connectDlg is None:
            return
        dlg_ret_code = self.connectDlg.result()
        if dlg_ret_code==1:
            # The user pressed the Ok button ==> Connect!
            self.signal_update_connected_ui.emit(False)
            brokers = self.connectDlg.getBrokers()
            assert brokers is not None, "The dialog should not return an empty broker user presses Ok"
            self.logger.info("Connecting to the BSDB %s",self.connectDlg.getBrokers())
            # Start the thread to connect
            connect_thread = threading.Thread(target=self.connectToIas, args=(brokers, self.frid,), daemon=True)
            connect_thread.start()
        self.connectDlg.finished.disconnect(self.on_ConnectDialog_finished)
        self.connectDlg = None

    @Slot()
    def on_action_Pause_toggled(self):
        self.active_table_model.pause(self.ui.action_Pause.isChecked())

    @Slot()
    def on_action_Remove_cleared_toggled(self):
        self.active_table_model.remove_cleared(self.ui.action_Remove_cleared.isChecked())

    def _abort_connect(self, exclude_hb: bool = False) -> None:
        """
        Clean up resources created during a connection attempt.

        Args:
            exclude_hb: if True, leaves the heartbeat engine running so the
                IAS still knows this client is alive. Used by disconnectFromIas.
        """
        if self.alarm_ack is not None:
            try:
                self.alarm_ack.close()
            except Exception:
                self.logger.exception("Error closing alarm ack")
            self.alarm_ack = None
        if self.command_sender is not None:
            try:
                self.command_sender.close()
            except Exception:
                self.logger.exception("Error closing command sender")
            self.command_sender = None
        if self.value_consumer is not None:
            try:
                self.value_consumer.close()
            except Exception:
                self.logger.exception("Error closing value consumer")
            self.value_consumer = None
        if not exclude_hb:
            if self.hb_engine is not None:
                try:
                    self.hb_engine.close()
                except Exception:
                    self.logger.exception("Error closing heartbeat engine")
                self.hb_engine = None
            if self.hb_producer is not None:
                try:
                    self.hb_producer.close()
                except Exception:
                    self.logger.exception("Error closing heartbeat producer")
                self.hb_producer = None

    def connectToIas(self, bsdb_brokers: str, full_running_id: str) -> None:
        """
        Connect to the IAS passing this as listener

        This function must run in a thread, outside of the Qt thread.
        Everything is all-or-nothing: on any failure all resources created
        during this attempt are closed and cleared.
        """
        hb_created_by_this_attempt = False
        try:
            # Start the heartbeat engine (only if not already running)
            if self.hb_frequency > 0 and self.hb_engine is None:
                hb_created_by_this_attempt = True
                self.logger.info("Starting heartbeat engine")
                self.hb_producer = HbKafkaProducer(
                    bsdb_brokers, f"AlarmGui-{socket.gethostname()}")
                hb = Heartbeat(HeartbeatProducerType.CLIENT, "AlarmGui", socket.gethostname())
                self.hb_engine = HbEngine(hb, self.hb_frequency, self.hb_producer)
                self.hb_engine.start()
                self.logger.info(
                    f"AlarmGui Heartbeats enabled, frequency={self.hb_frequency}s, brokers={bsdb_brokers}")

            self.logger.info("Building the value consumer with client id=%s and group_id=%s", self.client_id, self.group_id)
            self.value_consumer = KafkaValueConsumer(
                self,
                bsdb_brokers,
                self.client_id,
                self.group_id)
            self.logger.info("Starting to get alarms from the BSDB...")
            consumer_ready = Event()
            self.value_consumer.start(ready_event=consumer_ready)
            if not consumer_ready.wait(timeout=30):
                raise RuntimeError("Consumer did not become ready within 30 s")
            self.logger.info("Connected to the BSDB")

            # Build the command sender
            self.logger.info("Building the CommandSender")
            self.command_sender = IasCommandSender(
                sender_full_running_id=full_running_id,
                bsdb_sender_id=f"CommandSender-{self.group_id}",
                brokers=bsdb_brokers)
            # Initialize the command sender
            self.command_sender.set_up()
            # Connect the Alarm ACK
            self.logger.info("Building the AlarmAck")
            self.alarm_ack = AlarmAck(full_running_id=full_running_id, command_sender=self.command_sender)
            self.alarm_ack.start()

            if self.hb_engine is not None:
                self.hb_engine.update_hb_state(HeartbeatStatus.RUNNING)
            self.logger.info("Successfully connected to IAS")
            self.signal_update_connected_ui.emit(True)

        except Exception as e:
            self.logger.error("Error connecting to IAS: %s", str(e))
            self.signal_update_connected_ui.emit(False)
            self._abort_connect(exclude_hb=not hb_created_by_this_attempt)

    def iasValueReceived(self, iasValue):
        # Discard non alarms IasValues
        if not iasValue or iasValue.valueType!=IASType.ALARM:
            return
        self.active_table_model.iasValueFromBsdb(iasValue)
        self.shelved_table_model.iasValueFromBsdb(iasValue)

    def disconnectFromIas(self) -> None:
        """
        Disconnect from the IAS but keep the heartbeat engine running
        so the IAS still knows this client is alive.

        This function must not be run in the QT thread.
        """
        self.logger.info("Disconnected from IAS")
        self.signal_update_connected_ui.emit(False)
        self._abort_connect(exclude_hb=True)

    def onTableSelectionChanged(self, selected, deselected, mode: TableMode):
        """
        The user selected one row of the table: fills the
        details in the right side of the GUI
        """
        view = self.ui.alarmTable if mode == TableMode.ACTIVE else self.ui.shelvedTable
        for index in view.selectionModel().selectedRows():
            if mode==TableMode.ACTIVE:
                ias_value = self.active_table_model.alarm_at_row(index)
            else:
                ias_value = self.shelved_table_model.alarm_at_row(index)
            self.fill_details(ias_value, mode=mode)

    def fill_details(self, ias_value: IasValue, mode: TableMode)-> None:
        """
        Fills the details in the right side of the GUI
        with the details of the IasValue

        Args:
            ias_value: the IasValue whose fields will be shown in the details
            mode: the table the IasValue comes from (the details helper for
                  that table is filled)
        """
        if mode==TableMode.ACTIVE:
            # Remember which alarm is currently displayed so the "Ack" button
            # in the details panel can acknowledge it.
            self._details_ias_value = ias_value
            self.active_alarm_details.update(ias_value)
            self._update_ack_btn_state()
        else:
            self.shelved_alarm_details.update(ias_value)

    def _update_ack_btn_state(self) -> None:
        """
        Enables the "Ack" button in the details panel only when an alarm is
        currently displayed and it is not yet acknowledged (UNACK).
        """
        ias_value = self._details_ias_value
        self.ui.ack_btn.setEnabled(
            ias_value is not None
            and not Alarm.fromString(ias_value.value).is_acked())

    def _update_clear_btn_state(self) -> None:
        """
        Enables the "Clear" button in the details panel only when the active
        details text editor is not empty.

        Connected to the editor's textChanged signal, so it is refreshed on
        every change to the editor content (filled by fill_details, cleared by
        the button / popup menu / menu bar).
        """
        self.ui.clear_btn.setEnabled(bool(self.ui.alarmDetailsTE.toPlainText().strip()))

    def on_ack_btn_clicked(self) -> None:
        """
        Slot for the "Ack" button in the active details panel.

        Opens the AckAlarmDlg (the same dialog the "Acknowledge" popup menu
        item opens) for the alarm currently displayed in the details panel.
        Nothing happens if no alarm is shown, the alarm is already
        acknowledged, or the alarm cannot be acknowledged (not connected).
        """
        ias_value = self._details_ias_value
        if ias_value is None:
            self.logger.info("Ack button pressed but no alarm is shown in the details")
            return
        alarm = Alarm.fromString(ias_value.value)
        if alarm.is_acked():
            self.logger.info("Ack button pressed but %s is already acknowledged", ias_value.id)
            return
        if self.alarm_ack is None:
            self.logger.info("Ack button pressed but the alarm cannot be acknowledged (not connected)")
            return
        self.logger.info("Showing dialog to ACK %s", ias_value.id)
        al_ack_dlg = AckAlarmDlg(
            ias_value=ias_value,
            alarm_ack=self.alarm_ack,
            parent=self)
        al_ack_dlg.open()

def parse(app) -> dict[str, typing.Any]:
    """
    Parse the command line arguments

    Returns:
        A dictionary with the params set in the command line:
            - 'ias_cdb': str if the parent folder of the IAS CDB if set in the command line
            - 'bsdb_url': str  BSDB (Kafka) URL
            - 'hbfrequency': int  heartbeat frequency in seconds (or None)
            - 'connect_to_bsdb': bool  True unless --donotconnect is set
    """
    parser = QCommandLineParser()
    parser.addHelpOption()
    parser.addVersionOption()

    cdb_option = QCommandLineOption(
            ["j", "jCdb"],
            "The parent folder of the IAS CDB",
            "ias_cdb"
        )
    parser.addOption(cdb_option)

    bsdb_option = QCommandLineOption(
            ["b", "bsdburl"],
            "The URL of the BSDB (kafka) in format server:port, server:port...",
            "bsdb_url"
        )
    parser.addOption(bsdb_option)

    hb_frequency_option = QCommandLineOption(
        ["f", "hbfrequency"],
        f"Heartbeat frequency in seconds (0 to disable, default from CDB or {HB_FREQUENCY_DEFAULT})",
        "hbfrequency"
    )
    parser.addOption(hb_frequency_option)

    do_not_autoconnect = QCommandLineOption(
        [ "n", "donotconnect"],
        "Do not connect automatically to the BSDB at startup"
    )
    parser.addOption(do_not_autoconnect)

    log_level = QCommandLineOption(
        [ "l", "loglevel"],
        "Set the log level (debug, info, warning, error, critical). Default is info",
        "log_level",
        "info"      
    )
    parser.addOption(log_level)

    parser.process(app)

    ret: dict[str, typing.Any] = {}
    if parser.isSet(cdb_option):
        ret["ias_cdb"] = parser.value(cdb_option)
    if parser.isSet(bsdb_option):
        ret["bsdb_url"] = parser.value(bsdb_option)
    if parser.isSet(hb_frequency_option):
        ret["hbfrequency"] = parser.value(hb_frequency_option)
    if parser.isSet(do_not_autoconnect):
        ret["connect_to_bsdb"] = False
    else:
        ret["connect_to_bsdb"] = True
    ret["log_level"] = parser.value(log_level)

    return ret

if __name__ == "__main__":
    
    app = QApplication(sys.argv)
    app.setApplicationName("IasAlarmGui")
    app.setApplicationVersion("1.0")

    cmd_line_args = parse(app)

    Log.init_logging(__file__, file_level_name='debug', console_level_name=cmd_line_args['log_level'])
    logger = logging.getLogger(__name__)
    logger.debug("IAS Alarm GUI started")

    if not DefaultPaths.check_ias_folders():
        logger.error("IAS folders not set!")
        sys.exit(1)

    cdb_parent_folder= cmd_line_args.get("ias_cdb", None)
    if cdb_parent_folder is not None:
        logger.debug("IAS CDB parent path from command line: %s",cdb_parent_folder)
    else:
        logger.debug("No CDB folder from command line")

    bsdb_url_from_cdmline = cmd_line_args.get("bsdb_url", None)
    if bsdb_url_from_cdmline:
        logger.debug("BSDB URL from command line is %s",bsdb_url_from_cdmline)
    else:
        logger.info("No BSDB URL from command line")
    
    bsdb = IasKafkaHelper.get_bsdb_url(
        kafka_brokers=bsdb_url_from_cdmline,
        jCdb=cdb_parent_folder)

    hbfrequency = cmd_line_args.get("hbfrequency", None)
    if hbfrequency is not None:
        hbfrequency = int(hbfrequency)

    hb_frequency = get_hb_frequency(hbfrequency, cdb_parent_folder)

    connect_to_bsdb = cmd_line_args.get("connect_to_bsdb")

    widget = MainWindow(bsdb_url=bsdb, hb_frequency=hb_frequency, jCdb=cdb_parent_folder)
    widget.show()
    if connect_to_bsdb and bsdb is not None:
        # Start the thread to connect
        connect_thread = threading.Thread(
            target=widget.connectToIas,
            args=(bsdb,widget.frid,),
            daemon=True)
        connect_thread.start()
    sys.exit(app.exec())
