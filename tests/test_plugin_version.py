import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / ".github" / "scripts" / "plugin_version.py"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("plugin_version", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PLUGIN = (
    '{\n    "name": "MKS",\n    "version": "1.4.6-dev",\n'
    '    "minimum_cura_version": "5",\n    "api": "8"\n}\n'
)


def test_real_plugin_json_has_a_valid_version(script):
    text = (ROOT / "plugin.json").read_text(encoding="utf-8")
    script.parse_version(script.read_version(text))


def test_versions_are_ordered(script):
    versions = ["1.10.0", "1.5.1-dev", "1.5.0", "1.9.0", "1.5.0-dev"]
    assert sorted(versions, key=script.parse_version) == [
        "1.5.0-dev", "1.5.0", "1.5.1-dev", "1.9.0", "1.10.0"]


@pytest.mark.parametrize("text", [PLUGIN, PLUGIN.replace("\n", "\r\n")])
def test_only_the_version_changes(script, text):
    assert script.set_version(text, "1.5.0") == text.replace("1.4.6-dev", "1.5.0")


def test_setting_the_same_version_changes_nothing(script):
    assert script.set_version(PLUGIN, "1.4.6-dev") == PLUGIN


@pytest.mark.parametrize(
    "version", ["", "v1.5.0", "1.5", "1.5.0-rc", "1.5.0\n", "1.5.0-dev1"])
def test_invalid_versions_are_refused(script, version):
    with pytest.raises(ValueError):
        script.set_version(PLUGIN, version)


@pytest.mark.parametrize("version", ["1.4.5", "1.4.5-dev"])
def test_lower_versions_are_refused(script, version):
    with pytest.raises(ValueError):
        script.set_version(PLUGIN, version)


@pytest.mark.parametrize("text", [
    '{"minimum_cura_version": "5"}',
    '{"version": "1.0.0", "version": "1.0.1"}',
])
def test_the_version_entry_must_be_unique(script, text):
    with pytest.raises(ValueError):
        script.read_version(text)
