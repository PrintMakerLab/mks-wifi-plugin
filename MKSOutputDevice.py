# Copyright (c) 2021
# MKS Plugin is released under the terms of the AGPLv3 or higher.
from UM.i18n import i18nCatalog
from UM.Application import Application
from UM.Logger import Logger
from UM.Signal import signalemitter
from UM.Message import Message
from UM.Settings.InstanceContainer import InstanceContainer

from cura.PrinterOutput.PrinterOutputDevice import ConnectionState
from cura.CuraApplication import CuraApplication
from cura.PrinterOutput.NetworkedPrinterOutputDevice import NetworkedPrinterOutputDevice
from cura.PrinterOutput.Models.PrinterOutputModel import PrinterOutputModel
from cura.PrinterOutput.Models.PrintJobOutputModel import PrintJobOutputModel
from cura.Machines.ContainerTree import ContainerTree

from PyQt6.QtWidgets import QFileDialog, QMessageBox
from PyQt6.QtNetwork import QNetworkProxy, QTcpSocket
from PyQt6.QtCore import QUrl, QTimer, pyqtSignal, pyqtProperty, pyqtSlot, QCoreApplication
from queue import Queue
from typing import Callable, Optional

import re  # For escaping characters in the settings.
import json
import copy
import os.path
import time
import sys

from UM.Resources import Resources
from . import Constants, MKSDialog
from . import utils
from .MKSOutputController import MKSOutputController
from .MKSUploader import MKSUploader, UploadResult

Resources.addSearchPath(
    os.path.join(os.path.abspath(
        os.path.dirname(__file__))))  # Plugin translation file import

catalog = i18nCatalog("mksplugin")

if catalog.hasTranslationLoaded():
    Logger.log("i", "MKS WiFi Plugin translation loaded!")

# Seconds after a cancelled or failed upload in which the printer may still report its
# error. The WiFi module itself waits 10 seconds for more data.
LATE_UPLOAD_ERROR_PERIOD = 15

# Seconds after which the printer state is too old to decide about an upload. While polling with
# the default update interval, the state is newer than that.
MAX_STATUS_AGE = 4

# Milliseconds to wait for a new state. Without an answer the last known state is used, unless it is
# known to be wrong.
STATUS_TIMEOUT = 5000

# Milliseconds without any answer to a request until the connection counts as dead. After a restart
# of the printer the old connection still looks open, and the last known state would stay visible.
ANSWER_TIMEOUT = 15000

# State answers in a row without temperatures until the state is not trusted any more. The WiFi
# module still answers when the main board hangs, and can report "printing" without a print.
MAX_STATES_WITHOUT_TEMPERATURE = 8

# Seconds in which the printer has to report that it is idle, otherwise a waiting print is not
# started. Nobody expects it to start much later.
PRINT_CHECK_TIMEOUT = 30

# M23 selects a file for the M24 after it, M32 selects and starts it. Marlin does M32 even while
# it prints.
SELECT_FILE_COMMANDS = ("M23", "M32")

# Pause, stop, emergency stop and abort. A print that still waits must not start after them.
STOP_COMMANDS = ("M25", "M26", "M112", "M524")

@signalemitter
class MKSOutputDevice(NetworkedPrinterOutputDevice):
    version = 3
    """The file format version of the serialised g-code.
    It can only read settings with the same version as the version it was
    written with. If the file format is changed in a way that breaks reverse
    compatibility, increment this version number!
    """

    escape_characters = {
        re.escape("\\"):
        "\\\\",  # The escape character.
        re.escape("\n"):
        "\\n",  # Newlines. They break off the comment.
        # Carriage return. Windows users may need this for visualisation in their editors.
        re.escape("\r"):
        "\\r"
    }
    """Dictionary that defines how characters are escaped when embedded in
    g-code.
    Note that the keys of this dictionary are regex strings. The values are
    not.
    """

    _setting_keyword = ";SETTING_"

    def __init__(self, instance_id: str, address: str, properties: dict,
                 **kwargs) -> None:
        super().__init__(device_id=instance_id,
                         address=address,
                         properties=properties,
                         **kwargs)

        self.init_translations()

        if len(address.split(':')) > 1:
            self._address = address.split(':')[0]
            self._port = int(address.split(':')[1])
        else:
            self._address = address
            self._port = 8080
        self._key = instance_id
        self._properties = properties

        self._target_bed_temperature = 0

        self._application = CuraApplication.getInstance()
        self._monitor_view_qml_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "qml",
            "MonitorItem.qml")

        # Make sure the output device gets selected above local file output and Octoprint XD
        self.setPriority(3)
        self._active_machine = CuraApplication.getInstance().getMachineManager(
        ).activeMachine
        self.setName(instance_id)
        self.setShortDescription(
            self._translations.get("print_over_tft_action_button"))
        self.setDescription(self._translations.get("print_over_tft_tooltip"))
        self.setIconName("print")
        connected_message = self._translations.get("connected_message")
        if connected_message:
            self.setConnectionText(connected_message.format(self._key))
        Application.getInstance().globalContainerStackChanged.connect(
            self._onGlobalContainerChanged)

        self._socket = None
        self._gl = None
        self._command_queue = Queue()
        # When M997 was first sent for the print that waits in the queue
        self._print_check_started_at: Optional[float] = None
        self._print_allowed = False  # the answer was "idle"
        self._isPrinting = False
        self._isPause = False
        self._isSending = False
        self._gcode = None
        self._connection_state = ConnectionState.Closed
        self._printing_filename = ""
        self._printing_progress = 0
        self._printing_time = 0
        self._start_time = 0
        self._pause_time = 0
        self.last_update_time = 0
        self.angle = 10
        self._sdFileList = False
        self.sdFiles = []
        self._mdialog = None
        self._mfilename = None
        self._uploadpath = ''

        self._settings_reply = None
        self._printer_reply = None
        self._job_reply = None
        self._command_reply = None

        self._image_reply = None
        self._stream_buffer = b""
        self._stream_buffer_start_index = -1

        self._uploader = None
        self._upload_generation = 0  # ignores late callbacks of cancelled uploads
        self._upload_failed_at = None  # when the last upload was cancelled or failed, None after a success
        self._upload_error_seen = False  # unclear printer error during the current upload
        self._file_list_needed = False  # M20 was skipped because the printer was busy

        self._last_file_name = None
        self._last_file_path = None

        self._progress_message = None
        self._error_message = None
        self._connection_message = None
        self.__additional_components_view = None

        self._ischanging = False

        self._update_timer = QTimer()
        # Qt counts in milliseconds, the setting is in seconds
        self._poll_interval: int = utils.DEFAULT_UPDATE_INTERVAL * 1000
        self._update_timer.setInterval(self._poll_interval)
        self._update_timer.setSingleShot(False)
        self._update_timer.timeout.connect(self._update)
        self._reconnect_enabled = True

        self._status_answered_at: Optional[float] = None  # time of the last M997 answer
        self._waiting_upload: Optional[Callable[[], object]] = None
        self._status_timer = QTimer()
        self._status_timer.setInterval(STATUS_TIMEOUT)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._on_status_timeout)

        self._status_lost = False  # the known state is wrong or unknown, wait for a new one
        # None until the first temperature: some printers may never send any
        self._states_without_temperature: Optional[int] = None
        self._answer_timer = QTimer()
        self._answer_timer.setInterval(ANSWER_TIMEOUT)
        self._answer_timer.setSingleShot(True)
        self._answer_timer.timeout.connect(self._on_answer_timeout)

        self._preheat_timer = QTimer()
        self._preheat_timer.setSingleShot(True)
        self._preheat_timer.timeout.connect(self.cancelPreheatBed)
        self._exception_message = None
        self._output_controller = MKSOutputController(self)
        self._number_of_extruders = CuraApplication.getInstance(
        ).getGlobalContainerStack().getProperty("machine_extruder_count",
                                                "value")
        self._camera_url = ""
        # Application.getInstance().getOutputDeviceManager().outputDevicesChanged.connect(self._onOutputDevicesChanged)
        CuraApplication.getInstance().getCuraSceneController(
        ).activeBuildPlateChanged.connect(self.CreateMKSController)
        #Camera view (experimental)
        # Connect to mataDataChanged event
        self._active_machine.metaDataChanged.connect(self._onMetaDataChanged)

    _translations = {}

    def init_translations(self):
        self._translations = {
            "button_cancel": catalog.i18nc("@action:button", "Cancel"),
            "print_over_tft_action_button": catalog.i18nc("@action:button", "Print over TFT"),
            "print_over_tft_tooltip": catalog.i18nc("@properties:tooltip", "Print over TFT"),
            "connected_message": catalog.i18nc("@info:status Don't translate the XML tags <message>!", "Connected to TFT on <message>{0}</message>"),
            "print_over_action_button": catalog.i18nc("@action:button Don't translate the XML tags <message>!", "Print over <message>{0}</message>"),
            "print_over_tooltip": catalog.i18nc("@properties:tooltip Don't translate the XML tags <message>!", "Print over <message>{0}</message>"),
            "file_exists_title": catalog.i18nc("@info:status Don't translate the XML tags <filename>!", "<filename>{0}</filename> already exists."),
            "file_exists_label": catalog.i18nc("@info:status Don't translate the XML tags <filename>!", "<filename>{0}</filename> already exists, please rename it."),
            "file_include_chinese_title": catalog.i18nc("@info:status", "File name can not include chinese."),
            "file_include_chinese_label": catalog.i18nc("@info:status", "File name can not include chinese, please rename it."),
            "file_too_long_title": catalog.i18nc("@info:status", "File name is too long to upload."),
            "file_too_long_label": catalog.i18nc("@info:status", "File name is too long to upload, please rename it."),
            "sending_file": catalog.i18nc("@info:status", "Sending file to printer"),
            "uploading_file": catalog.i18nc("@info:status", "Uploading print job to printer"),
            "print_job_title": catalog.i18nc("@info:title", "Sending Print Job"),
            "print_job_label": catalog.i18nc("@label", "Print job"),
            "file_cant_transfer": catalog.i18nc("@info:status", "File cannot be transferred during printing."),
            "file_send_failed": catalog.i18nc("@info:status", "Send file to printer failed. Check printer SD card."),
            "file_send_failed2": catalog.i18nc("@info:status", "Now is printing. Send file to printer failed."),
            "file_send_success": catalog.i18nc("@info:status", "Print job was successfully sent to the printer."),
            "file_send_unconfirmed": catalog.i18nc("@info:status", "The printer did not confirm the upload. Please check the file list on the printer."),
            "upload_disconnected": catalog.i18nc("@info:status", "Upload was cancelled, the connection to the printer was closed."),
            "printer_silent": catalog.i18nc("@info:status", "The printer does not answer. Check that it is on and connected, then try again."),
            "board_silent": catalog.i18nc("@info:status", "The WiFi module of the printer answers, but its main board sends no temperatures. The shown state may be wrong. Look at the printer: if it is not printing, turn it off and on again."),
            "print_not_started": catalog.i18nc("@info:status", "The file was sent, but the print could not be started: no connection to the printer."),
            "print_command_dropped": catalog.i18nc("@info:status", "The waiting print command was cancelled, because a new upload was started."),
            "print_connection_closed": catalog.i18nc(
                "@info:status",
                "The print was not started, because the connection to the printer was closed."),
            "connection_failed": catalog.i18nc(
                "@info:status",
                "Could not connect to the printer. Automatic reconnection is turned off."),
            "print_printer_busy": catalog.i18nc(
                "@info:status", "The print was not started, because the printer is busy."),
            "print_printer_not_ready": catalog.i18nc(
                "@info:status",
                "The print was not started, because the printer did not report that it is ready."),
            "gcode_prepare": catalog.i18nc("@warning:status", "Please prepare G-code before exporting."),
            "connected": catalog.i18nc("@info:status", "TFT Connect succeed"),
            "error_1": catalog.i18nc("@info:status", "Error: Command can not send"),
            "error_2": catalog.i18nc("@info:status", "Error: Another file is uploading, please try later."),
            "choose_file": catalog.i18nc("@info:title", "Choose file"),
            "gcode": catalog.i18nc("@label", "G-code"),
            "all": catalog.i18nc("@label", "All"),
        }

    sdFilesChanged = pyqtSignal()
    connectionStateChanged = pyqtSignal(str)

    def _onOutputDevicesChanged(self):
        Logger.log("d", "MKS _onOutputDevicesChanged")

    def connect(self):
        if self._socket is not None:
            self._socket.close()
            self._socket.abort()
            self._socket = None
        self._socket = QTcpSocket()
        # The printer is in the local network, a system proxy usually cannot reach it
        self._socket.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self._socket.connectToHost(self._address, self._port)
        global_container_stack = Application.getInstance().getGlobalContainerStack()

        print_over_action_button = self._translations.get("print_over_action_button")
        if print_over_action_button:
            self.setShortDescription(print_over_action_button.format(global_container_stack.getName()))

        print_over_tooltip = self._translations.get("print_over_tooltip")
        if print_over_tooltip:
            self.setDescription(print_over_tooltip.format(global_container_stack.getName()))

        Logger.log("d", "MKS socket connecting to %s:%s" % (str(self._address), str(self._port)))
        self._setAcceptsCommands(True)
        self._socket.readyRead.connect(self.on_read)
        self._socket.connected.connect(self._on_socket_connected)
        self._socket.disconnected.connect(self._on_socket_disconnected)
        self.setConnectionState(ConnectionState.Connecting)
        self._apply_update_interval()
        # A tick without a connection tries again, so a slow network gets the whole interval
        self._update_timer.setInterval(self._poll_interval)
        self._update_timer.start()

    def _on_socket_connected(self) -> None:
        # The first status request and the file list must not wait for a long interval
        self._shorten_update_interval()

    def _on_socket_disconnected(self) -> None:
        # The next tick notices the lost connection and tries again. When the plugin closes the
        # socket itself, connect() sets the interval again afterwards.
        self._shorten_update_interval()

    def _apply_update_interval(self) -> None:
        stack = Application.getInstance().getGlobalContainerStack()
        interval = utils.parse_update_interval(
            stack.getMetaDataEntry(Constants.UPDATE_INTERVAL))
        self._reconnect_enabled = interval != utils.NO_RECONNECT
        # -1 only turns off the reconnect, the printer is still polled
        if not self._reconnect_enabled:
            interval = utils.DEFAULT_UPDATE_INTERVAL
        self._poll_interval = interval * 1000

    def _short_interval(self) -> int:
        """Used after the connection is established and for commands, so that a long interval
        does not delay them."""
        return min(utils.DEFAULT_UPDATE_INTERVAL * 1000, self._poll_interval)

    def _shorten_update_interval(self) -> None:
        """Does not start the timer, because an upload may be running."""
        # Setting the interval restarts a running timer, so only do it when it is needed.
        # Otherwise several commands in a row would keep postponing the first one.
        if self._update_timer.interval() > self._short_interval():
            self._update_timer.setInterval(self._short_interval())

    def reconnect_printer(self) -> None:
        """Applies changed settings without cancelling a running upload."""
        self._apply_update_interval()
        # The upload keeps the timer stopped and starts it again when it ends
        if self._is_upload_running():
            self._shorten_update_interval()
            return
        self._close_connection()
        self.connect()

    def disconnect(self):
        upload_running = self._is_upload_running()
        self._abort_upload()
        self._close_connection()
        if self._progress_message:
            self._progress_message.hide()
            self._progress_message = None
        if self._error_message:
            self._error_message.hide()
        if upload_running:
            self.show_error_message(self._translations.get("upload_disconnected"))

    def _close_connection(self):
        Logger.log("d", "MKS socket disconnecting from %s:%s" % (str(self._address), str(self._port)))
        if self._socket is not None:
            self._socket.readyRead.disconnect(self.on_read)
            self._socket.close()
            # self._socket.abort()
        self._update_timer.stop()
        self._answer_timer.stop()
        self._drop_waiting_commands()
        if self._waiting_upload is not None:
            self._waiting_upload = None
            self._status_timer.stop()
            self._show_separate_message("upload_disconnected")
        self.setConnectionState(ConnectionState.Closed)

    def _drop_waiting_commands(self) -> None:
        """The next connection may come much later. An old M23 and M24 would start a print then."""
        if self._discard_print_start(self._take_print_start()):
            self._show_separate_message("print_connection_closed")
        if self._drop_print_commands():
            self._ischanging = False  # a waiting resume command, the print is still paused
        self._command_queue = Queue()

    def getProperties(self):
        return self._properties
    
    #camera view (experimental), begining#
    cameraSettingsChanged = pyqtSignal()

    #Execute when metaData change
    def _onMetaDataChanged(self):
        self.cameraSettingsChanged.emit()

    @pyqtProperty(bool, notify=cameraSettingsChanged)
    def isCameraView(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.IS_CAMERA_VIEW in meta_data:
                return True
        return False
    
    @pyqtProperty(QUrl, notify=cameraSettingsChanged)
    def cameraUrl(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.CAMERA_URL in meta_data:
                camera_url = global_container_stack.getMetaDataEntry(Constants.CAMERA_URL)
                if camera_url:
                    return QUrl(camera_url) 
        return QUrl("")
    
    @pyqtProperty(float, notify=cameraSettingsChanged)
    def cameraVideoZoom(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.CAMERA_VIDEO_ZOOM in meta_data:
                camera_video_zoom = global_container_stack.getMetaDataEntry(Constants.CAMERA_VIDEO_ZOOM)
                if camera_video_zoom: # Cura will crush if not check is the value not None
                    return float(camera_video_zoom)
        return float(1.0)
    #camera view (experimental), end#

    @pyqtSlot(str, result=str)
    def getProperty(self, key):
        key = key.encode("utf-8")
        if key in self._properties:
            return self._properties.get(key, b"").decode("utf-8")
        else:
            return ""

    @pyqtSlot(result=str)
    def getKey(self):
        return self._key

    @pyqtProperty(str, constant=True)
    def address(self):
        return self._properties.get(b"address", b"").decode("utf-8")

    @pyqtProperty(str, constant=True)
    def name(self):
        return self._properties.get(b"name", b"").decode("utf-8")

    @pyqtProperty(str, constant=True)
    def firmwareVersion(self):
        return self._properties.get(b"firmware_version", b"").decode("utf-8")

    @pyqtProperty(str, constant=True)
    def ipAddress(self):
        return self._address

    @pyqtSlot(float, float)
    def preheatBed(self, temperature, duration):
        self._setTargetBedTemperature(temperature)
        if duration > 0:
            self._preheat_timer.setInterval(duration * 1000)
            self._preheat_timer.start()
        else:
            self._preheat_timer.stop()

    @pyqtSlot()
    def cancelPreheatBed(self):
        self._setTargetBedTemperature(0)
        self._preheat_timer.stop()

    @pyqtSlot()
    def printtest(self):
        self.sendCommand("M104 S0\r\n M140 S0\r\n M106 S255")

    @pyqtSlot()
    def openfan(self):
        self.sendCommand("M106 S255")

    @pyqtSlot()
    def closefan(self):
        self.sendCommand("M106 S0")

    @pyqtSlot()
    def unlockmotor(self):
        self.sendCommand("M84")

    @pyqtSlot()
    def e0down(self):
        if not self._isPrinting:
            self.sendCommand("T0\r\n G91\r\n G1 E10 F1000\r\n G90")
        else:
            self.show_error_message(self._translations.get("error_1"))

    @pyqtSlot()
    def e0up(self):
        if not self._isPrinting:
            self.sendCommand("T0\r\n G91\r\n G1 E-10 F1000\r\n G90")
        else:
            self.show_error_message(self._translations.get("error_1"))

    @pyqtSlot()
    def e1down(self):
        if not self._isPrinting:
            self.sendCommand("T1\r\n G91\r\n G1 E10 F1000\r\n G90")
        else:
            self.show_error_message(self._translations.get("error_1"))

    @pyqtSlot()
    def e1up(self):
        if not self._isPrinting:
            self.sendCommand("T1\r\n G91\r\n G1 E-10 F1000\r\n G90")
        else:
            self.show_error_message(self._translations.get("error_1"))

    @pyqtSlot(result=int)
    def printer_E_num(self):
        return self._number_of_extruders

    @pyqtSlot()
    def printer_state(self):
        if len(self._printers) <= 0:
            return "offline"
        return self.printers[0].state

    @pyqtSlot()
    def isprinterprinting(self):
        if self._isPrinting:
            return "true"
        return "false"

    @pyqtSlot()
    def selectfile(self):
        if self._last_file_name:
            return True
        else:
            return False

    @pyqtSlot(str,str,str)
    def deleteSDFiles(self, drive_prefix, current_path, filename):
        self._sendCommand("M30 " + drive_prefix + current_path + filename)
        self._sendCommand("M20")

    @pyqtSlot(str,str,str)
    def printSDFiles(self, drive_prefix, current_path, filename):
        self._sendCommand("M23 " + drive_prefix + current_path + filename)
        self._sendCommand("M24")

    @pyqtSlot()
    def refreshSDFiles(self):
        self._sendCommand("M20")

    @pyqtSlot()
    def selectFileToUplload(self):
        if self._waiting_upload is not None:
            return  # a second click
        active_machine = Application.getInstance().getGlobalContainerStack()
        active_machine.setMetaDataEntry(Constants.SAVE_PATH, "")
        if self._is_upload_running():
            self.show_error_message(self._translations.get("error_2"))
        else:
            filename, _ = QFileDialog.getOpenFileName(None, self._translations.get("choose_file"), active_machine.getMetaDataEntry(Constants.SAVE_PATH), self._translations.get("gcode") + "(*.gcode *.g *.gco);;" + self._translations.get("all") + "(*.*)")
            active_machine.setMetaDataEntry(Constants.SAVE_PATH, filename)
            self._uploadpath = filename
            if ".g" in filename.lower():
                filename = self.check_valid_filepath(filename)
                if not filename:
                    return  # rename dialog was cancelled
                # The dialogs may have been open for a long time
                if not self._wait_for_status(lambda: self._upload_selected_file(filename)):
                    self._upload_selected_file(filename)

    def _upload_selected_file(self, filename: str) -> None:
        if self.isBusy():
            self.isBusy_error_message()
        else:
            self.uploadfunc(filename)

    def show_dialog(self, filename, label, title):
        dialog = MKSDialog.MKSDialog()
        dialog.init_dialog(filename, label, title)
        dialog.exec()
        new_filename = ""
        if dialog.accepted():
            new_filename = dialog.get_filename()
        dialog.close()
        return new_filename

    def show_exists_dialog(self, filename):
        title = self._translations.get("file_exists_title").format(
            filename[filename.rfind("/") + 1:])
        label = self._translations.get("file_exists_label").format(
            filename[filename.rfind("/") + 1:])
        return self.show_dialog(filename, label, title)

    def show_contains_chinese_dialog(self, filename):
        title = self._translations.get("file_include_chinese_title")
        label = self._translations.get("file_include_chinese_label")
        return self.show_dialog(filename, label, title)

    def show_to_long_dialog(self, filename):
        title = self._translations.get("file_too_long_title")
        label = self._translations.get("file_too_long_label")
        return self.show_dialog(filename, label, title)

    def get_max_filename_len(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.MAX_FILENAME_LEN in meta_data:
                # Shorter names leave no room for a number before ".gcode", so no
                # free name could be found.
                return max(int(global_container_stack.getMetaDataEntry(Constants.MAX_FILENAME_LEN)), 10)
        return 30

    def is_auto_file_renaming_enabled(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.AUTO_FILE_RENAMING in meta_data:
                return True
        return False

    def is_print_auto_start_enabled(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.AUTO_PRINT in meta_data:
                return True
        return False

    def check_valid_filename(self, filename):
        if not filename:
            return ""  # rename dialog was cancelled

        # Check the name that ends up on the SD card, not the original one
        if utils.contains_cyrillic(filename):
            filename = utils.transliterate(filename)
        filename = MKSUploader.sanitize_filename(filename)

        file_already_exists = utils.file_exists(self.sdFiles, filename)
        max_filename_len = self.get_max_filename_len()
        filename_too_long = len(filename) > max_filename_len

        if file_already_exists or filename_too_long:
            if self.is_auto_file_renaming_enabled():
                filename = self.check_valid_filename(utils.generate_new_filename(self.sdFiles, filename, max_filename_len))
            elif file_already_exists:
                filename = self.check_valid_filename(self.show_exists_dialog(filename))
            else: #filename_too_long
                filename = self.check_valid_filename(self.show_to_long_dialog(filename))

        if utils.contains_chinese(filename):
            filename = self.check_valid_filename(self.show_contains_chinese_dialog(filename))

        return filename

    def check_valid_filepath(self, filepath):
        filename = filepath[filepath.rfind("/") + 1:]
        filename = self.check_valid_filename(filename)
        if not filename:
            return ""
        return filepath[:filepath.rfind("/")] + "/" + filename

    def show_error_message(self, message):
        if self._error_message is not None:
            self._error_message.hide()
        self._error_message = Message(message)
        self._error_message.show()

    def _show_separate_message(self, key: str) -> None:
        """Unlike show_error_message(), this does not hide the message about the last upload."""
        Message(self._translations.get(key)).show()

    def show_progress_message(self):
        if self._application.getVersion().split(".")[0] < "4":
            Application.getInstance().showPrintMonitor.emit(True)
            status = self._translations.get("sending_file")
            self._progress_message = Message(status, 0, False, -1)
        else:
            status = self._translations.get("uploading_file")
            title = self._translations.get("print_job_title")
            self._progress_message = Message(
                status,
                0,
                False,
                -1,
                title,
                option_text=self._translations.get("print_job_label"),
                option_state=self.is_print_auto_start_enabled())
            self._progress_message.addAction(
                "Cancel",  self._translations.get("button_cancel"), None, "")
            self._progress_message.actionTriggered.connect(
                self._cancelSendGcode)
            self._progress_message.optionToggled.connect(
                self._onOptionStateChanged)
        self._progress_message.show()

    def isBusy_error_message(self):
        if self._exception_message:
            self._exception_message.hide()
        self._exception_message = Message(
            self._translations.get("file_cant_transfer"))
        self._exception_message.show()
    
    def isSocketInConnectedState(self) -> bool:
        return self._socket is not None and self._socket.state() == QTcpSocket.SocketState.ConnectedState # QAbstractSocket::ConnectedState

    def _is_upload_running(self) -> bool:
        return self._progress_message is not None or self._uploader is not None

    def _wait_for_status(self, upload: Callable[[], object]) -> bool:
        """Asks for a new status if the known one is old. Returns True if the upload has to wait,
        it is started later then. Somebody may have started a print at the printer."""
        if self._waiting_upload is not None:
            return True  # a second click
        if not self.isSocketInConnectedState():
            return False
        if not self._status_lost and (
                self._status_answered_at is None
                or time.monotonic() - self._status_answered_at <= MAX_STATUS_AGE):
            return False
        self._waiting_upload = upload
        self._print_allowed = False  # the upload drops a waiting print
        self._log_traffic("_send_data: M105 M997")
        self._socket.write(b"M105\r\nM997\r\n")
        self._expect_answer()
        self._status_timer.start()
        return True

    def _on_status_timeout(self) -> None:
        if self._status_lost and self._waiting_upload is not None:
            Logger.log("w", "MKS upload not started, the state of the printer is unknown")
            self._waiting_upload = None
            self._show_separate_message(
                "board_silent" if self._is_board_silent() else "printer_silent")
            return
        self._run_waiting_upload()

    def _expect_answer(self) -> None:
        # Further requests must not extend the wait, they are sent more often than it ends
        if not self._answer_timer.isActive():
            self._answer_timer.start()

    def _on_answer_timeout(self) -> None:
        if self._is_upload_running():
            return  # the module may be too busy to answer
        Logger.log("w", "MKS wifi: no answer from the printer, closing the connection")
        self._set_status_lost()
        self._close_connection()
        if self._reconnect_enabled:
            self.connect()
        else:
            self._show_separate_message("printer_silent")
            # A second close would disconnect readyRead again, which raises TypeError
            self._socket = None

    def _is_board_silent(self) -> bool:
        return (self._states_without_temperature is not None
                and self._states_without_temperature >= MAX_STATES_WITHOUT_TEMPERATURE)

    def _set_status_lost(self) -> None:
        """Stops showing the last state. isBusy() keeps it, so that nothing is sent to a printer
        that may still be printing."""
        self._status_lost = True
        if self._printers:
            self.printer_get_print_job().updateState("offline")
            self._printers[0].updateState("offline")

    def _on_status_answer(self) -> None:
        self._status_answered_at = time.monotonic()
        self._status_lost = False
        if self._waiting_upload is not None:
            # Not directly: the upload may open a dialog, and the parser would have to wait
            self._application.callLater(self._run_waiting_upload)

    def _run_waiting_upload(self) -> None:
        upload = self._waiting_upload
        if upload is None:
            return  # already started or cancelled
        self._waiting_upload = None
        self._status_timer.stop()
        upload()

    def _prepare_upload(self):
        self._update_timer.stop()
        self._answer_timer.stop()  # the module may not answer during the upload
        self._isSending = True
        self._preheat_timer.stop()
        # A print command may still wait for the timer. Without this, that file would be
        # started when this upload ends.
        if self._drop_print_commands():
            self.show_error_message(self._translations.get("print_command_dropped"))

    def _drop_print_commands(self) -> bool:
        """Removes print commands that are not sent yet. Returns True if there were any."""
        dropped = False
        for _ in range(self._command_queue.qsize()):
            command = self._command_queue.get()
            if self._is_command(command, *SELECT_FILE_COMMANDS, "M24"):
                Logger.log("w", "Dropped waiting command: %s" % command.strip())
                dropped = True
            else:
                self._command_queue.put(command)
        return dropped

    def _take_print_start(self) -> list[str]:
        """Removes M23 or M32 and the M24 after it from the queue and returns them. A single M24
        resumes a paused print, so it stays in the queue."""
        start = []
        others = []
        select_found = False
        while not self._command_queue.empty():
            command = self._command_queue.get()
            if self._is_command(command, *SELECT_FILE_COMMANDS):
                select_found = True
                start.append(command)
            elif select_found and self._is_command(command, "M24"):
                select_found = False
                start.append(command)
            else:
                others.append(command)
        for command in others:
            self._command_queue.put(command)
        return start

    def _discard_print_start(self, commands: list[str]) -> bool:
        """Call this when commands from _take_print_start() are not sent. Returns True if there
        were any. The M24 can be a click on Resume, and the printer stays paused without it."""
        if any(self._is_command(command, "M24") for command in commands):
            self._ischanging = False
        return bool(commands)

    def _is_print_check_expired(self) -> bool:
        return (self._print_check_started_at is not None
                and time.monotonic() - self._print_check_started_at >= PRINT_CHECK_TIMEOUT)

    def _check_waiting_print(self) -> None:
        """Decides with a new status answer if the waiting print may start. The known state can be
        old, and somebody may have started a print on the screen of the printer."""
        if self._print_check_started_at is None:
            return
        # An upload that waits for the same answer drops the print, so do not start it before
        self._print_allowed = not self.isBusy() and self._waiting_upload is None
        if self.isBusy():
            self._print_check_started_at = None
            if self._discard_print_start(self._take_print_start()):
                Logger.log("w", "The printer is busy, dropped the waiting print command")
                self._show_separate_message("print_printer_busy")

    def _abort_upload(self):
        """Stops the running upload, if any. Does not touch the update timer."""
        self._isSending = False
        if self._uploader is not None:
            self._uploader.cancel()
            # Release immediately so a new upload can start right away; the
            # cancelled worker's late callbacks are ignored via the generation.
            self._uploader = None
            self._upload_generation += 1
            self._upload_failed_at = time.monotonic()

    def sendfile(self, file_name, file_str):
        if self._uploader is not None:
            # Safety net, callers check this before they change any state
            Logger.log("w", "MKS upload requested while another upload is running")
            self.show_error_message(self._translations.get("error_2"))
            return
        data = file_str if isinstance(file_str, (bytes, bytearray)) else file_str.encode("utf-8")
        safe_name = MKSUploader.sanitize_filename(file_name)
        if safe_name != file_name:
            Logger.log("i", "MKS upload: file name '%s' sanitized to '%s'" % (file_name, safe_name))
            file_name = safe_name
        # M23 (auto start) must use the name that actually ends up on the SD card
        self._last_file_name = file_name
        self._upload_error_seen = False
        self._upload_generation += 1
        generation = self._upload_generation
        self._uploader = MKSUploader(
            host=self._address,
            filename=file_name,
            data=data,
            dispatch=self._application.callLater,
            on_progress=lambda sent, total: self._onUploadProgress(sent, total, generation),
            on_finished=lambda result, status, detail: self._onUploadFinished(result, status, detail, generation),
            logger=Logger.log,
        )
        self._uploader.start()

    def got_ioerror(self, error):
        Logger.log("e", Constants.EXCEPTION_MESSAGE % str(error))
        self._abort_upload()
        # preferences.setValue("mkswifi/uploadingfile", "False")
        if self._progress_message is not None:
            self._progress_message.hide()
            self._progress_message = None
        self._error_message = Message(
            self._translations.get("file_send_failed"))
        self._error_message.show()
        self._update_timer.start()

    def got_exeption(self, error):
        self._abort_upload()
        # preferences.setValue("mkswifi/uploadingfile", "False")
        self._update_timer.start()
        if self._progress_message is not None:
            self._progress_message.hide()
            self._progress_message = None
        Logger.log("e", Constants.EXCEPTION_MESSAGE % str(error))

    def uploadfunc(self, filename):
        if self._is_upload_running():
            self.show_error_message(self._translations.get("error_2"))
        else:
            active_machine = Application.getInstance().getGlobalContainerStack()
            active_machine.setMetaDataEntry(Constants.SAVE_PATH, "")
            # preferences.addPreference("mkswifi/uploadingfile", "True")
            try:
                with open(self._uploadpath, "rb") as f:
                    single_string_file_data = f.read()
                self._prepare_upload()
                file_name = filename[filename.rfind("/") + 1:]
                self._progress_message = Message(self._translations.get("uploading_file"), 0, False, -1, self._translations.get(
                    "print_job_title"), option_text=self._translations.get("print_job_label"), option_state=self.is_print_auto_start_enabled())
                self._progress_message.addAction(
                    "Cancel", self._translations.get("button_cancel"), None, "")
                self._progress_message.actionTriggered.connect(
                    self._cancelSendGcode)
                self._progress_message.optionToggled.connect(
                    self._onOptionStateChanged)
                self._progress_message.show()

                self.sendfile(file_name, single_string_file_data)
                
                self._gcode = None
            except IOError as e:
                self.got_ioerror(e)
            except Exception as e:
                self.got_exeption(e)

    @ pyqtProperty("QVariantList", notify=sdFilesChanged)
    def getSDFiles(self):
        return self.sdFiles

    def _setTargetBedTemperature(self, temperature):
        if not self._updateTargetBedTemperature(temperature):
            return
        self._sendCommand(["M140 S%s" % temperature])

    @ pyqtSlot(str)
    def sendCommand(self, cmd):
        self._sendCommand(cmd)

    @staticmethod
    def _command_names(text: str) -> list[str]:
        """The command of every line, without its parameters. A file name can contain "M20"."""
        return re.findall(r"^\s*([A-Z]\d+)", text, re.MULTILINE)

    @classmethod
    def _is_command(cls, text: str, *names: str) -> bool:
        """True if the text starts with one of the commands. M260 is not M26."""
        found = cls._command_names(text)
        return bool(found) and found[0] in names

    def _sendCommand(self, cmd):
        # A list holds one command per entry and is only compared with whole entries
        names = self._command_names(cmd) if isinstance(cmd, str) else cmd
        if self._ischanging and ("G28" in names or "G0" in names):
            return
        if self.isBusy() and "M20" in names:
            self._file_list_needed = True
            return
        if self.isSocketInConnectedState():
            if isinstance(cmd, str) and self._is_command(cmd, *STOP_COMMANDS):
                # stop must not be followed by a start
                self._discard_print_start(self._take_print_start())
            if isinstance(cmd, str) and self._is_command(cmd, *SELECT_FILE_COMMANDS):
                # Only the last chosen file is started, and only after a new status answer
                self._discard_print_start(self._take_print_start())
                self._print_check_started_at = None
                self._print_allowed = False
            if isinstance(cmd, str):
                self._command_queue.put(cmd + "\r\n")
            elif isinstance(cmd, list):
                for each_command in cmd:
                    self._command_queue.put(each_command + "\r\n")
            self._shorten_update_interval()

    @pyqtProperty(int, notify = connectionStateChanged)
    def connectionState(self) -> "ConnectionState":
        return self._connection_state

    @pyqtProperty(bool)
    def isConnected(self) -> bool:
        state = (self._connection_state == ConnectionState.Connected or self._connection_state == ConnectionState.Busy)
        return state

    def setConnectionState(self, connection_state: "ConnectionState") -> None:
        if self._connection_state != connection_state:
            self._connection_state = connection_state
            # Logger.log("d", "connectionState for %s now is %d" % (self._key, self._connection_state))
            self.connectionStateChanged.emit(self._key)
        else:
            self._connection_state = connection_state

    def isBusy(self):
        return self._isPrinting or self._isPause

    def requestWrite(self,
                     node,
                     file_name=None,
                     filter_by_machine=False,
                     file_handler=None,
                     **kwargs):
        if self._is_upload_running():
            self.show_error_message(self._translations.get("error_2"))
            return
        if self._waiting_upload is not None:
            return  # a second click
        self.writeStarted.emit(self)
        active_build_plate = Application.getInstance().getMultiBuildPlateModel(
        ).activeBuildPlate
        scene = Application.getInstance().getController().getScene()
        if not hasattr(scene, "gcode_dict"):
            self.setInformation(self._translations.get("gcode_prepare"))
            return False
        gcode_lines = []
        gcode_dict = getattr(scene, "gcode_dict")
        gcode_list = gcode_dict.get(active_build_plate, None)
        if gcode_list is not None:
            has_settings = False
            for gcode in gcode_list:
                if gcode[:len(self._setting_keyword)] == self._setting_keyword:
                    has_settings = True
                gcode_lines.append(gcode)
            # Serialise the current container stack and put it at the end of the file.
            if not has_settings:
                settings = self._serialiseSettings(
                    Application.getInstance().getGlobalContainerStack())
                gcode_lines.append(settings)
        else:
            self.setInformation(self._translations.get("gcode_prepare"))
            return False

        Logger.log("d", "mks ready for print")
        job_name = Application.getInstance().getPrintInformation().jobName

        def start_print() -> None:
            self._gcode = gcode_lines
            self.startPrint(job_name)

        # Cura can slice again or show another plate during the wait, so all data of the print is
        # collected before
        if not self._wait_for_status(start_print):
            start_print()

    def startPrint(self, job_name: Optional[str] = None):
        if self._is_upload_running():
            self.show_error_message(self._translations.get("error_2"))
            return
        global_container_stack = CuraApplication.getInstance(
        ).getGlobalContainerStack()
        if not global_container_stack:
            return
        if self._error_message:
            self._error_message.hide()
            self._error_message = None
        if self._progress_message:
            self._progress_message.hide()
            self._progress_message = None
        if self.isBusy():
            if self._progress_message is not None:
                self._progress_message.hide()
                self._progress_message = None
            if self._error_message is not None:
                self._error_message.hide()
                self._error_message = None
            self._error_message = Message(
                self._translations.get("file_send_failed2"))
            self._error_message.show()
            return
        if job_name is None:
            job_name = Application.getInstance().getPrintInformation().jobName
        job_name = job_name.strip()
        if job_name == "":
            job_name = "cura_file"
        filename = "%s.gcode" % job_name

        dialog_opened_at = time.monotonic()
        filename = self.check_valid_filename(filename)
        gcode_lines = self._gcode

        def upload() -> None:
            if self.isBusy():
                self.isBusy_error_message()
                return
            if filename != "":
                self._gcode = gcode_lines
                self._startPrint(filename)

        # The status was checked before the dialog, so only ask again when it was open for long
        dialog_was_long = time.monotonic() - dialog_opened_at > MAX_STATUS_AGE
        if filename == "" or not dialog_was_long or not self._wait_for_status(upload):
            upload()

    def _messageBoxCallback(self, button):
        if button == QMessageBox.StandardButton.Yes:
            self.startPrint()
        else:
            CuraApplication.getInstance().getController().setActiveStage(
                "PrepareStage")

    def _startPrint(self, file_name="cura_file.gcode"):
        active_machine = Application.getInstance().getGlobalContainerStack()
        if not active_machine:
            return
        if self._is_upload_running():
            self.show_error_message(self._translations.get("error_2"))
            return
        self._prepare_upload()
        try:
            active_machine.setMetaDataEntry(Constants.SAVE_PATH, "")
            self.show_progress_message()
            progress_message = self._progress_message
            Logger.log(
                "d", "mks file name: " + file_name + " original file name: " + Application.getInstance().
                getPrintInformation().jobName.strip())
            
            parts = []
            last_process_events = time.time()
            for line in self._gcode:
                parts.append(line)
                if time.time() > last_process_events + 0.05:
                    QCoreApplication.processEvents()
                    last_process_events = time.time()
            if self._progress_message is not progress_message:
                Logger.log("i", "MKS upload cancelled while preparing the file")
                return
            single_string_file_data = "".join(parts)

            self.sendfile(file_name, single_string_file_data)
            
            self._gcode = None
        except IOError as e:
            self.got_ioerror(e)
        except Exception as e:
            self.got_exeption(e)

    def _printFile(self):
        self._sendCommand("M23 " + self._last_file_name)
        self._sendCommand("M24")

    def _onUploadProgress(self, bytes_sent: int, bytes_total: int, generation: int = None):
        if generation is not None and generation != self._upload_generation:
            return  # belongs to a cancelled upload
        if self._progress_message is None or bytes_total <= 0:
            return
        new_progress = bytes_sent / bytes_total * 100
        # Treat upload progress as response, uploads can take longer than the timeout.
        self._last_response_time = time.time()
        if new_progress > self._progress_message.getProgress():
            self._progress_message.show()
            self._progress_message.setProgress(new_progress)

    def _onUploadFinished(self, result, http_status, detail, generation=None):
        if generation is not None and generation != self._upload_generation:
            Logger.log("d", "MKS upload: ignoring result of a cancelled upload (%s)" % result)
            return
        self._uploader = None
        self._isSending = False
        if self._progress_message is not None:
            self._progress_message.hide()
            self._progress_message = None

        if result == UploadResult.OK and self._upload_error_seen:
            Logger.log("w", "MKS upload: the printer reported an error, upload is not confirmed")
            result = UploadResult.OK_NO_RESPONSE
        self._upload_failed_at = None if result == UploadResult.OK else time.monotonic()

        if result == UploadResult.CANCELLED:
            Logger.log("i", "MKS upload cancelled")
        elif result in (UploadResult.OK, UploadResult.OK_NO_RESPONSE):
            start_print = result == UploadResult.OK and self.is_print_auto_start_enabled()
            if result != UploadResult.OK:
                key = "file_send_unconfirmed"
            elif start_print and not self.isSocketInConnectedState():
                Logger.log("w", "MKS upload: no connection, auto start skipped")
                key = "print_not_started"
            else:
                key = "file_send_success"
            self.show_error_message(self._translations.get(key))
            # The next upload may be checked before the printer sends a new file list
            if not utils.file_exists(self.sdFiles, self._last_file_name):
                self.sdFiles.append(self._last_file_name)
                self.sdFilesChanged.emit()
            meta_data = Application.getInstance().getGlobalContainerStack().getMetaData()
            if Constants.AUTO_MONITOR_TAB in meta_data:
                CuraApplication.getInstance().getController().setActiveStage("MonitorStage")
            self._sendCommand("M20")
            # Only start printing a file the module has confirmed ({"err":0}).
            if start_print:
                self._printFile()
            elif self.is_print_auto_start_enabled():
                Logger.log("w", "MKS upload not confirmed, auto start skipped")
        else:
            Logger.log("e", "MKS upload failed (%s, HTTP %s): %s" % (result, http_status, detail))
            self.show_error_message(self._translations.get("file_send_failed"))

        self._update_timer.start()

    def _setHeadPosition(self, x, y, z, speed):
        self._sendCommand("G0 X%s Y%s Z%s F%s" % (x, y, z, speed))

    def _setHeadX(self, x, speed):
        self._sendCommand("G0 X%s F%s" % (x, speed))

    def _setHeadY(self, y, speed):
        self._sendCommand("G0 Y%s F%s" % (y, speed))

    def _setHeadZ(self, z, speed):
        self._sendCommand("G0 Z%s F%s" % (z, speed))

    def _homeHead(self):
        # Logger.log("e", "_homeHead_homeHead---------------")
        self._sendCommand("G28 X Y")

    def _homeBed(self):
        self._sendCommand("G28 Z")

    def _moveHead(self, x, y, z, speed):
        self._sendCommand(
            ["G91", "G0 X%s Y%s Z%s F%s" % (x, y, z, speed), "G90"])

    def _update(self):
        if self.isSocketInConnectedState():
            had_commands = not self._command_queue.empty()
            self.write_socket_data()
            # The interval of the user starts after the first answer of the printer. A tick with
            # commands asks for no status, so the next one follows soon to show their effect.
            if (not had_commands and self._connection_state == ConnectionState.Connected
                    and self._update_timer.interval() != self._poll_interval):
                self._update_timer.setInterval(self._poll_interval)
        elif self._reconnect_enabled:
            Logger.log("d", "MKS wifi reconnecting")
            # Not disconnect(): it would hide the message about the last upload
            self._close_connection()
            self.connect()
        elif (self._socket is None
              or self._socket.state() == QTcpSocket.SocketState.UnconnectedState):
            Logger.log("d", "MKS wifi connection lost, automatic reconnection is off")
            was_connecting = self._connection_state == ConnectionState.Connecting
            self._close_connection()
            if was_connecting:
                self._show_separate_message("connection_failed")
            # A second close would disconnect readyRead again, which raises TypeError
            self._socket = None

    def _log_traffic(self, text: str) -> None:
        # Every few seconds there is a new line, too much for cura.log unless support needs it
        stack = Application.getInstance().getGlobalContainerStack()
        if stack and Constants.DEBUG_LOG in stack.getMetaData():
            Logger.log("d", text.replace("\r", " ").replace("\n", " "))

    def write_socket_data(self):
        if self._socket is None:
            Logger.log("w", "Socket not found") 
            return
        print_start = self._take_print_start()
        print_waits = bool(print_start) and not self._print_allowed
        if print_waits and self._is_print_check_expired():
            Logger.log("w", "The printer did not report idle, dropped the waiting print command")
            self._print_check_started_at = None
            self._show_separate_message("print_printer_not_ready")
            self._discard_print_start(print_start)
            print_start = []
            print_waits = False
        request_status = print_waits or not (print_start or self._command_queue.qsize())
        _send_data = "M105\r\nM997\r\n" if request_status else ""
        if print_start and not print_waits:
            for command in print_start:
                self._log_traffic("_send_data: %s" % command)
                self._socket.write(command.encode(sys.getfilesystemencoding()))
            self._print_check_started_at = None
        if self.isBusy():
            _send_data += "M994\r\nM992\r\nM27\r\n"
        while self._command_queue.qsize() > 0:
            _queue_data = self._command_queue.get()
            names = self._command_names(_queue_data)
            if "M24" in names:
                self._log_traffic("_send_data: %s" % _queue_data)
                self._socket.write(
                    _queue_data.encode(sys.getfilesystemencoding()))
                continue
            if self.isBusy() and "M20" in names:
                self._file_list_needed = True
                continue
            _send_data += _queue_data
        if print_waits:
            for command in print_start:
                self._command_queue.put(command)
            if self._print_check_started_at is None:
                self._print_check_started_at = time.monotonic()
        if self.isSocketInConnectedState():
            if _send_data:
                self._log_traffic("_send_data: %s" % _send_data)
            self._socket.write(_send_data.encode(sys.getfilesystemencoding()))
            if request_status:
                self._expect_answer()
        self._socket.flush()

    def _setJobState(self, job_state):
        command = None
        if job_state == "abort":
            command = "M26"
        elif job_state == "print":
            if self._isPause:
                command = "M25"
            else:
                command = "M24"
        elif job_state == "pause":
            command = "M25"
        if command:
            self._sendCommand(command)

    @pyqtSlot()
    def cancelPrint(self):
        # Logger.log("e", "cancelPrint: %s" % str(self._isPause))
        self._sendCommand("M26")

    @pyqtSlot()
    def pausePrint(self):
        # if self.printers[0].state == "paused":
        # Logger.log("e", "pausePrint: %s" % str(self._isPause))
        if self._isPause:
            self._ischanging = True
            self._sendCommand("M24")
        else:
            self._sendCommand("M25")

    @pyqtSlot()
    def resumePrint(self):
        # Logger.log("e", "resumePrint: %s" % str(self._isPause))
        if self._isPause:
            self._ischanging = True
        self._sendCommand("M24")

    def printer_set_connect(self):
        self._sendCommand("M20")
        self.setConnectionState(ConnectionState.Connected)
        self.setConnectionText(self._translations.get("connected"))

    def get_current_temp(self, temp):
        return float(temp[0:temp.find("/")])

    def get_target_temp(self, temp):
        return float(temp[temp.find("/") + 1:len(temp)])

    def printer_info_update(self, info):
        printer = self.printers[0]
        t0_temp = info[info.find("T0:") + len("T0:"):info.find("T1:")]
        t1_temp = info[info.find("T1:") + len("T1:"):info.find("@:")]
        bed_temp = info[info.find("B:") + len("B:"):info.find("T0:")]
        printer.updateBedTemperature(self.get_current_temp(bed_temp))
        printer.updateTargetBedTemperature(self.get_target_temp(bed_temp))
        extruder0 = printer.extruders[0]
        extruder0.updateHotendTemperature(self.get_current_temp(t0_temp))
        extruder0.updateTargetHotendTemperature(self.get_target_temp(t0_temp))
        if self._number_of_extruders > 1:
            extruder1 = printer.extruders[1]
            extruder1.updateHotendTemperature(self.get_current_temp(t1_temp))
            extruder1.updateTargetHotendTemperature(self.get_target_temp(t1_temp))

    def printer_get_print_job(self):
        printer = self.printers[0]
        if printer.activePrintJob is None:
            print_job = PrintJobOutputModel(output_controller=self._output_controller)
            printer.updateActivePrintJob(print_job)
        else:
            print_job = printer.activePrintJob
        return print_job

    def printer_update_state(self, info):
        printer = self.printers[0]
        job_state = "offline"
        if "IDLE" in info:
            self._isPrinting = False
            self._isPause = False
            job_state = 'idle'
            printer.acceptsCommands = True
            if self._file_list_needed:
                self._file_list_needed = False
                self._sendCommand("M20")
        elif "PRINTING" in info:
            self._isPrinting = True
            self._isPause = False
            job_state = 'printing'
            printer.acceptsCommands = False
        elif "PAUSE" in info:
            self._isPrinting = False
            self._isPause = True
            job_state = 'paused'
            printer.acceptsCommands = False
        if self._isPrinting:
            self._ischanging = False
        if self._states_without_temperature is not None:
            self._states_without_temperature += 1
        if self._is_board_silent():
            if self._states_without_temperature == MAX_STATES_WITHOUT_TEMPERATURE:  # only once
                Logger.log("w", "MKS wifi: %s, but no temperatures from the main board" % info)
                self._show_separate_message("board_silent")
            self._set_status_lost()
            return
        print_job = self.printer_get_print_job()
        print_job.updateState(job_state)
        printer.updateState(job_state)
        if job_state != "offline":  # an unknown answer says nothing about the printer
            self._check_waiting_print()
            self._on_status_answer()

    def printer_update_printing_filename(self, info):
        if self.isBusy() and info.rfind("/") != -1:
            self._printing_filename = info[info.rfind("/") + 1:info.rfind(";")]
        else:
            self._printing_filename = ""
        self.printer_get_print_job().updateName(self._printing_filename)

    def printer_update_printing_time(self, info):
        if self.isBusy():
            tm = info[info.find("M992") + len("M992"):len(info)].replace(" ", "")
            mms = tm.split(":")
            self._printing_time = int(mms[0]) * 3600 + int(mms[1]) * 60 + int(mms[2])
        else:
            self._printing_time = 0 
        self.printer_get_print_job().updateTimeElapsed(self._printing_time)

    def printer_update_totaltime(self, info):
        totaltime = 0
        if self.isBusy():
            self._printing_progress = int(info[info.find("M27") + len("M27"):len(info)].replace(" ", ""))
            if self._printing_progress == 0:
                totaltime = self._printing_time
            else:
                totaltime = int(self._printing_time / self._printing_progress * 100)
        else:
            self._printing_progress = 0
            totaltime = self._printing_time
        self.printer_get_print_job().updateTimeTotal(totaltime)

    @staticmethod
    def _is_file_name(line: str) -> bool:
        # The answer with the name of the printed file has a path and a size: "1:/a.gcode;123"
        return (line.lower().endswith(("gcode", "gco", ".g"))
                and not any(character in line for character in ":/;"))

    def printer_file_list_parse(self, info):
        if 'Begin file list' in info:
            self._sdFileList = True
            self.sdFiles = []
            self.last_update_time = time.time()
            return True
        if 'End file list' in info:
            self._sdFileList = False
            self.sdFilesChanged.emit()
            return True
        if self._sdFileList:
            filename = info.replace("\n", "").replace("\r", "")
            if filename.lower().endswith("gcode") or filename.lower().endswith("gco") or filename.lower().endswith(".g"):
                self.sdFiles.append(filename)
            return True
        return False

    def printer_upload_routine(self):
        if self._upload_failed_at is not None and time.monotonic() - self._upload_failed_at < LATE_UPLOAD_ERROR_PERIOD:
            # The printer does not say which file it means, most likely the previous one.
            # Do not stop the current upload, but do not trust its result either.
            Logger.log("w", "MKS upload: printer error shortly after a cancelled or failed upload")
            self._upload_error_seen = True
            return
        self._drop_print_commands()
        self._sendCommand("M20")
        self._abort_upload()
        if self._progress_message is not None:
            self._progress_message.hide()
            self._progress_message = None
        if self._error_message is not None:
            self._error_message.hide()
            self._error_message = None
        self._error_message = Message(self._translations.get("file_send_failed"))
        self._error_message.show()
        self._update_timer.start()

    def read_line(self, line):
        # First, because a file name can look like another answer, for example "BOLT01.gcode"
        # or "M27_nut.gcode". A file missing in the list could be overwritten without a question.
        if self._sdFileList and self._is_file_name(line):
            self.printer_file_list_parse(line)
            return
        if "B:" in line and "T0:" in line:
            self._states_without_temperature = 0
            self.printer_info_update(line)
            return
        if line.startswith("M997"):
            self.printer_update_state(line)
            return
        if line.startswith("M994"):
            self.printer_update_printing_filename(line)
            return
        if line.startswith("M992"):
            self.printer_update_printing_time(line)
            return
        if line.startswith("M27"):
            self.printer_update_totaltime(line)
            return
        if self.printer_file_list_parse(line):
            return
        if line.startswith("Upload"):
            self.printer_upload_routine()

    def on_read(self):
        if not self._socket:
            self.disconnect()
            return
        self._answer_timer.stop()
        # An error can come before a line is read
        received = b""
        try:
            if self._connection_state != ConnectionState.Connected:
                self.printer_set_connect()
            if not self._printers:
                self._createPrinterList()
            while self._socket.canReadLine():
                # Kept before decoding, so that the warning can show an unreadable answer
                received = self._socket.readLine().data()
                s = str(received, encoding=sys.getfilesystemencoding())
                s = s.replace("\r", "").replace("\n", "")
                self._log_traffic("mks recv: " + s)
                self.read_line(s)
        except Exception as e:
            Logger.logException(
                "w", "MKS: error while parsing printer response %r: %s" % (received, e))

    def _updateTargetBedTemperature(self, temperature):
        if self._target_bed_temperature == temperature:
            return False
        self._target_bed_temperature = temperature
        self.targetBedTemperatureChanged.emit()
        return True

    def _createPrinterList(self):
        printer = PrinterOutputModel(
            output_controller=self._output_controller,
            number_of_extruders=self._number_of_extruders)
        printer.updateName(self.name)
        self._printers = [printer]
        self.printersChanged.emit()

    def _onOptionStateChanged(self, optstate):
        # Same storage as MachineConfig.setPrintAutostart: the key only exists when
        # enabled (is_print_auto_start_enabled checks for presence, so "False" was "on").
        active_machine = Application.getInstance().getGlobalContainerStack()
        if optstate:
            active_machine.setMetaDataEntry(Constants.AUTO_PRINT, "true")
        else:
            active_machine.setMetaDataEntry(Constants.AUTO_PRINT, None)
            active_machine.removeMetaDataEntry(Constants.AUTO_PRINT)

    def _cancelSendGcode(self, message_id, action_id):
        self._update_timer.start()
        self._isPrinting = False
        self._abort_upload()
        if self._progress_message is not None:
            self._progress_message.hide()
            self._progress_message = None

    def CreateMKSController(self):
        Logger.log("d", "Creating additional ui components for mkscontroller.")
        self.__additional_components_view = Application.getInstance(
        ).createQmlComponent(self._monitor_view_qml_path, {"manager": self})
        # trlist = CuraApplication.getInstance()._additional_components
        # for comp in trlist:
        Logger.log("w", "create mkscontroller ")
        if not self.__additional_components_view:
            Logger.log("w", "Could not create ui components for tft35.")

    def _onGlobalContainerChanged(self) -> None:
        self._global_container_stack = Application.getInstance(
        ).getGlobalContainerStack()
        if not self._global_container_stack:
            return
        definitions = self._global_container_stack.definition.findDefinitions(
            key="cooling")
        if definitions:
            Logger.log("d", definitions[0].label)

    def _createFlattenedContainerInstance(self, instance_container1,
                                          instance_container2):
        """Create a new container with container 2 as base and container 1 written over it."""

        flat_container = InstanceContainer(instance_container2.getName())

        # The metadata includes id, name and definition
        flat_container.setMetaData(
            copy.deepcopy(instance_container2.getMetaData()))

        if instance_container1.getDefinition():
            flat_container.setDefinition(
                instance_container1.getDefinition().getId())

        for key in instance_container2.getAllKeys():
            flat_container.setProperty(
                key, "value", instance_container2.getProperty(key, "value"))

        for key in instance_container1.getAllKeys():
            flat_container.setProperty(
                key, "value", instance_container1.getProperty(key, "value"))

        return flat_container

    def _prepareResult(self, escaped_string, prefix, prefix_length):
        # Introduce line breaks so that each comment is no longer than 80 characters. Prepend each line with the prefix.
        result = ""

        # Lines have 80 characters, so the payload of each line is 80 - prefix.
        for pos in range(0, len(escaped_string), 80 - prefix_length):
            result += prefix + \
                escaped_string[pos: pos + 80 - prefix_length] + "\n"

        return result

    def _serialiseSettings(self, stack):
        """Serialises a container stack to prepare it for writing at the end of the g-code.
        The settings are serialised, and special characters (including newline)
        are escaped.
        :param stack: A container stack to serialise.
        :return: A serialised string of the settings.
        """
        container_registry = self._application.getContainerRegistry()

        # The prefix to put before each line.
        prefix = self._setting_keyword + str(MKSOutputDevice.version) + " "
        prefix_length = len(prefix)

        quality_type = stack.quality.getMetaDataEntry("quality_type")
        container_with_profile = stack.qualityChanges
        machine_definition_id_for_quality = ContainerTree.getInstance(
        ).machines[stack.definition.getId()].quality_definition
        if container_with_profile.getId() == "empty_quality_changes":
            # If the global quality changes is empty, create a new one
            quality_name = container_registry.uniqueName(
                stack.quality.getName())
            quality_id = container_registry.uniqueName(
                (stack.definition.getId() + "_" +
                 quality_name).lower().replace(" ", "_"))
            container_with_profile = InstanceContainer(quality_id)
            container_with_profile.setName(quality_name)
            container_with_profile.setMetaDataEntry("type", "quality_changes")
            container_with_profile.setMetaDataEntry("quality_type",
                                                    quality_type)
            # For extruder stacks, the quality changes should include an intent category.
            if stack.getMetaDataEntry("position") is not None:
                container_with_profile.setMetaDataEntry(
                    "intent_category",
                    stack.intent.getMetaDataEntry("intent_category",
                                                  "default"))
            container_with_profile.setDefinition(
                machine_definition_id_for_quality)
            container_with_profile.setMetaDataEntry(
                "setting_version",
                stack.quality.getMetaDataEntry("setting_version"))

        flat_global_container = self._createFlattenedContainerInstance(
            stack.userChanges, container_with_profile)
        # If the quality changes is not set, we need to set type manually
        if flat_global_container.getMetaDataEntry("type", None) is None:
            flat_global_container.setMetaDataEntry("type", "quality_changes")

        # Ensure that quality_type is set. (Can happen if we have empty quality changes).
        if flat_global_container.getMetaDataEntry("quality_type",
                                                  None) is None:
            flat_global_container.setMetaDataEntry(
                "quality_type",
                stack.quality.getMetaDataEntry("quality_type", "normal"))

        # Get the machine definition ID for quality profiles
        flat_global_container.setMetaDataEntry(
            "definition", machine_definition_id_for_quality)

        serialized = flat_global_container.serialize()
        data = {"global_quality": serialized}

        all_setting_keys = flat_global_container.getAllKeys()
        for extruder in stack.extruderList:
            extruder_quality = extruder.qualityChanges
            if extruder_quality.getId() == "empty_quality_changes":
                # Same story, if quality changes is empty, create a new one
                quality_name = container_registry.uniqueName(
                    stack.quality.getName())
                quality_id = container_registry.uniqueName(
                    (stack.definition.getId() + "_" +
                     quality_name).lower().replace(" ", "_"))
                extruder_quality = InstanceContainer(quality_id)
                extruder_quality.setName(quality_name)
                extruder_quality.setMetaDataEntry("type", "quality_changes")
                extruder_quality.setMetaDataEntry("quality_type", quality_type)
                extruder_quality.setDefinition(
                    machine_definition_id_for_quality)
                extruder_quality.setMetaDataEntry(
                    "setting_version",
                    stack.quality.getMetaDataEntry("setting_version"))

            flat_extruder_quality = self._createFlattenedContainerInstance(
                extruder.userChanges, extruder_quality)
            # If the quality changes is not set, we need to set type manually
            if flat_extruder_quality.getMetaDataEntry("type", None) is None:
                flat_extruder_quality.setMetaDataEntry("type",
                                                       "quality_changes")

            # Ensure that extruder is set. (Can happen if we have empty quality changes).
            if flat_extruder_quality.getMetaDataEntry("position",
                                                      None) is None:
                flat_extruder_quality.setMetaDataEntry(
                    "position", extruder.getMetaDataEntry("position"))

            # Ensure that quality_type is set. (Can happen if we have empty quality changes).
            if flat_extruder_quality.getMetaDataEntry("quality_type",
                                                      None) is None:
                flat_extruder_quality.setMetaDataEntry(
                    "quality_type",
                    extruder.quality.getMetaDataEntry("quality_type",
                                                      "normal"))

            # Change the default definition
            flat_extruder_quality.setMetaDataEntry(
                "definition", machine_definition_id_for_quality)

            extruder_serialized = flat_extruder_quality.serialize()
            data.setdefault("extruder_quality", []).append(extruder_serialized)

            all_setting_keys.update(flat_extruder_quality.getAllKeys())

        # Check if there is any profiles
        if not all_setting_keys:
            Logger.log(
                "i",
                "No custom settings found, not writing settings to g-code.")
            return ""

        json_string = json.dumps(data)

        # Escape characters that have a special meaning in g-code comments.
        pattern = re.compile("|".join(
            MKSOutputDevice.escape_characters.keys()))

        # Perform the replacement with a regular expression.
        escaped_string = pattern.sub(
            lambda m: MKSOutputDevice.escape_characters[re.escape(m.group(0))],
            json_string)

        return self._prepareResult(escaped_string, prefix, prefix_length)
