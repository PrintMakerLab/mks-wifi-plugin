# Copyright (c) 2026
# MKS Plugin is released under the terms of the AGPLv3 or higher.

# Tests for the preview images added to the G-code. Cura, Uranium and PyQt6 are
# replaced by stand-ins, so they do not need to be installed.

import importlib
import os
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = "mks_preview_under_test"
STUBBED_MODULES = ["UM", "UM.Application", "UM.Logger", "cura", "cura.Snapshot",
                   "PyQt6", "PyQt6.QtCore"]
HEADER = ";FLAVOR:Marlin\n"
BLACK_PIXEL = "0000\rM10086 ;\r"


@pytest.fixture
def preview():
    stubs = {name: MagicMock() for name in STUBBED_MODULES}
    package = types.ModuleType(PACKAGE)
    package.__path__ = [REPO_ROOT]
    stubs[PACKAGE] = package
    # patch.dict restores sys.modules, so other tests are not affected
    with patch.dict(sys.modules, stubs):
        return importlib.import_module(PACKAGE + ".MKSPreview")


def first_block(preview, metadata, size=1, encoder_error=None):
    """Runs add_preview() with a square black image, returns the start of the G-code"""
    image = preview.Snapshot.snapshot.return_value
    scaled = image.scaled.return_value
    scaled.size.return_value.height.return_value = size
    scaled.size.return_value.width.return_value = size
    color = scaled.pixelColor.return_value
    color.red.return_value = color.green.return_value = color.blue.return_value = 0
    scaled.pixelColor.side_effect = encoder_error

    app = preview.Application.getInstance.return_value
    stack = app.getGlobalContainerStack.return_value
    stack.getMetaData.return_value = metadata
    stack.getMetaDataEntry.side_effect = metadata.get
    scene = app.getController.return_value.getScene.return_value
    scene.gcode_dict = {0: [HEADER, "G28\n"]}
    preview.add_preview(None)
    return scene.gcode_dict[0][0]


def test_gcode_without_preview_sizes_does_not_start_with_an_empty_line(preview):
    assert first_block(preview, {}).startswith(HEADER)


def test_gcode_does_not_start_with_an_empty_line_when_encoding_fails(preview):
    block = first_block(preview, {"mks_simage": "1"}, encoder_error=ValueError("broken image"))
    assert block.startswith(HEADER)


@pytest.mark.parametrize("metadata, expected", [
    ({"mks_simage": "1"}, ";simage:" + BLACK_PIXEL),
    ({"mks_gimage": "1"}, ";;gimage:" + BLACK_PIXEL),
    ({"mks_simage": "1", "mks_gimage": "1"},
     ";simage:" + BLACK_PIXEL + ";;gimage:" + BLACK_PIXEL),
])
def test_preview_is_still_separated_from_the_gcode(preview, metadata, expected):
    assert first_block(preview, metadata).startswith(expected + "\r" + HEADER)


@pytest.mark.parametrize("key, marker", [
    ("mks_simage", ";;simage:"),
    ("mks_gimage", ";;;gimage:"),
])
def test_short_encoded_preview_does_not_start_with_an_empty_line(preview, key, marker):
    metadata = {key: "50", "mks_is_preview_encoded": "True"}
    block = first_block(preview, metadata, size=50)
    assert block.startswith(marker)
    assert "\r" + HEADER in block


def test_short_encoded_previews_are_still_separated(preview):
    metadata = {"mks_simage": "50", "mks_gimage": "50", "mks_is_preview_encoded": "True"}
    block = first_block(preview, metadata, size=50)
    assert block.startswith(";;simage:")
    assert "\r;;;gimage:" in block
