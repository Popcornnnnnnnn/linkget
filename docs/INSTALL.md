# Install, update, uninstall

## macOS: recommended

Install [Homebrew](https://brew.sh/) first if it is not installed. Then:

```sh
brew install Popcornnnnnnnn/tap/linkget
linkget
```

The tap distributes the latest stable release. It installs Python, gallery-dl, yt-dlp, ffmpeg, ExifTool, cryptography and Deno as dependencies, plus `linkget-pan`, the helper for cloud drives, torrents and Telegram. Deno runs YouTube's JavaScript challenges. Homebrew may ask you to confirm trust in this third-party formula. After installation, `linkget` is available on PATH; follow Homebrew's shellenv instructions if `brew` itself is not on PATH.

To add the macOS app (Apple Silicon, macOS 13 or later):

```sh
linkget install-menubar
open ~/Applications/LinkGet.app
```

This downloads the app of the same version from the GitHub release and checks its SHA-256 and signature. By default it never replaces an existing app; pass `--upgrade` to verify and atomically replace `~/Applications/LinkGet.app` (and relaunch it if running). The app is signed with a Developer ID certificate and notarized by Apple, so you can also download the DMG from the [GitHub release](https://github.com/Popcornnnnnnnn/linkget/releases/latest). The app uses the `linkget` command, so install that first.

To update both the CLI and `LinkGet.app` in lockstep (keeping versions aligned across Macs):

```sh
linkget upgrade               # upgrades CLI and atomically upgrades ~/Applications/LinkGet.app
linkget upgrade --check       # inspect CLI, App, and latest GitHub release versions
linkget upgrade --app-only    # align LinkGet.app to the installed CLI version
# or manually via Homebrew:
brew update
brew upgrade linkget gallery-dl yt-dlp ffmpeg deno
```

To sync library history, portable preferences, and E2E-encrypted account logins across your Macs via iCloud Drive:

```sh
linkget sync enable
linkget sync set-passphrase   # optional: encrypts cookies/tokens locally with AES-256-GCM before iCloud Drive sync
linkget sync status
```

Interactive terminal runs automatically check for a newer GitHub release at most once every 24 hours without delaying command execution. Set `LINKGET_NO_UPDATE_CHECK=1` to disable update notifications.

To uninstall:

```sh
linkget logout all     # optional: remove saved website sessions first
brew uninstall linkget
# if you installed the app, also move ~/Applications/LinkGet.app to the Trash
```

Homebrew may also remove dependencies installed only for this tool when no other installed package needs them. Dependencies explicitly installed by you, or still required elsewhere, are preserved. Inspect unused dependencies with `brew autoremove --dry-run`; `brew autoremove` removes them. It applies to all unused Homebrew dependencies, not just linkget.

Your downloads, Photos items, and linkget user data are not removed by package uninstallation.

Release acceptance was performed on Apple Silicon with macOS 27.0.1 and a clean macOS 27.0 virtual machine. Intel Macs, older macOS versions and browser permission flows outside the tested Chrome/local-Terminal path have not been physically validated. Folder mode avoids Photos automation permissions; Photos imports should be run from a local Terminal.

## User data

On macOS, data lives in `~/Library/Application Support/linkget/`:

| Path | Contents | Removal |
| --- | --- | --- |
| `sessions/` | Website login copies; restricted to your user | `linkget logout all` removes them |
| `preferences.json` | Default save destination, browser choice and disconnected sites | Can be removed manually after uninstall |
| `originals/` | Staged Photos import sources; verified writer-owned copies may be removed | Failed, shared, legacy or uncertain sources remain; verify or consolidate before removal |

Successful imports can retain additional originals when creation evidence or exclusive ownership cannot be established. Verification alone does not authorize deletion. The conservative policy can retain more temporary data; linkget does not automatically purge it. **Do not delete leftover `originals/` files just to uninstall linkget.** If Photos uses referenced files, deleting originals breaks the items in your library. To reclaim the retained copies, first use Photos > File > Consolidate for those items and verify that the library has its own originals. linkget does not automate this operation.

`LINKGET_HOME=/path/to/data` overrides the data directory for isolated testing or a portable setup. Do not point it to a temporary folder when importing into Photos, because failed or unverified imports may still reference staged originals there.

## Wheel alternative

The GitHub release includes a wheel. Use an isolated installer:

```sh
uv tool install ./linkget-*-py3-none-any.whl
# or: pipx install ./linkget-*-py3-none-any.whl
```

This installs linkget but not its external download engines. On macOS:

```sh
brew install gallery-dl yt-dlp ffmpeg deno
linkget doctor
```

`linkget install-menubar` adds the macOS app here too. The app includes `linkget-pan`; the wheel does not. On an Intel Mac, use the Homebrew package to get `linkget-pan`.

Uninstall with the same installer (`uv tool uninstall linkget` or `pipx uninstall linkget`). Avoid keeping both a Homebrew and a uv/pipx installation on PATH: use `which -a linkget` to see which command is running.

No PyPI release is available for this project. Do not assume a similarly named package belongs to this project.
