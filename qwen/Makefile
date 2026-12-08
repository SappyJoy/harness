.PHONY: check validate test install update

PLUGINS = milestone-flow fleet mason-lsp

check: validate test

validate:
	python3 -m json.tool .claude-plugin/marketplace.json > /dev/null
	@for p in $(PLUGINS); do python3 -m json.tool plugins/$$p/.claude-plugin/plugin.json > /dev/null || exit 1; done
	python3 -m json.tool plugins/milestone-flow/hooks/hooks.json > /dev/null
	python3 -m json.tool plugins/fleet/hooks/hooks.json > /dev/null
	python3 -m json.tool plugins/mason-lsp/.lsp.json > /dev/null

test:
	python3 -m unittest discover -s plugins/milestone-flow/tests -v
	python3 -m unittest discover -s plugins/fleet/tests -v

install:
	qwen extensions sources add $(CURDIR)
	@for p in $(PLUGINS); do qwen extensions install $(CURDIR):$$p --consent || exit 1; done

update:
	qwen extensions sources update harness-qwen || true
	@for p in $(PLUGINS); do qwen extensions uninstall $$p || true; qwen extensions install $(CURDIR):$$p --consent || exit 1; done
