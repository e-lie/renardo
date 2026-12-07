.PHONY: tauri_run_deb_archlinux tauri_build format publish_beta download_artifacts sync_versions logs install_archlinux install_macos uninstall_macos

VERSION_FILE := VERSION
CURRENT_VERSION := $(shell cat $(VERSION_FILE))
GITHUB_REPO := e-lie/renardo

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

install_macos:
	@echo "Fetching release info for v$(CURRENT_VERSION)..."
	@mkdir -p /tmp/renardo-install
	@DMG_URL=$$(curl -s "$(GITHUB_RELEASE_API)" \
		| grep -o '"browser_download_url": *"[^"]*\.dmg"' \
		| grep -o 'https://[^"]*'); \
	if [ -z "$$DMG_URL" ]; then echo "Error: no DMG found for v$(CURRENT_VERSION)"; exit 1; fi; \
	echo "Downloading $$DMG_URL..."; \
	curl -L -o /tmp/renardo-install/renardo.dmg "$$DMG_URL"; \
	echo "Mounting DMG..."; \
	hdiutil attach /tmp/renardo-install/renardo.dmg -mountpoint /tmp/renardo-dmg -nobrowse -quiet; \
	echo "Copying Renardo.app to /Applications..."; \
	cp -R /tmp/renardo-dmg/Renardo.app /Applications/; \
	hdiutil detach /tmp/renardo-dmg -quiet; \
	echo "Removing quarantine attribute..."; \
	xattr -cr /Applications/Renardo.app; \
	rm -rf /tmp/renardo-install; \
	echo "Renardo installed successfully."

uninstall_macos:
	@echo "Uninstalling Renardo..."
	@rm -rf /Applications/Renardo.app
	@echo "Renardo removed from /Applications."

tauri_build:
	python3 src-tauri/scripts/prepare_resources.py
	rm -rf src-tauri/target/release/bundle src-tauri/target/release/python
	APPIMAGE_EXTRACT_AND_RUN=1 NO_STRIP=true npx --prefix webclient tauri build --bundles deb appimage

tauri_run_deb_archlinux:
	rm -rf src-tauri/target/deb_extract && mkdir -p src-tauri/target/deb_extract
	cd src-tauri/target/deb_extract && bsdtar xf ../release/bundle/deb/*.deb && bsdtar xf data.tar.*
	src-tauri/target/deb_extract/usr/bin/renardo
