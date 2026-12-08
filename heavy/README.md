# heavy

Run a memory-heavy or GPU job under a per-machine FIFO queue lock with a hard cgroup v2 RAM cap (`MemoryMax`, swap disabled), so multiple local coding-agent sessions share one workstation without thrashing or OOM-killing each other.

## Requirements

- Linux with systemd user scopes (`systemd-run --user --scope`), cgroup v2 memory controller, `flock`, and `bash`
- Optional: `nvidia-smi` (for `-g` GPU lock + outsider process detection)

## Install

```sh
sh install.sh
```

Installs to `~/.local/bin/heavy` (override target directory with `PREFIX=/path/to/bin sh install.sh`).

## Usage

```sh
heavy -m 8G pytest -q                  # reserve 8 GB RAM share and cap the scope at 8 GB
heavy -g -m 12G python3 train.py       # also take the exclusive GPU lock
heavy --help                           # print usage summary
```

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `HEAVY_MAX` | `20G` | Default RAM cap when `-m` is omitted |
| `HEAVY_RAM_BUDGET_MB` | `MemTotal - 6144` | Total RAM budget shared across concurrent `heavy` leases |
| `HEAVY_RAM_RESERVE_MB` | `6144` | Host RAM reserved outside the `heavy` budget |
| `HEAVY_LOCK_DIR` | `${XDG_RUNTIME_DIR:-/tmp}/heavy-lock` | Directory storing active/waiting lease files |
| `HEAVY_POLL` | `5` | Queue poll interval in seconds |
| `HEAVY_GPU_BUSY_MB` | `300` | Minimum `nvidia-smi` memory (MiB) treated as a non-`heavy` GPU outsider |

## Tests

```sh
python3 -m unittest discover -s tests -v
```

CLI/installer tests run anywhere on Linux; cgroup scope and lock-queue tests run automatically when `systemd-run --user --scope` with a memory controller is available.
