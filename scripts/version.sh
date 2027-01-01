#!/usr/bin/env bash
# One version for every part of Claude Lock (computer app, phone app, releases).
#   scripts/version.sh            show it
#   scripts/version.sh 1.3.0      set it everywhere, and copy the shared rules and help into the phone app
set -euo pipefail
cd "$(dirname "$0")/.."
cur=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' claudelock/__init__.py)
if [ $# -eq 0 ]; then echo "$cur"; exit 0; fi
v=$1
[[ $v =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "usage: $0 MAJOR.MINOR.PATCH" >&2; exit 1; }
IFS=. read -r a b c <<< "$v"
code=$((a * 10000 + b * 100 + c))
sed -i "s/^__version__ = \".*\"/__version__ = \"$v\"/" claudelock/__init__.py
sed -i "s/^version = \".*\"/version = \"$v\"/" pyproject.toml
sed -i "s/^version: .*/version: $v+$code/" mobile/pubspec.yaml
cp claudelock/rules.json mobile/assets/rules.json
cp claudelock/help.json mobile/assets/help.json
echo "$cur → $v (phone build $code)"
