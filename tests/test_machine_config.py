# Copyright (c) 2026
# MKS Plugin is released under the terms of the AGPLv3 or higher.

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from plugin_loader import load_plugin_module

KEY = "mks_update_interval"
CURRENT_IP = "mks_current_ip"


class FakeStack:
    def __init__(self) -> None:
        self.metadata = {}

    def getMetaData(self) -> dict:
        return self.metadata

    def getMetaDataEntry(self, key: str):
        return self.metadata.get(key)

    def setMetaDataEntry(self, key: str, value) -> None:
        self.metadata[key] = value

    def removeMetaDataEntry(self, key: str) -> None:
        self.metadata.pop(key, None)


@pytest.fixture
def config() -> SimpleNamespace:
    module = load_plugin_module("MachineConfig")
    stack = FakeStack()
    application = MagicMock()
    application.getGlobalContainerStack.return_value = stack
    module.Application.getInstance.return_value = application
    module.CuraApplication.getInstance.return_value = application

    machine = module.MachineConfig()
    plugin = MagicMock()
    machine._network_plugin = plugin
    return SimpleNamespace(machine=machine, metadata=stack.metadata, plugin=plugin,
                           application=application)


@pytest.mark.parametrize("stored", [None, "abc"])
def test_default_is_shown_when_nothing_is_saved(config, stored):
    if stored is not None:
        config.metadata[KEY] = stored

    assert config.machine.getUpdateInterval() == "2"


@pytest.mark.parametrize("interval", ["-1", "1", "10", "60"])
def test_new_interval_is_saved_and_reconnects(config, interval):
    config.metadata[CURRENT_IP] = "192.168.0.10"
    saved_at_reconnect = []
    config.plugin.mks_reconnect_current_printer.side_effect = (
        lambda: saved_at_reconnect.append(config.metadata.get(KEY)))

    config.machine.setUpdateInterval(interval)

    assert config.metadata[KEY] == interval
    # The new device reads the metadata, so it has to be saved first
    assert saved_at_reconnect == [interval]


def test_same_interval_does_not_reconnect(config):
    config.metadata[CURRENT_IP] = "192.168.0.10"

    config.machine.setUpdateInterval("2")
    config.plugin.mks_reconnect_current_printer.assert_not_called()

    config.machine.setUpdateInterval("10")
    config.machine.setUpdateInterval("10")
    config.plugin.mks_reconnect_current_printer.assert_called_once_with()


def test_default_is_not_stored(config):
    config.machine.setUpdateInterval("10")
    config.machine.setUpdateInterval("2")

    assert KEY not in config.metadata


@pytest.mark.parametrize("value", ["0", "61", "abc", ""])
def test_invalid_interval_is_ignored(config, value):
    config.metadata[CURRENT_IP] = "192.168.0.10"
    config.metadata[KEY] = "10"

    config.machine.setUpdateInterval(value)

    assert config.metadata[KEY] == "10"
    config.plugin.mks_reconnect_current_printer.assert_not_called()


@pytest.mark.parametrize("has_plugin", [True, False])
def test_interval_is_saved_without_a_connected_printer(config, has_plugin):
    if not has_plugin:
        config.metadata[CURRENT_IP] = "192.168.0.10"
        config.machine._network_plugin = None

    config.machine.setUpdateInterval("10")

    assert config.metadata[KEY] == "10"
    config.plugin.mks_reconnect_current_printer.assert_not_called()


def test_disabling_the_plugin_removes_the_interval(config):
    config.metadata[KEY] = "10"

    config.machine.pluginDisable()

    assert KEY not in config.metadata


def test_connect_to_the_same_address_reconnects(config):
    config.metadata[CURRENT_IP] = "192.168.0.10"

    config.machine.mks_connect_printer("192.168.0.10")

    config.plugin.mks_reconnect_current_printer.assert_called_once_with()
    config.plugin.mks_current_ip_check.assert_not_called()


def test_connect_to_another_address_changes_the_printer(config):
    config.metadata[CURRENT_IP] = "192.168.0.10"

    config.machine.mks_connect_printer("192.168.0.11")

    assert config.metadata[CURRENT_IP] == "192.168.0.11"
    config.plugin.mks_current_ip_check.assert_called_once_with()
    config.plugin.mks_reconnect_current_printer.assert_not_called()


DEBUG_LOG = "mks_debug_log"


def test_debug_log_is_off_by_default(config):
    assert config.machine.isDebugLogEnabled() is False


def test_debug_log_is_saved_and_removed(config):
    config.machine.setDebugLog("true")
    assert config.metadata[DEBUG_LOG] == "true"
    assert config.machine.isDebugLogEnabled() is True

    config.machine.setDebugLog("false")
    assert DEBUG_LOG not in config.metadata
    assert config.machine.isDebugLogEnabled() is False


def test_debug_log_without_an_active_printer(config):
    config.application.getGlobalContainerStack.return_value = None

    config.machine.setDebugLog("true")

    assert config.machine.isDebugLogEnabled() is False
    assert DEBUG_LOG not in config.metadata


def test_disabling_the_plugin_turns_the_debug_log_off(config):
    config.machine.setDebugLog("true")

    config.machine.pluginDisable()

    assert DEBUG_LOG not in config.metadata
