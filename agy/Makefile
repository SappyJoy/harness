.PHONY: check validate test install

PLUGINS := preferences fleet milestone-flow playwright

check: validate test

validate:
	@for p in $(PLUGINS); do \
		agy plugin validate --strict "plugins/$$p" || exit 1; \
	done

test:
	python3 -m unittest discover -s tests -v
	python3 -m unittest discover -s plugins/fleet/tests -v
	python3 -m unittest discover -s plugins/milestone-flow/tests -v

install:
	sh scripts/install.sh
