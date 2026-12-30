PREFIX ?= $(HOME)/.local
BLOOD ?= blood
PYTHON ?= python3
PROGRAM := build/agent-panes
SOURCES := package.blood package.lock $(wildcard src/*.blood)

.PHONY: all check test-tmux test-kitty bench install

all: $(PROGRAM)

$(PROGRAM): $(SOURCES)
	mkdir -p build
	$(BLOOD) --frozen build --release -o $@

check: $(PROGRAM)
	$(BLOOD) --frozen check --all-errors
	$(BLOOD) --frozen lint
	$(BLOOD) --frozen test --engine native
	$(PROGRAM) --demo --once --no-color | grep -q 'DIRECTORY'

test-tmux: $(PROGRAM)
	$(PYTHON) -B tests/terminals.py

test-kitty: $(PROGRAM)
	$(PYTHON) -B tests/kitty_overlay.py

bench: $(PROGRAM)
	$(PYTHON) -B tests/bench.py $(BENCH_ARGS)

install: $(PROGRAM)
	install -d "$(DESTDIR)$(PREFIX)/bin" "$(DESTDIR)$(PREFIX)/share/agent-panes" "$(DESTDIR)$(PREFIX)/share/licenses/agent-panes"
	install -m 644 LICENSE "$(DESTDIR)$(PREFIX)/share/licenses/agent-panes/"
	install -m 755 $(PROGRAM) "$(DESTDIR)$(PREFIX)/bin/agent-panes"
	install -m 644 integrations/*.conf "$(DESTDIR)$(PREFIX)/share/agent-panes/"
