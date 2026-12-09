#!/bin/sh
# Installs the latest Umbra release: curl -fsSL https://raw.githubusercontent.com/randyren278/umbra/main/install.sh | sh
# Checks the zip against its .sha256 and the app's signature, then installs it as `make install` does.
# It updates the Umbra already there (the one `umbra` runs, else /Applications or ~/Applications)
# and points agent skill links at the app's skill. APPDIR and BINDIR choose the install instead;
# SKILLS_CLAUDE and SKILLS_CODEX move the skill links; UMBRA_APPLICATIONS stands in for /Applications
# in tests.
# UMBRA_UPDATES may name another URL that answers like GitHub's releases/latest.
set -eu

fail() {
    echo "install.sh: $*" >&2
    exit 1
}

# Points <skills dir>/umbra at the skill inside the app, if that agent is installed (its home exists).
# A link to an old copy of Umbra's skill (in another app, or in a clone nobody is changing) moves to
# the app; a checkout with changes of its own is someone's work and stays. A folder holding only a
# copy of the skill is kept aside. Anything else that is there stays.
link_skill() {
    [ -d "$(dirname "$1")" ] && [ -d "$skill" ] || return 0
    here=$1/umbra
    if [ -L "$here" ]; then
        to=$(realpath "$here" 2>/dev/null || readlink "$here")
        [ "$to" = "$(realpath "$skill")" ] && return 0
        if [ -e "$to" ] && ! grep -qx 'name: umbra' "$to/SKILL.md" 2>/dev/null; then
            echo "Left $here alone: it links to $to, which isn't Umbra's skill"
            return 0
        fi
        # git only with the developer tools: without them, macOS offers to install them.
        if [ -d "$to" ] && xcode-select -p >/dev/null 2>&1 && checkout=$(git -C "$to" rev-parse --show-toplevel 2>/dev/null) \
            && { [ -n "$(git -C "$checkout" status --porcelain 2>/dev/null)" ] \
                 || [ "$(git -C "$checkout" rev-list --count '@{u}..HEAD' 2>/dev/null || echo 0)" != 0 ]; }; then
            echo "Left $here alone: it links to $checkout, a checkout with changes of its own"
            return 0
        fi
        ln -sfn "$skill" "$here"
        echo "Moved $here to the installed app's skill (it linked to $to; ln -sfn '$to' '$here' undoes it)"
    elif [ -d "$here" ]; then
        if [ "$(ls -A "$here")" = SKILL.md ] && grep -qx 'name: umbra' "$here/SKILL.md"; then
            kept=$here.$(date +%Y%m%d-%H%M%S)
            mv "$here" "$kept"
            ln -s "$skill" "$here"
            echo "Linked the agent skill at $here; the copy that was there is now $kept"
        else
            echo "Left $here alone: it is a folder of its own"
        fi
    elif [ -e "$here" ]; then
        echo "Left $here alone: it is not a link"
    else
        mkdir -p "$1"
        ln -s "$skill" "$here"
        echo "Linked the agent skill at $here"
    fi
}

# The Umbra.app a `umbra` binary or link belongs to, or nothing.
app_of() {
    target=$(realpath "$1" 2>/dev/null) || return 0
    case $target in
        */Cellar/*) ;;  # Homebrew's to update
        */Umbra.app/Contents/MacOS/umbra) echo "${target%/Contents/MacOS/umbra}" ;;
    esac
}

# Every Umbra.app this person has: the one their `umbra` runs first, then any a daemon runs from,
# then the usual places. Only apps under their home or the system Applications folder count.
installs() {
    {
        app_of "$bindir/umbra"
        command -v umbra >/dev/null 2>&1 && app_of "$(command -v umbra)"
        ps -axo command= | sed -nE 's#^(.*/Umbra\.app)/Contents/MacOS/umbra (serve|mcp)$#\1#p'
        for app in "$HOME/Applications/Umbra.app" "$applications/Umbra.app"; do [ -d "$app" ] && echo "$app"; done
    } | while IFS= read -r app; do
        app=$(realpath "$app" 2>/dev/null) || continue
        case $app in "$HOME"/*|"$applications"/*) echo "$app" ;; esac
    done | awk '!seen[$0]++'
}

# The daemons an app runs, one per profile.
daemons_of() {
    want=$(realpath "$1" 2>/dev/null) || return 0
    ps -axo pid=,command= | sed -nE 's#^ *([0-9]+) (.*/Umbra\.app)/Contents/MacOS/umbra serve$#\1 \2#p' |
        while read -r pid app; do
            if [ "$(realpath "$app" 2>/dev/null)" = "$want" ]; then echo "$pid"; fi
        done
}

# Downloads the release, checks it and swaps it in for the app at $installed (if any).
put_in_place() {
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
    # As `make install`: copy beside, stop the old app's daemon, then swap by rename.
    mkdir -p "$appdir" "$bindir"
    rm -rf "$installed.new" "$installed.old"
    ditto "$tmp/unzipped/Umbra.app" "$installed.new"
    # Every profile's daemon saves its cookies on SIGTERM and goes; the next command starts the new build.
    for pid in $(daemons_of "$installed"); do kill -TERM "$pid" 2>/dev/null || true; done
    tries=0
    while [ -n "$(daemons_of "$installed")" ] && [ $tries -lt 80 ]; do sleep 0.1; tries=$((tries + 1)); done
    [ -z "$(daemons_of "$installed")" ] || fail "an Umbra daemon from $installed didn't stop; nothing was changed"
    if [ -d "$installed" ]; then mv "$installed" "$installed.old"; fi
    if ! mv "$installed.new" "$installed"; then
        [ -d "$installed.old" ] && mv "$installed.old" "$installed"
        fail "could not move the new Umbra.app into $appdir; the old one is back"
    fi
    rm -rf "$installed.old"
}

main() {
    bindir=${BINDIR:-$HOME/.local/bin}
    applications=$(realpath "${UMBRA_APPLICATIONS:-/Applications}")  # tests stand in for /Applications
    HOME=$(realpath "$HOME")
    found=$(installs)
    if [ -n "${APPDIR:-}" ]; then
        appdir=$APPDIR
    elif [ -n "$found" ]; then
        appdir=$(dirname "$(printf '%s\n' "$found" | head -n 1)")
    else
        appdir=$HOME/Applications
    fi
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

    # A `umbra` in BINDIR that isn't a link into an Umbra.app is someone else's: leave it.
    if [ -e "$bindir/umbra" ] || [ -L "$bindir/umbra" ]; then
        case $(readlink "$bindir/umbra" || true) in
            */Umbra.app/Contents/MacOS/umbra) ;;
            *) fail "$bindir/umbra exists and is not Umbra's link; move it, or set BINDIR" ;;
        esac
    fi

    current=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$installed/Contents/Info.plist" 2>/dev/null || true)
    if [ "$current" = "$version" ] && codesign --verify --strict "$installed" 2>/dev/null; then
        echo "Umbra $version in $installed is already up to date"
    else
        put_in_place
        echo "Installed Umbra $version in $installed"
    fi
    mkdir -p "$bindir"
    ln -sfn "$installed/Contents/MacOS/umbra" "$bindir/umbra"
    printf '%s\n' "$found" | while IFS= read -r other; do
        if [ -n "$other" ] && [ "$other" != "$(realpath "$installed")" ]; then
            echo "Also found Umbra at $other and left it alone; remove it if nothing uses it"
        fi
    done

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
