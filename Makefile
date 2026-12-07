.PHONY: tauri_run_deb_archlinux tauri_build tauri_build_macos tauri_dev format publish_beta download_artifacts sync_versions logs install_archlinux install_macos install_macos_dmg install_macos_ci uninstall_macos smoke_test

VERSION_FILE := VERSION
CURRENT_VERSION := $(shell cat $(VERSION_FILE))
GITHUB_REPO := e-lie/renardo

# macOS Tauri targets: architecture as named by the CI artifacts, temp files
# under the git-ignored directory instead of /tmp
ARCH := $(shell uname -m)
APP_DIR := /Applications/Renardo.app
APP_EXE := $(if $(filter Darwin,$(shell uname -s)),$(APP_DIR)/Contents/MacOS/renardo,/usr/bin/renardo)
TMP_DIR := $(CURDIR)/ignored_files/tmp
DMG_MOUNT := $(TMP_DIR)/renardo-dmg
SMOKE_VENV := $(TMP_DIR)/smoke-venv
RELEASE_DMG := src-tauri/target/release/bundle/dmg/*.dmg
CI_DMG_DIR := ignored_files/artifacts/renardo-macos-$(ARCH)

format:
	uv run ruff format src/
	cd webclient && npm run format

publish_beta:
	@echo "Current version: $(CURRENT_VERSION)"
	@NEW_VERSION=$$(python3 src-tauri/scripts/bump_version.py) && \
		echo "New version: $$NEW_VERSION" && \
		git add $(VERSION_FILE) webclient/package.json packaging/archlinux/PKGBUILD src-tauri/Cargo.toml src-tauri/Cargo.lock && \
		git commit -m "Bump version to $$NEW_VERSION" && \
		git tag "v$$NEW_VERSION" && \
		git push && \
		git push origin "v$$NEW_VERSION" && \
		gh release create "v$$NEW_VERSION" --prerelease --title "Renardo $$NEW_VERSION" --notes "Pre-release $$NEW_VERSION"
	@echo "Published v$$(cat $(VERSION_FILE))"

download_artifacts:
	@echo "Clearing ignored_files/artifacts..."
	@rm -rf ignored_files/artifacts && mkdir -p ignored_files/artifacts
	@echo "Downloading latest release artifacts..."
	gh release download --repo e-lie/renardo --dir ignored_files/artifacts --pattern '*'
	@echo "Done."

logs:
	lnav $(shell uv run python -c "from platformdirs import user_log_dir; print(user_log_dir('renardo'))")

install_archlinux:
	cd packaging/archlinux && makepkg -si && find . ! -name 'PKGBUILD' -mindepth 1 -delete

sync_versions:
	python3 src-tauri/scripts/bump_version.py --set $(CURRENT_VERSION)

GITHUB_RELEASE_API := https://api.github.com/repos/$(GITHUB_REPO)/releases/tags/v$(CURRENT_VERSION)

# Install a dmg into /Applications. DMG defaults to the local tauri build.
install_macos_dmg:
	@set -e; \
	eval set -- $(or $(DMG),$(RELEASE_DMG)); \
	if [ $$# -ne 1 ] || [ ! -f "$$1" ]; then echo "Error: expected one dmg, found: $${*:-none}"; exit 1; fi; \
	echo "Mounting $$1..."; \
	rm -rf $(DMG_MOUNT); mkdir -p $(DMG_MOUNT); \
	hdiutil attach "$$1" -mountpoint $(DMG_MOUNT) -nobrowse -quiet; \
	trap 'hdiutil detach $(DMG_MOUNT) -quiet || true' EXIT; \
	echo "Copying Renardo.app to /Applications..."; \
	rm -rf $(APP_DIR); \
	cp -R $(DMG_MOUNT)/Renardo.app /Applications/; \
	hdiutil detach $(DMG_MOUNT) -quiet; \
	trap - EXIT; \
	echo "Removing quarantine attribute..."; \
	xattr -cr $(APP_DIR); \
	echo "Renardo installed successfully."

# Install the dmg from the last green CI run of the branch (tauri by default)
install_macos_ci:
	@set -e; \
	RUN_ID=$$(gh run list --workflow tauri-build.yml --branch $(or $(BRANCH),tauri) \
		--status success --limit 1 --json databaseId -q '.[0].databaseId'); \
	if [ -z "$$RUN_ID" ]; then echo "Error: no successful tauri-build run on branch $(or $(BRANCH),tauri)"; exit 1; fi; \
	echo "Downloading CI artifacts of run $$RUN_ID..."; \
	rm -rf $(CI_DMG_DIR); mkdir -p $(CI_DMG_DIR); \
	gh run download "$$RUN_ID" -n renardo-macos-$(ARCH) -D $(CI_DMG_DIR); \
	$(MAKE) install_macos_dmg DMG=$(CI_DMG_DIR)/*.dmg

install_macos:
	@echo "Fetching release info for v$(CURRENT_VERSION)..."
	@mkdir -p $(TMP_DIR)/renardo-install
	@DMG_URL=$$(curl -s "$(GITHUB_RELEASE_API)" \
		| grep -o '"browser_download_url": *"[^"]*\.dmg"' \
		| grep -o 'https://[^"]*'); \
	if [ -z "$$DMG_URL" ]; then echo "Error: no DMG found for v$(CURRENT_VERSION)"; exit 1; fi; \
	case "$$DMG_URL" in *arm64*|*aarch64*) ARCH=arm64 ;; *) ARCH=x86_64 ;; esac; \
	if [ "$$ARCH" != "$(ARCH)" ]; then echo "Warning: $$DMG_URL is built for $$ARCH, this Mac is $(ARCH)"; fi; \
	echo "Downloading $$DMG_URL..."; \
	curl -L -o $(TMP_DIR)/renardo-install/renardo.dmg "$$DMG_URL"; \
	$(MAKE) install_macos_dmg DMG=$(TMP_DIR)/renardo-install/renardo.dmg; \
	rm -rf $(TMP_DIR)/renardo-install

# Smoke test of the installed bundle, same checks as the CI
smoke_test:
	uv venv --allow-existing $(SMOKE_VENV)
	uv pip install --python $(SMOKE_VENV)/bin/python psutil
	$(SMOKE_VENV)/bin/python tests/bundle_smoke.py $(or $(APP),$(APP_EXE))

uninstall_macos:
	@echo "Uninstalling Renardo..."
	@rm -rf /Applications/Renardo.app
	@echo "Renardo removed from /Applications."

tauri_build:
	python3 src-tauri/scripts/prepare_resources.py
	rm -rf src-tauri/target/release/bundle src-tauri/target/release/python
	APPIMAGE_EXTRACT_AND_RUN=1 NO_STRIP=true npx --prefix webclient tauri build --bundles deb appimage

# Debug run from the source tree: the shell starts uvicorn with `uv`, which
# serves webclient/dist, so the front must be built first
tauri_dev:
	cd webclient && npm install && npm run build
	npx --prefix webclient tauri dev

tauri_build_macos:
	cd webclient && npm install
	python3 src-tauri/scripts/prepare_resources.py
	rm -rf src-tauri/target/release/bundle src-tauri/target/release/python
	npx --prefix webclient tauri build --bundles dmg
	@echo "dmg in src-tauri/target/release/bundle/dmg/"

tauri_run_deb_archlinux:
	rm -rf src-tauri/target/deb_extract && mkdir -p src-tauri/target/deb_extract
	cd src-tauri/target/deb_extract && bsdtar xf ../release/bundle/deb/*.deb && bsdtar xf data.tar.*
	src-tauri/target/deb_extract/usr/bin/renardo
