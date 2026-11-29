# Makefile for ZhiYin (AI 智慧注音輸入法) Linux installation
# Usage:
#   make install                  # installs to $(HOME)/.local/share/ZhiYin
#   sudo make install PREFIX=/usr/local

PREFIX ?= $(HOME)/.local
DESTDIR ?=
INSTALL_DIR := $(DESTDIR)$(PREFIX)/share/ZhiYin
REPO_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)

.PHONY: install uninstall

install:
	install -d "$(INSTALL_DIR)"
	install -m 644 "$(REPO_ROOT)/README.md" "$(REPO_ROOT)/LICENSE" "$(REPO_ROOT)/requirements.txt" "$(INSTALL_DIR)/"
	cp -R "$(REPO_ROOT)/ime_engine" "$(INSTALL_DIR)/"
	cp -R "$(REPO_ROOT)/scripts" "$(INSTALL_DIR)/"
	cp -R "$(REPO_ROOT)/models" "$(INSTALL_DIR)/"
	rm -rf "$(INSTALL_DIR)/ime_engine/__pycache__" "$(INSTALL_DIR)/scripts/__pycache__"
	rm -f "$(INSTALL_DIR)/models/user_memory.db"*
	@echo "Installed ZhiYin core to $(INSTALL_DIR)"
	@echo "Run 'bash $(INSTALL_DIR)/scripts/setup_linux.sh' to initialize .venv and download models."

uninstall:
	rm -rf "$(INSTALL_DIR)"
	@echo "Removed $(INSTALL_DIR)"
