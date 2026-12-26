# Jungle Display

A dashboard for the Jungle Leopard 9.16" USB display (`33C3:7792`, 1920×462) on Windows:
CPU, RAM, disk activity and space, network, heaviest processes, clock, Claude Code sessions, and Claude and GPT limits.

It also runs on macOS, see [macOS](#macos). How the app works inside, with diagrams:
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Everyday use

Double-click the **Jungle Display** shortcut on the Desktop, or `start.cmd`. The window shows a preview
of the picture being sent to the display, with Start/Stop, Rotate 90°, Flip 180°, brightness and a
checkbox to start with Windows.

Pick **Tiếng Việt** (the default) or **English** in the top right corner of the window; the display
switches right away. Any new visible text in the code needs a translation in `jungle_display/lang.py`.

There are three pages: Overview, Claude Code and Computer. Change page with the ◀ ▶ buttons, the menu
next to the clock, or **Ctrl + Alt + PgDn / PgUp** (works while another app is in front). Pages can also
change automatically. When a new Claude session is waiting for you, the app opens the Claude page, then
returns to the previous page once nothing is waiting.

Closing the window keeps the app running next to the clock; the preview stops drawing. Click the icon to
reopen the window, or right-click it for the menu. Only **Quit** stops the app and clears the display.

The `.cmd` files do the same things without a window: `stop`, `rotate`, `flip`, `autostart-on`,
`autostart-off`.

Only one program can use the display at a time, so close the vendor's software first.
After unplugging and replugging the cable, the app reconnects by itself. The log is `data/app.log`.
If you move this folder, turn autostart off and on again and
recreate the shortcut.

## Installing from scratch

```powershell
uv venv --python 3.14 .venv
uv pip install -r requirements.txt
```

## Other commands

```powershell
.venv\Scripts\python -m jungle_display info            # model, firmware
.venv\Scripts\python -m jungle_display page 2          # select page 1-3
.venv\Scripts\python -m jungle_display language en     # vi or en
.venv\Scripts\python -m jungle_display brightness 60   # brightness 10-100
.venv\Scripts\python -m jungle_display run             # run without a window
.venv\Scripts\python -m jungle_display preview         # save a frame to preview.png
uv pip install pytest; .venv\Scripts\python -m pytest  # tests
```

## macOS

```bash
uv venv --python 3.13 .venv
uv pip install -r requirements.txt
.venv/bin/python -m jungle_display.macos_app   # creates ~/Applications/Jungle Display.app
```

Then open **Jungle Display** from Spotlight or Finder. The first time, macOS may ask for access to the folder
this project is in, for example Desktop; the app cannot start without it. Run the last command again after
moving the folder.

It has the same window as on Windows, with these differences:

- Closing the window leaves an icon in the menu bar; its menu has Open window, Start/Stop, pages and Quit.
- The page shortcut is **Control + Option + PgDn / PgUp** (on a MacBook, Fn + ↓ / ↑ for PgDn / PgUp).
- **Start at login** adds a file to `~/Library/LaunchAgents`.
- How busy the disk is, is an estimate: macOS gives no exact number. Read and write speeds are exact.
- Instead of the `.cmd` files, use the commands above with `.venv/bin/python`.

If the app cannot reach the display and
even `info` hangs, unplug the USB cable and plug it back in.

## Source code

- `panel.py`: communication with the display
- `system.py`: machine stats
- `claude.py`: Claude sessions and limits
- `codex.py`: ChatGPT limits
- `render.py`: landscape and portrait layouts, colors, text and icons; change the look here.
  On Windows the icons come from the Segoe Fluent Icons font in Windows 11; without it there is text only
- `lang.py`: Vietnamese and English display text
- `app.py`: main loop, reconnecting, command line
- `gui.py`: control window and the icon next to the clock
- `settings.py`: settings stored in `data`
- `macos_app.py`: creates `Jungle Display.app`
- `host.py`: picks `windows.py` or `macos.py`, which hold everything specific to one system (fonts, icons,
  single-copy lock, autostart, hotkeys, process list)

## Claude data

The app looks for sign-ins in `~/.claude` and `~/claude-homes/*/.claude`. Team/Enterprise plans are
labeled "Work" and other plans "Personal"; the dashboard has room for three accounts, including GPT.
Sessions are read from the `sessions` folder inside those folders. Two Claude Desktop apps with
different accounts still write their sessions to the shared `~/.claude`, so a session's account is read
from the `CLAUDE_CODE_ACCOUNT_UUID` variable of its process.

Limits are fetched with the sign-in token in each folder's `.credentials.json`, which is sent only to
`api.anthropic.com`, about every 2 minutes. The token is never logged or saved. This API is not
officially documented, so it may change. On errors or an expired sign-in, the dashboard keeps the latest
numbers and marks them "old data"; the app never refreshes the sign-in itself.

On macOS, Claude Code keeps the sign-in of `~/.claude` in the login keychain instead of a file, and the app
reads it from there. macOS may ask for permission; after a refusal the app asks again after 10 minutes.

## GPT data

If `~/.codex/auth.json` exists, the dashboard also shows GPT limits. Its token is sent only to
`chatgpt.com`, about every 2 minutes, and is never logged or saved. The app does not refresh the token:
open `codex` when the GPT part says "old data". This API is unofficial, so it may change.
