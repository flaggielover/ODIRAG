#!/usr/bin/env bash
# Install the two font families the whitepaper uses (both SIL Open Font License).
#   Inter          - Debian/Ubuntu package `fonts-inter` (apt-get install fonts-inter)
#   JetBrains Mono - pinned GitHub release v2.304, verified by sha256
set -euo pipefail
# The diagram and chart scripts measure text with these exact files, so a system-wide
# "Inter" from another source is not enough.
for w in Regular Medium SemiBold Bold; do
  if [ ! -f "/usr/share/fonts/opentype/inter/Inter-$w.otf" ]; then
    echo "Inter-$w.otf not found: install it with 'apt-get install fonts-inter'." >&2
    exit 1
  fi
done
# diagrams/lib.py measures monospace text with this exact file, so check the file itself.
if [ -f "$HOME/.local/share/fonts/JetBrainsMono-Regular.ttf" ]; then
  echo "JetBrains Mono already installed"; exit 0
fi
tmp=$(mktemp -d)
curl -sSL -o "$tmp/jbm.zip" https://github.com/JetBrains/JetBrainsMono/releases/download/v2.304/JetBrainsMono-2.304.zip
echo "6f6376c6ed2960ea8a963cd7387ec9d76e3f629125bc33d1fdcd7eb7012f7bbf  $tmp/jbm.zip" | sha256sum -c -
unzip -q "$tmp/jbm.zip" -d "$tmp/jbm"
mkdir -p "$HOME/.local/share/fonts"
cp "$tmp"/jbm/fonts/ttf/JetBrainsMono-{Regular,Medium,SemiBold,Bold}.ttf "$HOME/.local/share/fonts/"
fc-cache -f >/dev/null
echo "JetBrains Mono installed"
