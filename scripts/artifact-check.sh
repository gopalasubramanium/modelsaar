#!/usr/bin/env sh
# Release artifacts, exactly as the release workflow builds them: sdist + wheel, metadata check, then a
# FRESH install of each artifact (no source tree on the path) and the shipped entry points on top of it.
#   wheel venv : modelsaar --version, the 0.2 entry-point check (init, serve, endpoints, CLIs), simulated eval
#   sdist venv : install from the source distribution, modelsaar --version, packaged data files present
# Simulated models only; nothing is published. Usage: scripts/artifact-check.sh [dist-dir]   (repository root)
set -eu
PY="${PYTHON:-python3}"
ROOT="$(pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
DIST="${1:-$WORK/dist}"
WANT="$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)"
if [ ! -d "$DIST" ] || [ -z "$(ls "$DIST" 2>/dev/null)" ]; then
  "$PY" -m venv "$WORK/build" && "$WORK/build/bin/pip" -q install build twine >/dev/null
  "$WORK/build/bin/python" -m build -q -o "$DIST" . >/dev/null
  "$WORK/build/bin/twine" check "$DIST"/* | sed 's/\x1b\[[0-9;]*m//g'
fi
DIST="$(cd "$DIST" && pwd -P)"   # absolute: the installs below run from another directory
WHL="$(ls "$DIST"/modelsaar-"$WANT"-*.whl)"; SDIST="$(ls "$DIST"/modelsaar-"$WANT".tar.gz)"
echo "artifacts: $(basename "$WHL") $(sha256sum "$WHL" | cut -c1-16)…  $(basename "$SDIST") $(sha256sum "$SDIST" | cut -c1-16)…"
cd "$WORK"   # away from the source tree: only the installed package can be imported
echo "== wheel: fresh install"
"$PY" -m venv "$WORK/whl" && "$WORK/whl/bin/pip" -q install "$WHL" >/dev/null
V="$("$WORK/whl/bin/modelsaar" --version)"; echo "$V"; [ "$V" = "modelsaar $WANT" ]
"$WORK/whl/bin/python" -c "import modelsaar, pathlib; p = pathlib.Path(modelsaar.__file__).resolve(); assert 'site-packages' in str(p), p; print('imported from', p.parent)"
PATH="$WORK/whl/bin:$PATH" "$WORK/whl/bin/python" "$ROOT/scripts/roadmap_entrypoints_check.py" | tail -4
"$WORK/whl/bin/modelsaar" eval --mode simulated --limit 12 --out "$WORK/eval.json" >/dev/null 2>&1 && echo "simulated eval: ok"
echo "== sdist: fresh install"
"$PY" -m venv "$WORK/sd" && "$WORK/sd/bin/pip" -q install "$SDIST" >/dev/null
V="$("$WORK/sd/bin/modelsaar" --version)"; echo "$V"; [ "$V" = "modelsaar $WANT" ]
"$WORK/sd/bin/python" -c "
from modelsaar.catalogue import load_catalogue
from modelsaar.evaluation.harness import load_tasks
import modelsaar, pathlib
assert all((pathlib.Path(modelsaar.__file__).parent / 'static' / f).is_file() for f in ('status.html', 'console.html', 'console.css', 'console.js'))
print('catalogue entries:', len(load_catalogue()), ' eval tasks:', len(load_tasks()), ' status page: present')"
echo "artifact-check: PASS"
