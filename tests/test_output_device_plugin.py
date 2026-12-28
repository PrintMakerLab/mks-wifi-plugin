# Copyright (c) 2026
# MKS Plugin is released under the terms of the AGPLv3 or higher.

# Tests for MKSOutputDevicePlugin. Cura, Uranium and PyQt6 are replaced by small
# stand-ins, so they do not need to be installed.

from unittest.mock import MagicMock

import pytest
from plugin_loader import load_plugin_module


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
