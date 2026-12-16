#!/bin/sh
# Run the newest build from dist/ without installing it. On Windows: run_release.cmd
set -e
cd "$(dirname "$0")/.."
if [ "$(uname)" = Darwin ]; then
    app="dist/TV Cast.app"
    if [ ! -d "$app" ]; then
        echo "No app yet. Build one with: python3 packaging/build_macos.py" >&2
        exit 1
    fi
    exec "$app/Contents/MacOS/TV Cast" "$@"
fi
package=$(ls -t dist/tvcast_*_amd64.deb 2>/dev/null | head -n 1)
if [ -z "$package" ]; then
    echo "No package yet. Build one with: python3 packaging/build_deb.py" >&2
    exit 1
fi
# Unpack only when the package has changed
if [ ! -e build/release/.ready ] || [ "$package" -nt build/release/.ready ]; then
    echo "Unpacking $package"
    rm -rf build/release
    mkdir -p build/release
    dpkg-deb -x "$package" build/release
    touch build/release/.ready
fi
exec build/release/usr/lib/tvcast/python/bin/python3 -I -B -m tvcast "$@"
