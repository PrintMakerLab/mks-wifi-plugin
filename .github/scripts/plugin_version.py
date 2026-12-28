"""Read and change the plugin version in plugin.json.

Used by the workflow release-version.yml. Run a command in the root of the repository:

update: offer the next version. Reads DRAFT_VERSION and RELEASE_NOTES of the draft release.
check-tag: compare RELEASE_TAG with the version in plugin.json at that tag.

Both write to GITHUB_OUTPUT (update only) and GITHUB_STEP_SUMMARY, if they are set.
"""

import argparse
import os
import re
import subprocess
import sys

VERSION = r"([0-9]+)\.([0-9]+)\.([0-9]+)(-dev)?"
# Group 2 is the value, so that only the value is replaced.
ENTRY = r'("version"\s*:\s*")([^"]*)'


def parse_version(version: str) -> tuple[int, int, int, bool]:
    """Return a sortable value: a -dev version comes before its release."""
    match = re.fullmatch(VERSION, version)
    if not match:
        raise ValueError(f"Invalid version: {version!r}")
    major, minor, patch, dev = match.groups()
    return int(major), int(minor), int(patch), dev is None


def read_version(text: str) -> str:
    """Return the version in the text of a plugin.json."""
    entries = re.findall(ENTRY, text)
    if len(entries) != 1:
        raise ValueError(f'Expected one "version" entry, found {len(entries)}')
    return entries[0][1]


def set_version(text: str, version: str) -> str:
    """Return the text with the new version and everything else unchanged."""
    current = read_version(text)
    if parse_version(version) < parse_version(current):
        raise ValueError(f"Version {version} is lower than {current}")
    # json.dumps would reformat the whole file.
    return re.sub(ENTRY, lambda match: match.group(1) + version, text)


def next_version(current: str, draft: str, has_changes: bool, tags: set[str]) -> str | None:
    """Return the version to offer, or None if there is nothing to offer."""
    major, minor, patch, is_release = parse_version(current)
    if not is_release:
        if not has_changes:
            return None
        return max(draft, current.removesuffix("-dev"), key=parse_version)
    if current in tags:
        patch += 1
        while f"{major}.{minor}.{patch}" in tags:
            patch += 1
        return f"{major}.{minor}.{patch}-dev"
    if has_changes and parse_version(draft) > parse_version(current):
        return draft
    return None


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, encoding="utf-8").stdout


def append_line(variable: str, line: str) -> None:
    """Append a line to the file that GitHub Actions names in the variable."""
    path = os.environ.get(variable)
    if path:
        with open(path, "a", encoding="utf-8") as file:
            file.write(line + "\n")


def report(message: str) -> None:
    print(message)
    append_line("GITHUB_STEP_SUMMARY", message)


def update() -> None:
    draft = os.environ.get("DRAFT_VERSION", "")
    notes = os.environ.get("RELEASE_NOTES", "")
    if not notes.strip():
        raise ValueError("RELEASE_NOTES is empty: Release Drafter gave no answer")
    has_changes = "* No changes" not in notes.splitlines()
    if has_changes:
        # next_version does not look at the draft in every case, but the warning uses it.
        parse_version(draft)

    # newline="" keeps the line endings.
    with open("plugin.json", encoding="utf-8", newline="") as file:
        text = file.read()
    current = read_version(text)
    tags = set(git("tag", "--list").splitlines())
    version = next_version(current, draft, has_changes, tags)

    if version:
        new_text = set_version(text, version)
        with open("plugin.json", "w", encoding="utf-8", newline="") as file:
            file.write(new_text)
        report(f"Offering version {version} instead of {current}.")
    else:
        report(f"No new version to offer, plugin.json stays at {current}.")
    append_line("GITHUB_OUTPUT", f"version={version or ''}")

    planned = version or current
    if has_changes and current not in tags and draft != planned:
        message = (f"The draft release has version {draft}, but develop will have {planned}. "
                   "Correct the tag of the draft before publishing.")
        print(f"::warning::{message}")
        append_line("GITHUB_STEP_SUMMARY", message)


def check_tag() -> None:
    tag = os.environ.get("RELEASE_TAG", "")
    version = read_version(git("show", f"refs/tags/{tag}:plugin.json"))
    if tag != version:
        raise ValueError(f"Tag {tag!r} does not match version {version!r} in plugin.json")
    report(f"Tag {tag} matches the version in plugin.json.")


def main() -> None:
    commands = {"update": update, "check-tag": check_tag}
    parser = argparse.ArgumentParser(description="Change or check the plugin version.")
    parser.add_argument("command", choices=commands)
    command = commands[parser.parse_args().command]
    try:
        command()
    except ValueError as error:
        print(f"::error::{error}")
        sys.exit(1)
    except subprocess.CalledProcessError as error:
        print(f"::error::git failed: {error.stderr.strip()!r}")
        sys.exit(1)


if __name__ == "__main__":
    main()
