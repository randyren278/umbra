#!/bin/sh
# Installs the latest Umbra release: curl -fsSL https://raw.githubusercontent.com/randyren278/umbra/main/install.sh | sh
# Checks the zip against its .sha256 and the app's signature, then installs it as `make install` does.
# APPDIR and BINDIR move the install; SKILLS_CLAUDE and SKILLS_CODEX move the agent skill links.
# UMBRA_UPDATES may name another URL that answers like GitHub's releases/latest.
set -eu

fail() {
    echo "install.sh: $*" >&2
    exit 1
}

# Links <skills dir>/umbra to the skill inside the app, if that agent is installed (its home exists).
# Never replaces a folder, file or link that is already there.
link_skill() {
    [ -d "$(dirname "$1")" ] && [ -d "$skill" ] || return 0
    if [ -L "$1/umbra" ]; then
        to=$(readlink "$1/umbra")
        [ "$to" = "$skill" ] || echo "Left $1/umbra alone: it links to $to"
    elif [ -e "$1/umbra" ]; then
        echo "Left $1/umbra alone: it is not a link"
    else
        mkdir -p "$1"
        ln -s "$skill" "$1/umbra"
        echo "Linked the agent skill at $1/umbra"
    fi
}

main() {
    appdir=${APPDIR:-$HOME/Applications}
    bindir=${BINDIR:-$HOME/.local/bin}
    installed=$appdir/Umbra.app
    skill=$installed/Contents/Resources/skill
    case ${UMBRA_UPDATES:-} in
        http*) feed=$UMBRA_UPDATES ;;
        *) feed=https://api.github.com/repos/randyren278/umbra/releases/latest ;;
    esac

    [ "$(uname -s)" = Darwin ] || fail "Umbra runs on macOS only"
    macos=$(sw_vers -productVersion)
    [ "${macos%%.*}" -ge 14 ] || fail "Umbra needs macOS 14 or later, and this is $macos"

    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    curl -fsSL "$feed" -o "$tmp/release.json" || fail "could not read $feed"
    urls=$(grep -o '"browser_download_url": *"[^"]*"' "$tmp/release.json" | sed 's/.*: *"//; s/"$//')
    zip=$(printf '%s\n' "$urls" | grep '/Umbra-[^/]*\.zip$' | head -n 1)
    [ -n "$zip" ] || fail "the latest release has no Umbra zip"
    printf '%s\n' "$urls" | grep -qxF "$zip.sha256" || fail "the latest release has no checksum for ${zip##*/}"
    name=${zip##*/}
    version=${name#Umbra-}
    version=${version%.zip}

    echo "Downloading Umbra $version"
    curl -fsSL "$zip" -o "$tmp/$name" || fail "could not download $zip"
    curl -fsSL "$zip.sha256" -o "$tmp/$name.sha256" || fail "could not download $zip.sha256"
    want=$(cut -d ' ' -f 1 < "$tmp/$name.sha256")
    got=$(shasum -a 256 "$tmp/$name" | cut -d ' ' -f 1)
    [ -n "$want" ] && [ "$want" = "$got" ] || fail "$name does not match its checksum; nothing was installed"
    ditto -x -k "$tmp/$name" "$tmp/unzipped" || fail "could not unzip $name"
    [ -x "$tmp/unzipped/Umbra.app/Contents/MacOS/umbra" ] || fail "$name holds no Umbra.app"
    codesign --verify --deep --strict "$tmp/unzipped/Umbra.app" || fail "Umbra.app's signature does not verify; nothing was installed"
    codesign -dv "$tmp/unzipped/Umbra.app" 2>&1 | grep -qxF 'Identifier=com.randyren.umbra' || fail "$name is not signed as Umbra; nothing was installed"
    [ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$tmp/unzipped/Umbra.app/Contents/Info.plist")" = "$version" ] \
        || fail "$name does not hold Umbra $version; nothing was installed"
    # A `umbra` in BINDIR that isn't a link into an Umbra.app is someone else's: leave it.
    if [ -e "$bindir/umbra" ] || [ -L "$bindir/umbra" ]; then
        case $(readlink "$bindir/umbra" || true) in
            */Umbra.app/Contents/MacOS/umbra) ;;
            *) fail "$bindir/umbra exists and is not Umbra's link; move it, or set BINDIR" ;;
        esac
    fi

    # As `make install`: copy beside, stop the old app's daemon, then swap by rename.
    mkdir -p "$appdir" "$bindir"
    rm -rf "$installed.new" "$installed.old"
    ditto "$tmp/unzipped/Umbra.app" "$installed.new"
    if [ -x "$installed/Contents/MacOS/umbra" ]; then "$installed/Contents/MacOS/umbra" stop < /dev/null || true; fi
    if [ -d "$installed" ]; then mv "$installed" "$installed.old"; fi
    if ! mv "$installed.new" "$installed"; then
        [ -d "$installed.old" ] && mv "$installed.old" "$installed"
        fail "could not move the new Umbra.app into $appdir; the old one is back"
    fi
    rm -rf "$installed.old"
    ln -sfn "$installed/Contents/MacOS/umbra" "$bindir/umbra"
    echo "Installed Umbra $version in $installed and linked $bindir/umbra"

    link_skill "${SKILLS_CLAUDE:-$HOME/.claude/skills}"
    link_skill "${SKILLS_CODEX:-$HOME/.codex/skills}"

    echo
    case ":$PATH:" in
        *":$bindir:"*) ;;
        *) echo "Put $bindir on your PATH:  echo 'export PATH=\"$bindir:\$PATH\"' >> ~/.zprofile" ;;
    esac
    echo "Connect your agent:  umbra mcp --print-config"
    echo "Sign in to sites:    umbra sign-in"
    echo "Update later:        umbra update"
}

# The whole script is read before anything runs, so a cut-off download does nothing.
main "$@"
