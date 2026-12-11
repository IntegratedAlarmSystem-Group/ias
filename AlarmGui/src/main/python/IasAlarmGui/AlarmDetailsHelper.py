# This Python file uses the following encoding: utf-8
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QLabel, QWidget, QHBoxLayout, QLayout, QTextEdit
from PySide6.QtGui import QAction
from PySide6.QtCore import QObject, QEvent

from IasBasicTypes.Alarm import Alarm
from IasBasicTypes.IasValue import IasValue

from IasCdb.Dao.IasioDao import IasioDao

class AlarmDetailsHelper(QObject):
    def __init__(self, alarm_list: QTextEdit, iasios: dict[str, IasioDao] | None = None):
        """
        Constructor

        Args:
            alarm_list: The QTextEdit widget for displaying details
            iasios: Optional mapping of IASIO id to IasioDao from the CDB
        """
        super().__init__()
        self.details_text = alarm_list
        self.details_text.setLineWrapMode(QTextEdit.WidgetWidth)
        # The details editor is display-only: the content is set by update()
        # from the selected alarm, the user cannot type into it. The
        # right-click popup menu offers the standard read-only items (Copy,
        # Select all) plus a "Clear alarm details" item that empties the editor.
        self.details_text.setReadOnly(True)
        self.details_text.clear()
        self.iasios: dict[str, IasioDao] | None = iasios

        # The details editor is a plain QTextEdit created by the .ui file, so we
        # cannot override its contextMenuEvent. A right-click inside the text
        # area is delivered to the QTextEdit's viewport (a child QWidget), not
        # to the QTextEdit itself, so the event filter is installed on the
        # viewport. It intercepts ContextMenu events and shows a menu built
        # from the standard read-only items plus "Clear alarm details".
        self._details_viewport = self.details_text.viewport()
        self._details_viewport.installEventFilter(self)

        # The "Clear alarm details" item: created once, empties the editor when
        # triggered.
        self.clear_action = QAction("Clear alarm details", self.details_text)
        self.clear_action.triggered.connect(self.clear_details)

    def eventFilter(self, obj, event: QEvent) -> bool:
        """
        Event filter installed on the details text editor's viewport.

        Intercepts right-click (Context) events to show the popup menu with the
        standard read-only items (Copy, Select all) plus a "Clear alarm details"
        item that empties the editor. All other events are passed on unhandled.

        Returns:
            True if the event was handled (the context menu was shown), False
            otherwise (so the event continues its normal propagation).
        """
        if obj is self._details_viewport and event.type() == QEvent.Type.ContextMenu:
            self._show_details_menu(event)
            return True
        return False

    def _show_details_menu(self, event: QEvent) -> None:
        """
        Shows the popup menu for the details text editor at the cursor: the
        editor's standard read-only context menu (Copy, Select all) plus an
        extra "Clear alarm details" item that empties the editor.
        """
        menu = self.details_text.createStandardContextMenu()
        menu.addSeparator()
        menu.addAction(self.clear_action)
        menu.exec(event.globalPos())

    def clear_details(self) -> None:
        """
        Clears the content of the details text editor
        """
        self.details_text.clear()

    def format_and_add(self, key: str, value: str)-> str:
        if value is not None:
            return f"**{key}**: {value}\n\n"
        else:
            return f"**{key}**: -\n\n"


    def format_frid(self, frid: str)->str:
        return frid.replace("@", " @ ")

    def format_frids(self, frids: list[str])->str:
        ret = ""
        for frid in frids:
            ret+=f"   - {self.format_frid(frid)}\n"
        return ret

    def update(self, ias_value: IasValue) -> None:
        """
        Fills the details in the right side of the GUI
        with the details of the IasValue

        Args:
            ias_value: the IasValue whose fields will be shown in the details
        """
        self.details_text.clear()

        md = ""

        alarm=Alarm.fromString(ias_value.value)
        iasio = self.iasios.get(ias_value.id) if self.iasios else None

        if iasio is not None:
            md = md + self.format_and_add("Display Tag", iasio.get_tag_to_display())

        md = md + self.format_and_add("ID", ias_value.id)
        md = md + self.format_and_add("Set", alarm.is_set())
        md = md + self.format_and_add("Ack", alarm.is_acked())
        md = md + self.format_and_add("Priority", alarm.priority)
        md = md + self.format_and_add("Validity", ias_value.iasValidityStr)
        md = md + self.format_and_add("Mode", ias_value.modeStr)
        md = md + self.format_and_add("Type", ias_value.valueTypeStr)

        if iasio is not None:
            md = md + self.format_and_add("Tag", iasio.get_tag_to_display())
            if iasio.shortDesc:
                md = md + self.format_and_add("Short Desc", iasio.shortDesc)
            if iasio.docUrl:
                md = md + self.format_and_add("Doc URL", iasio.docUrl)
            if iasio.templateId:
                md = md + self.format_and_add("Template ID", iasio.templateId)
            if iasio.canShelve:
                md = md + self.format_and_add("Can Shelve", str(iasio.canShelve))
            if iasio.autoAck:
                md = md + self.format_and_add("Auto Ack", str(iasio.autoAck))
            sound_str = iasio.sound.to_string()
            if sound_str and sound_str != "NONE":
                md = md + self.format_and_add("Sound", sound_str)
            if iasio.emails:
                md = md + self.format_and_add("Emails", iasio.emails)
        md = md + self.format_and_add("FRID", "\n"+self.format_frid(ias_value.fullRunningId))
        md = md + self.format_and_add("Dependencies", "\n"+self.format_frids(ias_value.dependentsFullRuningIds))

        self.details_text.setMarkdown(md)
