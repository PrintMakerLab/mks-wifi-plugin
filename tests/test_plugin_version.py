import importlib.util
import json
import os
import subprocess
import sys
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
    '{\n    "name": "MKS",\n    "version": "1.4.5",\n'
    '    "minimum_cura_version": "5",\n    "api": "8"\n}\n'
)


@pytest.mark.parametrize("text", [PLUGIN, PLUGIN.replace("\n", "\r\n")])
@pytest.mark.parametrize("version", ["1.5.0", "1.5.0-rc", "1.5.0-rc.2"])
def test_only_the_version_changes(script, text, version):
    assert script.set_version(text, version) == text.replace("1.4.5", version)


@pytest.mark.parametrize("version", ["", "v1.5.0", "1.5", "1.5.0\n", '1.5.0"', "1.5.0-a b"])
def test_invalid_versions_are_refused(script, version):
    with pytest.raises(ValueError):
        script.set_version(PLUGIN, version)


@pytest.mark.parametrize("text", [
    '{"minimum_cura_version": "5"}',
    '{"version": "1.0.0", "version": "1.0.1"}',
])
def test_the_version_entry_must_be_unique(script, text):
    with pytest.raises(ValueError):
        script.set_version(text, "1.5.0")


@pytest.mark.parametrize("tags, expected", [
    ({"1.4.5", "1.4.5-rc"}, "1.5.0-rc"),
    ({"1.5.0-rc"}, "1.5.0-rc.2"),
    ({"1.5.0-rc", "1.5.0-rc.2", "1.5.0-rc.10"}, "1.5.0-rc.11"),
    ({"1.5.0-rc.2"}, "1.5.0-rc.3"),  # the first tag was deleted
    ({"1.5.0-rc-test", "11.5.0-rc"}, "1.5.0-rc"),
])
def test_next_prerelease(script, tags, expected):
    assert script.next_prerelease("1.5.0", tags) == expected


@pytest.mark.parametrize("version, tags", [
    ("1.5.0", {"1.5.0"}),   # already released
    ("1.5.0-rc", set()),
    ("", set()),
])
def test_prerelease_needs_an_unreleased_version(script, version, tags):
    with pytest.raises(ValueError):
        script.next_prerelease(version, tags)


# The format of Release Please, see "chore: release" pull requests.
NOTES = """\
## [1.5.0](https://github.com/o/r/compare/1.4.5...1.5.0) (2026-12-28)


### New

* add a setting ([#1](https://github.com/o/r/issues/1)) ([abc](https://github.com/o/r/commit/abc))


### Bug Fixes

* fix ### in names ([#2](https://github.com/o/r/issues/2))
"""


def test_release_body_has_the_format_of_older_releases(script):
    assert script.release_body(NOTES) == """\
# What's Changed

## New

* add a setting ([#1](https://github.com/o/r/issues/1)) ([abc](https://github.com/o/r/commit/abc))


## Bug Fixes

* fix ### in names ([#2](https://github.com/o/r/issues/2))

**Full Changelog**: https://github.com/o/r/compare/1.4.5...1.5.0
"""


def test_release_body_without_a_previous_release(script):
    assert script.release_body("## 1.5.0 (2026-12-28)\n\n### New\n\n* a\n") == (
        "# What's Changed\n\n## New\n\n* a\n")


@pytest.mark.parametrize("notes", ["", "\n", "### New\n\n* a\n"])
def test_unexpected_notes_are_refused(script, notes):
    with pytest.raises(ValueError):
        script.release_body(notes)


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
         "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
        cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    # Bytes, so that Windows does not change the line endings.
    (path / "plugin.json").write_bytes(PLUGIN.encode())
    git(path, "init")
    git(path, "commit", "--allow-empty", "-m", "first")
    git(path, "tag", "1.5.0-rc")
    return path


def run(repo, command, **variables):
    return subprocess.run(
        [sys.executable, str(SCRIPT), command], cwd=repo, env={**os.environ, **variables},
        capture_output=True, encoding="utf-8")


def test_set_command_changes_plugin_json(repo):
    result = run(repo, "set", VERSION="1.5.0-rc")
    assert result.returncode == 0, result.stderr
    assert (repo / "plugin.json").read_bytes().decode() == PLUGIN.replace("1.4.5", "1.5.0-rc")


def test_prerelease_command_prints_only_the_version(repo):
    result = run(repo, "prerelease", VERSION="1.5.0")
    assert result.returncode == 0, result.stderr
    assert result.stdout == "1.5.0-rc.2\n"


def test_body_command_prints_the_body(repo, script):
    result = run(repo, "body", RELEASE_NOTES=NOTES)
    assert result.returncode == 0, result.stderr
    assert result.stdout == script.release_body(NOTES)


@pytest.mark.parametrize("command", ["set", "prerelease", "body"])
def test_errors_are_reported_and_change_nothing(repo, command):
    result = run(repo, command, VERSION="v1", RELEASE_NOTES="")
    assert result.returncode == 1
    # stdout goes to a file or an output of the workflow, so the error must not be there.
    assert result.stdout == ""
    assert result.stderr.startswith("::error::")
    assert (repo / "plugin.json").read_bytes().decode() == PLUGIN


def read_json(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def test_release_please_updates_the_plugin_version():
    package = read_json(".github/release-please-config.json")["packages"]["."]
    assert package["extra-files"] == [
        {"type": "json", "path": "plugin.json", "jsonpath": "$.version"}]
    assert package["include-v-in-tag"] is False
    assert package["include-component-in-tag"] is False


def test_every_pull_request_type_has_a_section_in_the_release_notes():
    workflow = (ROOT / ".github/workflows/pull-request-validation-title.yml").read_text("utf-8")
    types = workflow.split("types: |\n")[1].split("#")[0].split()
    sections = read_json(".github/release-please-config.json")["packages"]["."][
        "changelog-sections"]
    assert "feat" in types
    assert set(types) <= {section["type"] for section in sections}
