"""Bootstrap AMAZONIA from any Python >=3.8, including an unsupported interpreter.

Do not import installed AMAZONIA or scientific tooling: this file must run
before any dependencies exist. Never overwrite the caller's virtualenv.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

SUPPORTED = ((3, 12), (3, 11), (3, 13), (3, 14))
DEFAULT = (3, 12)
PACKAGE = '.[agents]'
CHECK = ('import amazonia; import amazonia.egin_runtime; '
         'import amazonia.core_tools; import paramiko; import keyring')


class BootstrapError(Exception):
    pass


class WheelUnavailable(BootstrapError):
    """A candidate interpreter lacks compatible binary dependencies."""


def version_tag(version):
    return f'{version[0]}.{version[1]}'


def probe(argv, *, runner=subprocess.run):
    """Determine actual interpreter version, not shell/launcher name."""
    try:
        proc = runner([*argv, '-c',
                       'import sys,json;print(json.dumps({"version":list(sys.version_info[:3]),'
                       '"executable":sys.executable}))'],
                      capture_output=True, text=True, timeout=15)
        if proc.returncode:
            return None
        info = json.loads(proc.stdout.strip())
        version = info['version']
        executable = info['executable']
        if (not isinstance(version, list) or len(version) != 3
                or any(type(i) is not int for i in version)
                or not isinstance(executable, str) or not executable):
            return None
        return tuple(version), executable
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None


def commands_for(version, platform=None):
    platform = sys.platform if platform is None else platform
    suffix = version_tag(version)
    if platform == 'win32':
        return [('py', '-' + suffix), ('python',), ('python3',)]
    return [('python' + suffix,), ('python3',), ('python',)]


def installed_versions(*, probe_fn=probe, platform=None):
    found = {}
    for version in SUPPORTED:
        for command in commands_for(version, platform):
            result = probe_fn(command)
            if not result or result[0][:2] != version:
                continue
            found.setdefault(version, result[1])
            break
    result = probe_fn((sys.executable,))
    if result and result[0][:2] in SUPPORTED:
        found.setdefault(result[0][:2], result[1])
    return found


def python_in(env, *, platform=None):
    platform = sys.platform if platform is None else platform
    if platform == 'win32':
        return env / 'Scripts' / 'python.exe'
    return env / 'bin' / 'python'


def cli_in(env, *, platform=None):
    platform = sys.platform if platform is None else platform
    if platform == 'win32':
        return env / 'Scripts' / 'amazonia.exe'
    return env / 'bin' / 'amazonia'


def existing_version(env, *, probe_fn=probe, platform=None):
    if env.is_symlink() or not env.is_dir():
        return None
    exe = python_in(env, platform=platform)
    result = probe_fn((str(exe),)) if exe.is_file() else None
    return result[0][:2] if result and result[0][:2] in SUPPORTED else None


def environment_target(root, version, *, existing=existing_version):
    base = root / '.amazonia-home'
    if base.exists() or base.is_symlink():
        if base.is_symlink():
            raise BootstrapError('Refusing symlinked environment: ' + str(base))
        if existing(base) == version:
            return base
        alternate = root / ('.amazonia-home-py' + str(version[0]) + str(version[1]))
        if alternate.exists() or alternate.is_symlink():
            if alternate.is_symlink() or existing(alternate) != version:
                raise BootstrapError('Existing alternate environment needs manual reconciliation: '
                                     + str(alternate))
        return alternate
    return base


def invoke(argv, *, cwd, runner=subprocess.run, error_type=BootstrapError):
    result = runner([str(x) for x in argv], cwd=str(cwd), check=False)
    if result.returncode:
        raise error_type('Command failed (exit {}) using interpreter {}. '
                         'Inspect the pip output above.'.format(result.returncode, argv[0]))


def select(root, requested=None, *, discover=installed_versions, existing=existing_version):
    available = discover()
    base = root / '.amazonia-home'
    if requested is None:
        if base.is_symlink():
            raise BootstrapError('Refusing symlinked environment: ' + str(base))
        prior = existing(base)
        if prior in SUPPORTED:
            # Preserving a validated existing environment beats creating another.
            return prior, available.get(prior) or str(python_in(base))
    versions = [requested] if requested else list(SUPPORTED)
    for version in versions:
        if version in available:
            return version, available[version]
    return None


def install_python_windows(version, *, runner=subprocess.run):
    manager = shutil.which('py')
    if not manager:
        raise BootstrapError('Python Install Manager unavailable. Install Python {} '
                             'from python.org (or use winget) and rerun.'.format(version_tag(version)))
    print('Installing Python {} using the Windows Python Install Manager...'.format(version_tag(version)),
          flush=True)
    result = runner([manager, 'install', version_tag(version)], check=False)
    if result.returncode:
        raise BootstrapError('Could not install Python {}. Try: '
                             'winget install -e --id Python.Python.{}'.format(
                                 version_tag(version), version_tag(version)))


def run_bootstrap(root, *, requested=None, install_python=False, runner=subprocess.run,
                  discover=installed_versions, existing=existing_version,
                  provision=install_python_windows, dry_run=False):
    root = Path(root).resolve(strict=True)
    if not (root / 'pyproject.toml').is_file():
        raise BootstrapError('Run from the AMAZONIA repository root (missing pyproject.toml)')
    selection = select(root, requested, discover=discover, existing=existing)
    if selection is None:
        if install_python and os.name == 'nt' and not dry_run:
            provision(requested or DEFAULT)
            selection = select(root, requested, discover=discover, existing=existing)
        if selection is None:
            options = ', '.join(version_tag(v) for v in SUPPORTED)
            raise BootstrapError('No supported Python runtime found ({}). On Windows use '
                                 'py install 3.12 or rerun with --install-python. '
                                 'Do not use Python 3.15 for Home agent dependencies.'.format(options))
    primary_version, primary_exe = selection
    available = discover()
    candidates = [selection]
    if requested is None:
        candidates += [(v, available[v]) for v in SUPPORTED
                       if v in available and v != primary_version]
    unavailable = []
    for version, exe in candidates:
        target = environment_target(root, version, existing=existing)
        python = python_in(target)
        cli = cli_in(target)
        print('AMAZONIA Home: Python {} via {}'.format(version_tag(version), exe))
        print('Isolated environment: {}'.format(target))
        if dry_run:
            return {'version': version_tag(version), 'environment': str(target), 'dry_run': True}
        if not target.exists():
            invoke([exe, '-m', 'venv', str(target)], cwd=root, runner=runner)
        if existing(target) != version:
            raise BootstrapError('Environment is incomplete or using an unexpected Python version: '
                                 + str(target) + '. Preserve it and investigate before retrying.')
        # Check precompiled wheels before installing. No native source build is
        # attempted, even if the caller itself runs on Python 3.15.
        invoke([python, '-m', 'pip', 'install', '--upgrade', 'pip'], cwd=root, runner=runner)
        try:
            invoke([python, '-m', 'pip', 'install', '--dry-run', '--only-binary=:all:',
                    '-e', PACKAGE], cwd=root, runner=runner, error_type=WheelUnavailable)
        except WheelUnavailable:
            unavailable.append(version_tag(version))
            if requested:
                raise
            print('No complete binary dependency resolution for Python {}; '
                  'checking other installed interpreters.'.format(version_tag(version)), flush=True)
            continue
        invoke([python, '-m', 'pip', 'install', '--only-binary=:all:', '-e', PACKAGE],
               cwd=root, runner=runner)
        invoke([python, '-m', 'pip', 'check'], cwd=root, runner=runner)
        invoke([python, '-c', CHECK], cwd=root, runner=runner)
        invoke([cli, '--version'], cwd=root, runner=runner)
        print('\nReady. No activation required. Execute:')
        print('  "{}" install'.format(cli))
        print('  "{}" setup'.format(cli))
        print('  "{}" chat'.format(cli))
        return {'version': version_tag(version), 'environment': str(target), 'dry_run': False}
    # An installed newer candidate may have no binary wheels. If the user
    # explicitly allowed Python provisioning, prefer one bounded 3.12
    # installation rather than stopping after the newer candidate fails.
    if (install_python and os.name == 'nt' and requested is None
            and DEFAULT not in available and not dry_run):
        provision(DEFAULT)
        refreshed = discover()
        if DEFAULT not in refreshed:
            raise BootstrapError('Python 3.12 provisioning completed without a usable interpreter')
        return run_bootstrap(root, requested=DEFAULT, install_python=False,
                             runner=runner, discover=discover, existing=existing,
                             provision=provision, dry_run=dry_run)
    raise BootstrapError('None of the installed Python versions ({}) can resolve '
                         'binary agent dependencies. Use --install-python with '
                         'Python Install Manager to add a stable runtime, or '
                         'inspect the package index/network.'.format(', '.join(unavailable)))


def main(argv=None):
    p = argparse.ArgumentParser(description='Select a compatible isolated AMAZONIA Python environment')
    p.add_argument('--python', choices=[version_tag(v) for v in SUPPORTED],
                   help='Force a supported interpreter (default: reuse existing or prefer 3.12)')
    p.add_argument('--install-python', action='store_true',
                   help='On Windows, install Python 3.12 through the Python Install Manager if absent')
    p.add_argument('--dry-run', action='store_true', help='Show interpreter/environment without changes')
    opts = p.parse_args(argv)
    requested = tuple(map(int, opts.python.split('.'))) if opts.python else None
    try:
        run_bootstrap(Path(__file__).resolve().parents[1], requested=requested,
                      install_python=opts.install_python, dry_run=opts.dry_run)
    except BootstrapError as exc:
        print('AMAZONIA installation blocked: {}'.format(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
