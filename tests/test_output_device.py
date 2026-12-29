# Copyright (c) 2026
# MKS Plugin is released under the terms of the AGPLv3 or higher.

# Tests for the upload handling in MKSOutputDevice. Cura, Uranium and PyQt6 are
# replaced by small stand-ins, so they do not need to be installed.

from queue import Queue
from unittest.mock import MagicMock

import pytest
from plugin_loader import load_plugin_module


class FakeTimer:
    def __init__(self, active):
        self.active = active
        self.intervals = []  # every value that was set, the last one is used
        self.timeout = MagicMock()

    def interval(self):
        return self.intervals[-1]

    def setInterval(self, interval):
        self.intervals.append(interval)

    def setSingleShot(self, single_shot):
        pass

    def isActive(self):
        return self.active

    def start(self):
        self.active = True

    def stop(self):
        self.active = False


class Env:
    """An output device with a fake printer, dialog and uploader."""

    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        self.module = load_plugin_module("MKSOutputDevice")
        self.metadata = {}
        self.now = 1000
        self.uploads = []
        self.dialogs = []
        self.dialog_replies = []

        env = self

        class FakeUploader(self.module.MKSUploader):
            start_error = None

            def start(self):
                if FakeUploader.start_error:
                    raise FakeUploader.start_error
                self.cancelled = False
                env.uploads.append(self)

            def cancel(self):
                self.cancelled = True

            def finish(self, result="ok"):
                self._on_finished(result, 200, "")

        self.uploader_class = self.module.MKSUploader = FakeUploader

        stack = MagicMock()
        stack.getMetaData.return_value = self.metadata
        stack.getMetaDataEntry.side_effect = self.metadata.get
        self.app = MagicMock()
        self.app.getVersion.return_value = "5.14.0"
        self.app.getGlobalContainerStack.return_value = stack
        self.app.getMultiBuildPlateModel.return_value.activeBuildPlate = 0
        self.scene = self.app.getController.return_value.getScene.return_value
        self.module.Application.getInstance.return_value = self.app
        self.module.CuraApplication.getInstance.return_value = self.app
        # Every look at the clock is a second later, so processEvents() always runs
        clock = iter(range(10 ** 9))
        self.module.time = MagicMock(time=lambda: next(clock), monotonic=lambda: self.now)

        self.module.QTimer = lambda: FakeTimer(active=False)

        # The real __init__ is used, so a missing attribute is noticed
        device = self.device = self.module.MKSOutputDevice("mks:127.0.0.1", "127.0.0.1", {})
        device._socket = MagicMock()
        device._printers = device.printers = [MagicMock()]
        device._update_timer.start()
        self.connected = True
        device.isSocketInConnectedState = lambda: self.connected
        device.show_dialog = self._show_dialog

    def _show_dialog(self, filename, label, title):
        self.dialogs.append(filename)
        return self.dialog_replies.pop(0)

    def print_job(self, name, gcode="G28\n"):
        """"Print over ..." button"""
        self.app.getPrintInformation.return_value.jobName = name
        self.scene.gcode_dict = {0: [";SETTING_3 {}\n", gcode]}
        self.device.requestWrite(None)

    def upload_file(self, name):
        """"Upload file" button on the monitor page"""
        path = self.tmp_path / (name + ".gcode")
        path.write_bytes(b"G28\n")
        self.module.QFileDialog.getOpenFileName.return_value = (path.as_posix(), "")
        self.device.selectFileToUplload()

    def on_process_events(self, callback):
        """Runs the callback once, while the G-code is being prepared"""
        callbacks = [callback]
        self.module.QCoreApplication.processEvents.side_effect = lambda: callbacks and callbacks.pop()()

    def sent(self, command):
        """How often the command was written to the socket"""
        return sum(call.args[0].count(command.encode()) for call in self.device._socket.write.call_args_list)

    def names(self):
        return [upload._filename for upload in self.uploads]

    def messages(self):
        return [call.args[0] for call in self.module.Message.call_args_list]

    def commands(self):
        return [command.strip() for command in self.device._command_queue.queue]


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


@pytest.fixture(params=["print_job", "upload_file"])
def send(request, env):
    """Both ways to send a file must behave the same"""
    return getattr(env, request.param)


AUTO_PRINT = "mks_print_autostart"
MAX_LEN = "mks_max_filename_len"


# -- 1. existing files must not be overwritten --------------------------------

def test_sanitized_name_is_renamed_when_it_exists(env, send):
    env.metadata[env.module.Constants.AUTO_FILE_RENAMING] = "true"
    env.device.sdFiles = ["my_part.gcode"]
    send("my part")
    assert env.names() == ["my_part1.gcode"]


def test_user_is_asked_when_sanitized_name_exists(env, send):
    env.device.sdFiles = ["my_part.gcode"]
    env.dialog_replies = ["other part.gcode"]
    send("my part")
    assert env.dialogs == ["my_part.gcode"]
    assert env.names() == ["other_part.gcode"]


def test_name_typed_in_the_dialog_is_checked_again(env, send):
    env.device.sdFiles = ["a.gcode", "my_part.gcode"]
    env.dialog_replies = ["my part.gcode", "b.gcode"]
    send("a")
    assert env.dialogs == ["a.gcode", "my_part.gcode"]
    assert env.names() == ["b.gcode"]


def test_uploaded_name_is_known_before_the_printer_sends_a_new_list(env, send):
    env.metadata[env.module.Constants.AUTO_FILE_RENAMING] = "true"
    send("模型")
    env.uploads[0].finish()
    env.device.sdFilesChanged.emit.assert_called_once_with()
    send("零件")
    assert env.names() == ["cura_file.gcode", "cura_file1.gcode"]


def test_failed_upload_is_not_added_to_the_file_list(env):
    env.print_job("part")
    env.uploads[0].finish("failed")
    assert env.device.sdFiles == []


def test_upper_and_lower_case_are_the_same_file(env, send):
    env.metadata[env.module.Constants.AUTO_FILE_RENAMING] = "true"
    env.device.sdFiles = ["part.gcode", "PART1.GCODE"]
    send("Part")
    assert env.names() == ["Part2.gcode"]


def test_user_is_asked_when_only_the_case_differs(env, send):
    env.device.sdFiles = ["part.gcode"]
    env.dialog_replies = [""]
    send("Part")
    assert env.dialogs == ["Part.gcode"]
    assert env.uploads == []


@pytest.mark.parametrize("busy_state", ["M997 PRINTING", "M997 PAUSE"])
def test_file_list_is_loaded_when_the_printer_becomes_idle(env, busy_state):
    env.device.refreshSDFiles()  # queued on connect, before the state is known
    env.device.read_line(busy_state)
    env.device.write_socket_data()
    assert env.sent("M20") == 0
    env.device.read_line("M997 IDLE")
    env.device.write_socket_data()
    assert env.sent("M20") == 1
    env.device.read_line("M997 IDLE")
    env.device.write_socket_data()
    assert env.sent("M20") == 1


def test_file_list_is_not_requested_again_without_need(env):
    env.device.read_line("M997 IDLE")
    assert env.commands() == []


def test_file_list_requested_while_busy_is_loaded_later(env):
    env.device.read_line("M997 PRINTING")
    env.device.refreshSDFiles()
    env.device.read_line("M997 IDLE")
    assert env.commands() == ["M20"]


def test_sendfile_cleans_the_name_itself(env):
    env.device.sendfile("a b.gcode", "G28")
    assert env.names() == ["a_b.gcode"]


def test_cyrillic_is_transliterated(env, send):
    send("Деталь")
    assert env.names() == ["Detal.gcode"]


def test_closing_the_rename_dialog_sends_nothing(env, send):
    env.device.sdFiles = ["part.gcode"]
    env.dialog_replies = [""]
    send("part")
    assert env.uploads == []
    assert env.device._update_timer.active


@pytest.mark.parametrize("limit", ["0", "5", "6", "7", "9"])
def test_very_small_name_limit_does_not_loop(env, limit):
    env.metadata.update({env.module.Constants.AUTO_FILE_RENAMING: "true", MAX_LEN: limit})
    env.device.sdFiles = ["cura.gcode", "cura_file.gcode"]
    env.print_job("模型")
    assert len(env.names()) == 1
    assert env.names()[0] not in env.device.sdFiles


def test_name_limit_is_respected(env, send):
    env.metadata.update({env.module.Constants.AUTO_FILE_RENAMING: "true", MAX_LEN: "12"})
    send("my part long name")
    assert env.names() == ["my_par.gcode"]


# -- 2. no upload may keep running without its progress window ----------------

def test_failure_reported_by_the_printer_stops_the_upload(env, send):
    env.metadata[AUTO_PRINT] = "true"
    send("a")
    env.device.read_line("Upload failed")
    assert env.uploads[0].cancelled
    env.uploads[0].finish()  # late answer
    assert env.commands() == ["M20"]
    send("b")
    assert env.names() == ["a.gcode", "b.gcode"]


def test_disconnect_stops_the_upload(env, send):
    env.metadata[AUTO_PRINT] = "true"
    send("a")
    env.device.disconnect()
    assert env.uploads[0].cancelled
    env.uploads[0].finish()  # must not wake up the removed printer
    assert not env.device._update_timer.active
    assert env.commands() == []


def test_cancel_button_stops_the_upload(env, send):
    send("a")
    env.device._cancelSendGcode(None, None)
    assert env.uploads[0].cancelled
    assert env.device._progress_message is None
    assert env.device._update_timer.active


def test_late_answer_of_a_cancelled_upload_does_not_affect_the_next_one(env, send):
    env.metadata[AUTO_PRINT] = "true"
    send("a")
    env.device._cancelSendGcode(None, None)
    send("b")
    env.uploads[0].finish()
    assert env.commands() == []
    assert env.device._uploader is env.uploads[1]
    assert env.device._progress_message is not None


def test_late_error_of_a_cancelled_upload_does_not_stop_the_next_one(env, send):
    send("a")
    env.device._cancelSendGcode(None, None)
    send("b")
    env.device.read_line("Upload failed")
    assert not env.uploads[1].cancelled
    assert env.device._progress_message is not None


def test_late_error_of_a_failed_upload_does_not_stop_the_next_one(env, send):
    send("a")
    env.uploads[0].finish("failed")
    send("b")
    env.device.read_line("Upload failed")
    assert not env.uploads[1].cancelled


def test_error_is_not_ignored_long_after_a_cancelled_upload(env, send):
    send("a")
    env.device._cancelSendGcode(None, None)
    send("b")
    env.now += 60
    env.device.read_line("Upload failed")
    assert env.uploads[1].cancelled


def test_error_after_a_cancelled_upload_makes_the_next_one_unconfirmed(env, send):
    # The error may be about the current file, and the module confirms an upload
    # before the file is written to the SD card.
    env.metadata[AUTO_PRINT] = "true"
    send("a")
    env.device._cancelSendGcode(None, None)
    send("b")
    env.device.read_line("Upload failed")
    env.uploads[1].finish()
    assert env.commands() == ["M20"]
    assert env.messages()[-1].startswith("The printer did not confirm")
    send("c")
    env.uploads[2].finish()
    assert "M23 c.gcode" in env.commands()


def test_error_after_an_unconfirmed_upload_does_not_stop_the_next_one(env, send):
    send("a")
    env.uploads[0].finish("ok_no_response")
    send("b")
    env.device.read_line("Upload failed")
    assert not env.uploads[1].cancelled


@pytest.mark.parametrize("cancel_first", [False, True])
def test_error_after_a_confirmed_upload_stops_the_print(env, send, cancel_first):
    env.metadata[AUTO_PRINT] = "true"
    if cancel_first:
        send("a")
        env.device._cancelSendGcode(None, None)
    send("b")
    env.uploads[-1].finish()
    env.device.read_line("Upload failed")
    assert set(env.commands()) == {"M20"}
    assert env.messages()[-1].startswith("Send file to printer failed")


def test_user_is_told_when_a_disconnect_stops_the_upload(env, send):
    send("a")
    env.device.disconnect()
    assert "Upload was cancelled, the connection to the printer was closed." in env.messages()


def test_disconnect_without_upload_shows_no_message(env):
    env.device.disconnect()
    assert env.messages() == []


@pytest.mark.parametrize("error", [RuntimeError("can't start new thread"), OSError("no network")])
def test_upload_that_cannot_start_does_not_block_the_next_one(env, send, error):
    env.uploader_class.start_error = error
    send("a")
    env.uploader_class.start_error = None
    send("b")
    assert env.names() == ["b.gcode"]


# -- 3. a refused upload must not change the running one ----------------------

@pytest.mark.parametrize("window_visible", [True, False])
def test_second_upload_is_refused_and_changes_nothing(env, send, window_visible):
    env.metadata[AUTO_PRINT] = "true"
    send("a")
    if not window_visible:
        env.device._progress_message = None
    progress_message = env.device._progress_message
    send("b")
    assert env.names() == ["a.gcode"]
    assert not env.device._update_timer.active
    assert env.device._progress_message is progress_message
    env.uploads[0].finish()
    assert env.commands() == ["M20", "M23 a.gcode", "M24"]


def test_unconfirmed_upload_is_not_started(env, send):
    env.metadata[AUTO_PRINT] = "true"
    send("a")
    env.uploads[0].finish("ok_no_response")
    assert env.commands() == ["M20"]


def test_waiting_print_command_is_dropped_by_the_next_upload(env, send):
    env.metadata[AUTO_PRINT] = "true"
    send("a")
    env.uploads[0].finish()
    send("b")
    assert "The waiting print command was cancelled, because a new upload was started." in env.messages()
    env.device._cancelSendGcode(None, None)
    assert env.commands() == ["M20"]


def test_unreadable_file_does_not_drop_the_waiting_print_command(env):
    env.metadata[AUTO_PRINT] = "true"
    env.print_job("a")
    env.uploads[0].finish()
    env.module.QFileDialog.getOpenFileName.return_value = ((env.tmp_path / "missing.gcode").as_posix(), "")
    env.device.selectFileToUplload()
    assert env.commands() == ["M20", "M23 a.gcode", "M24"]
    assert env.device._update_timer.active


def test_user_is_told_when_the_print_cannot_be_started(env, send):
    env.metadata[AUTO_PRINT] = "true"
    send("a")
    env.connected = False
    env.uploads[0].finish()
    assert env.commands() == []
    assert env.messages()[-1] == "The file was sent, but the print could not be started: no connection to the printer."


@pytest.mark.parametrize("result", ["ok", "ok_no_response", "failed"])
def test_result_message_stays_visible_when_the_plugin_reconnects(env, send, result):
    env.metadata[AUTO_PRINT] = "true"
    send("a")
    env.connected = False
    env.uploads[0].finish(result)
    message = env.device._error_message
    old_socket = env.device._socket
    env.device._update()
    message.hide.assert_not_called()
    assert env.device._error_message is message  # the next message still replaces it
    old_socket.close.assert_called()
    assert env.device._socket is not old_socket
    assert env.device._update_timer.active


# -- 5. cancelling while the file is still being prepared ---------------------

def test_cancel_while_preparing_sends_nothing(env):
    env.on_process_events(lambda: env.device._cancelSendGcode(None, None))
    env.print_job("a")
    assert env.uploads == []
    assert env.device._update_timer.active


def test_disconnect_while_preparing_sends_nothing(env):
    env.on_process_events(env.device.disconnect)
    env.print_job("a")
    assert env.uploads == []
    assert not env.device._update_timer.active


def test_new_upload_after_cancel_while_preparing(env):
    def cancel_and_print_again():
        env.device._cancelSendGcode(None, None)
        env.print_job("b")

    env.on_process_events(cancel_and_print_again)
    env.print_job("a")
    assert env.names() == ["b.gcode"]
    assert not env.uploads[0].cancelled
    assert env.device._error_message is None


def test_second_print_while_preparing_is_refused(env):
    env.on_process_events(lambda: env.print_job("b"))
    env.print_job("a")
    assert env.names() == ["a.gcode"]
    assert not env.device._update_timer.active


# -- status updates continue when nothing is sent -----------------------------

def test_status_updates_continue_without_gcode(env):
    env.scene.gcode_dict = {}
    env.device.requestWrite(None)
    assert env.device._update_timer.active


def test_status_updates_continue_when_printer_is_busy(env):
    env.device._isPrinting = True
    env.print_job("a")
    assert env.uploads == []
    assert env.device._update_timer.active


def socket_connects(env):
    """Calls the handler of the connected signal, like Qt does"""
    env.device._socket.connected.connect.call_args.args[0]()


def printer_answers(env):
    """The first answer after connecting changes the state and asks for the file list"""
    env.device._socket.canReadLine.return_value = False
    env.device.on_read()


@pytest.mark.parametrize("stored, short, polling, reconnect", [
    (None, 2000, 2000, True), ("1", 1000, 1000, True), ("10", 2000, 10000, True),
    ("60", 2000, 60000, True), ("abc", 2000, 2000, True), ("-1", 2000, 2000, False)])
def test_update_interval_is_used_after_connecting(env, stored, short, polling, reconnect):
    if stored is not None:
        env.metadata[env.module.Constants.UPDATE_INTERVAL] = stored
    timer = env.device._update_timer
    env.device.connect()
    assert timer.interval() == polling  # a slow network needs time to connect
    assert timer.active
    assert env.device._reconnect_enabled is reconnect

    socket_connects(env)
    assert timer.interval() == short
    env.device._update()
    assert env.sent("M997") == 1
    assert timer.interval() == short  # no answer yet

    printer_answers(env)
    assert timer.interval() == short
    env.device._update()
    assert env.sent("M20") == 1
    assert timer.interval() == short  # a status request follows soon
    env.device._update()
    assert env.sent("M997") == 2
    assert timer.interval() == polling


def test_reconnect_attempts_use_the_interval(env):
    env.metadata[env.module.Constants.UPDATE_INTERVAL] = "60"
    env.device.connect()
    env.connected = False
    env.module.QTcpSocket.reset_mock()
    env.device._update()
    env.module.QTcpSocket.assert_called_once_with()
    assert env.device._update_timer.interval() == 60000
    assert env.device._update_timer.active


def test_reconnect_is_logged_without_the_debug_log(env):
    env.device.connect()
    env.connected = False
    env.module.Logger.log.reset_mock()
    env.device._update()
    lines = [call.args[1] for call in env.module.Logger.log.call_args_list]
    assert "MKS wifi reconnecting" in lines
    assert any(line.startswith("MKS socket connecting to ") for line in lines)


def test_established_connection_does_not_start_the_timer_during_an_upload(env, send):
    env.metadata[env.module.Constants.UPDATE_INTERVAL] = "60"
    env.device.connect()
    send("a")
    socket_connects(env)
    assert env.device._update_timer.interval() == 2000
    assert not env.device._update_timer.active


def socket_disconnects(env):
    """Calls the handler of the disconnected signal, like Qt does"""
    env.connected = False
    env.device._socket.disconnected.connect.call_args.args[0]()


def connect_and_poll(env, interval):
    env.metadata[env.module.Constants.UPDATE_INTERVAL] = interval
    env.device.connect()
    socket_connects(env)
    printer_answers(env)
    env.device._update()  # sends M20
    env.device._update()


def test_command_does_not_wait_for_a_long_interval(env):
    connect_and_poll(env, "60")
    timer = env.device._update_timer
    assert timer.interval() == 60000
    env.device.sendCommand("M25")
    assert timer.interval() == 2000
    changes = len(timer.intervals)
    env.device.sendCommand("M106")
    # setInterval() restarts a running QTimer, so it would delay the first command
    assert len(timer.intervals) == changes
    env.device._update()
    assert env.sent("M25") == env.sent("M106") == 1
    assert timer.interval() == 2000
    # The monitor has to show the effect of the command soon
    status_requests = env.sent("M997")
    env.device._update()
    assert env.sent("M997") == status_requests + 1
    assert timer.interval() == 60000


def test_lost_connection_is_noticed_quickly_with_a_long_interval(env):
    connect_and_poll(env, "60")
    timer = env.device._update_timer
    socket_disconnects(env)
    assert timer.interval() == 2000
    assert timer.active
    env.device._update()  # the first retry, further ones use the interval of the user
    assert timer.interval() == 60000


def test_lost_connection_does_not_start_the_timer_during_an_upload(env, send):
    connect_and_poll(env, "60")
    send("a")
    socket_disconnects(env)
    assert not env.device._update_timer.active
    env.uploads[0].finish()
    assert env.device._update_timer.interval() == 2000
    assert env.device._update_timer.active


def test_command_keeps_a_shorter_interval(env):
    connect_and_poll(env, "1")
    timer = env.device._update_timer
    changes = len(timer.intervals)
    env.device.sendCommand("M25")
    env.device._update()
    assert env.sent("M25") == 1
    assert timer.interval() == 1000
    assert len(timer.intervals) == changes


def test_command_during_an_upload_does_not_start_the_timer(env, send):
    connect_and_poll(env, "60")
    send("a")
    env.device.sendCommand("M106")
    assert env.commands() == ["M106"]
    assert not env.device._update_timer.active


@pytest.fixture
def no_reconnect(env):
    env.metadata[env.module.Constants.UPDATE_INTERVAL] = "-1"
    env.device.connect()
    env.connected = False
    return env


def set_socket_state(env, name):
    state = getattr(env.module.QTcpSocket.SocketState, name)
    env.device._socket.state.return_value = state


def test_lost_connection_stays_closed(no_reconnect):
    env = no_reconnect
    set_socket_state(env, "UnconnectedState")
    socket = env.device._socket
    env.device._update()
    socket.close.assert_called_once_with()
    assert env.device._socket is None
    assert not env.device._update_timer.active
    assert env.device._connection_state == env.module.ConnectionState.Closed
    env.device.disconnect()  # the user removes the printer later
    socket.readyRead.disconnect.assert_called_once()


def test_old_commands_are_not_sent_after_a_lost_connection(no_reconnect):
    env = no_reconnect
    env.connected = True
    env.device.sendCommand("M23 a.gcode")
    env.device.sendCommand("M24")
    old_socket = env.device._socket
    env.connected = False
    set_socket_state(env, "UnconnectedState")
    env.device._update()

    # The user clicks Connect later
    env.module.QTcpSocket.return_value = MagicMock()
    env.device.reconnect_printer()
    env.connected = True
    env.device._update()
    assert env.device._socket is not old_socket
    assert env.sent("M23") == env.sent("M24") == 0
    assert env.sent("M997") == 1


@pytest.mark.parametrize("state", ["HostLookupState", "ConnectingState"])
def test_slow_first_connection_is_not_closed(no_reconnect, state):
    env = no_reconnect
    set_socket_state(env, state)
    socket = env.device._socket
    env.device._update()
    socket.close.assert_not_called()
    assert env.device._socket is socket
    assert env.device._update_timer.active


def test_commands_are_still_sent_without_reconnection(no_reconnect):
    env = no_reconnect
    env.connected = True
    env.device.sendCommand("M24")
    env.device._update()
    assert env.sent("M24") == 1


def test_connection_lost_during_upload_is_closed_afterwards(no_reconnect):
    env = no_reconnect
    env.print_job("a")
    set_socket_state(env, "UnconnectedState")
    env.uploads[0].finish()
    env.device._update()
    assert env.device._socket is None
    assert not env.device._update_timer.active


# -- reconnect after the settings were changed --------------------------------

def test_reconnect_uses_the_new_interval(env):
    old_socket = env.device._socket
    env.metadata[env.module.Constants.UPDATE_INTERVAL] = "10"
    env.device.reconnect_printer()
    old_socket.close.assert_called()
    assert env.device._socket is not old_socket
    assert env.device._update_timer.interval() == 10000
    assert env.device._update_timer.active


def test_reconnect_does_not_stop_an_upload(env, send):
    connect_and_poll(env, "2")
    send("a")
    socket = env.device._socket
    env.metadata[env.module.Constants.UPDATE_INTERVAL] = "10"
    env.device.reconnect_printer()
    assert not env.uploads[0].cancelled
    assert env.device._socket is socket
    assert not env.device._update_timer.active
    env.uploads[0].finish()
    assert env.device._update_timer.active
    assert env.device._update_timer.interval() == 2000  # the file list is requested first
    env.device._update()
    env.device._update()
    assert env.device._update_timer.interval() == 10000


# -- commands of a closed connection ------------------------------------------

PRINT_LOST = "The print was not started, because the connection to the printer was closed."


def lose_connection(env):
    env.connected = False
    set_socket_state(env, "UnconnectedState")
    env.module.QTcpSocket.return_value = MagicMock()  # the next connection
    env.device._update()


@pytest.mark.parametrize("interval", ["2", "-1"])
def test_waiting_commands_are_dropped_with_the_connection(env, interval):
    connect_and_poll(env, interval)
    env.device.printSDFiles("", "", "a.gcode")
    env.device.sendCommand("G28")
    lose_connection(env)
    assert env.messages() == [PRINT_LOST]

    if interval == "-1":
        env.device.reconnect_printer()  # the user clicks Connect
    env.connected = True
    env.device._update()
    assert env.sent("M997") == 1
    assert env.sent("M23") == env.sent("M24") == env.sent("G28") == 0
    assert env.messages() == [PRINT_LOST]


@pytest.mark.parametrize("interval", ["2", "-1"])
def test_no_message_when_no_print_was_waiting(env, interval):
    connect_and_poll(env, interval)
    env.device.sendCommand("G28")
    lose_connection(env)
    assert env.commands() == []
    assert env.messages() == []


def test_user_sees_the_lost_print_after_a_disconnect(env):
    connect_and_poll(env, "2")
    env.device.printSDFiles("", "", "a.gcode")
    env.device.disconnect()
    assert env.messages() == [PRINT_LOST]
    assert env.device._error_message is None  # disconnect() hides this one


def test_lost_print_does_not_hide_the_upload_result(env, send):
    connect_and_poll(env, "2")
    env.metadata[AUTO_PRINT] = "true"
    send("a")
    env.uploads[0].finish()
    upload_result = env.device._error_message
    lose_connection(env)
    assert env.messages()[-1] == PRINT_LOST
    upload_result.hide.assert_not_called()
    assert env.device._error_message is upload_result


def test_lost_resume_command_does_not_block_movements(env):
    connect_and_poll(env, "2")
    env.device.read_line("M997 PAUSE")
    env.device.resumePrint()
    lose_connection(env)
    env.connected = True
    env.device.sendCommand("G28")
    assert env.commands() == ["G28"]


@pytest.mark.parametrize("end", ["cancel", "fail"])
def test_shorter_interval_is_used_right_after_an_upload(env, send, end):
    connect_and_poll(env, "60")
    send("a")
    env.metadata[env.module.Constants.UPDATE_INTERVAL] = "1"
    env.device.reconnect_printer()
    assert not env.device._update_timer.active
    if end == "cancel":
        env.device._cancelSendGcode(None, None)
    else:
        env.uploads[0].finish("failed")
    assert env.device._update_timer.active
    assert env.device._update_timer.interval() == 1000


# -- first connection fails without automatic reconnection ---------------------

NOT_CONNECTED = "Could not connect to the printer. Automatic reconnection is turned off."


def test_user_is_told_when_the_connection_fails(no_reconnect):
    lose_connection(no_reconnect)
    assert no_reconnect.messages() == [NOT_CONNECTED]


def test_lost_connection_is_not_reported_as_a_failed_one(env):
    connect_and_poll(env, "-1")
    lose_connection(env)
    assert env.device._socket is None
    assert env.messages() == []  # the plugin shows "disconnected"


def test_failed_connection_is_not_reported_when_it_is_tried_again(env):
    env.device.connect()
    lose_connection(env)
    assert env.messages() == []


def test_failed_connection_does_not_hide_the_upload_result(no_reconnect, send):
    env = no_reconnect
    send("a")
    env.uploads[0].finish()
    upload_result = env.device._error_message
    lose_connection(env)
    assert env.messages()[-1] == NOT_CONNECTED
    upload_result.hide.assert_not_called()


# -- settings changed at an unusual moment -------------------------------------

def test_reconnect_closes_the_old_connection_first(env):
    connect_and_poll(env, "2")
    old_socket = env.device._socket
    env.module.QTcpSocket.return_value = MagicMock()
    states = []
    env.device.connectionStateChanged.emit.side_effect = (
        lambda key: states.append(env.device._connection_state))
    env.device.reconnect_printer()
    old_socket.readyRead.disconnect.assert_called_once_with(env.device.on_read)
    old_socket.close.assert_called()
    state = env.module.ConnectionState
    assert states == [state.Closed, state.Connecting]


def test_reconnect_while_the_file_is_prepared_does_not_stop_the_upload(env):
    connect_and_poll(env, "2")
    socket = env.device._socket
    env.module.QTcpSocket.return_value = MagicMock()
    env.on_process_events(env.device.reconnect_printer)
    env.print_job("a")
    env.module.QCoreApplication.processEvents.assert_called()
    assert env.names() == ["a.gcode"]
    assert env.device._socket is socket
    assert not env.device._update_timer.active


# -- a print is only started on an idle printer --------------------------------

PRINTER_BUSY = "The print was not started, because the printer is busy."


def start_from_sd_card(env):
    env.device.printSDFiles("", "", "a.gcode")


def start_after_an_upload(env):
    env.metadata[AUTO_PRINT] = "true"
    env.print_job("a")
    env.uploads[0].finish()


@pytest.fixture(params=[start_from_sd_card, start_after_an_upload])
def start_print(request, env):
    """Both ways to start a file. The last known state is idle."""
    connect_and_poll(env, "60")
    env.device.read_line("M997 IDLE")
    env.device._socket.write.reset_mock()
    return lambda: request.param(env)


def test_print_starts_after_a_new_idle_answer(env, start_print):
    start_print()
    env.device._update()
    assert env.sent("M997") == 1
    assert env.sent("M23") == env.sent("M24") == 0
    assert env.device._update_timer.interval() == 2000
    env.device.read_line("M997 IDLE")
    env.device._update()
    env.device._update()
    written = b"".join(call.args[0] for call in env.device._socket.write.call_args_list)
    assert written.count(b"M23 a.gcode\r\nM24\r\n") == 1
    assert env.sent("M23") == env.sent("M24") == 1
    assert PRINTER_BUSY not in env.messages()


@pytest.mark.parametrize("state", ["M997 PRINTING", "M997 PAUSE"])
def test_print_is_not_started_on_a_busy_printer(env, start_print, state):
    start_print()
    env.device._update()
    env.device.read_line(state)
    env.device.read_line("M997 IDLE")
    env.device._update()
    assert env.sent("M23") == env.sent("M24") == 0
    assert env.messages().count(PRINTER_BUSY) == 1


def test_print_waits_for_an_answer(env, start_print):
    start_print()
    env.device.read_line("M997 IDLE")  # answers a request from before the click
    for _ in range(3):
        env.device._update()
    assert env.sent("M23") == env.sent("M24") == 0
    assert env.sent("M997") == 3


def test_other_commands_do_not_wait_for_the_print(env, start_print):
    start_print()
    env.device.sendCommand("M106")
    env.device._update()
    assert env.sent("M106") == 1
    assert env.commands() == ["M23 a.gcode", "M24"]


@pytest.mark.parametrize("print_waiting", [False, True])
def test_resume_is_sent_at_once(env, print_waiting):
    connect_and_poll(env, "60")
    env.device.read_line("M997 PAUSE")
    if print_waiting:
        env.device.printSDFiles("", "", "a.gcode")
    env.device.resumePrint()
    env.device._update()
    assert env.sent("M24") == 1
    assert env.sent("M23") == 0


def test_resume_is_kept_when_the_printer_is_busy(env):
    connect_and_poll(env, "60")
    env.device.printSDFiles("", "", "a.gcode")
    env.device._update()
    env.device.resumePrint()
    env.device.read_line("M997 PAUSE")
    assert env.commands() == ["M24"]


def test_only_the_last_chosen_file_is_started(env):
    connect_and_poll(env, "60")
    for name in ("a.gcode", "b.gcode"):
        env.device.printSDFiles("", "", name)
        env.device._update()
        env.device.read_line("M997 IDLE")
    env.device._update()
    assert env.sent("M23 a.gcode") == 0
    assert env.sent("M23 b.gcode") == env.sent("M24") == 1


def test_new_upload_drops_a_print_that_waits_for_the_status(env, start_print):
    start_print()
    env.device._update()
    env.print_job("b")
    env.device.read_line("M997 IDLE")
    env.device._cancelSendGcode(None, None)
    env.device._update()
    assert env.sent("M23") == env.sent("M24") == 0
    assert ("The waiting print command was cancelled, because a new upload was started."
            in env.messages())


def test_unknown_state_does_not_start_the_print(env, start_print):
    start_print()
    env.device._update()
    env.device.read_line("M997 HOMING")
    env.device._update()
    assert env.sent("M23") == env.sent("M24") == 0


# -- an upload is only started with a fresh status -----------------------------

@pytest.fixture
def old_status(env):
    """The last answer said idle, but that was a minute ago"""
    connect_and_poll(env, "60")
    env.device.read_line("M997 IDLE")
    env.now += 60
    env.device._socket.write.reset_mock()
    env.later = []
    env.app.callLater.side_effect = lambda func, *args: env.later.append(lambda: func(*args))
    return env


def run_event_loop(env):
    while env.later:
        env.later.pop(0)()


def status_timeout(env):
    timer = env.device._status_timer
    if timer.active:
        timer.stop()  # single shot
        timer.timeout.connect.call_args.args[0]()


def test_old_status_is_refreshed_before_an_upload(old_status, send):
    env = old_status
    send("a")
    assert env.sent("M997") == 1
    assert env.uploads == []
    assert env.device._update_timer.active
    env.device.read_line("M997 IDLE")
    assert env.uploads == []  # not from the parser, a dialog would block it
    run_event_loop(env)
    assert env.names() == ["a.gcode"]
    status_timeout(env)
    env.device.read_line("M997 IDLE")
    run_event_loop(env)
    assert env.names() == ["a.gcode"]


@pytest.mark.parametrize("state", ["M997 PRINTING", "M997 PAUSE"])
def test_no_upload_when_the_new_status_is_busy(old_status, send, state):
    env = old_status
    send("a")
    env.device.read_line(state)
    run_event_loop(env)
    assert env.uploads == []
    assert env.messages()[-1] in ("Now is printing. Send file to printer failed.",
                                  "File cannot be transferred during printing.")


def test_upload_starts_when_the_printer_does_not_answer(old_status, send):
    env = old_status
    send("a")
    assert env.device._status_timer.interval() == 5000
    status_timeout(env)
    assert env.names() == ["a.gcode"]
    env.device.read_line("M997 IDLE")
    run_event_loop(env)
    assert env.names() == ["a.gcode"]


def test_two_clicks_start_one_upload(old_status, send):
    env = old_status
    send("a")
    send("a")
    assert env.sent("M997") == 1
    env.device.read_line("M997 IDLE")
    env.device.read_line("M997 IDLE")
    run_event_loop(env)
    assert env.names() == ["a.gcode"]
    assert env.messages().count("Error: Another file is uploading, please try later.") == 0


@pytest.mark.parametrize("answered", [False, True])
@pytest.mark.parametrize("close", ["disconnect", "lose"])
def test_closed_connection_cancels_a_waiting_upload(old_status, send, close, answered):
    env = old_status
    send("a")
    if answered:
        env.device.read_line("M997 IDLE")  # but the action has not run yet
    if close == "disconnect":
        env.device.disconnect()
    else:
        lose_connection(env)
    run_event_loop(env)
    status_timeout(env)
    assert env.uploads == []
    assert env.messages() == [
        "Upload was cancelled, the connection to the printer was closed."]


@pytest.mark.parametrize("age", [0, 3])
def test_fresh_status_starts_the_upload_at_once(old_status, send, age):
    env = old_status
    env.device.read_line("M997 IDLE")
    env.now += age
    send("a")
    assert env.names() == ["a.gcode"]


def test_upload_does_not_wait_without_a_connection(old_status, send):
    env = old_status
    env.connected = False
    send("a")
    assert env.names() == ["a.gcode"]


def test_upload_uses_the_gcode_from_the_click(old_status):
    env = old_status
    env.print_job("a", gcode="G28 first\n")
    # Cura slices again: it empties the same list and fills it slowly
    env.scene.gcode_dict[0][:] = [";SETTING_3 {}\n", "G28 half\n"]
    env.scene.gcode_dict[1] = [";SETTING_3 {}\n", "G28 other plate\n"]
    env.app.getMultiBuildPlateModel.return_value.activeBuildPlate = 1
    env.app.getPrintInformation.return_value.jobName = "b"
    env.device._gcode = None  # as "Upload file" does
    env.device.read_line("M997 IDLE")
    run_event_loop(env)
    assert env.names() == ["a.gcode"]
    assert env.uploads[0]._data == b";SETTING_3 {}\nG28 first\n"


def test_gcode_is_collected_once_and_after_the_preview_is_added(old_status):
    env = old_status
    env.device.writeStarted.emit.side_effect = (
        lambda device: env.scene.gcode_dict[0].insert(0, ";preview\n"))
    env.print_job("a")
    env.print_job("a")  # a second click while the first one waits
    env.device.read_line("M997 IDLE")
    run_event_loop(env)
    env.device.writeStarted.emit.assert_called_once_with(env.device)
    assert env.uploads[0]._data.startswith(b";preview\n")


def test_gcode_is_released_when_the_waiting_upload_is_cancelled(old_status):
    env = old_status
    env.print_job("a")
    env.device.disconnect()
    assert env.device._waiting_upload is None
    assert env.device._gcode is None


NOT_READY = ("The print was not started, because the printer did not report that it is ready.")


def tick(env, seconds, answer=None):
    """Lets the timer run every 2 seconds, the printer may answer every time"""
    for _ in range(seconds // 2):
        env.now += 2
        env.device._update()
        if answer:
            env.device.read_line(answer)


@pytest.mark.parametrize("answer", [None, "M997 HOMING"])
def test_print_does_not_wait_forever(env, start_print, answer):
    start_print()
    tick(env, 28, answer)
    assert env.device._update_timer.interval() == 2000
    assert env.commands() == ["M23 a.gcode", "M24"]
    assert NOT_READY not in env.messages()
    tick(env, 8, answer)
    assert env.commands() == []
    assert env.messages().count(NOT_READY) == 1
    tick(env, 4, "M997 IDLE")
    assert env.sent("M23") == env.sent("M24") == 0
    assert env.device._update_timer.interval() == 60000


def test_print_starts_with_an_idle_answer_just_before_the_limit(env, start_print):
    start_print()
    tick(env, 30)
    env.device.read_line("M997 IDLE")
    env.now += 5  # the next tick is late
    env.device._update()
    assert env.sent("M23") == env.sent("M24") == 1
    assert NOT_READY not in env.messages()


def test_waiting_time_of_a_new_print_starts_again(env, start_print):
    start_print()
    tick(env, 28)
    env.device.printSDFiles("", "", "b.gcode")
    tick(env, 20)
    assert env.commands() == ["M23 b.gcode", "M24"]


# -- the status is checked after the dialogs ------------------------------------

@pytest.fixture(params=["file dialog", "rename dialog", "rename dialog of print over"])
def upload_after_long_dialog(request, old_status):
    """The state is fresh at the click, but a dialog is open for a minute"""
    env = old_status
    env.device.read_line("M997 IDLE")

    def wait(reply):
        env.now += 60
        return reply

    if request.param == "file dialog":
        path = env.tmp_path / "part.gcode"
        path.write_bytes(b"G28\n")
        env.module.QFileDialog.getOpenFileName.side_effect = (
            lambda *args: wait((path.as_posix(), "")))
        return env.device.selectFileToUplload
    env.device.sdFiles = ["a.gcode"]
    env.device.show_dialog = lambda *args: wait("part.gcode")
    if request.param == "rename dialog":
        return lambda: env.upload_file("a")
    return lambda: env.print_job("a")


@pytest.mark.parametrize("state, names", [
    ("M997 IDLE", ["part.gcode"]), ("M997 PRINTING", [])])
def test_status_is_checked_after_a_long_dialog(old_status, upload_after_long_dialog, state, names):
    env = old_status
    upload_after_long_dialog()
    assert env.uploads == []
    assert env.sent("M997") == 1
    env.device.read_line(state)
    run_event_loop(env)
    assert env.names() == names
    if not names:
        assert env.messages()[-1] == "File cannot be transferred during printing."


def test_cancelled_file_dialog_does_not_ask_for_the_status(old_status):
    env = old_status
    env.module.QFileDialog.getOpenFileName.return_value = ("", "")
    env.device.selectFileToUplload()
    assert env.sent("M997") == 0
    assert env.device._waiting_upload is None


def test_status_is_not_requested_again_after_a_short_dialog(old_status):
    env = old_status
    env.device.sdFiles = ["a.gcode"]
    env.dialog_replies = ["b.gcode"]
    env.print_job("a")
    status_timeout(env)  # no answer
    assert env.sent("M997") == 1
    assert env.names() == ["b.gcode"]


def test_file_dialog_does_not_open_while_an_upload_waits(old_status):
    env = old_status
    env.print_job("a")
    env.module.QFileDialog.getOpenFileName.reset_mock()
    env.device.selectFileToUplload()
    env.module.QFileDialog.getOpenFileName.assert_not_called()


# -- stopping, resuming and file names that look like commands -----------------

@pytest.mark.parametrize("confirmed", [False, True])
def test_stop_cancels_a_waiting_print(env, start_print, confirmed):
    start_print()
    env.device._update()
    if confirmed:
        env.device.read_line("M997 IDLE")
    env.device.cancelPrint()
    assert "M23 a.gcode" not in env.commands()
    env.device._update()
    env.device.read_line("M997 IDLE")
    env.device._update()
    assert env.sent("M26") == 1
    assert env.sent("M23") == env.sent("M24") == 0


def test_lost_resume_command_is_not_reported_as_a_print(env):
    connect_and_poll(env, "2")
    env.device.read_line("M997 PAUSE")
    env.device.resumePrint()
    lose_connection(env)
    assert env.messages() == []
    assert not env.device._ischanging


@pytest.mark.parametrize("name", ["M20.gcode", "part M20.gcode"])
def test_file_with_a_command_in_its_name_is_started(env, name):
    # The known state is still busy, but the print has just ended
    connect_and_poll(env, "60")
    env.device.read_line("M997 PRINTING")
    env.device.printSDFiles("", "", name)
    assert env.commands() == ["M23 " + name, "M24"]
    env.device._update()
    env.device.read_line("M997 IDLE")
    env.device._update()
    assert env.sent("M23 " + name) == env.sent("M24") == 1


@pytest.mark.parametrize("name", ["M20.gcode", "M24.gcode", "G28.gcode", "G0.gcode"])
def test_file_with_a_command_in_its_name_is_deleted(env, name):
    connect_and_poll(env, "60")
    env.device.read_line("M997 PAUSE")
    env.device.resumePrint()
    env.device._update()
    env.device.deleteSDFiles("", "", name)
    env.device._update()
    assert env.sent("M30 " + name) == 1
    assert env.device._file_list_needed  # M20 itself still waits for the end of the print


@pytest.mark.parametrize("command", ["G28 X Y", "G0 X1", "G91\r\n G0 X1\r\n G90"])
def test_movement_is_still_blocked_while_the_print_resumes(env, command):
    connect_and_poll(env, "60")
    env.device.read_line("M997 PAUSE")
    env.device.resumePrint()
    env.device.sendCommand(command)
    assert env.commands() == ["M24"]


# -- file names that look like other answers of the printer -------------------

TEMPERATURES = "T:25 /0 B:24 /60 T0:25 /200 T1:0 /0 @:0 B@:0"


@pytest.mark.parametrize("name", [
    "BRACKET_T0.gcode", "BOLT01.GCO", "M27_nut.gcode", "M992.gcode", "M994_a.g", "M997 IDLE.gcode"])
def test_file_that_looks_like_an_answer_is_not_overwritten(env, name):
    env.device._isPrinting = True
    for line in ["Begin file list", name, "other.gcode", "End file list"]:
        env.device.read_line(line)
    assert env.device.sdFiles == [name, "other.gcode"]
    assert env.device.isBusy()


def test_user_is_asked_for_a_file_that_looks_like_temperatures(env, send):
    for line in ["Begin file list", "BRACKET_T0.gcode", "End file list"]:
        env.device.read_line(line)
    env.dialog_replies = [""]
    send("BRACKET_T0")
    assert env.dialogs == ["BRACKET_T0.gcode"]
    assert env.uploads == []


def test_answers_between_the_file_names_are_still_used(env):
    env.device._isPrinting = True
    env.device._number_of_extruders = 1
    for line in ["Begin file list", "a.gcode", TEMPERATURES, "M994 1:/part.gcode;1234",
                 "M27 50", "M997 IDLE", "b.gcode", "End file list"]:
        env.device.read_line(line)
    assert env.device.sdFiles == ["a.gcode", "b.gcode"]
    env.device.printers[0].updateBedTemperature.assert_called_once_with(24)
    assert env.device._printing_filename == "part.gcode"
    assert env.device._printing_progress == 50
    assert not env.device.isBusy()


# -- the printer is reached without a proxy ------------------------------------

@pytest.mark.parametrize("open_connection", ["connect", "_update"])
def test_printer_is_reached_without_a_proxy(env, open_connection):
    env.connected = False
    socket = env.module.QTcpSocket.return_value = MagicMock()
    getattr(env.device, open_connection)()
    calls = [call[0] for call in socket.method_calls]
    assert "setProxy" in calls
    assert calls.index("setProxy") < calls.index("connectToHost")
    proxy = env.module.QNetworkProxy
    proxy.assert_called_once_with(proxy.ProxyType.NoProxy)
    socket.setProxy.assert_called_once_with(proxy.return_value)


# -- commands typed on the monitor page ----------------------------------------

def send_manual_command(env, command):
    """What Cura does with a command typed on the monitor page"""
    env.device._output_controller.sendRawCommand(env.device.printers[0], command)


def test_manual_command_keeps_the_case_of_the_file_name(env):
    send_manual_command(env, "m30 1:/part.gcode")
    assert env.commands() == ["M30 1:/part.gcode"]


def test_other_manual_commands_are_sent_in_upper_case(env):
    send_manual_command(env, "g28 x")
    assert env.commands() == ["G28 X"]


def test_manual_print_start_waits_until_the_printer_is_idle(env):
    env.device.read_line("M997 IDLE")
    send_manual_command(env, " m23 part.gcode")
    send_manual_command(env, "m24")
    env.device.write_socket_data()
    assert env.sent("M23") == env.sent("M24") == 0
    env.device.read_line("M997 IDLE")
    env.device.write_socket_data()
    assert env.sent("M23 part.gcode") == env.sent("M24") == 1


@pytest.mark.parametrize("command", ["m260 a1", "m230 s1"])
def test_similar_command_does_not_drop_a_waiting_print(env, command):
    send_manual_command(env, "m23 part.gcode")
    send_manual_command(env, "m24")
    send_manual_command(env, command)
    env.device.write_socket_data()  # asks for the state first
    env.device.read_line("M997 IDLE")
    env.device.write_socket_data()
    assert env.sent("M23 part.gcode") == env.sent("M24") == 1
    assert env.sent(command.upper()) == 1


def test_similar_command_does_not_wait_for_an_idle_printer(env):
    send_manual_command(env, "m230 s1")
    env.device.write_socket_data()
    assert env.sent("M230 S1") == 1


def test_similar_command_is_not_dropped_with_a_waiting_print(env):
    for command in ("m23 part.gcode", "m24", "m240", "m230 s1"):
        send_manual_command(env, command)
    assert env.device._drop_print_commands()
    assert env.commands() == ["M240", "M230 S1"]


def test_similar_command_is_not_taken_for_the_start_of_the_selected_file(env):
    for command in ("m23 part.gcode", "m240", "m24"):
        send_manual_command(env, command)
    env.device.write_socket_data()
    assert env.sent("M240\r\n") == 1
    assert env.sent("M23 part.gcode") == env.sent("M24\r\n") == 0
    env.device.read_line("M997 IDLE")
    env.device.write_socket_data()
    assert env.sent("M23 part.gcode") == env.sent("M24\r\n") == 1


# M32 selects and starts a file with one command. Marlin does that even while it prints.

def test_m32_waits_until_the_printer_is_idle(env):
    env.device.read_line("M997 IDLE")  # an old answer is not enough
    send_manual_command(env, "m32 !part.gco#")
    env.device.write_socket_data()
    assert env.sent("M32") == 0
    env.device.read_line("M997 IDLE")
    env.device.write_socket_data()
    env.device.write_socket_data()
    assert env.sent("M32 !part.gco#") == 1


def test_m32_is_dropped_when_the_printer_is_busy(env):
    send_manual_command(env, "m32 !part.gco#")
    env.device.write_socket_data()
    env.device.read_line("M997 PRINTING")
    env.device.write_socket_data()
    env.device.read_line("M997 IDLE")
    env.device.write_socket_data()
    assert env.sent("M32") == 0
    assert env.device._translations["print_printer_busy"] in env.messages()


def test_m26_cancels_a_waiting_m32(env):
    send_manual_command(env, "m32 !part.gco#")
    send_manual_command(env, "m26")
    assert env.commands() == ["M26"]


def test_upload_drops_a_waiting_m32(env, send):
    send_manual_command(env, "m32 !part.gco#")
    send("other")
    assert "M32 !part.gco#" not in env.commands()
    assert env.device._translations["print_command_dropped"] in env.messages()


@pytest.mark.parametrize("first, last", [
    (["m23 a.gcode", "m24"], ["m32 !b.gco#"]),
    (["m32 !a.gco#"], ["m23 b.gcode", "m24"]),
])
def test_only_the_last_file_is_started_with_m23_and_m32(env, first, last):
    for command in first + last:
        send_manual_command(env, command)
    assert [command.lower() for command in env.commands()] == last


@pytest.mark.parametrize("start", [["m23 a.gcode", "m24"], ["m32 !a.gcode#"]])
@pytest.mark.parametrize("stop", ["m25", "m26", "m112", "m524"])
def test_stop_commands_cancel_a_waiting_print(env, start, stop):
    for command in start:
        send_manual_command(env, command)
    env.device.write_socket_data()
    send_manual_command(env, stop)
    env.device.write_socket_data()
    env.device.read_line("M997 IDLE")
    env.device.write_socket_data()
    assert env.sent(stop.upper() + "\r\n") == 1
    assert env.sent("M23") == env.sent("M24") == env.sent("M32") == 0


def drop_because_busy(env):
    env.device.read_line("M997 PAUSE")


def drop_because_stopped(env):
    send_manual_command(env, "m26")


def drop_because_another_file_is_chosen(env):
    send_manual_command(env, "m23 b.gcode")


def drop_because_nobody_answers(env):
    env.now += 60
    env.device.write_socket_data()


def drop_because_disconnected(env):
    env.device._close_connection()


@pytest.mark.parametrize("drop", [
    drop_because_busy, drop_because_stopped, drop_because_another_file_is_chosen,
    drop_because_nobody_answers, drop_because_disconnected])
def test_head_can_move_after_a_resume_was_dropped_with_the_print(env, drop):
    env.device.read_line("M997 PAUSE")
    send_manual_command(env, "m32 !a.gco#")
    env.device.write_socket_data()
    env.device.resumePrint()
    drop(env)
    assert "M24" not in env.commands()
    env.device._homeBed()
    assert not env.device._ischanging
    if drop is not drop_because_disconnected:
        assert "G28 Z" in env.commands()


START_COMMANDS = pytest.mark.parametrize("start", [["m23 a.gcode", "m24"], ["m32 !a.gcode#"]])


@START_COMMANDS
@pytest.mark.parametrize("confirmed", [False, True])
def test_waiting_print_does_not_start_before_a_waiting_upload(old_status, send, start, confirmed):
    env = old_status
    for command in start:
        send_manual_command(env, command)
    env.device.write_socket_data()
    if confirmed:  # allowed to print, but the timer did not send it before the upload
        env.device.read_line("M997 IDLE")
        env.now += 5  # an old status, but the print has not expired
    send("b")
    assert env.uploads == []
    env.device.write_socket_data()
    env.device.read_line("M997 IDLE")
    env.device.write_socket_data()  # the timer is faster than the upload
    run_event_loop(env)
    assert env.names() == ["b.gcode"]
    assert env.sent("M23") == env.sent("M24") == env.sent("M32") == 0
    assert env.device._translations["print_command_dropped"] in env.messages()


@START_COMMANDS
def test_waiting_print_starts_when_the_waiting_upload_is_cancelled(old_status, start):
    env = old_status
    for command in start:
        send_manual_command(env, command)
    env.device.write_socket_data()
    env.device.sdFiles = ["b.gcode"]
    env.dialog_replies = ["", ""]
    env.print_job("b")
    env.device.read_line("M997 IDLE")
    run_event_loop(env)
    assert env.uploads == []
    env.device.write_socket_data()
    env.device.read_line("M997 IDLE")
    env.device.write_socket_data()
    assert env.sent(start[0].split()[0].upper()) == 1


# -- debug log ----------------------------------------------------------------

DEBUG_LOG = "mks_debug_log"


def receive(env, line):
    """One line from the printer, through the socket"""
    env.device._socket.canReadLine.side_effect = [True, False]
    env.device._socket.readLine.return_value.data.return_value = line + b"\r\n"
    env.device.on_read()


def traffic(env):
    """What was logged about sent and received data"""
    lines = [call.args[1] for call in env.module.Logger.log.call_args_list]
    return [line for line in lines if line.startswith(("_send_data: ", "mks recv: "))]


def test_traffic_is_not_logged_by_default(env):
    env.device.write_socket_data()
    receive(env, b"M997 IDLE")
    assert traffic(env) == []


def test_traffic_is_logged_when_the_setting_is_on(env):
    env.metadata[DEBUG_LOG] = "true"
    env.device.write_socket_data()
    receive(env, b"M997 IDLE")
    assert traffic(env) == ["_send_data: M105  M997  ", "mks recv: M997 IDLE"]


def test_debug_log_setting_is_used_at_once(env):
    env.metadata[DEBUG_LOG] = "true"
    receive(env, b"M997 IDLE")
    del env.metadata[DEBUG_LOG]
    receive(env, b"M997 PAUSE")
    assert traffic(env) == ["mks recv: M997 IDLE"]


def test_printer_works_without_the_debug_log(env):
    env.device.write_socket_data()
    receive(env, b"M997 PRINTING")
    assert env.sent("M105") == env.sent("M997") == 1
    assert env.device._isPrinting


def test_answer_is_handled_without_an_active_printer(env):
    env.app.getGlobalContainerStack.return_value = None
    receive(env, b"M997 PRINTING")
    # on_read() hides exceptions, so check the result
    assert env.device._isPrinting


def start_print_from_sd_card(env):
    env.device.printSDFiles("", "", "a.gcode")
    env.device.write_socket_data()  # asks for the status first
    env.device.read_line("M997 IDLE")
    env.device.write_socket_data()


def resume_print(env):
    env.device.read_line("M997 PAUSE")
    env.device.sendCommand("M24")
    env.device.write_socket_data()


@pytest.mark.parametrize("action, commands", [
    (start_print_from_sd_card, ["M23 a.gcode", "M24"]), (resume_print, ["M24"])])
@pytest.mark.parametrize("enabled", [True, False])
def test_print_commands_are_in_the_debug_log(env, action, commands, enabled):
    if enabled:
        env.metadata[DEBUG_LOG] = "true"
    action(env)
    for command in commands:
        assert env.sent(command) == 1
        assert sum(command in line for line in traffic(env)) == (1 if enabled else 0)


@pytest.mark.parametrize("enabled", [True, False])
def test_status_request_before_an_upload_is_in_the_debug_log(old_status, enabled):
    env = old_status
    if enabled:
        env.metadata[DEBUG_LOG] = "true"
    env.module.Logger.log.reset_mock()
    env.print_job("a")
    assert env.sent("M997") == 1
    assert [line.strip() for line in traffic(env)] == (["_send_data: M105 M997"] if enabled else [])


@pytest.mark.parametrize("answer", [b"B:50 /60 T0:oops /0 T1:0 /0 @:0", b"M997 \xff\xfe"])
def test_parse_warning_shows_the_answer_without_the_debug_log(env, answer):
    receive(env, b"M997 IDLE")
    receive(env, answer)
    warnings = [call.args[1] for call in env.module.Logger.logException.call_args_list]
    assert len(warnings) == 1
    assert repr(answer)[2:-1] in warnings[0]
    assert "IDLE" not in warnings[0]


def test_unreadable_answer_after_a_good_one_is_logged(env):
    env.metadata[DEBUG_LOG] = "true"
    bad = b"B:50 /60 T0:oops /0 T1:0 /0 @:0"
    env.device._socket.canReadLine.side_effect = [True, True, False]
    env.device._socket.readLine.return_value.data.side_effect = [b"M997 IDLE\r\n", bad + b"\r\n"]
    env.device.on_read()
    warnings = [call.args[1] for call in env.module.Logger.logException.call_args_list]
    assert len(warnings) == 1
    assert "oops" in warnings[0] and "IDLE" not in warnings[0]
    assert traffic(env) == ["mks recv: M997 IDLE", "mks recv: " + bad.decode()]


def test_nothing_is_logged_when_nothing_else_is_sent(env):
    env.metadata[DEBUG_LOG] = "true"
    env.device.sendCommand("M24")  # written on its own, the rest stays empty
    env.device.write_socket_data()
    assert [line.strip() for line in traffic(env)] == ["_send_data: M24"]


# -- a connection or a printer that stopped answering ---------------------------

def answer_timeout(env):
    """Runs the timer that waits for any answer, if it is active"""
    timer = env.device._answer_timer
    if timer.active:
        timer.stop()  # single shot
        timer.timeout.connect.call_args.args[0]()


def shown_state(env):
    return env.device._printers[0].updateState.call_args.args[0]


def printer_sends(env, *lines):
    """The printer sends these lines"""
    env.device._number_of_extruders = 1
    env.device._socket.canReadLine.side_effect = [True] * len(lines) + [False]
    env.device._socket.readLine.return_value.data.side_effect = [
        (line + "\r\n").encode() for line in lines]
    env.device.on_read()


TEMPERATURE_LINE = "T:20 /0 B:21 /0 T0:20 /0 T1:0 /0 @:0 B@:0"
BOARD_SILENT = "The WiFi module of the printer answers"
NO_ANSWER = "The printer does not answer"


@pytest.fixture
def polled(env):
    """A connected printer that has answered the last status request"""
    connect_and_poll(env, "2")
    printer_sends(env, TEMPERATURE_LINE, "M997 IDLE")
    return env


@pytest.mark.parametrize("interval", ["2", "60"])
def test_silent_connection_is_opened_again(env, interval):
    connect_and_poll(env, interval)
    printer_sends(env, TEMPERATURE_LINE, "M997 PRINTING")
    env.device._update()
    assert env.device._answer_timer.interval() == 15000
    env.module.QTcpSocket.reset_mock()
    answer_timeout(env)
    env.module.QTcpSocket.assert_called_once_with()
    assert env.device._update_timer.active
    assert shown_state(env) == "offline"  # not "printing" any more


def test_answer_keeps_the_connection(polled):
    polled.device._update()
    assert polled.device._answer_timer.active
    printer_sends(polled, "ok")
    assert not polled.device._answer_timer.active


def test_later_requests_do_not_extend_the_wait(polled):
    env = polled
    env.device._update()
    start = env.device._answer_timer.start = MagicMock()
    env.device._update()
    start.assert_not_called()


def test_silence_during_an_upload_does_not_close_the_connection(polled, send):
    env = polled
    env.device._update()
    send("a")
    assert not env.device._answer_timer.active
    env.uploads[0].finish()
    env.device._update()  # sends M20
    env.device._update()
    assert env.device._answer_timer.active


def test_silent_connection_stays_closed_without_reconnection(no_reconnect):
    env = no_reconnect
    env.connected = True
    env.device._update()
    env.module.QTcpSocket.reset_mock()
    answer_timeout(env)
    env.module.QTcpSocket.assert_not_called()
    assert not env.device._update_timer.active
    assert env.device._socket is None
    assert any(NO_ANSWER in message for message in env.messages())


def test_disconnect_stops_waiting_for_an_answer(polled):
    polled.device._update()
    polled.device.disconnect()
    assert not polled.device._answer_timer.active


@pytest.mark.parametrize("old_state", ["M997 IDLE", "M997 PRINTING"])
def test_no_upload_with_the_status_of_a_dead_connection(polled, send, old_state):
    env = polled
    printer_sends(env, TEMPERATURE_LINE, old_state)
    env.device._update()
    answer_timeout(env)
    env.device._socket.write.reset_mock()
    send("a")
    assert env.sent("M997") == 1
    status_timeout(env)
    assert env.uploads == []
    assert NO_ANSWER in env.messages()[-1]


def test_upload_works_after_the_printer_was_restarted(polled, send):
    """The old connection said "printing", the restarted printer is idle"""
    env = polled
    env.app.callLater.side_effect = lambda func, *args: func(*args)
    printer_sends(env, TEMPERATURE_LINE, "M997 PRINTING")
    env.device._update()
    answer_timeout(env)
    send("a")
    printer_sends(env, TEMPERATURE_LINE, "M997 IDLE")
    assert env.names() == ["a.gcode"]


@pytest.mark.parametrize("state", ["M997 PRINTING", "M997 IDLE"])
def test_state_without_temperatures_is_not_trusted(polled, state):
    env = polled
    for _ in range(6):  # the fixture already sent one state after the temperatures
        printer_sends(env, state)
    assert shown_state(env) != "offline"
    for _ in range(4):
        printer_sends(env, state)
    assert shown_state(env) == "offline"
    # Only one message for the same problem
    assert sum(BOARD_SILENT in message for message in env.messages()) == 1

    printer_sends(env, TEMPERATURE_LINE, state)
    assert shown_state(env) == state.split()[1].lower()


def test_no_upload_when_the_main_board_is_silent(polled, send):
    env = polled
    for _ in range(8):
        printer_sends(env, "M997 IDLE")
    send("a")
    printer_sends(env, "M997 IDLE")
    status_timeout(env)
    assert env.uploads == []
    assert BOARD_SILENT in env.messages()[-1]


def test_print_is_not_started_when_the_main_board_is_silent(polled):
    env = polled
    for _ in range(8):
        printer_sends(env, "M997 IDLE")
    env.device.printSDFiles("", "", "a.gcode")
    for _ in range(3):
        env.device._update()
        printer_sends(env, "M997 IDLE")
    assert env.sent("M24") == 0


def test_printer_that_never_sends_temperatures_is_trusted(env):
    connect_and_poll(env, "2")
    for _ in range(20):
        printer_sends(env, "M997 PRINTING")
    assert shown_state(env) == "printing"
    assert not any(BOARD_SILENT in message for message in env.messages())


def test_status_check_before_an_upload_asks_for_temperatures(old_status, send):
    send("a")
    assert old_status.sent("M105") == old_status.sent("M997") == 1


def test_status_is_checked_after_a_connection_without_any_state(env, send):
    connect_and_poll(env, "2")
    answer_timeout(env)
    send("a")
    status_timeout(env)
    assert env.uploads == []
    assert NO_ANSWER in env.messages()[-1]
