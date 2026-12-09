#!/usr/bin/env python3
"""Check that the local Codex marketplace and packaged skills are loadable."""

from __future__ import annotations

import ast
import json
import re
import shlex
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKETPLACE = Path(".agents/plugins/marketplace.json")
LINK = re.compile(r"\[[^]]+\]\(([^)]+)\)")
INSTALL_PLUGINS_RE = re.compile(r"^\s*for\s+name\s+in\s+([^;]+);\s*do\b", re.M)
AGENT_HEADER = "# Managed by harness-codex toolkit.\n"
SUPPORTED_HOOK_EVENTS = frozenset(
    {
        "SessionStart",
        "UserPromptSubmit",
        "PreToolUse",
        "PostToolUse",
        "SubagentStart",
        "PreCompact",
        "PostCompact",
        "Stop",
        "Notification",
    }
)


def check(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    marketplace = root / MARKETPLACE
    try:
        catalog = json.loads(marketplace.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{marketplace}: {exc}"]

    if not catalog.get("name") or not isinstance(catalog.get("plugins"), list):
        errors.append("marketplace needs a name and plugins list")
        return errors

    names: set[str] = set()
    for entry in catalog["plugins"]:
        name = entry.get("name", "")
        if name in names:
            errors.append(f"duplicate marketplace plugin: {name}")
        names.add(name)
        source = entry.get("source", {})
        raw_path = source.get("path", "") if isinstance(source, dict) else ""
        if not raw_path.startswith("./") or ".." in Path(raw_path).parts:
            errors.append(f"{name}: source.path must stay inside the repo")
            continue
        plugin = root / raw_path
        if (plugin / "plugin.json").exists():
            errors.append(f"{name}: root plugin.json shadows the Codex manifest")
        try:
            manifest = json.loads((plugin / ".codex-plugin/plugin.json").read_text())
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{name}: invalid plugin.json: {exc}")
            continue
        if manifest.get("name") != name or not manifest.get("description"):
            errors.append(f"{name}: manifest name or description mismatch")
        if manifest.get("skills") != "./skills":
            errors.append(f"{name}: manifest does not enable packaged skills")
        skills = list((plugin / "skills").glob("*/SKILL.md"))
        if not skills:
            errors.append(f"{name}: no packaged skills")
        skill_names: set[str] = set()
        for skill in skills:
            body = skill.read_text()
            parts = body.split("---", 2)
            if len(parts) < 3 or parts[0].strip():
                errors.append(f"{skill}: missing YAML frontmatter")
                continue
            fields = {}
            for line in parts[1].splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    fields[key.strip()] = value.strip()
            skill_name = fields.get("name", "")
            if skill_name != skill.parent.name or not fields.get("description"):
                errors.append(f"{skill}: name or description mismatch")
            if skill_name in skill_names:
                errors.append(f"{name}: duplicate skill {skill_name}")
            skill_names.add(skill_name)
            for target in LINK.findall(body):
                if target.startswith(("http://", "https://", "#")):
                    continue
                local = (skill.parent / target.split("#", 1)[0]).resolve()
                if not local.is_relative_to(plugin.resolve()) or not local.is_file():
                    errors.append(f"{skill}: broken local link {target}")
        hook_file = plugin / "hooks" / "hooks.json"
        if hook_file.exists():
            if manifest.get("hooks") != "./hooks/hooks.json":
                errors.append(f"{name}: manifest does not enable packaged hooks")
            try:
                hooks = json.loads(hook_file.read_text())["hooks"]
            except (OSError, json.JSONDecodeError, KeyError) as exc:
                errors.append(f"{name}: invalid hooks: {exc}")
                continue
            if not isinstance(hooks, dict):
                errors.append(f"{name}: hooks field must be a JSON object")
                continue
            if name == "milestone-flow" and "PostToolUse" in hooks:
                errors.append(f"{name}: must not register PostToolUse hooks (use UserPromptSubmit/SessionStart)")
            for event_name, groups in hooks.items():
                if event_name not in SUPPORTED_HOOK_EVENTS:
                    errors.append(f"{name}: unsupported Codex hook event {event_name}")
                    continue
                if not isinstance(groups, list):
                    errors.append(f"{name}: hook event {event_name} must map to a list")
                    continue
                for group in groups:
                    for hook in group.get("hooks", []):
                        command = hook.get("command", "")
                        try:
                            paths = [arg.removeprefix("${PLUGIN_ROOT}/")
                                     for arg in shlex.split(command) if arg.startswith("${PLUGIN_ROOT}/")]
                        except ValueError:
                            paths = []
                        if hook.get("type") != "command" or len(paths) != 1:
                            errors.append(f"{name}: unsupported hook command {command}")
                        else:
                            script = (plugin / paths[0]).resolve()
                            if not script.is_relative_to(plugin.resolve()) or not script.is_file():
                                errors.append(f"{name}: invalid hook script {paths[0]}")
                            elif script.suffix == ".py":
                                try:
                                    ast.parse(script.read_text(encoding="utf-8"), filename=str(script))
                                except SyntaxError as exc:
                                    errors.append(f"{name}: syntax error in hook script {paths[0]}: {exc}")

    install_sh = root / "scripts" / "install.sh"
    if install_sh.is_file():
        m = INSTALL_PLUGINS_RE.search(install_sh.read_text(encoding="utf-8"))
        if not m:
            errors.append(f"{install_sh}: could not locate plugin install loop")
        else:
            installed_names = set(m.group(1).split())
            if installed_names != names:
                errors.append(
                    f"{install_sh}: plugin list {sorted(installed_names)} does not match marketplace {sorted(names)}"
                )

    agents_dir = root / "config" / "agents"
    if agents_dir.is_dir():
        for agent_file in sorted(agents_dir.glob("*.toml")):
            raw = agent_file.read_text(encoding="utf-8")
            if not raw.startswith(AGENT_HEADER):
                errors.append(f"{agent_file}: missing managed toolkit header")
            try:
                parsed = tomllib.loads(raw)
            except tomllib.TOMLDecodeError as exc:
                errors.append(f"{agent_file}: invalid TOML: {exc}")
                continue
            if parsed.get("name") != agent_file.stem:
                errors.append(f"{agent_file}: name must match filename stem {agent_file.stem!r}")
            for field in ("description", "developer_instructions"):
                val = parsed.get(field)
                if not isinstance(val, str) or not val.strip():
                    errors.append(f"{agent_file}: missing non-empty {field}")
    return errors


if __name__ == "__main__":
    problems = check()
    if problems:
        print("\n".join(problems), file=sys.stderr)
        raise SystemExit(1)
    print("Codex marketplace and skills: OK")
