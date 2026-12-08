---
name: fleet
description: Your machines in one list (`~/.config/fleet/fleet.toml` or `FLEET_LIST`) — what each machine is for, how to reach it over SSH, its house rules, and `fleet.py status` (which hosts are up, GPU memory free and whose processes, RAM, disk, and LAN services). Use before GPU or heavy jobs, before copying files between machines, or when checking which remote host is free.
---

# Fleet

Your machine inventory lives in `~/.config/fleet/fleet.toml` (override with `FLEET_LIST`). Start from the bundled template [fleet.toml.example](../../fleet.toml.example):

```sh
mkdir -p ~/.config/fleet
cp <plugin_root>/fleet.toml.example ~/.config/fleet/fleet.toml
```

Edit `~/.config/fleet/fleet.toml` with your own machines (`hostnames`, `gpus`, `ram`, `for`, `prefer`, `rules`, and SSH `ways`). Keep private IP addresses and SSH keys in `~/.ssh/config`; each way in `fleet.toml` references an SSH alias.

## Check who is up now

Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/fleet.py" status [machine ...]` (relative to this skill directory: [fleet.py](../../scripts/fleet.py)).

It checks every configured machine in parallel and prints:
- which SSH way answered and its round-trip latency;
- free GPU memory and per-user GPU processes (`nvidia-smi`);
- free RAM and disk space;
- any configured LAN HTTP services (`serves`) with reported model and median/p90 latency over 20 requests.

When `~/.config/fleet/fleet.toml` does not exist yet, `fleet.py status` prints setup instructions and exits cleanly.

## Dynamic-IP LAN machines (`host_key`)

For a LAN machine whose IP changes across networks, set `lan_only = true`, `host_key = "ssh-ed25519 ..."`, and `addresses = [...]` in `fleet.toml`. Then:
- `fleet.py find <machine>` locates it on the local subnet by verifying its SSH host key.
- `fleet.py ssh-config` prints a `~/.ssh/config` `Host` block (`ProxyCommand` + `KnownHostsCommand`) so `ssh <machine>`, `scp`, and `sftp` work by name without hardcoding an IP.

Always ask the user before editing `~/.ssh/config`.

## Ways and file-copy guard

- Commands use the first SSH way that answers.
- File copies (`scp`, `rsync`, `sftp`) are only allowed over ways with `files = true`.
- A `PreToolUse` guard hook refuses copies over ways marked `files = false` (such as a metered jump host) and suggests the allowed `files = true` ways instead. When `fleet` is not configured, the guard fails open.
- Never route around a `files = false` restriction with `ssh ... cat` or tar pipes.

## Shared-machine etiquette

Follow the `house_rules` and per-machine `rules` configured in `fleet.toml`:
- Check `fleet.py status <host>` before choosing a GPU; leave busy cards alone.
- Run long remote training jobs detached (`tmux` or `nohup`) so an SSH disconnect does not kill them.
- Never install software, change settings, or stop processes you did not start on shared hosts without asking the user.
