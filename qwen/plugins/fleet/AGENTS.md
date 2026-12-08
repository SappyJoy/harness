# fleet plugin

Machine inventory, live status (`scripts/fleet.py`), `SessionStart` note (`scripts/note.py`), and `PreToolUse` file-copy guard (`scripts/guard.py`).

- User config path: `$FLEET_LIST` > `~/.config/fleet/fleet.toml` > plugin-local `fleet.toml` (template: `fleet.toml.example`).
- Test command: `python3 -m unittest discover -s tests -v`.
