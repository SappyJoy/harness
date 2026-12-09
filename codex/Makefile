.PHONY: check test test-full install

check: test
	python3 scripts/check_package.py

test:
	python3 -m unittest discover -s tests -v
	python3 -m unittest discover -s plugins/fleet/tests -p 'test_guard.py' -v
	python3 -m unittest discover -s plugins/fleet/tests -p 'test_list.py' -v
	python3 -m unittest discover -s plugins/fleet/tests -p 'test_note.py' -v
	python3 -m unittest discover -s plugins/fleet/tests -p 'test_hooks_json.py' -v
	python3 -m unittest discover -s plugins/fleet/tests -p 'test_heavy_hint.py' -v
	python3 -m unittest discover -s plugins/mason-lsp/tests -v

test-full: check
	python3 -m unittest discover -s plugins/fleet/tests -v

install:
	sh scripts/install.sh
