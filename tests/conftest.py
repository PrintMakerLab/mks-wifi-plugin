# Copyright (c) 2026
# MKS Plugin is released under the terms of the AGPLv3 or higher.

# Lets the unit tests run without Cura. This folder must not have an __init__.py,
# otherwise pytest imports the __init__.py of the plugin as well.

import importlib.util
import os
import sys
from unittest.mock import MagicMock

import pytest

if importlib.util.find_spec("UM") is None:
    sys.modules["UM"] = MagicMock()
    sys.modules["UM.Logger"] = MagicMock()


PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class PluginRootCollector:
    """The __init__.py of the plugin can only be imported by Cura. Treat the plugin
    folder as a normal folder, so pytest does not try to import it."""

    @staticmethod
    def pytest_collect_directory(path, parent):
        if os.path.samefile(path, PLUGIN_ROOT):
            return pytest.Dir.from_parent(parent, path=path)
        return None


def pytest_configure(config):
    # Hooks defined directly in this file are not used for the plugin folder
    config.pluginmanager.register(PluginRootCollector())
