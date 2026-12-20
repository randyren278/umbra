# Builds Umbra.app, installs it to ~/Applications and links `umbra` into ~/.local/bin.
# APPDIR and BINDIR move the install (make install APPDIR=/tmp/a BINDIR=/tmp/b); `make help` lists targets.
# BUILD gives a parallel lane its own output (make build BUILD=build-x), signed the same way.
# ARCHS lists the slices to build: this Mac's by default, both for `make release`.
BUILD ?= build
ARCHS ?= $(shell uname -m)
APPDIR ?= $(HOME)/Applications
BINDIR ?= $(HOME)/.local/bin
APP := $(BUILD)/Umbra.app
BIN := $(APP)/Contents/MacOS/umbra
SKILL := $(APP)/Contents/Resources/skill
SIGNED := $(BUILD)/.signed
INSTALLED := $(APPDIR)/Umbra.app
LINK := $(BINDIR)/umbra
plist = $(shell /usr/libexec/PlistBuddy -c 'Print :$(1)' Info.plist)
ID := $(call plist,CFBundleIdentifier)
VERSION := $(call plist,CFBundleShortVersionString)
MINOS := $(call plist,LSMinimumSystemVersion)
ZIP := dist/Umbra-$(VERSION).zip
# swiftc compiles one frontend job per file; without -j it runs them one at a time (106 s vs 28 s here).
JOBS ?= $(shell sysctl -n hw.ncpu)
OPT ?= -O
RELEASE := build-release
include xcode.env
DEVELOPER_DIR := $(patsubst DEVELOPER_DIR=%,%,$(shell scripts/xcode.sh 2>/dev/null))
ifneq ($(DEVELOPER_DIR),)
export DEVELOPER_DIR
endif

.PHONY: build dev install uninstall test check check-fast mutate icon release clean help

build: $(SIGNED)

# The bundle identifier is embedded in the binary as well, so the cookie store is the same
# however umbra is launched (from the app, a symlink or a copy). Without -target, swiftc would
# require the macOS it was built on rather than Info.plist's minimum. DEFINES is empty except for
# the release build, which sets UMBRA_RELEASE so only downloaded copies check for updates.
$(BUILD)/umbra-%: $(wildcard Sources/*.swift) Info.plist Makefile
	mkdir -p $(@D)
	xcrun swiftc $(OPT) -j $(JOBS) -swift-version 5 -warnings-as-errors -target $*-apple-macos$(MINOS) $(DEFINES) \
		-Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker Info.plist \
		-o $@.tmp $(wildcard Sources/*.swift)
	mv $@.tmp $@

$(BIN): $(foreach arch,$(ARCHS),$(BUILD)/umbra-$(arch))
	mkdir -p $(@D)
	lipo -create -output $@.tmp $^
	mv $@.tmp $@

$(APP)/Contents/Info.plist: Info.plist
	mkdir -p $(@D)
	cp $< $@

$(APP)/Contents/Resources/AppIcon.icns: assets/AppIcon.icns
	mkdir -p $(@D)
	cp $< $@

# The layered icon macOS 26 draws in light, dark and tinted (CFBundleIconName); older macOS uses the .icns.
$(APP)/Contents/Resources/Assets.car: assets/Assets.car
	mkdir -p $(@D)
	cp $< $@

# The agent skill ships inside the app, so an install or update brings the matching skill.
$(SKILL): $(shell find skill -type f)
	rm -rf $@
	ditto skill $@
	touch $@

# The linker signs only each slice. Signing the bundle seals Info.plist, the icon and the skill
# under the bundle identifier; the check stops the build if the identifier ever drifts.
$(SIGNED): $(BIN) $(APP)/Contents/Info.plist $(APP)/Contents/Resources/AppIcon.icns $(APP)/Contents/Resources/Assets.car $(SKILL)
	codesign --force --sign - --identifier $(ID) $(APP)
	codesign -dv $(APP) 2>&1 | grep -qxF 'Identifier=$(ID)' || { echo 'codesign: identifier is not $(ID)' >&2; exit 1; }
	touch $@

# Copies beside the installed app, then swaps it in by rename so a running job never sees half an app.
# The old app stops its daemon just before the swap, so the next command starts one from the new build.
# Live jobs run the installed app, so an agent's shell (Claude Code, Codex, a Qwen lane) never replaces it.
ifneq ($(filter install uninstall,$(MAKECMDGOALS)),)
ifneq ($(QWEN_LANE_ROOT)$(CLAUDECODE)$(AI_AGENT),)
$(error make $(filter install uninstall,$(MAKECMDGOALS)) is the owner's; an agent runs make build and build/Umbra.app/Contents/MacOS/umbra)
endif
endif
install: build
	mkdir -p "$(APPDIR)" "$(BINDIR)"
	rm -rf "$(INSTALLED).new" "$(INSTALLED).old"
	ditto $(APP) "$(INSTALLED).new"
	if [ -x "$(INSTALLED)/Contents/MacOS/umbra" ]; then "$(INSTALLED)/Contents/MacOS/umbra" stop || true; fi
	if [ -d "$(INSTALLED)" ]; then mv "$(INSTALLED)" "$(INSTALLED).old"; fi
	mv "$(INSTALLED).new" "$(INSTALLED)"
	rm -rf "$(INSTALLED).old"
	ln -sfn "$(INSTALLED)/Contents/MacOS/umbra" "$(LINK)"

# Removes the app, the link and the keep-signed-in launch agents it made, nothing else: the cookie
# stores stay signed in. First it stops the daemon (UMBRA_PROFILE's, or the default one) so none
# keeps running from a deleted app.
uninstall:
	if [ -x "$(INSTALLED)/Contents/MacOS/umbra" ]; then "$(INSTALLED)/Contents/MacOS/umbra" stop || true; fi
	for agent in $(HOME)/Library/LaunchAgents/$(ID).keep-signed-in*.plist; do \
		[ -f "$$agent" ] || continue; launchctl bootout gui/$$(id -u)/$$(basename "$$agent" .plist) 2>/dev/null; rm -f "$$agent"; done
	rm -rf "$(INSTALLED)" "$(INSTALLED).new" "$(INSTALLED).old"
	if [ "$$(readlink "$(LINK)")" = "$(INSTALLED)/Contents/MacOS/umbra" ]; then rm "$(LINK)"; fi
	@echo 'Kept the cookie stores in $(HOME)/Library/WebKit/$(ID)/ (delete that folder to sign out everywhere).'

# The static gate, before any test: each step prints its time. zsh gives a step its own clock:
# with SECONDS made a float, it counts from the start of the step's shell.
check: SHELL := /bin/zsh
check:
	@v=$$(xcrun swiftc --version 2>&1 | grep -o 'Apple Swift version.*'); [[ $$v == '$(SWIFT_VERSION)' ]] \
		|| { print -u2 "swiftc here: $${v:-none}\nCI's swiftc: $(SWIFT_VERSION)\nInstall Xcode build $(XCODE_BUILD) under /Applications (xcode.env)"; exit 1 }
	@mkdir -p $(BUILD)/check
	@typeset -F SECONDS; xcrun swiftc -dump-ast -j $(JOBS) -swift-version 5 -warnings-as-errors -target $(shell uname -m)-apple-macos$(MINOS) \
		$(wildcard Sources/*.swift) >$(BUILD)/check/ast.txt 2>&1 \
		|| { grep -E -A4 '^[^ (].*\.swift:[0-9]+:[0-9]+: (error|warning)' $(BUILD)/check/ast.txt; exit 1 } && printf '%-36s %5.1fs\n' 'swiftc -warnings-as-errors' $$SECONDS
	@typeset -F SECONDS; python3 scripts/lint.py --ast $(BUILD)/check/ast.txt && printf '%-36s %5.1fs\n' 'scripts/lint.py' $$SECONDS
	@typeset -F SECONDS; python3 scripts/lint.py --prose && printf '%-36s %5.1fs\n' 'scripts/lint.py --prose' $$SECONDS
	@typeset -F SECONDS; python3 scripts/lint.py --safety && printf '%-36s %5.1fs\n' 'scripts/lint.py --safety' $$SECONDS
	@typeset -F SECONDS; python3 scripts/deps.py $(BUILD)/check/ast.txt scripts/deps.txt && printf '%-36s %5.1fs\n' 'scripts/deps.py' $$SECONDS
	@typeset -F SECONDS; python3 scripts/lint.py --format && printf '%-36s %5.1fs\n' 'swift-format ratchet' $$SECONDS
	@typeset -F SECONDS; xcrun swiftc -typecheck -swift-version 5 -warnings-as-errors -target $(shell uname -m)-apple-macos$(MINOS) sdk/swift/Umbra.swift \
		&& printf '%-36s %5.1fs\n' 'sdk/swift typecheck' $$SECONDS
	@# node --check passes any ES module .ts, broken or not; stripping the types parses the whole file.
	@typeset -F SECONDS; node --no-warnings -e "require('node:module').stripTypeScriptTypes(require('node:fs').readFileSync('sdk/typescript/umbra.ts', 'utf8'))" \
		&& printf '%-36s %5.1fs\n' 'sdk/typescript syntax' $$SECONDS
	@typeset -F SECONDS; python3 scripts/pycheck.py && printf '%-36s %5.1fs\n' 'scripts/pycheck.py' $$SECONDS
	@typeset -F SECONDS; python3 scripts/dead.py && printf '%-36s %5.1fs\n' 'scripts/dead.py' $$SECONDS
	@typeset -F SECONDS; python3 scripts/verify.py && printf '%-36s %5.1fs\n' 'scripts/verify.py' $$SECONDS
	@typeset -F SECONDS; python3 scripts/ci_time.py cap && printf '%-36s %5.1fs\n' 'time-to-green cap' $$SECONDS
	@typeset -F SECONDS; for f in tests/*.sh scripts/*.sh; do zsh -n $$f || exit 1; done && sh -n install.sh && printf '%-36s %5.1fs\n' 'zsh -n, sh -n' $$SECONDS

# Same static checks without the pinned Xcode version gate, so local runs catch lint/deps/verify issues before pushing.
check-fast: SHELL := /bin/zsh
check-fast:
	@mkdir -p $(BUILD)/check
	@typeset -F SECONDS; xcrun swiftc -dump-ast -j $(JOBS) -swift-version 5 -warnings-as-errors -target $(shell uname -m)-apple-macos$(MINOS) \
		$(wildcard Sources/*.swift) >$(BUILD)/check/ast.txt 2>&1 \
		|| { grep -E -A4 '^[^ (].*\.swift:[0-9]+:[0-9]+: (error|warning)' $(BUILD)/check/ast.txt; exit 1 } && printf '%-36s %5.1fs\n' 'swiftc -warnings-as-errors' $$SECONDS
	@typeset -F SECONDS; python3 scripts/lint.py --ast $(BUILD)/check/ast.txt && printf '%-36s %5.1fs\n' 'scripts/lint.py' $$SECONDS
	@typeset -F SECONDS; python3 scripts/lint.py --prose && printf '%-36s %5.1fs\n' 'scripts/lint.py --prose' $$SECONDS
	@typeset -F SECONDS; python3 scripts/lint.py --safety && printf '%-36s %5.1fs\n' 'scripts/lint.py --safety' $$SECONDS
	@typeset -F SECONDS; python3 scripts/deps.py $(BUILD)/check/ast.txt scripts/deps.txt && printf '%-36s %5.1fs\n' 'scripts/deps.py' $$SECONDS
	@typeset -F SECONDS; python3 scripts/lint.py --format && printf '%-36s %5.1fs\n' 'swift-format ratchet' $$SECONDS
	@typeset -F SECONDS; xcrun swiftc -typecheck -swift-version 5 -warnings-as-errors -target $(shell uname -m)-apple-macos$(MINOS) sdk/swift/Umbra.swift \
		&& printf '%-36s %5.1fs\n' 'sdk/swift typecheck' $$SECONDS
	@typeset -F SECONDS; node --no-warnings -e "require('node:module').stripTypeScriptTypes(require('node:fs').readFileSync('sdk/typescript/umbra.ts', 'utf8'))" \
		&& printf '%-36s %5.1fs\n' 'sdk/typescript syntax' $$SECONDS
	@typeset -F SECONDS; python3 scripts/pycheck.py && printf '%-36s %5.1fs\n' 'scripts/pycheck.py' $$SECONDS
	@typeset -F SECONDS; python3 scripts/dead.py && printf '%-36s %5.1fs\n' 'scripts/dead.py' $$SECONDS
	@typeset -F SECONDS; python3 scripts/verify.py && printf '%-36s %5.1fs\n' 'scripts/verify.py' $$SECONDS
	@typeset -F SECONDS; python3 scripts/ci_time.py cap && printf '%-36s %5.1fs\n' 'time-to-green cap' $$SECONDS
	@typeset -F SECONDS; for f in tests/*.sh scripts/*.sh; do zsh -n $$f || exit 1; done && sh -n install.sh && printf '%-36s %5.1fs\n' 'zsh -n, sh -n' $$SECONDS

# Tests the build output, never the installed app.
test: build
	UMBRA=$(abspath $(BIN)) tests/run.sh

# Each mutant of each file in tests/mutants.json against that file's tests; slow, a build per mutant.
mutate:
	python3 tests/mutate.py --gate tests/mutants.json

icon:
	python3 assets/build.py

# A universal build in its own folder, so it never replaces the native one in build/.
release:
	$(MAKE) BUILD=$(RELEASE) ARCHS='arm64 x86_64' DEFINES='-D UMBRA_RELEASE' $(ZIP).sha256

# No resource forks or extended attributes, so any unzip tool leaves the signature intact.
$(ZIP): $(SIGNED)
	mkdir -p $(@D)
	rm -f $@.tmp
	ditto -c -k --norsrc --noextattr --keepParent $(APP) $@.tmp
	mv $@.tmp $@

$(ZIP).sha256: $(ZIP)
	cd $(@D) && shasum -a 256 $(notdir $<) > $(notdir $@)

clean:
	rm -rf $(BUILD) $(RELEASE) dist

# An unoptimized build in its own folder, for the edit-test loop: run a suite against it with
# UMBRA=build-dev/Umbra.app/Contents/MacOS/umbra. Timing suites assume -O, so they use `make build`.
dev:
	$(MAKE) build BUILD=build-dev OPT=-Onone

help:
	@echo 'make build      compile $(APP) and sign it ad hoc as $(ID)'
	@echo 'make dev        the same unoptimized into build-dev/, in seconds, for trying a change'
	@echo 'make check      the static gate before tests: warnings, lint and dependency rules, SDKs, Python, shell'
	@echo 'make check-fast the same static checks without the pinned Xcode version check'
	@echo 'make test       run tests/run.sh against $(APP)'
	@echo 'make mutate     the mutation gate: no test-surviving mutant of tests/mutants.json files goes unlisted'
	@echo 'make install    copy the app to $(APPDIR) and link umbra into $(BINDIR)'
	@echo 'make uninstall  remove that app and link (cookie stores are kept)'
	@echo 'make release    build $(RELEASE)/Umbra.app universal and write $(ZIP) and $(ZIP).sha256'
	@echo 'make icon       regenerate the artwork in assets/'
	@echo 'make clean      remove $(BUILD)/, $(RELEASE)/ and dist/'
	@echo 'Set APPDIR=... BINDIR=... to install or uninstall somewhere else, BUILD=... to build elsewhere.'
