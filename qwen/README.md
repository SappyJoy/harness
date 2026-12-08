# Qwen Code toolkit

**Status:** Older snapshot (Nov 18, 2026; `agy/` is the active mainline).

Qwen Code plugins (`milestone-flow`, `fleet`, `mason-lsp`) packaged as a local extension source.

## Install & check

From the repository root:

```sh
qwen extensions sources add ./qwen
make -C qwen install
```

Run validation and unit tests from `qwen/`:

```sh
make check
```
