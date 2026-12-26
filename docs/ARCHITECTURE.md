# Architecture

How Jungle Display is put together and what happens while it runs. For installing and everyday use, see
the [README](../README.md).

## Overview

The Jungle Leopard is not a monitor: the operating system sees a USB serial port. The app draws a
picture of the dashboard once per second, compresses it to JPEG and writes it to that port.

```mermaid
flowchart LR
    subgraph sources["Data sources"]
        os["Operating system<br>CPU, RAM, disk, network, processes"]
        cc["~/.claude<br>sessions and sign-in<br>(macOS: keychain)"]
        cx["~/.codex<br>sign-in"]
        api["Limits APIs<br>api.anthropic.com, chatgpt.com"]
    end
    subgraph collect["Collect"]
        system["system.py"]
        claude["claude.py"]
        codex["codex.py"]
    end
    app["app.py<br>Collector, Pager, run_loop"]
    render["render.py<br>Snapshot to picture"]
    panel["panel.py<br>JPEG over serial"]
    screen[["Jungle Leopard<br>1920x462"]]
    gui["gui.py<br>window and tray icon"]

    os --> system
    cc --> claude
    cx --> codex
    api --> claude
    api --> codex
    system --> app
    claude --> app
    codex --> app
    app -- "Snapshot" --> render
    render -- "image" --> app
    app -- "image" --> panel
    panel --> screen
    gui -- "start, stop, page" --> app
    app -- "preview, status" --> gui
```

| File | Responsibility | Must not |
|---|---|---|
| `panel.py` | Find the port, speak the protocol, keep the display awake | Know what is in the picture |
| `system.py` | Machine stats | Draw |
| `claude.py`, `codex.py` | Sessions and account limits | Save or log a token |
| `render.py` | Turn a `Snapshot` into an image | Read anything from the machine |
| `app.py` | Main loop, reconnecting, page changes, command line | Contain system-specific calls |
| `gui.py` | Control window and tray icon | Write to the port |
| `settings.py`, `lang.py` | Stored settings; Vietnamese and English text | |
| `host.py` | Choose `windows.py` or `macos.py` | Contain logic |
| `windows.py`, `macos.py` | Everything specific to one system | Be imported by anything but `host.py` |
| `macos_app.py` | Create `Jungle Display.app`, which starts `gui` from this folder | |

## Windows and macOS

```mermaid
flowchart TD
    shared["Shared code<br>app, gui, render, system"] --> host["host.py"]
    host -- "win32" --> windows["windows.py<br>Win32 calls, registry, Segoe fonts"]
    host -- "darwin" --> macos["macos.py<br>ps, flock, San Francisco, SF Symbols"]
```

Only one of the two modules is loaded, so **a change in `macos.py` cannot affect Windows**, nor the other
way round. A change in shared code affects both; run the tests on both systems after one.

| Name in `host.py` | Windows | macOS |
|---|---|---|
| `FONTS` | Segoe UI files | San Francisco, one variable font |
| `draw_icon`, `HAS_ICONS` | Segoe Fluent Icons (Windows 11) | SF Symbols drawn through AppKit |
| `acquire_lock` | `msvcrt.locking` | `flock` |
| `fixed_mounts` | Fixed drives | Data volume of the startup disk |
| `read_processes` | `NtQuerySystemInformation` | `ps` |
| `read_keychain` | Always none: the sign-in is in a file | Claude Code sign-in, through `security` |
| `read_disk_counters` | `IOCTL_DISK_PERFORMANCE` | `psutil` counters of the physical drive; busy time is estimated |
| `prepare_window` | DPI and taskbar icon | Finds the Tcl/Tk files |
| `window_image` | Pillow's `ImageTk` | PNG, because `ImageTk` fails with some Python builds |
| `window_scale`, `WINDOW_FONTS`, texts | Segoe UI, scaled by DPI | System font, scaled by macOS |
| `connect_window`, `window_visible` | Nothing | Dock icon, reopening, Command+Q |
| `start_tray`, `stop_tray` | `pystray` on its own thread | `pystray` on the main thread, as macOS requires |
| `get_autostart`, `set_autostart` | Registry `Run` key | LaunchAgent that opens the app hidden |
| `listen_hotkeys`, `PAGE_UP`, `PAGE_DOWN` | `RegisterHotKey`, own thread | Carbon hotkeys, main thread, no permission needed |

To add something system-specific, write a function with the same name and parameters in both modules and
list it in `host.py`. `tests/test_host.py` fails on either system if one of them is missing it.

## One frame

`run_loop` in `app.py` repeats this about once per second:

```mermaid
sequenceDiagram
    participant L as run_loop
    participant C as Collector
    participant P as Pager
    participant R as render
    participant D as Panel
    L->>C: snapshot()
    C-->>L: latest values
    L->>P: update(sessions)
    P-->>L: page to show
    L->>R: render(snapshot, portrait, page)
    R-->>L: image
    L->>L: dim to the chosen brightness
    opt page changed
        L->>D: several frames of a slide
    end
    L->>D: show(rotated image)
    Note over L: wait for the next second,<br>or until a button wakes the loop
```

- Brightness is applied to the image, because the 9.16" panel ignores the brightness command.
- Settings are reread on every frame, so the command line can change a running app.
- **Pages:** the user picks one, a timer moves on, or a session that starts waiting for the user opens the
  Claude page until nothing is waiting. `Pager` makes this decision.

## Threads

Slow work never blocks the picture: each source runs on its own thread and `snapshot()` only takes the
latest result.

| Thread | Interval | Work |
|---|---|---|
| Display loop | 1 s | CPU, RAM and network; draw; send |
| Keepalive | 1.5 s | Without it the firmware blanks the picture |
| Processes | 3 s | Top CPU and RAM |
| Sessions | 2 s | Claude Code session files |
| Claude limits, GPT limits | 5 s | Checks whether a request is due: every 2 minutes, up to 30 after errors |
| Disks | 30 s | Free space |

With `run`, the display loop is the main thread. With `gui`, Tk owns the main thread and `Engine` runs the
loop on another one; the tray icon passes its commands to Tk through a queue. The keepalive and display
threads share the port, so every write takes the lock in `Panel`.

## Connection

```mermaid
stateDiagram-v2
    [*] --> Searching
    Searching --> Connected: port 33C3 found and info reply received
    Searching --> Waiting: not found, busy or no reply
    Waiting --> Searching: after 3 s
    Connected --> Waiting: cable unplugged or write failed
    Connected --> [*]: stop, picture cleared
```

## Display protocol

USB `33C3:7792`, serial port at 2,000,000 baud. Numbers are little endian; a checksum is the sum of all
preceding bytes, kept to 16 bits.

| Message | Layout |
|---|---|
| Command | `55 AA`, length (2 bytes, payload + 7), opcode, payload, checksum (2 bytes) |
| Image, firmware above 2.8 | length (4 bytes), JPEG, checksum (2 bytes) |
| Image, older firmware | JPEG only |

- Opcodes used: `06` read info, `11` keepalive. **Never send `0C`: it flashes the firmware.**
- The info reply is JSON with the size, mounting angle, model and firmware version.
- The JPEG must use 4:2:0 color and stay under 260 KB, otherwise the firmware ignores it. `encode_jpeg`
  lowers the quality until it fits.

## Files in `data`

| File | Meaning |
|---|---|
| One small file per setting | Rotation, page, brightness, language and so on, see `settings.py` |
| `app.log` | Log, at most two files of 500 KB |
| `app.lock` | Held while the app runs, so only one copy uses the display |
| `stop` | Created by the `stop` command; the app sees it, quits and deletes it |
| `show` | Created when the app is opened a second time; the running copy shows its window |

## Privacy

Sign-in tokens are read from where their own tools keep them: a file, or for Claude Code on macOS the login
keychain. A keychain answer is kept in memory for 30 seconds. Each token is sent only in the header of a request to
its own service, redirects are refused, and it is never logged or saved.

## Changing things

- **Look of the dashboard:** `render.py`. Check with the `preview` command; no display needed.
- **New text:** write it in Vietnamese inside `t("…")` and add the English version to `lang.py`; a test finds
  missing ones.
- **New data:** collect it in `system.py` or a new module, add it to `Snapshot` and `Collector`, then draw it.
