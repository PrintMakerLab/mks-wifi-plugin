# Copyright (c) 2026
# MKS Plugin is released under the terms of the AGPLv3 or higher.

# QML only runs in Cura, and nothing reports a wrong slot name before that.

import os
import re

import pytest
import utils

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*path: str) -> str:
    with open(os.path.join(ROOT, *path), encoding="utf-8") as file:
        return file.read()


QML = read("qml", "MachineConfig.qml")


def test_every_method_used_in_qml_exists():
    used = set(re.findall(r"\bmanager\.(\w+)\(", QML))
    assert {"getUpdateInterval", "setUpdateInterval"} <= used
    assert used <= set(re.findall(r"def (\w+)\(", read("MachineConfig.py")))


@pytest.mark.parametrize("text", ["-1", "1", "2", "9", "10", "59", "60",
                                  "", "-", "0", "-2", "01", "61", "100", "1.5", "abc"])
def test_field_accepts_only_valid_intervals(text):
    field = QML.split("id: updateIntervalInput", 1)[1]
    pattern = re.search(r"regularExpression: /(.+)/", field).group(1)
    valid = str(utils.parse_update_interval(text)) == text
    assert bool(re.fullmatch(pattern, text)) == valid


def qml_block(start: str) -> str:
    """The text from the start up to the bracket that closes its first block"""
    text = QML[QML.index(start):]
    depth = 0
    for position, character in enumerate(text):
        depth += {"{": 1, "}": -1}.get(character, 0)
        if character == "}" and depth == 0:
            return text[:position + 1]
    raise AssertionError("No complete block after " + start)


def test_disconnect_stays_possible_while_the_plugin_reconnects():
    # Clicking Disconnect ends the editing of the interval. That reconnects, and the device is
    # gone before the mouse button is released. A disabled button would lose the click.
    enabled = qml_block(QML[QML.index("id: disconnectbtn"):].split("enabled: ", 1)[1])
    assert ("connectedDevice == null || connectedDevice.address == base.selectedPrinter"
            in enabled)
    assert "return manager.getCurrentAddress() == base.selectedPrinter" in enabled


def test_disconnect_button_is_updated_after_connect_and_disconnect():
    # getCurrentAddress() does not tell QML about a change
    enabled = qml_block(QML[QML.index("id: disconnectbtn"):].split("enabled: ", 1)[1])
    assert "base.connectionChanges" in enabled
    for function in ("connectPrinter", "disconnectPrinter"):
        assert "base.connectionChanges++" in qml_block("function %s()" % function)


def test_interval_field_is_reset_when_the_plugin_is_turned_off():
    handler = qml_block(QML[QML.index("id: mksSupport"):].split("onCheckedChanged: ", 1)[1])
    disable = handler.index("manager.pluginDisable()")  # deletes the saved interval
    assert handler.index("updateIntervalInput.text = manager.getUpdateInterval()") > disable


def test_every_method_used_in_qml_is_a_slot():
    used = set(re.findall(r"\bmanager\.(\w+)\(", QML))
    slots = re.findall(r"@pyqtSlot\(.*\)\n    def (\w+)\(", read("MachineConfig.py"))
    assert used <= set(slots)


def test_connect_button_also_works_for_the_current_address():
    # After a lost connection without automatic reconnection the address is still the same
    assert "getCurrentAddress" not in qml_block("function connectPrinter()")


def test_interval_field_saves_its_text():
    field = QML[QML.index("id: updateIntervalInput"):]
    handler = qml_block(field.split("onEditingFinished: ", 1)[1])
    assert "manager.setUpdateInterval(updateIntervalInput.text)" in handler


def test_invalid_interval_is_replaced_by_the_saved_one():
    field = QML[QML.index("id: updateIntervalInput"):]
    handler = qml_block(field.split("onActiveFocusChanged: ", 1)[1])
    condition = handler.index("if (!activeFocus && !acceptableInput)")
    assert handler.index("text = manager.getUpdateInterval()") > condition


def test_typed_interval_is_saved_when_the_window_closes():
    field = QML[QML.index("id: updateIntervalInput"):]
    handler = qml_block(field.split("Window.onVisibilityChanged: ", 1)[1])
    condition = handler.index("if (Window.visibility == Window.Hidden && acceptableInput)")
    assert handler.index("manager.setUpdateInterval(updateIntervalInput.text)") > condition


def test_debug_log_checkbox_shows_and_saves_the_setting():
    row = QML[:QML.index("id: debugLog")].rsplit("Row {", 1)[1]
    assert 'catalog.i18nc("@label", "Log printer communication (for troubleshooting)")' in row
    assert "enabled: mksSupport.checked" in row  # the label

    checkbox = QML[QML.rindex("UM.CheckBox {", 0, QML.index("id: debugLog")):]
    checkbox = checkbox[:checkbox.index("Row {")]
    assert "checked: manager.isDebugLogEnabled()" in checkbox
    assert "manager.setDebugLog(debugLog.checked)" in checkbox
    assert "enabled: mksSupport.checked" in checkbox


def test_debug_log_checkbox_is_reset_when_the_plugin_is_turned_off():
    handler = qml_block(QML[QML.index("id: mksSupport"):].split("onCheckedChanged: ", 1)[1])
    assert handler.index("debugLog.checked = false") > handler.index("manager.pluginDisable()")
