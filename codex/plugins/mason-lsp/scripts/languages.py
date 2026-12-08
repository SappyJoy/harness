"""The project's code languages, and for each whether mason-lsp has a server for it and
whether that server is installed.

Input: a project folder and the plugin's servers.json. Output: a `Survey` of three lists:
languages with a server ready, languages whose server isn't installed (with the mason
package that installs it), and code languages mason-lsp doesn't cover yet.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

# Code languages by extension. Data and markup (JSON, YAML, Markdown) aren't listed.
LANGUAGES = {
    ".py": "Python", ".pyi": "Python",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".mts": "TypeScript", ".cts": "TypeScript",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".c": "C", ".h": "C",
    ".cc": "C++", ".cpp": "C++", ".cxx": "C++", ".hh": "C++", ".hpp": "C++", ".hxx": "C++",
    ".go": "Go", ".rs": "Rust", ".lua": "Lua", ".sh": "shell", ".bash": "shell",
    ".java": "Java", ".kt": "Kotlin", ".kts": "Kotlin", ".scala": "Scala", ".rb": "Ruby",
    ".php": "PHP", ".cs": "C#", ".swift": "Swift", ".ex": "Elixir", ".exs": "Elixir",
    ".zig": "Zig", ".dart": "Dart", ".hs": "Haskell", ".ml": "OCaml", ".vue": "Vue",
    ".svelte": "Svelte", ".tf": "Terraform", ".nix": "Nix",
}
# The mason package for a language mason-lsp doesn't cover yet; None: mason has none.
PACKAGES_TO_ADD = {
    "Java": "jdtls", "Kotlin": "kotlin-lsp", "Scala": "metals", "Ruby": "ruby-lsp",
    "PHP": "intelephense", "C#": "csharp-language-server", "Swift": None, "Elixir": "elixir-ls",
    "Zig": "zls", "Dart": None, "Haskell": "haskell-language-server", "OCaml": "ocaml-lsp",
    "Vue": "vue-language-server", "Svelte": "svelte-language-server", "Terraform": "terraform-ls",
    "Nix": "nil",
}
# A server binary whose mason package has another name.
PACKAGE_OF_BINARY = {"basedpyright-langserver": "basedpyright"}
# Left out of mason-lsp on purpose (README), so not worth a suggestion.
NOT_SUGGESTED = {".ets"}
MAX_WALKED = 20000


@dataclass(frozen=True)
class Server:
    name: str
    binary: str
    extensions: tuple[str, ...]

    @property
    def package(self) -> str:
        return PACKAGE_OF_BINARY.get(self.binary, self.binary)


@dataclass
class Language:
    name: str
    files: int
    server: Server | None = None


@dataclass
class Survey:
    ready: list[Language] = field(default_factory=list)
    missing: list[Language] = field(default_factory=list)
    uncovered: list[Language] = field(default_factory=list)


def servers(lsp_json: Path) -> list[Server]:
    found = []
    for name, cfg in json.loads(lsp_json.read_text()).items():
        binary = Path((cfg.get("args") or [cfg["command"]])[0]).name
        found.append(Server(name, binary, tuple(cfg.get("extensionToLanguage", {}))))
    return found


def project_files(root: Path) -> list[str]:
    """The project's files: git's tracked files, or a bounded walk outside git."""
    try:
        done = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True,
                              text=True, timeout=10)
        if done.returncode == 0:
            return [f for f in done.stdout.split("\0") if f]
    except (OSError, subprocess.TimeoutExpired):
        pass
    found: list[str] = []
    for top, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "venv")]
        found += [os.path.relpath(os.path.join(top, f), root) for f in files]
        if len(found) > MAX_WALKED:
            break
    return found


def mason_bin() -> Path:
    """Where nvim's mason puts its binaries, as libexec/mason looks for them."""
    if os.environ.get("MASON_BIN"):
        return Path(os.environ["MASON_BIN"])
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(data) / (os.environ.get("NVIM_APPNAME") or "nvim") / "mason" / "bin"


def installed(binary: str) -> bool:
    candidate = mason_bin() / binary
    return (candidate.is_file() and os.access(candidate, os.X_OK)) or shutil.which(binary) is not None


def survey(files: list[str], known: list[Server], is_installed=installed) -> Survey:
    by_ext = {ext: s for s in known for ext in s.extensions}
    counts: Counter[tuple[str, Server | None]] = Counter()
    for f in files:
        ext = os.path.splitext(f)[1].lower()
        if ext in NOT_SUGGESTED or ext not in LANGUAGES:
            continue
        server = by_ext.get(ext)
        # one language per server: JavaScript files count under TypeScript's server
        name = LANGUAGES[ext] if server is None else _server_language(server)
        counts[(name, server)] += 1
    result = Survey()
    for (name, server), n in counts.most_common():
        lang = Language(name, n, server)
        if server is None:
            result.uncovered.append(lang)
        elif is_installed(server.binary):
            result.ready.append(lang)
        else:
            result.missing.append(lang)
    return result


def _server_language(server: Server) -> str:
    names = []
    for ext in server.extensions:
        name = LANGUAGES.get(ext)
        if name and name not in names:
            names.append(name)
    return " and ".join(names) if names else server.name
