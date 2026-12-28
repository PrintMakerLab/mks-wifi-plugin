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
