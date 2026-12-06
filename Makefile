.PHONY: test eval unittest harness

# One-command production gate
test:
	./bin/cr test

eval:
	./bin/cr eval

unittest:
	PYTHONPATH=src python3 -m unittest discover -s tests -v

harness: test
