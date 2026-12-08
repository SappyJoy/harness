"""Two copies of a project's code for the type checkers, built the same way so their
results compare: the last commit's (`head_tree`, kept per commit) and the work tree's
(`live_tree`, made for one check). Each holds the source and config files the checkers
read, a pyright config when the project has none (standard mode, as the language
server runs, with the folders the venv's editable installs point at, so imports
resolve inside the copy), and links to the project's node_modules in which npm
workspace packages point into the copy itself.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

SUFFIXES = {".py", ".pyi", ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".json",
            ".toml", ".cfg", ".ini"}
MAX_FILE_BYTES = 512 * 1024
MAX_FILES = 20000
PYRIGHT_CONFIG = {"typeCheckingMode": "standard"}
READY = ".mason-lsp-ready"
FICLONE = 0x40049409  # Linux's copy-on-write clone of a file (btrfs, xfs)


class TooBig(Exception):
    """The project has more source files than a check copies."""


def wanted(path: str) -> bool:
    parts = path.split("/")
    return os.path.splitext(path)[1] in SUFFIXES and "node_modules" not in parts


def _git(root: Path, *args: str, text: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=text, timeout=60)


def head_sha(root: Path) -> str | None:
    done = _git(root, "rev-parse", "HEAD")
    return done.stdout.strip() if done.returncode == 0 else None


def head_tree(root: Path, sha: str, cache: Path) -> Path:
    """The commit's source files under `cache`, extracted once (the folder is reused).
    Raises OSError when git can't list or read the commit."""
    dest = cache / sha
    if (dest / READY).exists():
        (dest / READY).touch()
        return dest
    cache.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=cache, prefix=".tmp-"))
    try:
        _extract(root, sha, tmp)
        _finish(root, tmp)
        (tmp / READY).touch()
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    try:
        tmp.rename(dest)
    except OSError:  # another hook made it first
        shutil.rmtree(tmp, ignore_errors=True)
    return dest


def _extract(root: Path, sha: str, tmp: Path) -> None:
    listing = _git(root, "ls-tree", "-r", "-z", "--long", sha)
    if listing.returncode != 0:
        raise OSError(f"git ls-tree {sha} failed")
    entries = []
    for line in listing.stdout.split("\0"):
        if not line:
            continue
        meta, path = line.split("\t", 1)
        mode, kind, blob, size = meta.split()
        if kind == "blob" and mode != "120000" and wanted(path) and size.isdigit() \
                and int(size) <= MAX_FILE_BYTES:
            entries.append((blob, path))
    if len(entries) > MAX_FILES:
        raise TooBig(len(entries))
    done = subprocess.run(["git", "-C", str(root), "cat-file", "--batch"],
                          input="".join(f"{blob}\n" for blob, _ in entries).encode(),
                          capture_output=True, timeout=120)
    if done.returncode != 0:
        raise OSError(f"git cat-file failed for {sha}")
    batch, pos = done.stdout, 0
    for _, path in entries:
        header_end = batch.index(b"\n", pos)
        header = batch[pos:header_end].split()
        if len(header) < 3:  # "<blob> missing"
            pos = header_end + 1
            continue
        size = int(header[2])
        body = batch[header_end + 1:header_end + 1 + size]
        pos = header_end + 1 + size + 1
        target = tmp / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)


def prune(cache: Path, keep: int) -> None:
    """Keep the `keep` commits' copies used last."""
    try:
        copies = sorted((p for p in cache.iterdir() if (p / READY).exists()),
                        key=lambda p: (p / READY).stat().st_mtime, reverse=True)
    except OSError:
        return
    for old in copies[keep:]:
        shutil.rmtree(old, ignore_errors=True)


def live_tree(root: Path, files: list[str], parent: Path) -> Path:
    """The work tree's source files among `files` (tracked and new), as copy-on-write
    clones where the file system has them, else hard links, in a new folder under
    `parent`; the caller removes it. Clones leave the project's files as they are; a
    link changes their ctime, so git re-reads them once."""
    paths = [p for p in files if wanted(p)]
    if len(paths) > MAX_FILES:
        raise TooBig(len(paths))
    parent.mkdir(parents=True, exist_ok=True)
    dest = Path(tempfile.mkdtemp(dir=parent, prefix="live-"))
    cloning = True
    for rel in paths:
        src = root / rel
        try:
            if src.is_symlink() or not src.is_file() or src.stat().st_size > MAX_FILE_BYTES:
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if cloning:
                cloning = _clone(src, target)
                if cloning:
                    continue
            try:
                os.link(src, target)
            except OSError:
                shutil.copyfile(src, target)
        except OSError:
            continue
    _finish(root, dest)
    return dest


def _clone(src: Path, target: Path) -> bool:
    """A copy-on-write clone; False where the file system (or the OS) has none."""
    try:
        import fcntl
        with open(src, "rb") as s, open(target, "wb") as t:
            fcntl.ioctl(t.fileno(), FICLONE, s.fileno())
        return True
    except (ImportError, OSError):
        try:
            target.unlink()
        except OSError:
            pass
        return False


def has_pyright_config(tree: Path) -> bool:
    if (tree / "pyrightconfig.json").exists():
        return True
    try:
        text = (tree / "pyproject.toml").read_text()
    except OSError:
        return False
    return "[tool.pyright]" in text or "[tool.basedpyright]" in text


def editable_paths(root: Path) -> list[str]:
    """Folders of the project that its venv's editable installs (`.pth` files) put on
    the import path, relative to the project. The checkers get the venv, so without
    them a copy's imports of those packages would resolve into the work tree."""
    found = []
    for pth in sorted(root.glob(".venv/lib/python*/site-packages/*.pth")):
        try:
            lines = pth.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith(("#", "import ")) or not os.path.isabs(line):
                continue
            try:
                rel = Path(line).resolve().relative_to(root.resolve())
            except ValueError:
                continue
            found.append(rel.as_posix())
    return list(dict.fromkeys(found))


def _finish(root: Path, tree: Path) -> None:
    if not has_pyright_config(tree):
        config = dict(PYRIGHT_CONFIG)
        extra = editable_paths(root)
        if extra:
            config["extraPaths"] = extra
        (tree / "pyrightconfig.json").write_text(json.dumps(config))
    for modules in node_modules_dirs(root):
        link_node_modules(modules, tree / modules.relative_to(root))


def node_modules_dirs(root: Path) -> list[Path]:
    """node_modules at the root and next to each package.json, as npm installs them."""
    found = []
    for package in [root / "package.json", *root.glob("*/package.json"), *root.glob("*/*/package.json")]:
        modules = package.parent / "node_modules"
        if "node_modules" not in package.parent.parts and modules.is_dir():
            found.append(modules)
    return found


def link_node_modules(live: Path, copy: Path) -> None:
    """A node_modules of links to the live one's entries. A relative link (an npm
    workspace package, `../../packages/x`) is kept relative, so it points into the copy."""
    for entry in _entries(live):
        rel = entry.relative_to(live)
        target = copy / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            if entry.is_symlink() and not os.path.isabs(os.readlink(entry)):
                target.symlink_to(os.readlink(entry))
            else:
                target.symlink_to(entry)
        except OSError:
            continue


def _entries(live: Path) -> list[Path]:
    found = []
    for entry in live.iterdir():
        if entry.name.startswith("@") and entry.is_dir() and not entry.is_symlink():
            found += list(entry.iterdir())
        else:
            found.append(entry)
    return found
