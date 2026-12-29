# MKS WiFi plugin: guide for AI agents

Cura plugin (Python, PyQt6, QML) that uploads G-code to printers with an MKS WiFi module and
monitors them. It runs inside Cura, on Windows, macOS and Linux. There is no build step.

## Commands

- Run all tests: `python -m pytest` (needs only `pip install pytest`, not Cura)
- Run one test: `python -m pytest tests/test_uploader.py -k cancel`
- Check a translation: `msgfmt --check-format i18n/ru_RU/mksplugin.po -o /dev/null`

"Unit tests" and "DCO" are required checks on `develop`.

## Where things are

- `__init__.py`: registers the `output_device` and `machine_action` plugin types
- `MKSOutputDevicePlugin.py`: creates and removes the device when the active printer changes
- `MKSOutputDevice.py`: connection, printer commands, file names, upload state, messages
- `MKSUploader.py`: HTTP upload in a worker thread. Must not import Cura, Uranium or Qt
- `MKSOutputController.py`: sends commands typed on the monitor page. Cura upper-cases the whole
  line. This keeps file names and messages as typed, see #414
- `MachineConfig.py`, `qml/MachineConfig.qml`: printer settings, stored in the printer metadata
- `qml/MonitorItem.qml`: monitor page
- `MKSPreview.py`, `encoders/`: preview images added to the G-code
- `Constants.py`: metadata keys. Users have them saved, so do not rename them
- `.github/scripts/plugin_version.py`: helpers for the release workflows

## Printer behaviour

- Port 80 (HTTP): upload. The module confirms with `{"err":0}` when it has all data, which can be
  before the file is completely written to the SD card.
- Port 8080 (TCP): commands and status. The socket ignores the system proxy, see #423. A timer sends
  status requests and the queued commands. The interval from the printer settings (2 seconds by
  default) is for status requests and repeated reconnect attempts. Once connected, waiting commands
  are sent within about 2 seconds and the file list is requested within about 4. The first retry
  after a lost connection comes within about 2 seconds. With `-1` the status is requested every 2
  seconds while connected, and after a lost connection the timer stops until the user connects
  again. Closing the connection empties the command queue. The timer is stopped during an upload,
  and every way out of an upload must start it again.
- The known printer state can be old. `M23` with its `M24`, or `M32`, is sent only after a new
  `M997` answer says idle, and is dropped after about 30 seconds without one. An upload asks for a
  new state first if the last answer is older than 4 seconds, also after a dialog. Collect
  everything that the upload needs before the wait, because Cura can slice again.
- After a restart of the printer the old connection can still look open. Without any answer to a
  status request for 15 seconds it is closed and opened again. Do not expect answers during an
  upload.
- The WiFi module also answers when the main board hangs, and can even report `PRINTING` without a
  print. A state is not trusted after 8 state answers in a row without temperatures, if the printer
  has sent temperatures before. While the state is lost, the monitor shows "offline" and an upload
  needs a new state first.
- `M20` lists files, `M23` selects a file, `M24` starts printing, `M32` does both, `M997` returns
  the state.
- Do not upload with Qt or `HttpRequestManager`: with Qt 6.10 (Cura 5.14) it stops after 16 KB.
  Keep the capitals in upload header names (`Content-Length`): the MKS firmware compares them
  case-sensitively, and Qt 6.10 sends them in lowercase, see #422.

## Rules that protect the user's files and prints

- `M25`, `M26`, `M112`, `M524`, another chosen file or an upload cancel a print that still waits.
- Check a file name only after `MKSUploader.sanitize_filename()`, and ignore upper/lower case.
- Start a print automatically only after a confirmed upload, and only that file.
- Refuse a second upload before changing any state (`_is_upload_running()`).
- Stop uploads with `_abort_upload()`. It also makes late answers of the old upload harmless.
- An empty name from the rename dialog means "cancelled": send nothing.

## Cura and Python

- Use PyQt6 only, with full enum names: `QMessageBox.StandardButton.Yes`.
- Never touch Qt or Cura objects from a worker thread. Go back with `Application.callLater()`.
- Never block the main thread with network calls or `sleep()`.
- `processEvents()` and dialogs let other events run. Check the state again afterwards.
- Use only the standard library. Cura has its own Python, and users cannot install packages.
- Cura 5.0 and newer must keep working. Before using an API, check that it exists in the oldest
  version in `supported_sdk_versions`. Add a version to that list only after testing it.
- Log with `UM.Logger`, never with `print()`.
- Log the regular traffic on port 8080 only with `_log_traffic()`. It is off by default, because it
  would fill `cura.log`, see #137. Uploads, reconnects, warnings and errors are always logged.
- Renaming a `pyqtProperty`, `pyqtSlot` or `pyqtSignal`? Search the `.qml` files too: nothing
  reports a mismatch before runtime.
- Style: PEP 8 with lines up to 100 characters, type hints for new code. Match the names around
  your change and do not reformat old code. Comments explain why, not what.
- QML: versioned imports as in the existing files, colors from `UM.Theme`.

## Tests

- For a bug, first write a test that fails for the right reason, then fix it.
- `tests/test_output_device.py` runs the real device class with a simulated Cura. Use its `env`
  and `send` fixtures: `send` covers both "Print over" and "Upload file".
- `tests/test_uploader.py` uses a real local server. Wait for events, not for fixed times.
- `tests/plugin_loader.py`: loads the plugin modules with stand-ins for Cura and Qt.
- `tests/test_output_device_plugin.py`: reconnects an existing printer or creates a missing one.
- `tests/test_machine_config.py`: saves and reads the update interval, and reconnects when it
  changes.
- `tests/test_machine_config_qml.py`: the QML calls only methods that exist, and accepts only
  valid intervals.
- `tests/test_plugin_version.py`: tests the helpers for the release workflows and the settings of
  Release Please.
- Do not add `tests/__init__.py`: pytest would then import the plugin, which only works in Cura.
- Passing tests do not prove that it works in Cura or on a printer. Say what was not tested, and
  list the manual checks in the pull request.

## Texts and translations

- Every text for the user goes through `catalog.i18nc("@info:status", "...")`.
- After a push, a bot opens a pull request that updates `i18n/`. Do not update `.pot` by hand.
- Never edit `.mo` files by hand. They are compiled from the `.po` files.

## Releases

- Do not change `version` in `plugin.json`, `CHANGELOG.md` or `.github/release-please-manifest.json`
  by hand. After every push to `develop`, `release.yml` runs Release Please. It keeps one pull
  request, `chore: release develop`, with the next version in all three files. Do not commit to its
  branch: the bot overwrites it.
- To release, merge that pull request. The bot then creates the tag and the release, and the tag
  builds the package. Tags have no `v`, for example `1.5.0`.
  The comment of the bot on each merged pull request then links to the release.
- The pull request titles decide the version: `feat` raises the minor version, `!` after the type
  (`feat!: ...`) the major version, everything else the patch version. Labels do not change the
  version, but every pull request still needs one. The bot adds it
  when the pull request is opened. If the type changes later, correct the label by hand.
- For another version, add `Release-As: 1.6.0` in the merge dialog, in the last paragraph of the
  commit message, next to the last `Signed-off-by`. In other places it is ignored without a warning.
- To make a pre-release, run the workflow "Release" by hand and choose the branch. It creates
  `1.5.0-rc`, then `1.5.0-rc.2`, and builds the package. It needs the open release pull request,
  because the version comes from there. GitHub can refuse a branch that changes workflows. If only
  the package failed, use "Re-run failed jobs": a complete new run creates another version.
- `develop` has no `-dev` version: `plugin.json` keeps the last released version.
- `.github/actions/build-package` builds the package for releases and pull requests. To test a pull
  request in Cura, download the package from its workflow run "Package". New files that users do not
  need must be added to the step "Remove development files".
- For a fix of an old version, set `version` by hand on a branch from its tag, and publish a release
  with the same tag. The workflow only changes `develop`.

## Git and pull requests

- Branch from `develop`: `issue-<number>` for a ticket.
- Commit and pull request titles: `<type>: <summary>`, lower case, no dot at the end. Types: feat,
  fix, perf, revert, docs, chore, refactor, test, build, ci, translation. The pull request title
  becomes the commit on `develop`, and Release Please reads its type.
- Sign off every commit: `git commit -s`. Do not add AI tools as co-authors.
- Write `closes #<number>` in the pull request and fill in the template.
- Workflows that run pull request code must use `pull_request`, never `pull_request_target`, which
  has access to secrets.
- Do not commit, push or post on GitHub unless the user asked for it.

## More information

- Contributing: https://github.com/PrintMakerLab/.github/blob/main/CONTRIBUTING.md
- Changes per Cura version: https://github.com/Ultimaker/Cura/wiki/SDK-Versions
- Marketplace rules: https://github.com/Ultimaker/Cura/wiki/Creating-Packages-Plugins-For-The-Marketplace
- QML: https://github.com/Ultimaker/Cura/wiki/QML-Best-Practices
- Cura log: Help > Show Configuration Folder > `cura.log`
