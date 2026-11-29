#!/bin/bash -eu
# Runs in the builder, in the repository root. The shipped runtime and the draft-gate test world (tests/gates_support.py, which builds
# an inventory in memory) go on PYTHONPATH, so the bundled target runs the code that ships.
export PYTHONPATH="$PWD/skills/one-man-band/scripts:$PWD/tests"
compile_python_fuzzer .clusterfuzzlite/fuzz_gates.py
