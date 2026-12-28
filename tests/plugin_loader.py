# Copyright (c) 2026
# MKS Plugin is released under the terms of the AGPLv3 or higher.

# Imports the plugin modules for the tests. Cura, Uranium and PyQt6 are replaced
# by small stand-ins, so they do not need to be installed.

import importlib
import os
import sys
import types
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = "mks_plugin_under_test"

STUBBED_MODULES = [
    "UM", "UM.i18n", "UM.Application", "UM.Logger", "UM.Signal", "UM.Message", "UM.Settings",
    "UM.Settings.InstanceContainer", "UM.Resources", "UM.OutputDevice",
    "UM.OutputDevice.OutputDevicePlugin", "UM.Settings.DefinitionContainer",
    "UM.Settings.ContainerRegistry", "cura.MachineAction", "cura.Snapshot",
    "cura", "cura.PrinterOutput", "cura.PrinterOutput.PrinterOutputDevice", "cura.CuraApplication",
    "cura.PrinterOutput.NetworkedPrinterOutputDevice", "cura.PrinterOutput.Models",
    "cura.PrinterOutput.Models.PrinterOutputModel", "cura.PrinterOutput.Models.PrintJobOutputModel",
    "cura.PrinterOutput.GenericOutputController", "cura.Machines", "cura.Machines.ContainerTree",
    "PyQt6", "PyQt6.QtWidgets", "PyQt6.QtNetwork", "PyQt6.QtCore",
]


def load_plugin_module(name: str) -> types.ModuleType:
    """Imports the real plugin module with the Cura, Uranium and PyQt6 stubs."""
    stubs = {name: MagicMock() for name in STUBBED_MODULES}
    stubs["UM.i18n"].i18nCatalog.return_value.i18nc.side_effect = lambda context, text: text
    stubs["UM.Signal"].signalemitter = lambda cls: cls
    stubs["UM.Message"].Message = MagicMock(side_effect=lambda *args, **kwargs: MagicMock())
    stubs["cura.PrinterOutput.NetworkedPrinterOutputDevice"].NetworkedPrinterOutputDevice = FakeBaseDevice
    stubs["PyQt6.QtWidgets"].QDialog = type("QDialog", (), {})
    # The plugin classes inherit from these, so a MagicMock is not enough
    stubs["PyQt6.QtCore"].QObject = type("QObject", (), {})
    stubs["UM.OutputDevice.OutputDevicePlugin"].OutputDevicePlugin = type(
        "OutputDevicePlugin", (), {})
    stubs["cura.MachineAction"].MachineAction = FakeMachineAction
    stubs["cura.PrinterOutput.GenericOutputController"].GenericOutputController = (
        FakeOutputController)
    for decorator in ("pyqtSlot", "pyqtProperty"):
        setattr(stubs["PyQt6.QtCore"], decorator, lambda *args, **kwargs: lambda func: func)

    package = types.ModuleType(PACKAGE)
    package.__path__ = [REPO_ROOT]
    stubs[PACKAGE] = package
    # patch.dict restores sys.modules, so other tests are not affected
    with patch.dict(sys.modules, stubs):
        return importlib.import_module(PACKAGE + "." + name)


class FakeMachineAction:
    def __init__(self, key: str, label: str) -> None:
        pass


class FakeOutputController:
    def __init__(self, output_device) -> None:
        self._output_device = output_device

    def sendRawCommand(self, printer, command: str) -> None:
        self._output_device.sendCommand(command.upper())  # as Cura does


class FakeBaseDevice:
    def __init__(self, **kwargs):
        self.writeStarted = MagicMock()
        self.setInformation = MagicMock()

    def _ignore(self, *args):
        pass

    setPriority = setName = setShortDescription = setDescription = setIconName = setConnectionText = _ignore
    _setAcceptsCommands = _ignore
