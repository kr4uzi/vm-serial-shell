"""The host's end of the link: handshake, acknowledged messages in order, keepalive.

Stop-and-wait in both directions: at most one message frame is in flight, because the emulated serial port has no
flow control and drops what overflows. A frame is resent after the retransmission timeout, estimated from the round
trips of frames that were not resent (Jacobson/Karn, as TCP) and doubled on every resend: a slow port (QEMU feeds a
guest about 10-15 KB/s) needs much longer for a 4 KB frame than a fixed timeout would allow."""
import collections
import os
import select
import struct
import time

from . import protocol as P
from .errors import LinkLost, NoGuest, OperationTimeout, ProtocolMismatch


class Link:
    INITIAL_RTO = 1.0   # retransmission timeout before the first measurement, seconds
    MIN_RTO = 0.2
    MAX_RTO = 10.0
    PING_AFTER = 5.0    # ping the guest when it has been silent this long
    DEAD_AFTER = 60.0   # the guest is gone when it has been silent this long (it answers pings at once)
    HELLO_EVERY = 1.0
    MAX_CHUNK = 4096    # data bytes per frame: halved on every resend, +MIN_CHUNK per clean frame
    MIN_CHUNK = 256

    def __init__(self, sock, trace=None):
        self.sock = sock
        self.trace = trace          # a callable for debug lines, or None
        self.decoder = P.FrameDecoder()
        self.inbox = collections.deque()
        self.info = None
        self.ready = None           # the info of the last READY the guest sent
        self.nonce = None
        self.tx_seq = 0
        self.rx_next = 0
        self.awaiting = None        # the seq of the message frame in flight
        self.acked = False
        self.last_heard = time.monotonic()
        self.last_ping = 0.0
        self.stats = collections.Counter()
        self.max_chunk = self.MAX_CHUNK
        self.chunk = self.MAX_CHUNK     # data bytes for the next message: smaller while frames get lost
        self.base_rto = self.INITIAL_RTO   # from the measurements
        self.rto = self.INITIAL_RTO        # base_rto, doubled per resend of the current frame
        self.srtt = None
        self.rttvar = 0.0

    # ---- bytes ----
    def _write(self, data):
        try:
            self.sock.sendall(data)
        except OSError as e:
            raise LinkLost(f'serial connection: {e}') from None

    def _transmit(self, frame_type, seq, payload=b''):
        if self.trace:
            self.trace(f'> {P.NAMES.get(frame_type, frame_type)} seq={seq} {len(payload)} bytes')
        self._write(P.encode_frame(frame_type, seq, payload))

    def _pump(self, timeout):
        """Reads what arrives within timeout seconds and handles the frames in it."""
        try:
            ready = select.select([self.sock], [], [], max(0.0, timeout))[0]
            if not ready:
                return
            data = self.sock.recv(65536)
        except OSError as e:
            raise LinkLost(f'serial connection: {e}') from None
        if not data:
            raise LinkLost('the serial connection closed (the VM stopped, or another client took the socket)')
        for frame in self.decoder.feed(data):
            self._handle(*frame)

    def _handle(self, frame_type, seq, payload):
        self.last_heard = time.monotonic()
        if self.trace:
            self.trace(f'< {P.NAMES.get(frame_type, frame_type)} seq={seq} {len(payload)} bytes')
        if frame_type == P.ACK:
            if self.awaiting is not None and seq == self.awaiting:
                self.acked = True
        elif frame_type == P.READY:
            self.ready = P.parse_info(payload)
        elif frame_type == P.HELLO_ACK:
            if self.nonce is not None and payload[:4] == P.u32(self.nonce):
                self.info = P.parse_info(payload[4:])
        elif P.is_message(frame_type) and self.info is not None:
            if seq == self.rx_next:
                self._transmit(P.ACK, seq)
                self.rx_next = (self.rx_next + 1) & 0xFF
                self.inbox.append((frame_type, payload))
            elif seq == (self.rx_next - 1) & 0xFF:
                self._transmit(P.ACK, seq)   # our ACK got lost and the guest sent the frame again
                self.stats['duplicates'] += 1
        # PONG: last_heard is all it is for

    def _keepalive(self, now):
        if now - self.last_heard > self.DEAD_AFTER:
            raise LinkLost(f'the guest stopped answering ({self.DEAD_AFTER:.0f} s without a frame)')
        if now - self.last_heard > self.PING_AFTER and now - self.last_ping > self.PING_AFTER:
            self.last_ping = now
            self._transmit(P.PING, 0, b'')

    # ---- session ----
    def wait_ready(self, deadline):
        """Listens, sending nothing, until pesh says READY (it does every 2 s while nobody talks to it). Until pesh
        runs, the port may be the console of the firmware or a boot loader, which would take bytes as keystrokes."""
        while self.ready is None:
            now = time.monotonic()
            if now >= deadline:
                raise NoGuest('no READY from pesh (it sends one every 2 s while idle)')
            self._pump(min(0.5, deadline - now))
        return self.ready

    def handshake(self, deadline):
        """Starts a session (a new nonce): the guest aborts whatever an earlier client left running and answers with
        its info. Raises NoGuest if nothing answers before deadline (a time.monotonic() value)."""
        self.nonce = struct.unpack('<I', os.urandom(4))[0] or 1
        self.info = None
        self.tx_seq = self.rx_next = 0
        self.awaiting = None
        self.inbox.clear()
        hello = P.u32(self.nonce) + f'proto={P.VERSION}\nclient=vmsh\n'.encode()
        next_hello = 0.0
        while self.info is None:
            now = time.monotonic()
            if now >= deadline:
                raise NoGuest('pesh did not answer. Is the VM running, pesh started in it, and nobody else '
                              'connected to the port? (A guest with an older pesh, protocol 1, does not answer.)')
            if now >= next_hello:
                self._transmit(P.HELLO, 0, hello)   # the same nonce each time: a resend is not a new session
                next_hello = now + self.HELLO_EVERY
            self._pump(min(0.2, deadline - now))
        self.last_heard = time.monotonic()
        proto = self.info.get('proto', '?')
        if proto != str(P.VERSION):
            raise ProtocolMismatch(f'the guest speaks protocol {proto}, this vmsh protocol {P.VERSION}: '
                            'put the pesh.exe from this skill into the guest')
        return self.info

    @property
    def consistent(self):
        """False after a send was interrupted: then only a new handshake puts both ends in step again."""
        return self.awaiting is None

    # ---- messages ----
    def _measured(self, rtt):
        if self.srtt is None:
            self.srtt, self.rttvar = rtt, rtt / 2
        else:
            self.rttvar = 0.75 * self.rttvar + 0.25 * abs(self.srtt - rtt)
            self.srtt = 0.875 * self.srtt + 0.125 * rtt
        self.base_rto = min(max(self.srtt + max(4 * self.rttvar, 0.01), self.MIN_RTO), self.MAX_RTO)

    def send(self, frame_type, payload, deadline=None):
        """Sends one message and waits for its ACK, resending it after each retransmission timeout."""
        seq = self.tx_seq
        self.awaiting, self.acked = seq, False
        self._transmit(frame_type, seq, payload)
        first = sent = time.monotonic()
        resent = False
        while not self.acked:
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                raise OperationTimeout('timed out')
            self._keepalive(now)
            if now - sent >= self.rto:
                self.stats['resent'] += 1
                self._transmit(frame_type, seq, payload)
                sent = now
                resent = True
                self.chunk = max(self.chunk // 2, self.MIN_CHUNK)
                self.rto = min(self.rto * 2, self.MAX_RTO)
            wait = self.rto - (now - sent)
            if deadline is not None:
                wait = min(wait, deadline - now)
            self._pump(wait)
        self.awaiting = None
        self.tx_seq = (seq + 1) & 0xFF
        if not resent:   # Karn: only a frame sent once tells the round trip
            self.chunk = min(self.chunk + self.MIN_CHUNK, self.max_chunk)
            self._measured(time.monotonic() - first)
        self.rto = self.base_rto   # the backoff was for that frame only: losses are handled by smaller frames

    def receive(self, deadline=None):
        """The next message from the guest: (type, payload)."""
        while not self.inbox:
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                raise OperationTimeout('timed out')
            self._keepalive(now)
            wait = 0.5 if deadline is None else min(0.5, deadline - now)
            self._pump(wait)
        return self.inbox.popleft()

    def poll(self):
        """A message that has already arrived, or None; does not wait."""
        if not self.inbox:
            self._pump(0)
        return self.inbox.popleft() if self.inbox else None

    def summary(self):
        guest = self.info.get('link', '') if self.info else ''
        return (f'host: resent={self.stats["resent"]} duplicates={self.stats["duplicates"]} '
                f'dropped={self.decoder.dropped} rto={self.rto:.2f}s chunk={self.chunk}; guest at handshake: {guest}')
