# fleet

Your machines in one list (`~/.config/fleet/fleet.toml` or `FLEET_LIST`), so every session knows which machine it runs on, which other hosts are available, how to reach them over SSH, and what house rules apply.

## Quick setup

```sh
mkdir -p ~/.config/fleet
cp fleet.toml.example ~/.config/fleet/fleet.toml
# Edit ~/.config/fleet/fleet.toml with your own machines and SSH aliases
python3 scripts/fleet.py status
```

## Components

- `fleet.toml.example` — template machine inventory (copy to `~/.config/fleet/fleet.toml`).
- `scripts/fleet.py` — live status (`status`), dynamic LAN discovery (`find`, `ssh-config`, `connect`, `known-hosts`).
- `scripts/note.py` — `SessionStart` hook injecting a concise fleet summary (or a short setup hint when unconfigured).
- `scripts/guard.py` — `PreToolUse` hook blocking `scp`/`rsync`/`sftp` over ways marked `files = false` (fails open when unconfigured).
