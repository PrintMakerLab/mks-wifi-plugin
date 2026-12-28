"""Read and change the plugin version in plugin.json.

Used by the workflow release-version.yml.
"""

import re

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
