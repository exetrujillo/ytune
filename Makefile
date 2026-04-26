VENV    = venv
PIP     = $(VENV)/bin/pip
RC_FILE = $(HOME)/.bashrc
ABS_DIR = $(shell pwd)

.PHONY: install uninstall

install: $(VENV)/bin/activate
	$(PIP) install -e . -q
	@if ! grep -q "alias ytune=" $(RC_FILE); then \
		echo "alias ytune='$(ABS_DIR)/$(VENV)/bin/ytune'" >> $(RC_FILE); \
		echo "Alias added. Run: source ~/.bashrc"; \
	else \
		echo "Alias already present in $(RC_FILE)"; \
	fi

$(VENV)/bin/activate:
	python3 -m venv $(VENV)

uninstall:
	@sed -i '/alias ytune=/d' $(RC_FILE) && echo "Alias removed from $(RC_FILE)"
	@rm -rf $(VENV)
