#!/bin/sh
# Puts the newest release of Odin into ~/.local, or wherever PREFIX says, and on a Mac the app into ~/Applications. The same line again
# updates it.
#
#     curl -fsSL https://raw.githubusercontent.com/iamvetruvian/odin/main/install.sh | sh
set -eu

stop() {
    echo "Odin: $1" >&2
    exit 1
}

# In a function, so that nothing runs of a script that arrived in part.
main() {
    to=${PREFIX:-$HOME/.local}
    needs='glibc 2.34 or later' app= loader=
    case "$(uname -sm)" in
        'Linux x86_64') file=odin-linux-x86_64.tar.gz loader=/lib64/ld-linux-x86-64.so.2
            grep -qw avx2 /proc/cpuinfo || stop 'It needs a processor with AVX2, as those since 2015 have it.' ;;
        'Linux aarch64') file=odin-linux-aarch64.tar.gz loader=/lib/ld-linux-aarch64.so.1 ;;
        'Darwin arm64') file=Odin-macos-arm64.zip app=Odin.app/Contents/MacOS needs='macOS 15 or later' ;;
        *) stop 'So far there are only builds for Linux on x86-64 and arm64, and for Macs with a chip of Apple.' ;;
    esac
    [ -z "$loader" ] || [ -x "$loader" ] || stop "It needs $needs. The loader $loader is missing."
    new=$(mktemp -d)
    trap 'rm -rf "$new"' EXIT
    curl -fL --progress-bar -o "$new/file" "https://github.com/iamvetruvian/odin/releases/latest/download/$file" || stop 'The download failed.'
    curl -fsSL -o "$new/SHA256SUMS" "https://github.com/iamvetruvian/odin/releases/latest/download/SHA256SUMS" || stop 'The list of sums failed.'
    want=$(awk -v f="$file" '$2 == f { print $1 }' "$new/SHA256SUMS")
    [ ${#want} -eq 64 ] || stop 'The list of sums has no sum for this file.'
    if command -v sha256sum > /dev/null 2>&1; then have=$(sha256sum "$new/file" | awk '{ print $1 }'); else have=$(shasum -a 256 "$new/file" | awk '{ print $1 }'); fi
    [ "$have" = "$want" ] || stop 'The file is not the one that its sum says.'
    tar -xf "$new/file" -C "$new"
    version=$("$new/${app:-bin}/odin" --version) || stop "It does not run here. It needs $needs."
    mkdir -p "$to/bin"
    # A browser that is running keeps the file that it was started from.
    if [ -n "$app" ]; then
        apps=${PREFIX:-$HOME}/Applications
        mkdir -p "$apps"
        [ ! -e "$apps/Odin.app" ] || mv "$apps/Odin.app" "$new/old"
        mv "$new/Odin.app" "$apps/"
        # And the app around it, until it ends: without that macOS no longer shows its windows to programs that move or read them. The next start takes the folder away.
        for own in "$HOME/Library/Caches/odin/running"/*; do ! kill -0 "${own##*/}" 2> /dev/null || mv "$new/old" "$own/old" 2> /dev/null || true; done
        # Otherwise it takes macOS a while to come across it, and until then no link and no name leads there.
        /System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$apps/Odin.app" 2> /dev/null || true
        ln -sf "$apps/$app/odin" "$to/bin/odin"
        echo "$version: Odin is in $apps, and odin in $to/bin."
    else
        mv -f "$new/bin/odin" "$to/bin/"
        cp -R "$new/share" "$to/"
        # Desktops don't show a program that they can't find, and few have this folder in the PATH that they were started with.
        # Quotes only where it has to have them: xdg-settings doesn't find a program in quotes, so it could never open links.
        case $to in *[!A-Za-z0-9/._-]*) q='"' ;; *) q= ;; esac
        sed "s|^Exec=odin|Exec=$q$to/bin/odin$q|" "$new/share/applications/odin.desktop" > "$to/share/applications/odin.desktop"
        ! command -v update-desktop-database > /dev/null || update-desktop-database -q "$to/share/applications" || true
        echo "$version is in $to/bin."
    fi
    case ":$PATH:" in
        *":$to/bin:"*) run=odin ;;
        *) run=$to/bin/odin; echo "That folder isn't in your PATH yet: export PATH=\"$to/bin:\$PATH\"" ;;
    esac
    echo "Run \"$run\" for the window, or \"$run help\" for what agents and scripts can do."
}

main
