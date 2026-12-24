"""The host side against a fake guest, on a clean and on a lossy line."""
import io
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fake_guest import connected_pair  # noqa: E402
from vmshlib import operations  # noqa: E402
from vmshlib import protocol as P  # noqa: E402
from vmshlib.errors import NoGuest, OperationTimeout, RemoteError  # noqa: E402
from vmshlib.link import Link  # noqa: E402


class FastLink(Link):
    INITIAL_RTO = 0.05
    MIN_RTO = 0.02
    MAX_RTO = 0.5
    HELLO_EVERY = 0.1


def soon(seconds=20):
    return time.monotonic() + seconds


class Text(io.StringIO):
    """A text stream with a .buffer, like sys.stdout."""

    def __init__(self):
        super().__init__()
        self.buffer = io.BytesIO()


class LinkTests(unittest.TestCase):
    drop = flip = 0.0
    transfer_size = 150_000
    transfer_time = 60      # a deadline, not a speed test: generous, so a loaded machine doesn't fail it

    def setUp(self):
        self.sock, self.guest, self.relays = connected_pair(self.drop, self.flip)
        self.link = FastLink(self.sock)
        self.link.handshake(soon())
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.guest.stop = True
        self.guest.join(2)
        self.sock.close()
        self.guest.sock.close()
        for relay in self.relays:
            relay.a.close()
            relay.b.close()
        self.tmp.cleanup()

    def run_command(self, command, **kw):
        out = Text()
        code = operations.run_command(self.link, command, soon(), out=out, **kw)
        return code, out.getvalue()

    def test_info(self):
        self.assertEqual(self.link.info['proto'], str(P.VERSION))
        self.assertEqual(self.link.info['oemcp'], '850')

    def test_commands(self):
        self.assertEqual(self.run_command('echo grüße'), (0, 'grüße\r\n'))   # decoded with the guest's code page
        self.assertEqual(self.run_command('exit 7'), (7, ''))
        code, out = self.run_command('spew 100000')
        self.assertEqual((code, len(out)), (0, 100000))
        self.assertEqual(self.run_command('nonsense')[0], 1)

    def test_many_commands(self):   # the 8-bit sequence numbers wrap around
        for i in range(300):
            self.assertEqual(self.run_command(f'echo {i}'), (0, f'{i}\r\n'))

    def test_transfers(self):
        data = os.urandom(self.transfer_size)
        local = os.path.join(self.tmp.name, 'up.bin')
        back = os.path.join(self.tmp.name, 'down.bin')
        with open(local, 'wb') as f:
            f.write(data)
        self.assertEqual(operations.put_file(self.link, local, r'X:\f.bin', soon(self.transfer_time)), len(data))
        self.assertEqual(self.guest.files[r'X:\f.bin'], data)
        self.assertEqual(operations.get_file(self.link, r'X:\f.bin', back, soon(self.transfer_time)), len(data))
        with open(back, 'rb') as f:
            self.assertEqual(f.read(), data)
        self.assertFalse(os.path.exists(back + '.vmsh-part'))

    def test_empty_file(self):
        local = os.path.join(self.tmp.name, 'empty')
        open(local, 'wb').close()
        self.assertEqual(operations.put_file(self.link, local, r'X:\empty', soon()), 0)
        self.assertEqual(operations.get_file(self.link, r'X:\empty', local + '2', soon()), 0)

    def test_transfer_errors(self):
        local = os.path.join(self.tmp.name, 'x')
        with self.assertRaises(RemoteError) as e:
            operations.get_file(self.link, r'X:\missing', local, soon())
        self.assertEqual(e.exception.code, 2)
        self.assertFalse(os.path.exists(local) or os.path.exists(local + '.vmsh-part'))
        with open(local, 'wb') as f:
            f.write(b'x' * 20000)
        with self.assertRaises(RemoteError) as e:
            operations.put_file(self.link, local, r'Z:\nope', soon())
        self.assertEqual(e.exception.code, 3)
        # the link is still in step afterwards
        self.assertEqual(self.run_command('echo after'), (0, 'after\r\n'))

    def test_timeout_cancels(self):
        with self.assertRaises(OperationTimeout):
            operations.run_command(self.link, 'sleep 30', time.monotonic() + 0.5, out=Text())
        self.assertIsNone(self.guest.op)
        self.assertEqual(self.run_command('echo next'), (0, 'next\r\n'))

    def test_new_session_aborts(self):
        self.link.send(P.EXEC, b'sleep 30', soon())
        resets = self.guest.resets
        self.link.handshake(soon())          # a second client, or vmsh started again
        self.assertEqual(self.guest.resets, resets + 1)
        self.assertIsNone(self.guest.op)
        self.assertEqual(self.run_command('echo fresh'), (0, 'fresh\r\n'))


class LossyLinkTests(LinkTests):
    """The same, with one byte in 2000 lost and one in 2000 corrupted, in both directions: a 4 KB frame rarely gets
    through whole, so this also tests that frames get smaller."""
    drop = 0.0005
    flip = 0.0005
    # about a quarter of the small frames get lost, and each loss waits out a retransmission timeout: 150 KB took
    # 56-114 s per test here. 40 KB still needs many resends and shrunk frames, in a fraction of the time.
    transfer_size = 40_000
    transfer_time = 120

    def test_lossy_line_was_lossy(self):
        self.run_command('spew 50000')
        self.assertGreater(sum(r.damaged for r in self.relays), 0)
        self.assertGreater(self.link.stats['resent'] + self.link.decoder.dropped, 0)


class ReadyTest(unittest.TestCase):
    def test_waits_silently_for_ready(self):
        sock, guest, relays = connected_pair()
        link = FastLink(sock)
        info = link.wait_ready(soon(5))
        self.assertEqual(info['version'], 'fake')
        self.assertEqual(relays[0].sent, 0)   # nothing went to the guest before READY
        link.handshake(soon())
        guest.stop = True
        guest.join(2)
        for s in (sock, guest.sock, relays[0].a, relays[0].b, relays[1].a, relays[1].b):
            s.close()


class NoGuestTest(unittest.TestCase):
    def test_silence(self):
        import socket
        a, b = socket.socketpair()
        with self.assertRaises(NoGuest):
            FastLink(a).handshake(time.monotonic() + 0.5)
        a.close()
        b.close()


if __name__ == '__main__':
    unittest.main()
