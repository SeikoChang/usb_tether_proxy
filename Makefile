# USB Tether Proxy Makefile
# Usage:
#   make test
#   make run-mac USER=admin PASS=password123
#   make run-iphone PORT=1080 USER=admin PASS=password123

PYTHON := python3
HOST ?= 0.0.0.0
PORT ?= 1080
LOCAL_PORT ?= 8080
IPHONE_IP ?= 172.20.10.1
USER ?= admin
PASS ?= password123
LOG_LEVEL ?= INFO

.PHONY: help test run-mac run-iphone debug-mac fix-net clean

help:
	@echo "Available commands:"
	@echo "  make test        - Run all unit and integration tests"
	@echo "  make run-mac     - Start macOS HTTP-to-SOCKS5 bridge (auto-configures system proxy)"
	@echo "  make debug-mac   - Start macOS bridge with DEBUG logging enabled"
	@echo "  make run-iphone  - Start iOS SOCKS5 server (run inside a-Shell)"
	@echo "  make fix-net     - Emergency reset: disable macOS iPhone USB system proxies"
	@echo "  make clean       - Remove Python bytecode and test cache files"

test:
	$(PYTHON) -m unittest discover -s tests -v

run-mac:
	$(PYTHON) mac/run_mac.py \
		--local-port $(LOCAL_PORT) \
		--iphone-ip $(IPHONE_IP) \
		--iphone-port $(PORT) \
		--user "$(USER)" \
		--password "$(PASS)" \
		--log-level $(LOG_LEVEL)

debug-mac:
	$(MAKE) run-mac LOG_LEVEL=DEBUG

run-iphone:
	$(PYTHON) iphone/run_iphone.py \
		--host $(HOST) \
		--port $(PORT) \
		--user "$(USER)" \
		--password "$(PASS)" \
		--log-level $(LOG_LEVEL)

fix-net:
	@echo "Disabling macOS system proxy on iPhone USB interfaces..."
	@networksetup -listallnetworkservices | grep -i "iphone.*usb" | while read -r svc; do \
		clean_svc=$$(echo "$$svc" | sed 's/^\*//'); \
		networksetup -setwebproxystate "$$clean_svc" off 2>/dev/null || true; \
		networksetup -setsecurewebproxystate "$$clean_svc" off 2>/dev/null || true; \
		echo "Restored: $$clean_svc"; \
	done

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.py[cod]" -delete 2>/dev/null || true
	rm -rf .pytest_cache .coverage htmlcov 2>/dev/null || true
	@echo "Workspace cleaned."
