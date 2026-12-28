# Copyright (c) 2026
# MKS Plugin is released under the terms of the AGPLv3 or higher.

# Tests for MKSOutputDevicePlugin. Cura, Uranium and PyQt6 are replaced by small
# stand-ins, so they do not need to be installed.

from unittest.mock import MagicMock

import pytest
from plugin_loader import load_plugin_module

CURRENT_IP = "mks_current_ip"
IP_LIST = "mks_ip_list"


@pytest.fixture
def plugin():
    plugin = load_plugin_module("MKSOutputDevicePlugin").MKSOutputDevicePlugin()
    plugin.mks_current_ip_check = MagicMock()
    return plugin


def test_existing_printer_is_reconnected(plugin):
    plugin._current_printer = MagicMock()
    plugin.mks_reconnect_current_printer()
    plugin._current_printer.reconnect_printer.assert_called_once_with()
    plugin.mks_current_ip_check.assert_not_called()


def test_missing_printer_is_created(plugin):
    plugin._current_printer = None
    plugin.mks_reconnect_current_printer()
    plugin.mks_current_ip_check.assert_called_once_with()


@pytest.fixture
def printer_list():
    """The plugin with two saved printers, connected to the first one"""
    module = load_plugin_module("MKSOutputDevicePlugin")
    metadata = {CURRENT_IP: "10.0.0.2", IP_LIST: "10.0.0.2,10.0.0.3"}
    stack = module.Application.getInstance.return_value.getGlobalContainerStack.return_value
    stack.getMetaData.return_value = metadata
    stack.getMetaDataEntry.side_effect = metadata.get
    stack.setMetaDataEntry.side_effect = metadata.__setitem__
    stack.removeMetaDataEntry.side_effect = lambda key: metadata.pop(key, None)
    plugin = module.MKSOutputDevicePlugin()
    plugin.printerListChanged = MagicMock()
    plugin.getOutputDeviceManager = MagicMock()
    plugin.addPrinter = MagicMock()
    plugin._current_printer = MagicMock(address="10.0.0.2")
    return plugin, metadata


@pytest.mark.parametrize("has_device", [True, False])
def test_removed_printer_is_not_connected_again(printer_list, has_device):
    plugin, metadata = printer_list
    if not has_device:
        plugin._current_printer = None
    plugin.mks_remove_printer_from_list("10.0.0.2")
    assert metadata == {IP_LIST: "10.0.0.3"}
    assert plugin._current_printer is None
    plugin.mks_reconnect_current_printer()  # for example after a new interval was saved
    plugin.addPrinter.assert_not_called()


def test_removing_another_printer_keeps_the_connection(printer_list):
    plugin, metadata = printer_list
    device = plugin._current_printer
    plugin.mks_remove_printer_from_list("10.0.0.3")
    assert metadata == {CURRENT_IP: "10.0.0.2", IP_LIST: "10.0.0.2"}
    assert plugin._current_printer is device
