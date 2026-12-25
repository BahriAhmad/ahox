#!/usr/bin/env bash
# Rakit dist/AHOX.exe (Windows 10/11 64-bit) dari Linux. Butuh: uv, go, 7z, curl.
# Manifest di registry/ ikut dikemas; jalankan ulang setelah menyegel video baru. Kunci privat TIDAK ikut.
set -euo pipefail
cd "$(dirname "$0")"
PY=3.14.7
PY_SHA=d297e5ff019966817ad8502465176139f2d3d840fa4ed84b13bed399a6ab1f15
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/ahox-windows"
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$CACHE" ../dist

[ -f "$CACHE/python.zip" ] || curl -fL "https://www.python.org/ftp/python/$PY/python-$PY-embed-amd64.zip" -o "$CACHE/python.zip"
echo "$PY_SHA  $CACHE/python.zip" | sha256sum -c --quiet
if ! cmp -s requirements.txt "$CACHE/requirements.txt"; then
  rm -rf "$CACHE/site"
  uv pip install -q --target "$CACHE/site" --python-platform x86_64-pc-windows-msvc --python-version 3.14 \
    --only-binary :all: -r requirements.txt
  cp requirements.txt "$CACHE/requirements.txt"
fi

P="$STAGE/files/python"; SITE="$P/Lib/site-packages"
mkdir -p "$SITE" "$STAGE/files/app/registry"
7z x -y -o"$P" "$CACHE/python.zip" >/dev/null
printf 'python314.zip\n.\nLib\\site-packages\n' > "$P/python314._pth"
cp -r "$CACHE/site/." "$SITE/"
mv "$SITE"/imageio_ffmpeg/binaries/ffmpeg-win-*.exe "$P/ffmpeg.exe"
echo "ffmpeg.exe berlisensi GPL v3 (dari paket PyPI imageio-ffmpeg). Kode sumber: https://ffmpeg.org" > "$P/LISENSI-ffmpeg.txt"
rm -rf "$SITE"/{imageio_ffmpeg,share,bin,pydeck/nbextension,pyarrow/include,pyarrow/tests,pandas/tests}
find "$SITE" -name '*.lib' -delete
../.venv/bin/python -m compileall -q -j 0 --invalidation-mode unchecked-hash "$SITE" || true  # buka pertama lebih cepat

cp ../core.py ../app_instan.py serve.py "$STAGE/files/app/"
cp -r ../registry/public_keys.json ../registry/manifests "$STAGE/files/app/registry/"
if find "$STAGE/files" -name '*.private' | grep -q .; then echo "BATAL: kunci privat ikut terkemas" >&2; exit 1; fi

(cd "$STAGE/files" && 7z a -tzip -mx=7 "$STAGE/payload.zip" . >/dev/null)
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -ldflags "-s -w -X main.build=$(date +%Y%m%d-%H%M%S)" -o "$STAGE/launcher.exe" launcher.go
cat "$STAGE/launcher.exe" "$STAGE/payload.zip" > ../dist/AHOX.exe
ls -lh ../dist/AHOX.exe
