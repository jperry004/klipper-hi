#!/bin/sh
# Make klipper-hi-package.tar.gz on a PC (not on the Hi):
#   pip install ziglang
#   sh install/make_package.sh [OUTPUT.tar.gz]
# c_helper.so is built for ARM Cortex-A7 (Allwinner T113) and glibc 2.29.
# The Hi's float ABI is not known, so both are built; install.sh keeps the
# one that loads. config/ is included if the repo has it.
# SCREEN=helix.tar.gz puts HelixScreen in it (install/get_screen.sh gets it).
set -eu
REPO=$(cd "$(dirname "$0")/.." && pwd)
OUT=${1:-klipper-hi-package.tar.gz}
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
PKG=$TMP/klipper-hi-package
mkdir -p "$PKG/lib"
cp -R "$REPO/klipper" "$PKG/klipper"
cp "$REPO/LICENSE" "$PKG/"
cp -R "$REPO/install" "$PKG/tools"
if [ -f "$REPO/config/printer.cfg" ]; then
    cp -R "$REPO/config" "$PKG/config"
else
    echo "NOTE: no config/printer.cfg: package can only run the connect test"
fi
if [ -n "${SCREEN:-}" ]; then
    mkdir "$PKG/screen"
    tar -xzf "$SCREEN" -C "$PKG/screen"
else
    echo "NOTE: no SCREEN: Creality's screen stays, without live values"
fi
# Klipper shows this as its version (Fluidd too)
(cd "$REPO" && git describe --tags --always --dirty 2>/dev/null || echo '?') \
    > "$PKG/klipper/klippy/.version"
find "$PKG" \( -name '*.so' -o -name '*.o' -o -name '*.pyc' \
    -o -name __pycache__ \) -exec rm -rf {} +
# The source list is Klipper's own
SOURCES=$(cd "$REPO/klipper/klippy/chelper" && python3 -c \
    "import ast; t = ast.parse(open('__init__.py').read())
print(' '.join(next(ast.literal_eval(n.value) for n in t.body
      if isinstance(n, ast.Assign) and n.targets[0].id == 'SOURCE_FILES')))")
for abi in softfp:gnueabi hardfp:gnueabihf; do
    (cd "$REPO/klipper/klippy/chelper" && python3 -m ziglang cc \
        -target "arm-linux-${abi#*:}.2.29" -mcpu=cortex_a7 -O2 -shared -fPIC \
        -fno-sanitize=undefined -Wno-unknown-attributes -s \
        -o "$PKG/lib/c_helper-${abi%:*}.so" $SOURCES -lm -lpthread)
done
tar -czf "$OUT" -C "$TMP" klipper-hi-package
echo "Wrote $OUT"
