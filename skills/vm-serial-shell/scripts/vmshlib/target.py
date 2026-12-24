"""Where a VM's serial port is: a Unix socket, a TCP port, or found from a VM name.

TARGET forms:
  /path/to/com1.sock       a Unix socket (Parallels --socket, QEMU -chardev socket,path=...,server=on)
  unix:PATH                the same, for a relative path without a slash
  tcp:HOST:PORT            a TCP socket (QEMU -serial tcp:...,server=on)
  NAME                     a Parallels VM (prlctl list -i NAME: its serial device with a socket), or a running QEMU
                           started with -name NAME (its -serial options, in order: COM1, COM2, ...)"""
import os
import re
import shlex
import shutil
import socket
import subprocess
import time

from .errors import NoGuest, VmshError


def resolve(target, com=1):
    """('unix', path) or ('tcp', (host, port)) for TARGET; com picks the VM's 1st, 2nd, ... serial port."""
    if target.startswith('tcp:'):
        host, _, port = target[4:].rpartition(':')
        return 'tcp', (host or 'localhost', int(port))
    if target.startswith('unix:'):
        return 'unix', target[5:]
    if '/' in target or os.path.exists(target):
        return 'unix', target
    found = parallels_port(target, com) or qemu_port(target, com)
    if not found:
        raise VmshError(f'{target!r} is no socket path, and no Parallels VM or running QEMU (-name) with a socket on '
                        f'serial port {com} was found')
    return found


# ---- Parallels ----
def parallels_port(name, com):
    prlctl = shutil.which('prlctl')
    if not prlctl:
        return None
    r = subprocess.run([prlctl, 'list', '-i', name], capture_output=True, text=True)
    if r.returncode:
        return None
    path = parse_prlctl(r.stdout, com)
    return ('unix', path) if path else None


def parse_prlctl(text, com):
    """The socket path of serial<com-1> in `prlctl list -i` output, e.g.
    "  serial0 (+) socket='/Users/me/vm/com1.sock' mode=server"."""
    for index, path in re.findall(r"^\s*serial(\d+) \([+-]\) socket='([^']*)'", text, re.M):
        if int(index) == com - 1:
            return path
    return None


# ---- QEMU ----
def qemu_port(name, com):
    try:
        ps = subprocess.run(['ps', '-A', '-ww', '-o', 'pid=,args='], capture_output=True, text=True).stdout
    except OSError:
        return None
    for line in ps.splitlines():
        pid, _, args = line.strip().partition(' ')
        if 'qemu-system' not in args:
            continue
        try:
            argv = shlex.split(args)
        except ValueError:
            argv = args.split()
        if qemu_name(argv) != name:
            continue
        found = parse_qemu_serial(argv, com)
        if found and found[0] == 'unix' and not os.path.isabs(found[1]):
            cwd = process_cwd(pid)
            if cwd:
                found = ('unix', os.path.join(cwd, found[1]))
        if found:
            return found
    return None


def qemu_name(argv):
    for i, arg in enumerate(argv[:-1]):
        if arg == '-name':
            parts = argv[i + 1].split(',')
            for part in parts:
                if part.startswith('guest='):
                    return part[6:]
            return parts[0]
    return None


def _options(text):
    opts = {}
    for item in text.split(','):
        key, _, value = item.partition('=')
        opts[key] = value
    return opts


def parse_qemu_serial(argv, com):
    """('unix', path) or ('tcp', (host, port)) of the com-th serial port in a QEMU command line."""
    chardevs, serials = {}, []
    for i, arg in enumerate(argv[:-1]):
        value = argv[i + 1]
        if arg == '-chardev':
            backend, _, rest = value.partition(',')
            opts = _options(rest)
            chardevs[opts.get('id')] = (backend, opts)
        elif arg == '-serial':
            serials.append(value)
        elif arg == '-device' and value.split(',')[0] == 'isa-serial':
            serials.append('chardev:' + _options(value.partition(',')[2]).get('chardev', ''))
    if len(serials) < com:
        return None
    spec = serials[com - 1]
    if spec.startswith('chardev:'):
        backend, opts = chardevs.get(spec[8:], (None, {}))
        if backend != 'socket':
            return None
        if opts.get('path'):
            return 'unix', opts['path']
        if opts.get('port'):
            return 'tcp', (opts.get('host') or 'localhost', int(opts['port']))
        return None
    if spec.startswith('unix:'):
        return 'unix', spec[5:].split(',')[0]
    if spec.startswith('tcp:'):
        host, _, port = spec[4:].split(',')[0].rpartition(':')
        return 'tcp', (host or 'localhost', int(port))
    return None


def process_cwd(pid):
    try:
        return os.readlink(f'/proc/{pid}/cwd')
    except OSError:
        pass
    if shutil.which('lsof'):
        out = subprocess.run(['lsof', '-a', '-p', str(pid), '-d', 'cwd', '-Fn'], capture_output=True, text=True).stdout
        for line in out.splitlines():
            if line.startswith('n'):
                return line[1:]
    return None


# ---- connecting ----
def connect(spec, deadline):
    """A connected socket; retries until deadline (the VM may not have created its socket yet)."""
    kind, address = spec
    last = None
    while True:
        family = socket.AF_UNIX if kind == 'unix' else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.connect(address)
            return sock
        except OSError as e:
            sock.close()
            last = e
        if time.monotonic() >= deadline:
            where = address if kind == 'unix' else '%s:%d' % address
            raise NoGuest(f'cannot connect to {where}: {last} (is the VM running with this serial port?)')
        time.sleep(0.5)
