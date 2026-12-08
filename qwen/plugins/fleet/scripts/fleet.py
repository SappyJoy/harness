#!/usr/bin/env python3
"""fleet: the machines in your fleet.toml, from any of them. Standard library only.

  fleet.py status [machine ...]   which machines are up now, by which way, GPU memory free
                                  and whose processes, RAM and disk, what each serves and its
                                  round trip from here; each as it answers
  fleet.py find <machine>         the address a LAN machine answers on today (its host key)
  fleet.py ssh-config             the ~/.ssh/config blocks: `ssh <name>` for each LAN machine
  fleet.py connect <machine>      ssh's ProxyCommand in those blocks
  fleet.py known-hosts            ssh's KnownHostsCommand in those blocks
"""
import argparse
import shlex
import sys
from pathlib import Path

import fleet_list
import lan
import status


def lan_machine(fleet, name: str):
    m = next((m for m in fleet.machines if m.name == name), None)
    if not m or not m.host_key:
        raise ValueError(f"no LAN machine with a host key called {name} in the fleet list")
    return m


def _setup_message(expected: Path, example: Path) -> str:
    return (
        f"fleet is not configured yet (no ~/.config/fleet/fleet.toml; expected {expected}).\n"
        f"Create one from the example template:\n"
        f"  mkdir -p {shlex.quote(str(expected.parent))} && cp {shlex.quote(str(example))} {shlex.quote(str(expected))}\n"
        f"Or set FLEET_LIST=/path/to/fleet.toml."
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="fleet", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    st = sub.add_parser("status", help="which machines are up now, what they serve and how fast")
    st.add_argument("machines", nargs="*", help="only these (names in fleet.toml)")
    for name, text in (("find", "the address a LAN machine answers on today"),
                       ("connect", "ssh's ProxyCommand: relay to a LAN machine wherever it is")):
        sub.add_parser(name, help=text).add_argument("machine")
    sub.add_parser("ssh-config", help="the ~/.ssh/config blocks for the LAN machines")
    sub.add_parser("known-hosts", help="the LAN machines' host keys, for ssh")
    args = parser.parse_args(argv)
    try:
        fleet = fleet_list.load()
        if args.command == "status":
            if not fleet.machines and not args.machines:
                print(
                    f"fleet config {fleet.path} has no [machines.<name>] entries yet; "
                    f"see {fleet_list.EXAMPLE} for examples."
                )
                return 0
            for lines in status.report(fleet, args.machines):
                print("\n".join(lines), flush=True)
        elif args.command == "find":
            address, looked = lan.find(lan_machine(fleet, args.machine))
            if not address:
                print(f"fleet: {args.machine} is not on this network ({looked})", file=sys.stderr)
                return 1
            print(address)
        elif args.command == "connect":
            return lan.connect(lan_machine(fleet, args.machine))
        elif args.command == "ssh-config":
            print(lan.ssh_config(fleet, str(Path(__file__).resolve())), end="")
        else:
            print(lan.known_hosts(fleet), end="")
    except fleet_list.NotConfiguredError as e:
        if args.command == "status":
            print(_setup_message(e.expected_path, e.example_path))
            return 0
        if args.command in ("ssh-config", "known-hosts"):
            return 0
        print(f"fleet: not configured (copy {e.example_path} to {e.expected_path})", file=sys.stderr)
        return 255 if args.command == "connect" else 1
    except (OSError, ValueError) as e:
        print(f"fleet: {e}", file=sys.stderr)
        return 255 if args.command == "connect" else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
