"""Offline wheel integration check. Run with a builder containing pip, setuptools and wheel."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / 'README.md').read_text().splitlines()[0].split()[-1][1:]


def check(tmp, artifact=None):
    src = tmp / 'src'
    src.mkdir()
    for name in ['providers', 'static', 'bench_corpora']:
        shutil.copytree(ROOT / name, src / name, ignore=shutil.ignore_patterns('__pycache__'))
    for path in [*ROOT.glob('*.py'), ROOT / 'LICENSE', ROOT / 'README.md',
                 ROOT / 'setup.cfg', ROOT / 'pyproject.toml']:
        if path.exists():
            shutil.copy(path, src)
    clean_env = {k:v for k,v in os.environ.items() if not k.startswith(('COCKPIT_', 'SPLASH_', 'HERMES_'))}
    env = dict(clean_env, HOME=str(tmp), PYTHONPATH='', COCKPIT_READ_ONLY='1',
               COCKPIT_DATA_DIR=str(tmp / 'db'), SPLASH_UPSTREAM='http://127.0.0.1:1',
               PIP_NO_INDEX='1', PIP_DISABLE_PIP_VERSION_CHECK='1')

    def run(*args):
        subprocess.run(args, cwd=tmp, env=env, check=True, timeout=90)

    if artifact is None:
        run(sys.executable, '-m', 'pip', 'wheel', '--no-build-isolation', '--no-deps', './src')
        wheel = tmp / f'inference_cockpit-{VERSION}-py3-none-any.whl'
    else:
        wheel = artifact.resolve(strict=True)
    with ZipFile(wheel) as archive:
        for path in src.rglob('*'):
            if path.is_file() and path.suffix in {'.py', '.html', '.css', '.js', '.txt'}:
                name = 'inference_cockpit/' + path.relative_to(src).as_posix()
                assert archive.read(name) == path.read_bytes(), name
        for name in archive.namelist():
            assert name.startswith(('inference_cockpit/', f'inference_cockpit-{VERSION}.dist-info/')), name
    run(sys.executable, '-m', 'venv', 'clean')
    bin_dir = tmp / 'clean' / 'bin'
    py = bin_dir / 'python'
    run(py, '-m', 'pip', 'install', '--no-deps', str(wheel))
    run(py, '-I', '-c', 'from inference_cockpit import bench_engine as b; '
        'assert all(b._load_bench_corpus(p) for p in b.BENCHMARK_CONTEXT_PROFILES)')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    env['DASHBOARD_PORT'] = str(port)
    base = f'http://127.0.0.1:{port}'
    proc = subprocess.Popen([bin_dir / 'inference-cockpit'], cwd=tmp, env=env)
    try:
        for _ in range(100):
            assert proc.poll() is None, 'installed dashboard exited early'
            try:
                with urlopen(base + '/', timeout=2) as response:
                    page = response.read().decode()
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError('dashboard never became ready')
        assert 'v' + VERSION in page and 'g-menu' in page and 'const readOnly = true' in page
        with urlopen(base + '/api/settings', timeout=2) as response:
            assert json.load(response)['upstream'] == env['SPLASH_UPSTREAM']
        with urlopen(base + '/api/data', timeout=8) as response:
            snapshot = json.load(response)
            assert snapshot['capabilities'] == ['inventory'] and not snapshot['ready'], snapshot
        with urlopen(base + '/api/system-memory', timeout=5) as response:
            assert json.load(response)['scope'] == 'dashboard host'
        assert 'id="g-memory"' in page and 'const memoryPanel' in page
        assert '__GRAPHITE-LEGACY_CSS__' not in page
        print('PASS:', wheel.name, 'isolated install, corpora, dashboard and settings')
    finally:
        proc.terminate()
        proc.wait(timeout=5)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder:
        check(Path(folder), Path(sys.argv[1]) if len(sys.argv) > 1 else None)
