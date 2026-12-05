#!/usr/bin/env bash
# Usage: build-native-release.sh REPO_WORKTREE COMMIT OUT_DIR
# Use a clean local x86-64 Linux worktree with both submodules initialized and
# an unused output directory. Requires system Docker and the October 30 builder
# image on bump-ai. Only use source reviewed for execution in this builder.
# Cargo fetch and vcpkg configure may fetch locked inputs. Compilation runs
# offline. No EQEmu executable is invoked. Intermediate files are disposable.
set -euo pipefail
[[ $# == 3 ]] || { echo 'expected REPO_WORKTREE COMMIT OUT_DIR' >&2; exit 2; }
repo=$(realpath "$1")
commit=$(git -C "$repo" rev-parse --verify "$2^{commit}")
[[ $(git -C "$repo" rev-parse HEAD) == "$commit" ]]
[[ -z $(git -C "$repo" status --porcelain --ignore-submodules=none) ]]
modules=$(git -C "$repo" submodule status --recursive)
[[ -n $modules ]] && ! grep -q '^[^ ]' <<<"$modules" || exit 2
mkdir -p "$(dirname "$3")"
mkdir "$3"
out=$(realpath "$3")
scratch=$(mktemp -d "$out/intermediate.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
image=sha256:dc2003a3fb395b63706f6dd975cb29e94c18fccf04784b4c47dab00d913f1894
mkdir -p "$scratch"/{build,vcpkg,cargo,actor-target,cache,ccache}
git clone --quiet --local --no-checkout "$repo/submodules/vcpkg" "$scratch/vcpkg"
git -C "$scratch/vcpkg" checkout --quiet --detach "$(git -C "$repo" rev-parse HEAD:submodules/vcpkg)"
# Reuse vcpkg packages produced during commissioning when available.
if docker inspect eqemu-staging-build-bf50825 >/dev/null 2>&1; then
  docker export eqemu-staging-build-bf50825 | tar -x -C "$scratch/cache" --strip-components=3 home/eqemu/.cache/vcpkg
fi
mkdir -p "$repo/build"
run=(docker run --rm --pull never --cpus 16 --memory 24g --memory-swap 24g --pids-limit 512
  --user "$(id -u):$(id -g)" --workdir /home/eqemu/code
  -v "$repo:/home/eqemu/code:ro" -v "$scratch/build:/home/eqemu/code/build"
  -v "$scratch/vcpkg:/home/eqemu/code/submodules/vcpkg" -v "$scratch/cache:/home/eqemu/.cache"
  -v "$scratch/cargo:/home/eqemu/.cargo" -v "$scratch/actor-target:/home/eqemu/actor-target"
  -v "$scratch/ccache:/home/eqemu/.ccache"
  -e CCACHE_DIR=/home/eqemu/.ccache -e CARGO_TARGET_DIR=/home/eqemu/actor-target
  -e VCPKG_MAX_CONCURRENCY=4 -e CMAKE_BUILD_PARALLEL_LEVEL=4 -e RUSTUP_TOOLCHAIN=1.99.0
  --entrypoint /bin/bash)
perl_core=/opt/eqemu-perl/lib/5.32.1/x86_64-linux-thread-multi/CORE
flags=(-G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo -DEQEMU_BUILD_LOGIN=ON
  -DEQEMU_BUILD_TESTS=OFF -DEQEMU_BUILD_CLIENT_FILES=OFF -DEQEMU_BUILD_PERL=ON
  -DEQEMU_BUILD_LUA=ON -DCMAKE_CXX_COMPILER_LAUNCHER=ccache
  -DPERL_EXECUTABLE=/opt/eqemu-perl/bin/perl "-DPERL_LIBRARY=$perl_core/libperl.so"
  "-DPERL_INCLUDE_PATH=$perl_core")
"${run[@]}" "$image" -ec 'cargo fetch --locked --manifest-path rust/actors/Cargo.toml
cmake -S . -B build "$@"' _ "${flags[@]}"
names=(world zone loginserver shared_memory)
"${run[@]}" --network none "$image" -ec 'cmake --build build --parallel 12 --target "$@"' _ "${names[@]}"
mkdir "$out/bin"
for name in "${names[@]}"; do cp "$scratch/build/bin/$name" "$out/bin/"; done
python3 - "$out" "$commit" "$image" "$modules" "${flags[@]}" <<'PY'
import hashlib, json, pathlib, sys
out = pathlib.Path(sys.argv[1])
hashes = {}
for binary in sorted((out / "bin").iterdir()):
    with binary.open("rb") as stream:
        hashes[binary.name] = hashlib.file_digest(stream, "sha256").hexdigest()
manifest = dict(source_commit=sys.argv[2], builder_image_id=sys.argv[3],
                binary_sha256=hashes, submodules=sys.argv[4].splitlines(),
                build_location="bump-ai bounded Docker builder", tests_compiled=False,
                rust_toolchain="1.99.0", build_flags=sys.argv[5:])
(out / "release-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
PY
