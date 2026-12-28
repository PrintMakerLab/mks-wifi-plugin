# Copyright (c) 2026
# MKS Plugin is released under the terms of the AGPLv3 or higher.

import pytest
from plugin_loader import load_plugin_module


@pytest.mark.parametrize("name, cls", [
    ("MKSOutputDevice", "MKSOutputDevice"),
    ("MKSOutputDevicePlugin", "MKSOutputDevicePlugin"),
    ("MachineConfig", "MachineConfig"),
])
def test_real_class_is_loaded(name, cls):
    assert isinstance(getattr(load_plugin_module(name), cls), type)
