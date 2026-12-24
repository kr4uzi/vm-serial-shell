#!/usr/bin/env python3
"""Downloads the prebuilt pesh.exe (x64 and x86) of a GitHub release into bin/, and checks them against the
release's SHA256SUMS.

  python3 -I fetch.py               the release that matches this plugin's version (.claude-plugin/plugin.json),
                                    or the latest release if the version is unknown
  python3 -I fetch.py --tag TAG     a given release, e.g. vm-serial-shell--v1.0.0

The binaries are built by the repository's GitHub Actions workflow from guest/src (see build.py to build them
yourself with mingw-w64 instead)."""
import argparse, hashlib, json, pathlib, sys, urllib.request

HERE = pathlib.Path(__file__).resolve().parent
REPOSITORY = 'kr4uzi/vm-serial-shell'
ASSETS = {'x64': 'pesh-x64.exe', 'x86': 'pesh-x86.exe'}


def plugin_version():
    manifest = HERE.parents[2] / '.claude-plugin' / 'plugin.json'
    try:
        return json.loads(manifest.read_text())['version']
    except (OSError, KeyError, ValueError):
        return None


def get(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'vm-serial-shell-fetch', 'Accept': 'application/octet-stream'})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--tag')
    p.add_argument('--out', type=pathlib.Path, default=HERE / 'bin')
    a = p.parse_args()

    tag = a.tag or (f'vm-serial-shell--v{v}' if (v := plugin_version()) else None)
    base = f'https://github.com/{REPOSITORY}/releases/' + (f'download/{tag}' if tag else 'latest/download')
    sums = {}
    for line in get(f'{base}/SHA256SUMS').decode().splitlines():
        digest, _, name = line.partition('  ')
        sums[name.strip()] = digest.strip()

    for arch, asset in ASSETS.items():
        data = get(f'{base}/{asset}')
        digest = hashlib.sha256(data).hexdigest()
        if sums.get(asset) != digest:
            sys.exit(f'{asset}: checksum mismatch ({digest}, expected {sums.get(asset)})')
        out = a.out / arch / 'pesh.exe'
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        print(f'{out}  {len(data)} bytes  sha256 {digest}')


if __name__ == '__main__':
    main()
