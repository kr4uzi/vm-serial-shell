"""Check the release ZIP and its relationship to both marketplaces, without a VM or network."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import zipfile

REPO = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def check(root):
    plugin = read(root / 'plugin.json')
    entry, = read(REPO / '.agents/plugins/marketplace.json')['plugins']
    assert entry['source']['source'] == 'local'
    assert read(REPO / entry['source']['path'] / 'plugin.json') == plugin
    assert entry['name'] == plugin['name']

    claude = REPO / '.claude-plugin'
    listing, = read(claude / 'marketplace.json')['plugins']
    for manifest in (listing, read(claude / 'plugin.json')):
        assert manifest['name'] == plugin['name']
        assert manifest['version'] == plugin['version'], 'Bump all plugin versions together'

    skill = root / 'skills' / plugin['name']
    assert (skill / 'SKILL.md').is_file()
    assert (skill / 'agents/openai.yaml').is_file()
    subprocess.run([sys.executable, '-I', skill / 'scripts/vmsh.py', '--help'],
                   cwd=root, stdout=subprocess.DEVNULL, check=True)

    # The ZIP ships only the portable manifest. Also check the normalized and legacy layouts.
    version = runpy.run_path(str(skill / 'guest/fetch.py'))['plugin_version']
    manifest = root / 'plugin.json'
    assert version() == plugin['version']
    for directory in ('.codex-plugin', '.claude-plugin'):
        (root / directory).mkdir()
        manifest = manifest.rename(root / directory / 'plugin.json')
        assert version() == plugin['version']
    manifest.unlink()
    assert version() is None  # standalone skill
    (root / 'plugin.json').write_text('{"name":"another-plugin","version":"9.0.0"}')
    assert version() is None


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='plugin test ') as directory:
        with zipfile.ZipFile(sys.argv[1]) as archive:
            archive.extractall(directory)
        check(Path(directory))
