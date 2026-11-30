# Installing Coppernicus

There are two ways to run Coppernicus:

- **The packaged app.** A macOS disk image (`.dmg`, Apple silicon) or a Windows `.zip`. It
  needs no Python and no uv. It contains everything it needs, with Coppernicus's own mesher
  (rust), the default. The optional Triangle mesher is not included: it is downloaded only if
  you choose it (see [Triangle](#the-triangle-mesher) below).
- **From source, with uv.** See [Install](../README.md#install) in the README. Nothing below
  applies to that: uv installs Triangle with KiPI and the rust mesher (coppermesh) from its
  prebuilt wheel on PyPI, so no Rust toolchain is needed.

## Where to download

From version 0.5.1, the files are attached to each release on the repository's
[Releases page](https://github.com/RaffaeleBiondi/Coppernicus/releases): the latest release
(still marked a pre-release until 1.0) holds `Coppernicus-<version>-macos-arm64.dmg`,
`Coppernicus-<version>-windows-x64.zip` and `SHA256SUMS.txt`. Earlier releases have no files.

To check a download, put `SHA256SUMS.txt` in the same folder as the file and run:

- **macOS:** `shasum -a 256 -c SHA256SUMS.txt --ignore-missing` (it prints `OK` for the file you
  have; `--ignore-missing` skips the other platform's file).
- **Windows (PowerShell):** `Get-FileHash Coppernicus-<version>-windows-x64.zip -Algorithm SHA256`,
  and compare the hash it prints with the line for that file in `SHA256SUMS.txt`. PowerShell
  prints capital letters and the file is in lowercase: the comparison ignores case.
  `(Get-FileHash <file> -Algorithm SHA256).Hash.ToLower()` prints it in lowercase.

The builds are not signed with an Apple or Microsoft certificate yet, so the first start asks
you to confirm, as described for each system below.

## macOS

Requirements: a Mac with Apple silicon (M1 or later) and macOS 14 or later. Intel Macs are not
supported: the app is built for Apple silicon only.

1. Download `Coppernicus-<version>-macos-arm64.dmg` and open it.
2. Drag **Coppernicus** onto **Applications**.
3. Copy the **Examples** folder somewhere you can write, for example your Documents folder.
   Coppernicus writes its results into a `results` folder next to a project file, and it cannot
   write inside the disk image or inside the app.
4. Start Coppernicus from Applications. The app is not notarized by Apple, so macOS stops it
   the first time:
   - **macOS 15 (Sequoia) and later:** macOS says that Coppernicus was not opened. Click
     **Done**, open **System Settings → Privacy & Security**, scroll down to the message about
     Coppernicus and click **Open Anyway**. Confirm with your password, then click **Open**.
   - **macOS 14:** right-click (or Control-click) Coppernicus in Applications, choose
     **Open**, then click **Open** in the dialog.

   macOS remembers the choice: later starts open directly.

The command line and the MCP server are inside the app:

```sh
/Applications/Coppernicus.app/Contents/MacOS/Coppernicus --version
/Applications/Coppernicus.app/Contents/MacOS/Coppernicus solve ~/Documents/Examples/power_chain/power_chain.coppernicus.yml --html
/Applications/Coppernicus.app/Contents/MacOS/Coppernicus mcp
```

## Windows

Requirements: 64-bit Windows 10 or 11 on an x64 processor.

> The Windows build is made by the release workflow but has not been tried on a Windows
> computer yet.

1. Download `Coppernicus-<version>-windows-x64.zip` and extract it into a folder of your own,
   for example `C:\Users\<you>\Coppernicus`. Do not run it from inside the zip.
2. Copy the `examples` folder somewhere you can write if you extracted into a protected
   folder: results are written next to a project file.
3. Start **Coppernicus.exe**. The program is not signed, so Microsoft Defender SmartScreen may
   show "Windows protected your PC": click **More info**, then **Run anyway**.

For the command line and the MCP server use **coppernicus-cli.exe** in the same folder (the
app itself has no console window):

```bat
coppernicus-cli.exe --version
coppernicus-cli.exe solve examples\power_chain\power_chain.coppernicus.yml --html
coppernicus-cli.exe mcp
```

## The Triangle mesher

Coppernicus meshes copper with its own mesher, rust, by default. It can also mesh with
[Triangle](https://www.cs.cmu.edu/~quake/triangle.html), by Jonathan Richard Shewchuk, through
the [`triangle`](https://pypi.org/project/triangle/) Python package, KiPI's own mesher, when you
choose it (`--mesher triangle`, or `mesher: triangle` in a project's `settings`). Triangle's
licence does not allow it to be distributed as part of Coppernicus, but it allows telling you how
to get it free of charge. So the packaged app does not contain it, and nothing is downloaded on
its start. When a command chooses the triangle mesher and Triangle is not there yet (or when you
run it with `--fetch-triangle`):

1. it shows "Downloading the Triangle mesher from PyPI (once)…" with a short licence note
   (the **Triangle's licence…** button shows the full terms);
2. it downloads the `triangle` wheel for its Python and your system from PyPI, the exact
   version and file that Coppernicus's `uv.lock` pins (about 1.4 MB);
3. it checks the file's SHA-256 against the hash the build embedded, and refuses any other
   file;
4. it unpacks it into a folder of your own, in one step, so that a failed or interrupted
   download leaves nothing behind:
   - macOS: `~/Library/Application Support/Coppernicus/site-packages`
   - Windows: `%LOCALAPPDATA%\Coppernicus\site-packages`

After that Triangle works offline. The command line prints the licence note and the progress
on the standard error stream. The app's **Mesher** box (top of the setup panel) offers Triangle: choosing it starts the same
download, after the licence note. Until then the app meshes with rust.

**One copy, checked at every start.** Each start reads the marker file
`.coppernicus-triangle.json` in that folder (the version installed and the SHA-256 of the wheel
it came from) and checks the SHA-256 of every installed file against the list the wheel
carries (its `RECORD`). This takes milliseconds and needs no network. The dialog and the
download come back only when the pinned version is missing or fails this check. When an update
of Coppernicus pins another version of `triangle`, the new one is installed in one step and the
old version's files are deleted: versions never pile up. Anything else found in or beside the
folder (a damaged or partial copy, a download that was interrupted) is deleted at start.

**The folder and its size.** About 4.5 MB on disk (81 files: the `triangle` package, with
its example meshes, and its `triangle-<version>.dist-info`), from a 1.4 MB download. Beside it,
in the same `Coppernicus` folder, the app keeps matplotlib's font cache (`matplotlib`, under
1 MB) and a zero-byte lock file used while installing.

**If the download fails** (no network, a proxy, PyPI unreachable), Coppernicus says why and
installs nothing. Check the connection and click **Retry**, or start Coppernicus again later.
The download uses the system's proxy settings and honours the `HTTPS_PROXY` variable.

**A computer without internet access.** Download the wheel named in the error message from
[PyPI](https://pypi.org/project/triangle/#files) on another computer, copy it over, and start
Coppernicus once with the variable `COPPERNICUS_TRIANGLE_URL` set to that file:

```sh
COPPERNICUS_TRIANGLE_URL=file:///Users/you/Downloads/triangle-20250106-cp312-cp312-macosx_11_0_arm64.whl \
  /Applications/Coppernicus.app/Contents/MacOS/Coppernicus
```

```bat
set COPPERNICUS_TRIANGLE_URL=file:///C:/Users/you/Downloads/triangle-20250106-cp312-cp312-win_amd64.whl
Coppernicus.exe
```

The SHA-256 is checked whatever the source. `COPPERNICUS_SITE_PACKAGES` moves the folder
Triangle goes into (it is used by the tests).

**Removing Triangle.** In the app, **Help → Remove downloaded mesher (Triangle)…** asks for
a confirmation, then deletes the folder. From a terminal, run the app with
`--remove-triangle`:

```sh
/Applications/Coppernicus.app/Contents/MacOS/Coppernicus --remove-triangle
```

```bat
coppernicus-cli.exe --remove-triangle
```

It deletes the folder (and anything an interrupted download left) and says how much it freed.
Deleting the `site-packages` folder by hand does the same. Coppernicus downloads Triangle again
only when the triangle mesher is chosen again (or with `--fetch-triangle`). To remove Coppernicus completely, delete the app (or the extracted folder),
that `Coppernicus` folder (it also holds matplotlib's font cache), and the app's settings (macOS:
`~/Library/Preferences/com.coppernicus.Coppernicus.plist`; Windows: the registry key
`HKEY_CURRENT_USER\Software\Coppernicus`).

**When a file is in use.** Windows cannot delete a library that a running program has
loaded, and the running app has Triangle loaded. So when the folder cannot be deleted now
(from the app's Help menu on Windows, or while another Coppernicus window is open), it is
left whole and marked, and Coppernicus says *"Triangle will be removed the next time
Coppernicus starts"*. The next start deletes it before anything uses it; it is downloaded
again only when the triangle mesher is chosen again. To remove it for good, close every Coppernicus window
and run `--remove-triangle` from a terminal; with no window open, nothing holds the files.
The mark is a file named `.triangle-remove` beside the folder.

## Licences

The disk image and the zip hold `LICENSE.txt` (Coppernicus, GPL-3.0-or-later),
`THIRD_PARTY_NOTICES.txt` (every library in the bundle with its version and licence, and their
licence texts: Qt and PySide6 under LGPL-3.0, VTK, NumPy, SciPy, shapely, KiPI..., and those of
the Rust crates compiled into coppermesh, the rust mesher), the
`licenses` folder (`TRIANGLE_NOTICE.txt`, Triangle's terms verbatim, and the LGPL-3.0 text) and
`INSTALL.md`, this page. The licence files are also inside the app.

## Building the packaged app

From a clone of the repository, with [uv](https://docs.astral.sh/uv/):

- **macOS (Apple silicon):** `packaging/build_macos.sh`. It writes `dist/Coppernicus.app` and
  `dist/Coppernicus-<version>-macos-arm64.dmg`.
- **Windows (x64, PowerShell):** `packaging\build_windows.ps1`. It writes `dist\Coppernicus\`
  and `dist\Coppernicus-<version>-windows-x64.zip`.

The builds also need a Rust toolchain ([rustup](https://rustup.rs); on Windows with the MSVC
build tools): the app bundles coppermesh, the rust mesher (the default one), built from this
checkout's `tools/mesher_rs`, not PyPI's wheel.

Each script makes a build environment of its own under `build/` (the packages of `uv.lock`,
without the dev tools, without `triangle` and without PyPI's coppermesh, on a uv-managed Python),
builds coppermesh into it from `tools/mesher_rs` (`uv pip install`;
`tools/mesher_rs/check_source.py` proves it is that build), installs PyInstaller
(`packaging/requirements-build.txt`), runs `packaging/coppernicus.spec`, and then
`packaging/check_bundle.py`, which fails the build if any part of `triangle` is in the bundle
or coppermesh is not, and writes the bundle's full listing to `dist/*-contents.txt`;
`tools/mesher_rs/check_fma.py` then fails it on a fused multiply-add in the bundled coppermesh.
The workflow `.github/workflows/release.yml` runs both scripts on a `v*` tag or by hand and keeps
the results as workflow artifacts. On a pushed `v*` tag its last job also attaches the `.dmg`, the `.zip`
and `SHA256SUMS.txt` to the GitHub release of that tag (it creates the release as a pre-release,
with that version's section of `CHANGELOG.md` as its notes, if it does not exist yet).

What is in `packaging/`:

| File | What it does |
|---|---|
| `coppernicus.spec` | PyInstaller: what goes into the bundle, the Triangle pin, the notices |
| `frozen_main.py` | The bundle's entry point: puts a downloaded Triangle on the path (or its stand-in), sets `KIPI_SERIAL=1` (one process, whatever the executable is named), then runs `coppernicus` |
| `notices.py` | Writes `THIRD_PARTY_NOTICES.txt` from what the bundle contains |
| `check_bundle.py` | Proves `triangle` is not in the bundle (files and PYZ modules) and coppermesh is |
| `build_macos.sh`, `build_windows.ps1` | The builds |
| `licenses/` | Triangle's terms (verbatim) and the LGPL-3.0 text |

The fetch, the check and the install are in `src/coppernicus/bootstrap_triangle.py`, tested by
`tests/test_bootstrap_triangle.py` without network.
