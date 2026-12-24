#!/usr/bin/env python3
"""Builds pesh.exe for x64 and x86 into bin/ with mingw-w64, checks that both load on Windows 7, and runs the host-side
unit test.

  python3 -I build.py                     build bin/x64/pesh.exe and bin/x86/pesh.exe
  python3 -I build.py --test              also build and run tests/link_test.cpp with the host's c++, and test pecheck.py
  python3 -I build.py --out DIR           build into DIR/x64, DIR/x86 instead of bin/
  python3 -I build.py --fetch-toolchain   first download llvm-mingw (msvcrt) into the cache (macOS, Linux x86-64)
  python3 -I build.py --toolchain DIR     use the mingw-w64 or llvm-mingw in DIR (DIR/bin/<triple>-g++)

pesh must run on Windows 7 and WinPE 3.x, which have no Universal CRT (ucrtbase.dll, api-ms-win-crt-*.dll): it must be
built by a toolchain that targets msvcrt.dll. Debian/Ubuntu's g++-mingw-w64 does (the GitHub release is built with it);
Homebrew's mingw-w64 and llvm-mingw's macOS builds target the UCRT. build.py takes the first msvcrt toolchain of:
--toolchain, the llvm-mingw in the cache (--cache, default ~/.cache/vm-serial-shell), <triple>-g++ on PATH. It
refuses a UCRT one. --fetch-toolchain puts llvm-mingw into the cache: on macOS its macOS compiler with the target
libraries of its msvcrt release (the libraries are the same files on every host), both pinned by SHA-256.

The binaries are static: no DLLs besides Windows' own (kernel32, advapi32, setupapi, msvcrt). pecheck.py then checks
every import against the exports of Windows 7 SP1 (win7/*.txt)."""
import argparse, hashlib, os, pathlib, platform, shutil, subprocess, sys, tarfile, tempfile, urllib.request

HERE = pathlib.Path(__file__).resolve().parent
SOURCES = ['main.cpp', 'frame.cpp', 'link.cpp', 'operations.cpp', 'ports.cpp', 'winutil.cpp']
# _WIN32_WINNT 0x0601: the headers declare nothing newer than Windows 7, so a newer API is a compile error
FLAGS = ['-std=c++20', '-O2', '-s', '-static', '-Wall', '-Wextra', '-mwindows', '-D_WIN32_WINNT=0x0601', '-DWINVER=0x0601']
LIBS = ['-lsetupapi']
TARGETS = {'x64': 'x86_64-w64-mingw32', 'x86': 'i686-w64-mingw32'}

LLVM_MINGW = '20261215'  # https://github.com/mstorsjo/llvm-mingw/releases; SHA-256 as GitHub lists them for the assets
LLVM_MINGW_ASSETS = {
    'msvcrt-linux': ('llvm-mingw-20261215-msvcrt-ubuntu-22.04-x86_64.tar.xz', '3977993456c53a4347f444c103d84db2dc05a83e358c3a30816601ed1ad6a9a7'),
    'macos': ('llvm-mingw-20261215-ucrt-macos-universal.tar.xz', 'b4351e7d29b9b0a706802a29e9006b0c617e06608d8d781d521d463c783bf46c'),
}
TARGET_DIRS = ('x86_64-w64-mingw32', 'i686-w64-mingw32', 'generic-w64-mingw32')  # what the msvcrt release gives


def run(cmd, **kw):
    print('+', ' '.join(str(c) for c in cmd), flush=True)
    return subprocess.run(cmd, check=True, **kw)


def default_cache():
    return pathlib.Path(os.environ.get('XDG_CACHE_HOME') or pathlib.Path.home() / '.cache') / 'vm-serial-shell'


def crt_of(cxx):
    """'msvcrt', 'ucrt', or None if cxx doesn't work"""
    try:
        out = subprocess.run([cxx, '-dM', '-E', '-x', 'c++', '-include', '_mingw.h', os.devnull],
                             capture_output=True, text=True, timeout=60)
    except OSError:
        return None
    if out.returncode:
        return None
    return 'ucrt' if '#define _UCRT' in out.stdout else 'msvcrt'


def candidates(triple, toolchain, cache):
    if toolchain:
        yield toolchain / 'bin' / f'{triple}-g++'
        return
    yield cache / f'llvm-mingw-{LLVM_MINGW}-msvcrt' / 'bin' / f'{triple}-g++'
    if path := shutil.which(f'{triple}-g++'):
        yield pathlib.Path(path)


def compiler(triple, toolchain, cache):
    refused = []
    for cxx in candidates(triple, toolchain, cache):
        crt = crt_of(cxx) if cxx.exists() else None
        if crt == 'msvcrt':
            return cxx
        if crt:
            refused.append(f'{cxx} targets the {crt.upper()}')
    msg = f'no {triple} compiler that targets msvcrt.dll found'
    if refused:
        msg += ' (' + '; '.join(refused) + ': its binaries do not start on Windows 7 or WinPE 3.x)'
    sys.exit(msg + f'.\nRun build.py --fetch-toolchain once (downloads llvm-mingw {LLVM_MINGW}, about 210 MB, into '
             f'{cache}), or pass --toolchain DIR of an msvcrt mingw-w64 (Debian/Ubuntu: apt install g++-mingw-w64).')


def download(asset, folder):
    name, digest = LLVM_MINGW_ASSETS[asset]
    path = folder / name
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        url = f'https://github.com/mstorsjo/llvm-mingw/releases/download/{LLVM_MINGW}/{name}'
        print(f'downloading {url}')
        request = urllib.request.Request(url, headers={'User-Agent': 'vm-serial-shell-build'})
        with urllib.request.urlopen(request, timeout=600) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != digest:
            sys.exit(f'{name}: SHA-256 mismatch (expected {digest})')
        path.write_bytes(data)
    return path


def extract(archive, dest, keep):
    """the members for which keep(path inside the toolchain) is true, without the archive's top folder"""
    with tarfile.open(archive) as tar:
        members = []
        for m in tar.getmembers():
            inner = m.name.partition('/')[2]
            if inner and keep(inner):
                m.name = inner
                members.append(m)
        tar.extractall(dest, members=members, filter='data')


def fetch_toolchain(cache):
    dest = cache / f'llvm-mingw-{LLVM_MINGW}-msvcrt'
    if dest.exists():
        print(f'{dest} exists')
        return
    host = platform.system(), platform.machine()
    if host[0] == 'Darwin':
        host_asset = 'macos'
    elif host == ('Linux', 'x86_64'):
        host_asset = None  # the msvcrt release itself
    else:
        sys.exit(f'--fetch-toolchain knows no llvm-mingw for {host[0]} {host[1]}: install an msvcrt mingw-w64 and use --toolchain')
    cache.mkdir(parents=True, exist_ok=True)
    msvcrt = download('msvcrt-linux', cache)
    host_archive = download(host_asset, cache) if host_asset else None
    work = pathlib.Path(tempfile.mkdtemp(dir=cache, prefix='.toolchain-'))
    try:
        is_target = lambda p: p.split('/')[0].endswith('-w64-mingw32')  # also aarch64/armv7: not needed
        if host_archive:
            extract(host_archive, work, lambda p: not is_target(p))
            extract(msvcrt, work, lambda p: p.split('/')[0] in TARGET_DIRS)
        else:
            extract(msvcrt, work, lambda p: not is_target(p) or p.split('/')[0] in TARGET_DIRS)
        for triple in TARGETS.values():
            if crt_of(work / 'bin' / f'{triple}-g++') != 'msvcrt':
                sys.exit(f'the assembled toolchain in {work} does not compile for {triple} with msvcrt')
        work.rename(dest)
    finally:
        if work.exists():
            shutil.rmtree(work)
    for name, _ in LLVM_MINGW_ASSETS.values():
        (cache / name).unlink(missing_ok=True)
    print(f'toolchain: {dest}')


def pecheck(*files, **kw):
    return subprocess.run([sys.executable, '-I', HERE / 'pecheck.py', *files], **kw)


def test_pecheck(cxx, work):
    """pecheck.py must refuse an API that Windows 7 lacks"""
    src = work / 'win8.cpp'
    src.write_text('#include <windows.h>\nint main() { FILETIME t; GetSystemTimePreciseAsFileTime(&t); return t.dwLowDateTime & 1; }\n')
    exe = work / 'win8.exe'
    run([cxx, '-O1', '-D_WIN32_WINNT=0x0602', '-o', exe, src])
    check = pecheck(exe, capture_output=True, text=True)
    if check.returncode != 1 or 'GetSystemTimePreciseAsFileTime: not exported' not in check.stdout:
        sys.exit('pecheck.py did not refuse a binary that imports GetSystemTimePreciseAsFileTime (Windows 8):\n' + check.stdout + check.stderr)
    print('pecheck.py refuses an import from Windows 8: ok')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--test', action='store_true', help='build and run the host-side unit test too, and test pecheck.py')
    p.add_argument('--out', type=pathlib.Path, default=HERE / 'bin')
    p.add_argument('--arch', choices=sorted(TARGETS), action='append', help='only this architecture (repeatable)')
    p.add_argument('--toolchain', type=pathlib.Path, help='root of an msvcrt mingw-w64 or llvm-mingw')
    p.add_argument('--cache', type=pathlib.Path, default=default_cache(), help='where --fetch-toolchain puts llvm-mingw')
    p.add_argument('--fetch-toolchain', action='store_true', help=f'download llvm-mingw {LLVM_MINGW} (msvcrt) into the cache first')
    a = p.parse_args()
    cache = a.cache.expanduser().resolve()

    if a.fetch_toolchain:
        fetch_toolchain(cache)

    if a.test:
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            sys.exit('no host C++ compiler for the test')
        exe = HERE / 'tests' / 'link_test'
        run([cxx, '-std=c++20', '-O1', '-Wall', '-Wextra', '-I', HERE / 'src', '-o', exe,
             HERE / 'tests' / 'link_test.cpp', HERE / 'src' / 'frame.cpp', HERE / 'src' / 'link.cpp'])
        run([exe])
        exe.unlink()

    built = []
    for arch in a.arch or sorted(TARGETS):
        cxx = compiler(TARGETS[arch], a.toolchain, cache)
        out = a.out / arch / 'pesh.exe'
        out.parent.mkdir(parents=True, exist_ok=True)
        run([cxx, *FLAGS, '-o', out, *(HERE / 'src' / s for s in SOURCES), *LIBS])
        print(f'{out}  {out.stat().st_size} bytes  sha256 {hashlib.sha256(out.read_bytes()).hexdigest()}')
        built.append(out)
        if a.test:
            with tempfile.TemporaryDirectory() as work:
                test_pecheck(cxx, pathlib.Path(work))
    if pecheck(*built).returncode:
        sys.exit('a binary would not start on Windows 7 (see above)')


if __name__ == '__main__':
    main()
