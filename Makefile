.PHONY: check hygiene test test-heavy test-agy test-codex test-claude test-qwen

check: hygiene test

hygiene:
	python3 scripts/check_hygiene.py

test: test-heavy test-agy test-codex test-claude test-qwen

test-heavy:
	python3 -m unittest discover -s heavy/tests -v

test-agy:
	$(MAKE) -C agy test

test-codex:
	$(MAKE) -C codex test-full

test-claude:
	$(MAKE) -C claude test

test-qwen:
	$(MAKE) -C qwen test
