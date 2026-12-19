# CircuitPython Devtools

Reusable shell scripts for deploying code and connecting to the serial REPL on CircuitPython boards (such as the Raspberry Pi Pico family) on macOS and Linux. Add this repository to each CircuitPython project as a Git submodule, or install it once standalone.

## Requirements

- `bash` (compatible with macOS system Bash 3.2 and newer Bash releases)
- `rsync` (used by `deploy` to sync `src/` to the `CIRCUITPY` drive)
- `screen` (used by `repl` to attach to the serial console)
- [`circup`](https://github.com/adafruit/circup) (used by `deploy` to install libraries from `requirements.txt`; not needed when a project has no `requirements.txt` or `lib/` on the device is already populated)

## Setup

### Git submodule

Add this repository as a Git submodule in your CircuitPython project:

```sh
git submodule add https://github.com/ide/circuitpython-devtools.git
```

Add the submodule's `bin` directory to `PATH`. For example, with [direnv](https://direnv.net/):

```sh
# .envrc
PATH_add circuitpython-devtools/bin
```

### Standalone

Clone this repository once and add its `bin` directory to `PATH`, or run `bin/deploy` and `bin/repl` directly from inside any CircuitPython project directory:

```sh
git clone https://github.com/ide/circuitpython-devtools.git
export PATH="$PWD/circuitpython-devtools/bin:$PATH"
```

## Project layout

`deploy` expects your CircuitPython project to place application source files in a `src/` directory at the project root, with an optional `requirements.txt` for libraries managed by `circup`:

```text
my-project/
├── requirements.txt   # Optional list of CircuitPython libraries for circup
└── src/
    ├── code.py
    └── settings.toml  # Optional; omit to keep device-local settings.toml
```

## `deploy`

Copies `src/` to the mounted `CIRCUITPY` drive using `rsync` and installs dependencies with `circup` when needed.

```sh
deploy [OPTIONS]
```

### Options

| Option | Description |
| --- | --- |
| `-p`, `--project-dir DIR` | Path to the CircuitPython project directory |
| `--device-path DIR` | Path to the mounted `CIRCUITPY` drive |
| `-d`, `--install-dependencies` | Install libraries from `requirements.txt` with `circup` |
| `-n`, `--dry-run` | Show what would change without modifying the device |
| `-h`, `--help` | Show usage help and exit |

### Environment variables

| Variable | Description |
| --- | --- |
| `CIRCUITPY_PROJECT_DIR` | Default project directory when `--project-dir` is omitted |
| `CIRCUITPY_DEVICE_PATH` | Default device mount path when `--device-path` is omitted |

### Project directory resolution

`deploy` resolves the project directory in this order:

1. `-p` / `--project-dir`
2. `CIRCUITPY_PROJECT_DIR`
3. Current Git repository root (`git rev-parse --show-toplevel`), or the enclosing parent repository when invoked from inside the `circuitpython-devtools` Git submodule
4. Current working directory (`$PWD`) when outside a Git repository

### Device detection

`deploy` resolves the `CIRCUITPY` drive in this order:

1. `--device-path`
2. `CIRCUITPY_DEVICE_PATH`
3. Automatic OS mount detection:
   - macOS: `/Volumes/CIRCUITPY`
   - Linux: `/media/$USER/CIRCUITPY`, then `/run/media/$USER/CIRCUITPY`

### Dependencies and `settings.toml`

- **Dependencies**: `deploy` runs `circup --path "$device_path" install --requirement "$project_directory/requirements.txt"` when `-d` / `--install-dependencies` is passed, or automatically when `requirements.txt` exists and `lib/` on the device is missing or empty.
- **Preserved files**: `rsync` runs with `--recursive --delete --checksum` while preserving `/boot_out.txt`, `/lib/`, `/log.txt`, and root dotfiles (such as `.fseventsd` and `.metadata_never_index`) on the device. macOS AppleDouble files (`/._*`) are deleted rather than preserved.
- **`settings.toml`**: When `src/settings.toml` is absent from your project, `deploy` excludes `/settings.toml` so device-local secrets and configuration remain untouched. When `src/settings.toml` is present, `deploy` copies it over the device's `/settings.toml`.

## `repl`

Connects to a CircuitPython board's serial console using `screen` (reattaching to an existing `circuitpython` session if one exists, or creating a new one).

```sh
repl [OPTIONS] [DEVICE]
```

### Options and environment variables

| Option / Variable | Description |
| --- | --- |
| `DEVICE` | Optional serial device path (for example, `/dev/tty.usbmodem1101` or `/dev/ttyACM0`) |
| `-h`, `--help` | Show usage help and exit |
| `CIRCUITPY_SERIAL_DEVICE` | Serial device path when `DEVICE` is omitted |
| `CIRCUITPY_BAUD_RATE` | Serial baud rate (default: `115200`) |

### Serial device detection

When neither `DEVICE` nor `CIRCUITPY_SERIAL_DEVICE` is set, `repl` searches for:

- macOS: `/dev/tty.usbmodem*`
- Linux: `/dev/ttyACM*`

If zero or multiple matching devices are found, `repl` exits with an error. When multiple devices are connected, `repl` lists each detected path so you can pass the intended one explicitly or set `CIRCUITPY_SERIAL_DEVICE`.

## Testing and linting

Run the automated test suite, Bash syntax check, and `shellcheck`:

```sh
python3 -m unittest discover -s tests -v
/bin/bash -n bin/deploy bin/repl
shellcheck bin/deploy bin/repl
```
