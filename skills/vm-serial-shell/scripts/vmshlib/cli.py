"""vmsh: run commands in a Windows VM and move files in and out, over its emulated serial port (pesh in the guest).

  vmsh.py TARGET [--timeout S] [--] COMMAND...   run a cmd.exe command line, stream its output, exit with its code
  vmsh.py TARGET --wait [--timeout S]            wait until pesh answers (after boot), print the guest's info
  vmsh.py TARGET --get REMOTE LOCAL              copy a file out of the guest (LOCAL '-' = stdout)
  vmsh.py TARGET --put LOCAL REMOTE              copy a file into the guest

TARGET: a socket path, tcp:HOST:PORT, or a VM name (Parallels VM, or QEMU started with -name NAME).

Exit codes: the command's own (0-254; 255 also stands for codes above 255, printed on stderr), 1 a transfer failed
in the guest, 124 timed out (the command was cancelled), 125 no connection / no answer / protocol mismatch,
130 interrupted."""
import argparse
import signal
import sys
import time

from . import operations, target
from .errors import NoGuest, ProtocolMismatch, VmshError
from .link import Link


def parse_args(argv):
    p = argparse.ArgumentParser(prog='vmsh.py', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('target', help='socket path, tcp:HOST:PORT, or VM name')
    p.add_argument('--com', type=int, default=1, help='with a VM name: which serial port (default 1 = COM1)')
    p.add_argument('--timeout', type=float, default=None,
                   help='seconds for the command or transfer (default 120; 0 = none); with --wait: for the wait '
                        '(default 300)')
    p.add_argument('--connect-timeout', type=float, default=15,
                   help='seconds to wait for pesh to answer before a command or transfer (default 15)')
    p.add_argument('--wait', action='store_true', help='wait until pesh answers, reconnecting while the VM boots')
    p.add_argument('--get', nargs=2, metavar=('REMOTE', 'LOCAL'))
    p.add_argument('--put', nargs=2, metavar=('LOCAL', 'REMOTE'))
    p.add_argument('--raw', action='store_true', help='write command output bytes unchanged (no decoding)')
    p.add_argument('--encoding', help="decode command output with this codec (default: the guest's OEM code page)")
    p.add_argument('--chunk', type=int, default=operations.DEFAULT_CHUNK, help='largest upload frame in bytes (default 4096; smaller ones are used while frames get lost)')
    p.add_argument('-v', '--verbose', action='store_true', help='print link statistics on stderr')
    p.add_argument('--trace', action='store_true', help='print every frame on stderr')
    p.add_argument('command', nargs='*', help='the command line; everything after -- is taken as it is')
    rest = []
    if '--' in argv:   # everything after -- is the command, dashes and all
        at = argv.index('--')
        argv, rest = argv[:at], argv[at + 1:]
    a = p.parse_intermixed_args(argv)
    a.command = a.command + rest
    actions = bool(a.get) + bool(a.put) + bool(a.command)
    if actions > 1:
        p.error('give one of COMMAND, --get, --put')
    if not actions and not a.wait:
        p.error('nothing to do: give a COMMAND, --get, --put or --wait')
    return a


def deadline_after(seconds):
    return None if not seconds else time.monotonic() + seconds


def describe(info, seconds=None):
    took = f' after {seconds:.0f} s' if seconds is not None else ''
    pe = ', WinPE' if info.get('winpe') == '1' else ''
    return (f'pesh {info.get("version", "?")} ready{took}: {info.get("computer", "?")} ({info.get("arch", "?")}{pe}), '
            f'{info.get("port", "?")}, OEM code page {info.get("oemcp", "?")}')


def wait_for_guest(name, com, seconds, trace):
    """Finds the port, connects and handshakes until it works or seconds pass; tries again while the VM is not
    there yet and when the connection drops (VM restarting)."""
    start = time.monotonic()
    deadline = start + seconds
    last = None
    while time.monotonic() < deadline:
        try:
            spec = target.resolve(name, com)
        except VmshError as e:   # a VM name that is not running yet
            last = e
            time.sleep(1)
            continue
        try:
            sock = target.connect(spec, min(deadline, time.monotonic() + 5))
        except NoGuest as e:
            last = e
            continue
        link = Link(sock, trace)
        try:
            link.wait_ready(deadline)   # silent until pesh is there: before, the port may be a firmware console
            link.handshake(deadline)
            print(describe(link.info, time.monotonic() - start), file=sys.stderr)
            return link
        except ProtocolMismatch:
            raise
        except VmshError as e:
            last = e
            sock.close()
            time.sleep(1)
    raise NoGuest(f'pesh did not answer within {seconds:.0f} s' + (f': {last}' if last else ''))


def _terminate(signum, frame):
    raise KeyboardInterrupt   # SIGTERM (e.g. a tool's timeout) cancels the guest operation like Ctrl-C does


def main(argv=None):
    a = parse_args(sys.argv[1:] if argv is None else argv)
    signal.signal(signal.SIGTERM, _terminate)
    trace = (lambda line: print(line, file=sys.stderr)) if a.trace else None
    link = None
    try:
        if a.wait:
            link = wait_for_guest(a.target, a.com, a.timeout if a.timeout else 300, trace)
        else:
            spec = target.resolve(a.target, a.com)
            link = Link(target.connect(spec, time.monotonic() + a.connect_timeout), trace)
            link.handshake(time.monotonic() + a.connect_timeout)
        seconds = 120 if a.timeout is None or a.wait else a.timeout
        deadline = deadline_after(seconds)
        if a.get:
            started = time.monotonic()
            n = operations.get_file(link, a.get[0], a.get[1], deadline)
            if a.get[1] != '-':
                print(f'{n} bytes in {time.monotonic() - started:.1f} s', file=sys.stderr)
            return 0
        if a.put:
            started = time.monotonic()
            n = operations.put_file(link, a.put[0], a.put[1], deadline, a.chunk)
            print(f'{n} bytes in {time.monotonic() - started:.1f} s', file=sys.stderr)
            return 0
        if a.command:
            code = operations.run_command(link, ' '.join(a.command), deadline, a.raw, a.encoding)
            if code > 254:
                print(f'vmsh: exit code {code} (0x{code:08X})', file=sys.stderr)
                return 255
            return code
        return 0
    except VmshError as e:
        message = str(e)
        if e.exit_code == 124:
            message = f'no result within {seconds:.0f} s (--timeout); the command was cancelled'
        print(f'vmsh: {message}', file=sys.stderr)
        return e.exit_code
    except KeyboardInterrupt:
        print('vmsh: interrupted; the guest operation was cancelled', file=sys.stderr)
        return 130
    except OSError as e:
        print(f'vmsh: {e}', file=sys.stderr)
        return 125
    finally:
        if link is not None:
            if a.verbose:
                print(f'vmsh: {link.summary()}', file=sys.stderr)
            link.sock.close()
