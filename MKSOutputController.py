# Copyright (c) 2026
# MKS Plugin is released under the terms of the AGPLv3 or higher.
from typing import TYPE_CHECKING

from cura.PrinterOutput.GenericOutputController import GenericOutputController

from . import utils

if TYPE_CHECKING:
    from cura.PrinterOutput.Models.PrinterOutputModel import PrinterOutputModel


class MKSOutputController(GenericOutputController):
    def sendRawCommand(self, printer: "PrinterOutputModel", command: str) -> None:
        # Cura upper-cases the whole line, also file names, see #414
        self._output_device.sendCommand(utils.format_manual_command(command))
