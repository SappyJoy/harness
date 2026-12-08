.PHONY: check validate test

check: validate test

validate:
	claude plugin validate --strict .
	claude plugin validate --strict plugins/milestone-flow
	claude plugin validate --strict plugins/mason-lsp
	claude plugin validate --strict plugins/fleet

test:
	python3 -m unittest discover -s plugins/milestone-flow/tests -v
	python3 -m unittest discover -s plugins/mason-lsp/tests -v
	python3 -m unittest discover -s plugins/fleet/tests -v
