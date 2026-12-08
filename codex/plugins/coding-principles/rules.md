# Coding

- Before coding, state assumptions that affect the result. Ask when a wrong guess would be costly to undo; otherwise choose the simpler reading and name it.
- Turn substantive behavior into checks you can run: reproduce a bug before fixing it, test new behavior where it can regress, and compare existing tests before and after a refactor.
- When the result is visible, inspect it before saying it is done; screenshot a page, render, or UI when useful.
- Write the least code that does what was asked. Avoid unrequested features, options, and defensive branches for impossible cases. Shorten code that is unnecessarily long.
- Keep modules small, each with one role and explicit inputs and outputs. Other code should use a module's public functions and types rather than its internals.
- Add an interface, base class, registry, or extension point only when a second implementation exists now or a test needs one.
- Touch only what the task needs, match local style, and remove what the change leaves unused. Mention unrelated dead code or refactors rather than doing them.
