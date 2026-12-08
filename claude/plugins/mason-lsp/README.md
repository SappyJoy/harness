# mason-lsp

Lends Claude the language servers your nvim already has from mason, and tells it when
they beat grep, so it uses them on its own: definitions, references and callers by
symbol. Nothing new to install.

| Files | Server | mason package |
|---|---|---|
| `.py` `.pyi` | basedpyright, in standard mode as in your nvim | `basedpyright` |
| `.ts` `.tsx` `.js` `.jsx` `.mts` `.cts` `.mjs` `.cjs` | vtsls | `vtsls` |
| `.c` `.h` `.cc` `.cpp` `.cxx` `.hh` `.hpp` `.hxx` | clangd | `clangd` |
| `.go` | gopls | `gopls` |
| `.rs` | rust-analyzer | `rust-analyzer` |
| `.lua` | lua-language-server | `lua-language-server` |
| `.sh` `.bash` | bash-language-server | `bash-language-server` |

## Install

Turn it on only in the projects where it helps, without touching their shared
settings:

```fish
cd ~/src/<project>
claude plugin install mason-lsp@harness --scope local
```

A server starts the first time Claude edits or looks up a file of its language. For
Python, keep the project's venv at `.venv`; for TypeScript, run the project's install
first, so the servers can resolve imports.

## What Claude gets

- **The LSP tool**, backed by the servers above.
- **A note at the start of each session and subagent** (on): which of the project's
  languages have a server ready, and when LSP beats grep and Read: hover or
  goToDefinition for what a name is, findReferences for every use of a name grep
  can't tell apart, incomingCalls for who calls a function. It also has Claude load
  the LSP tool, which Claude Code keeps out of view until asked for. About 200 tokens
  each time. When a language's server is missing, Claude suggests
  `:MasonInstall <package>` to you; when mason-lsp doesn't cover a language yet,
  adding it.
- **Type errors after edits** (off): after a Bash command, Edit or Write that changed
  `.py` or `.ts` files, the type checkers run on them and on the files that use them,
  and Claude hears about errors the last commit doesn't have, such as a caller broken
  by a `sed` rename. On a medium-sized Python repo it adds about 11 seconds (2 to 39) to each
  call that changed such files.
- **A missing server named** (always): when a lookup fails because the server isn't
  installed, Claude is told which mason package to suggest.
- **The first lookup repeated** (always): see How it works.

## Switches

Set them in a settings file's `env`. For one project, just for you, that is its
`.claude/settings.local.json`:

```json
{ "env": { "MASON_LSP_AFTER_EDIT": "1" } }
```

| Variable | Default | What it does |
|---|---|---|
| `MASON_LSP_NOTE` | on | `0` drops the note |
| `MASON_LSP_AFTER_EDIT` | off | `1` reports type errors after edits |
| `MASON_LSP_MAX_WAIT` | 60 | seconds the first-lookup hook waits at most |
| `MASON_BIN` | mason's `bin` | where the servers are |

Claude Code's own `ENABLE_TOOL_SEARCH=auto` would show the LSP tool from the start
too, but it brings every held-back tool with it (Playwright's, the claude.ai
connectors'): about 25,000 tokens more on every message in a medium-sized codebase. The note
gets the LSP tool loaded for a few hundred.

## How it works

`libexec/mason <binary>` runs `~/.local/share/nvim/mason/bin/<binary>` (it follows
`XDG_DATA_HOME` and `NVIM_APPNAME` like nvim; `MASON_BIN` overrides the directory),
then falls back to `PATH`. A server that is in neither costs nothing until Claude
touches that language; then each lookup reports `crashed with exit code 127`, edits
go on without diagnostics, and a hook tells Claude which mason package to suggest.

A server that has just started answers its first `findReferences` from the open file
only, without saying so. After each server's first project-wide lookup, a small hook
waits until that server stops using CPU (at most a minute, `MASON_LSP_MAX_WAIT`; a
fixed 20 seconds where it can't watch processes, as on macOS) and tells Claude to
repeat the lookup.

The type-error check compares copies of the project at the last commit and as it is
now, so only errors the work introduced count, each reported once per session.

## Does it help?

In earlier trials (56 runs), Claude rarely used LSP without the note,
with this plugin or the official ones. With the note it used it on its own in 6 of 8
runs (the other two grepped a function name nothing else has), and in every run with
the CLAUDE.md line too: findReferences for renames, incomingCalls for "who calls
this". Every run in every arm got full marks, so it caught no mistake grep would have
missed, and with the note tokens, cost and time stayed within the spread of runs
without it. The type-error check only ever reported errors halfway through an edit
Claude was about to finish.

On another Python codebase before the note, Claude did as well without it: it used the LSP tool
only to rename fields with common names.

ArkTS (`.ets`) is left out: vtsls doesn't follow imports between `.ets` files, so it
would answer from the open file only.
