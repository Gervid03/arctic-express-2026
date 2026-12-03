#!/usr/bin/env bash
# Pull the full LLM-ready docs of CREEM and Keenable into vendor-docs/ (gitignored), for agents to grep.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p vendor-docs
get() { curl -fsSL -m 60 "$1" -o "vendor-docs/$2" && echo "ok   $2 ($(wc -c < "vendor-docs/$2") bytes)" || echo "FAIL $1"; }
get https://docs.creem.io/llms.txt        creem-llms.txt
get https://docs.creem.io/llms-full.txt   creem-llms-full.txt
get https://www.creem.io/SKILL.md         creem-SKILL.md
get https://docs.keenable.ai/llms.txt      keenable-llms.txt
get https://docs.keenable.ai/llms-full.txt keenable-llms-full.txt
echo "Any docs page: append .md to its URL for raw markdown (both sites)."
