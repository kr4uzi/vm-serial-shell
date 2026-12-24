#!/usr/bin/env python3
"""Builds pesh.exe for x64 and x86 into bin/ with mingw-w64, and runs the host-side unit test.

  python3 -I build.py            build bin/x64/pesh.exe and bin/x86/pesh.exe
  python3 -I build.py --test     also build and run tests/link_test.cpp with the host's c++
  python3 -I build.py --out DIR  build into DIR/x64, DIR/x86 instead of bin/

Needs x86_64-w64-mingw32-g++ and i686-w64-mingw32-g++ (macOS: brew install mingw-w64; Debian/Ubuntu: apt install
g++-mingw-w64). The binaries are static: no DLLs besides Windows' own."""
import argparse, hashlib, pathlib, shutil, subprocess, sys

HERE = pathlib.Path(__file__).resolve().parent
SOURCES = ['main.cpp', 'frame.cpp', 'link.cpp', 'operations.cpp', 'ports.cpp', 'winutil.cpp']
FLAGS = ['-std=c++20', '-O2', '-s', '-static', '-Wall', '-Wextra', '-mwindows']
TARGETS = {'x64': 'x86_64-w64-mingw32-g++', 'x86': 'i686-w64-mingw32-g++'}


def run(cmd):
    print('+', ' '.join(str(c) for c in cmd))
    subprocess.run(cmd, check=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--test', action='store_true', help='build and run the host-side unit test too')
    p.add_argument('--out', type=pathlib.Path, default=HERE / 'bin')
    p.add_argument('--arch', choices=sorted(TARGETS), action='append', help='only this architecture (repeatable)')
    a = p.parse_args()

    if a.test:
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            sys.exit('no host C++ compiler for the test')
        exe = HERE / 'tests' / 'link_test'
        run([cxx, '-std=c++20', '-O1', '-Wall', '-Wextra', '-I', HERE / 'src', '-o', exe,
             HERE / 'tests' / 'link_test.cpp', HERE / 'src' / 'frame.cpp', HERE / 'src' / 'link.cpp'])
        run([exe])
        exe.unlink()

    for arch in a.arch or sorted(TARGETS):
        cxx = TARGETS[arch]
        if not shutil.which(cxx):
            sys.exit(f'{cxx} not found (mingw-w64)')
        out = a.out / arch / 'pesh.exe'
        out.parent.mkdir(parents=True, exist_ok=True)
        run([cxx, *FLAGS, '-o', out, *(HERE / 'src' / s for s in SOURCES)])
        print(f'{out}  {out.stat().st_size} bytes  sha256 {hashlib.sha256(out.read_bytes()).hexdigest()}')


if __name__ == '__main__':
    main()
