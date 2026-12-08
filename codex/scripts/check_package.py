#!/usr/bin/env python3
"""Check that the local Codex marketplace and packaged skills are loadable."""

from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKETPLACE = Path(".agents/plugins/marketplace.json")
LINK = re.compile(r"\[[^]]+\]\(([^)]+)\)")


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
            for groups in hooks.values():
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
    return errors


if __name__ == "__main__":
    problems = check()
    if problems:
        print("\n".join(problems), file=sys.stderr)
        raise SystemExit(1)
    print("Codex marketplace and skills: OK")
