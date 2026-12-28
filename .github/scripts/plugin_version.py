"""Helpers for the release workflows. Run a command in the root of the repository:

set: write VERSION into plugin.json.
prerelease: print the next free pre-release version of VERSION, like 1.5.0-rc.
body: print the text of the GitHub release, made from RELEASE_NOTES of Release Please.
"""

import argparse
import os
import re
import subprocess
import sys

RELEASE = r"[0-9]+\.[0-9]+\.[0-9]+"
# Group 2 is the value, so that only the value is replaced.
ENTRY = r'("version"\s*:\s*")([^"]*)'


def set_version(text: str, version: str) -> str:
    """Return the text of a plugin.json with the new version and nothing else changed."""
    if not re.fullmatch(RELEASE + r"(-[0-9A-Za-z.-]+)?", version):
        raise ValueError(f"Invalid version: {version!r}")
    # json.dumps would reformat the whole file.
    text, count = re.subn(ENTRY, lambda match: match.group(1) + version, text)
    if count != 1:
        raise ValueError(f'Expected one "version" entry, found {count}')
    return text


def next_prerelease(version: str, tags: set[str]) -> str:
    """Return version-rc, then version-rc.2, version-rc.3 and so on."""
    if not re.fullmatch(RELEASE, version):
        raise ValueError(f"Invalid release version: {version!r}")
    if version in tags:
        raise ValueError(f"Version {version} is already released")
    pattern = re.escape(version) + r"-rc(?:\.([0-9]+))?"
    matches = [match for tag in tags if (match := re.fullmatch(pattern, tag))]
    if not matches:
        return f"{version}-rc"
    return f"{version}-rc.{max(int(match.group(1) or 1) for match in matches) + 1}"


def release_body(notes: str) -> str:
    """Return the notes without the version heading, which is the title of the release."""
    heading, _, changes = notes.strip().partition("\n")
    if not re.match(r"##? \[?[0-9]", heading):
        raise ValueError(f"Unexpected release notes: {heading!r}")
    changes = re.sub(r"^###", "##", changes.strip(), flags=re.MULTILINE)
    body = f"# What's Changed\n\n{changes}\n"
    link = re.search(r"\((https://[^)]+/compare/[^)]+)\)", heading)
    if link:
        body += f"\n**Full Changelog**: {link.group(1)}\n"
    return body


def set_command() -> None:
    # newline="" keeps the line endings.
    with open("plugin.json", encoding="utf-8", newline="") as file:
        text = set_version(file.read(), os.environ.get("VERSION", ""))
    with open("plugin.json", "w", encoding="utf-8", newline="") as file:
        file.write(text)


def prerelease_command() -> None:
    tags = subprocess.run(
        ["git", "tag", "--list"], check=True, stdout=subprocess.PIPE, encoding="utf-8").stdout
    print(next_prerelease(os.environ.get("VERSION", ""), set(tags.splitlines())))


def body_command() -> None:
    print(release_body(os.environ.get("RELEASE_NOTES", "")), end="")


def main() -> None:
    commands = {"set": set_command, "prerelease": prerelease_command, "body": body_command}
    parser = argparse.ArgumentParser(description="Helpers for the release workflows.")
    parser.add_argument("command", choices=commands)
    command = commands[parser.parse_args().command]
    try:
        command()
    except ValueError as error:
        # Not stdout: the workflows save it.
        print(f"::error::{error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
