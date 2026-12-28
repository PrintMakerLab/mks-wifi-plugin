import importlib.util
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


@pytest.mark.parametrize("current, draft, has_changes, tags, expected", [
    ("1.4.6-dev", "1.5.0", True, {"1.4.5"}, "1.5.0"),
    ("1.4.6-dev", "1.4.6", True, {"1.4.5"}, "1.4.6"),
    ("1.6.0-dev", "1.5.1", True, {"1.5.0"}, "1.6.0"),       # never lower
    ("1.5.1-dev", "1.5.1", False, {"1.5.0"}, None),         # no changes yet
    ("1.5.1-dev", "", False, {"1.5.0"}, None),
    ("1.5.0", "1.5.1", False, {"1.5.0"}, "1.5.1-dev"),      # just published
    ("1.5.0", "1.6.0", True, {"1.5.0"}, "1.5.1-dev"),
    ("1.5.0", "1.5.0", True, {"1.4.5"}, None),              # not published yet
    ("1.5.0", "1.6.0", True, {"1.4.5"}, "1.6.0"),
    ("1.5.0", "1.4.6", True, {"1.4.5"}, None),
    ("1.5.0", "1.5.0", True, {"1.4.5", "1.5.0-rc"}, None),  # a pre-release is no release
    ("1.5.0", "1.5.2", False, {"1.5.0", "1.5.1"}, "1.5.2-dev"),  # 1.5.1 is used already
    ("1.6.0-dev", "1.6.0", False, {"1.5.0", "1.5.1"}, None),  # fix for an old version
])
def test_next_version(script, current, draft, has_changes, tags, expected):
    assert script.next_version(current, draft, has_changes, tags) == expected


@pytest.mark.parametrize("draft", ["", "v1.5.0"])
def test_changes_need_a_valid_draft_version(script, draft):
    with pytest.raises(ValueError):
        script.next_version("1.4.6-dev", draft, True, set())


CHANGES = "# What's Changed\n\n- fix: something @x (#1)\n"


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
         "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
        cwd=repo, check=True, capture_output=True)


def commit_plugin(repo, version):
    # Bytes, so that Windows does not change the line endings.
    (repo / "plugin.json").write_bytes(PLUGIN.replace("1.4.6-dev", version).encode())
    git(repo, "add", "plugin.json")
    git(repo, "commit", "--allow-empty", "-m", version)


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init")
    git(path, "config", "core.autocrlf", "false")
    commit_plugin(path, "1.4.6-dev")
    git(path, "tag", "1.4.5")  # does not match plugin.json on purpose
    return path


def run(repo, command, **variables):
    env = {key: value for key, value in os.environ.items()
           if key not in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY")}
    env["GITHUB_OUTPUT"] = str(repo.parent / "output")
    env["GITHUB_STEP_SUMMARY"] = str(repo.parent / "summary")
    env.update(variables)
    return subprocess.run(
        [sys.executable, str(SCRIPT), command], cwd=repo, env=env,
        capture_output=True, text=True)


def written(repo, name):
    path = repo.parent / name
    return path.read_text(encoding="utf-8") if path.exists() else ""


def plugin_text(repo):
    return (repo / "plugin.json").read_bytes().decode()


def test_update_offers_the_draft_version(repo):
    result = run(repo, "update", DRAFT_VERSION="1.5.0", RELEASE_NOTES=CHANGES)
    assert result.returncode == 0, result.stderr
    assert "::warning::" not in result.stdout
    assert plugin_text(repo) == PLUGIN.replace("1.4.6-dev", "1.5.0")
    assert "version=1.5.0" in written(repo, "output").splitlines()
    assert "1.5.0" in written(repo, "summary")


def test_update_changes_nothing_without_changes(repo):
    result = run(repo, "update", DRAFT_VERSION="1.5.0",
                 RELEASE_NOTES="# What's Changed\n\n* No changes\n")
    assert result.returncode == 0, result.stderr
    assert plugin_text(repo) == PLUGIN
    assert "version=" in written(repo, "output").splitlines()
    assert written(repo, "summary").strip()


@pytest.mark.parametrize("draft, notes", [("v1.5.0", CHANGES), ("1.5.0", "")])
def test_update_reports_a_bad_draft_version(repo, draft, notes):
    result = run(repo, "update", DRAFT_VERSION=draft, RELEASE_NOTES=notes)
    assert result.returncode == 1
    assert "::error::" in result.stdout
    assert "Traceback" not in result.stderr
    assert plugin_text(repo) == PLUGIN


@pytest.mark.parametrize("current, draft, after", [
    ("1.4.6-dev", "1.4.5", "1.4.6"),
    ("1.5.0", "1.4.6", "1.5.0"),
])
def test_update_warns_if_the_draft_has_another_version(repo, current, draft, after):
    (repo / "plugin.json").write_bytes(PLUGIN.replace("1.4.6-dev", current).encode())
    result = run(repo, "update", DRAFT_VERSION=draft, RELEASE_NOTES=CHANGES)
    assert result.returncode == 0, result.stderr
    assert plugin_text(repo) == PLUGIN.replace("1.4.6-dev", after)
    warnings = [line for line in result.stdout.splitlines() if line.startswith("::warning::")]
    assert len(warnings) == 1
    summary = written(repo, "summary")
    assert "::warning::" not in summary
    for text in (warnings[0], summary):
        assert draft in text and after in text


def test_check_tag_accepts_the_same_version(repo):
    commit_plugin(repo, "1.5.0")
    git(repo, "tag", "1.5.0")
    result = run(repo, "check-tag", RELEASE_TAG="1.5.0")
    assert result.returncode == 0, result.stderr
    assert "1.5.0" in written(repo, "summary")


def test_check_tag_reports_a_different_version(repo):
    result = run(repo, "check-tag", RELEASE_TAG="1.4.5")
    assert result.returncode == 1
    errors = [line for line in result.stdout.splitlines() if line.startswith("::error::")]
    assert len(errors) == 1
    assert "1.4.5" in errors[0] and "1.4.6-dev" in errors[0]


def test_check_tag_reports_a_missing_tag(repo):
    result = run(repo, "check-tag", RELEASE_TAG="9.9.9")
    assert result.returncode == 1
    assert "::error::" in result.stdout
    assert "Traceback" not in result.stderr
