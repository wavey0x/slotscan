#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  echo "usage: scripts/update-reth.sh vX.Y.Z" >&2
}

[[ $# -eq 1 ]] || { usage; exit 2; }

reth_tag="$1"
[[ "$reth_tag" =~ ^v([0-9]+)\.([0-9]+)\.([0-9]+)$ ]] || {
  echo "Reth version must be a stable tag such as v2.12.1" >&2
  exit 2
}

reth_version="${reth_tag#v}"
slotscan_version="${reth_version}-slotscan.1"
repo_url="https://github.com/paradigmxyz/reth"
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
crate="$root/reth-slotscan"
lockfile="$crate/Cargo.lock"

tag_refs="$(git ls-remote --tags "$repo_url" \
  "refs/tags/${reth_tag}" "refs/tags/${reth_tag}^{}")"
reth_commit="$(awk -v ref="refs/tags/${reth_tag}^{}" '$2 == ref { print $1 }' <<<"$tag_refs")"
if [[ -z "$reth_commit" ]]; then
  reth_commit="$(awk -v ref="refs/tags/${reth_tag}" '$2 == ref { print $1 }' <<<"$tag_refs")"
fi
[[ "$reth_commit" =~ ^[0-9a-f]{40}$ ]] || {
  echo "official Reth tag ${reth_tag} was not found" >&2
  exit 1
}

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
upstream_manifest="$tmp/reth-Cargo.toml"
curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
  "https://raw.githubusercontent.com/paradigmxyz/reth/${reth_commit}/Cargo.toml" \
  --output "$upstream_manifest"

rust_version="$(sed -nE 's/^[[:space:]]*rust-version[[:space:]]*=[[:space:]]*"([^"]+)".*/\1/p' \
  "$upstream_manifest" | head -n1)"
[[ "$rust_version" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || {
  echo "could not read Reth's minimum Rust version at ${reth_commit}" >&2
  exit 1
}
if [[ "$rust_version" =~ ^[0-9]+\.[0-9]+$ ]]; then
  rust_channel="${rust_version}.0"
else
  rust_channel="$rust_version"
fi

upstream_lock="$tmp/reth-Cargo.lock"
curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
  "https://raw.githubusercontent.com/paradigmxyz/reth/${reth_commit}/Cargo.lock" \
  --output "$upstream_lock"

python3 - "$crate" "$reth_commit" "$slotscan_version" "$rust_version" "$rust_channel" "$upstream_lock" <<'PY'
import json
from pathlib import Path
import re
import subprocess
import sys

directory, revision, version, rust_version, channel, upstream_lock = sys.argv[1:]
crate = Path(directory)
manifest = crate / "Cargo.toml"
toolchain = crate / "rust-toolchain.toml"
repo = "https://github.com/paradigmxyz/reth"
registry = "registry+https://github.com/rust-lang/crates.io-index"


def replace_once(text, pattern, replacement, name):
    updated, count = re.subn(pattern, replacement, text, flags=re.MULTILINE)
    if count != 1:
        raise SystemExit(f"expected exactly one {name} declaration")
    return updated


# Reth vendors jsonrpsee. Its server types must come from the same commit.
git_crates = {
    "jsonrpsee", "reth-ethereum", "reth-ethereum-cli", "reth-node-core",
    "reth-node-version-build", "reth-rpc-eth-api",
}
registry_crates = (
    "alloy-consensus", "alloy-primitives", "alloy-rpc-types-trace", "evm2", "evm2-inspectors",
)
text = replace_once(
    manifest.read_text(), r'^version = "[^"]+"$', f'version = "{version}"', "package version",
)
text = replace_once(text, r'^rust-version = "[^"]+"$', f'rust-version = "{rust_version}"', "Rust version")
git_pattern = (
    rf'^(?P<name>jsonrpsee|reth-[a-z-]+) = \{{ git = "{re.escape(repo)}", '
    r'rev = "(?P<revision>[0-9a-f]{40})"'
)
matches = list(re.finditer(git_pattern, text, re.MULTILINE))
if len(matches) != len(git_crates) or {m["name"] for m in matches} != git_crates:
    raise SystemExit("unexpected Reth or jsonrpsee dependency set")
old_revisions = {m["revision"] for m in matches}
if len(old_revisions) != 1:
    raise SystemExit("Reth and jsonrpsee dependencies must start at one revision")
text = re.sub(git_pattern, lambda m: m[0].replace(m["revision"], revision), text, flags=re.MULTILINE)

# Pin shared types to the exact versions in the upstream release.
lock = Path(upstream_lock).read_text()
pins = {}
for name in registry_crates:
    versions = re.findall(
        rf'^\[\[package\]\]\nname = "{re.escape(name)}"\nversion = "([^"]+)"\n'
        rf'source = "{re.escape(registry)}"$',
        lock, re.MULTILINE,
    )
    if len(versions) != 1 or not re.fullmatch(r"\d+\.\d+\.\d+(?:[+-][0-9A-Za-z.-]+)?", versions[0]):
        raise SystemExit(f"expected one exact registry version for {name} in Reth's lockfile")
    pins[name] = versions[0]
    pattern = rf'^({re.escape(name)} = (?:\{{ version = )?")=[^"]+(".*)$'
    text = replace_once(text, pattern, lambda m: f"{m[1]}={pins[name]}{m[2]}", name)

toolchain_text = replace_once(
    toolchain.read_text(), r'^channel = "[^"]+"$', f'channel = "{channel}"', "Rust channel",
)
manifest.write_text(text)
toolchain.write_text(toolchain_text)

# Starting from the old lock can mix incompatible Alloy releases. Seed new
# revisions with Reth's entire graph, then let Cargo add the downstream node.
command = ["cargo", "metadata", "--format-version", "1", "--features", "production"]
if old_revisions == {revision}:
    command.append("--locked")
else:
    (crate / "Cargo.lock").write_text(lock)
metadata = json.loads(subprocess.check_output(command, cwd=crate))
packages = {p["id"]: p for p in metadata["packages"]}
root_id = metadata["resolve"]["root"]
root = packages[root_id]
if root["name"] != "reth-slotscan" or root["version"] != version:
    raise SystemExit("Cargo metadata contains the wrong SlotScan version")
node = next(n for n in metadata["resolve"]["nodes"] if n["id"] == root_id)
direct = {packages[i]["name"]: packages[i] for i in node["dependencies"]}
if direct["reth-ethereum"]["version"] != version.split("-")[0]:
    raise SystemExit("Cargo metadata contains the wrong Reth version")
for name in git_crates:
    if direct[name]["source"] != f"git+{repo}?rev={revision}#{revision}":
        raise SystemExit(f"Cargo did not resolve {name} at the exact Reth commit")
for name, expected in pins.items():
    dep = direct[name]
    if dep["source"] != registry or dep["version"] != expected:
        raise SystemExit(f"Cargo did not resolve {name} at Reth's locked version {expected}")
PY

[[ -s "$lockfile" ]] || { echo "Cargo.lock was not generated" >&2; exit 1; }
echo "prepared SlotScan Reth ${slotscan_version} at Reth commit ${reth_commit}"
