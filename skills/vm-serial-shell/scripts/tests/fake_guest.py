"""A stand-in for pesh.exe in the host tests: the same link rules as guest/src/link.cpp, with a toy command set and
files in a dict, behind a relay that can drop and corrupt bytes like an overflowing emulated serial port."""
import random
import socket
import struct
import threading
import time

from vmshlib import protocol as P


class FakeGuest(threading.Thread):
    """Commands: "echo TEXT", "exit N", "sleep S", "spew N" (N bytes of output)."""
    RESEND = 0.05
    GIVE_UP = 3.0

    def __init__(self, sock, oemcp='850'):
        super().__init__(daemon=True)
        self.sock = sock
        self.oemcp = oemcp
        self.files = {}
        self.decoder = P.FrameDecoder()
        self.session = None
        self.tx_seq = self.rx_next = 0
        self.queue = []
        self.in_flight = False
        self.sent_at = self.first_sent = 0.0
        self.op = None
        self.resets = 0
        self.chunk = 4096
        self.resent_this = False
        self.stop = False
        self.last_heard = 0.0
        self.last_ready = 0.0
        self.ready_every = 0.2

    def write(self, frame_type, seq, payload=b''):
        try:
            self.sock.sendall(P.encode_frame(frame_type, seq, payload))
        except OSError:
            self.stop = True

    def result(self, code):
        self.queue.append((P.RESULT, P.u32(code)))

    def reset(self):
        self.resets += 1
        self.op = None

    def handle(self, frame_type, seq, payload):
        if frame_type == P.HELLO:
            nonce = payload[:4]
            if self.session != nonce:
                self.reset()
                self.session = nonce
                self.tx_seq = self.rx_next = 0
                self.queue.clear()
                self.in_flight = False
            info = f'proto={P.VERSION}\nversion=fake\narch=x64\nport=COM1\noemcp={self.oemcp}\ncomputer=FAKE\n'
            self.write(P.HELLO_ACK, 0, nonce + info.encode())
        elif frame_type == P.PING:
            self.write(P.PONG, seq, payload)
        elif frame_type == P.ACK:
            if self.in_flight and seq == self.tx_seq:
                self.in_flight = False
                if not self.resent_this:
                    self.chunk = min(self.chunk + 256, 4096)
                self.queue.pop(0)
                self.tx_seq = (self.tx_seq + 1) & 0xFF
        elif P.is_message(frame_type) and self.session is not None:
            if seq == self.rx_next:
                self.write(P.ACK, seq)
                self.rx_next = (self.rx_next + 1) & 0xFF
                self.deliver(frame_type, payload)
            elif seq == (self.rx_next - 1) & 0xFF:
                self.write(P.ACK, seq)

    def deliver(self, frame_type, payload):
        if frame_type == P.CANCEL:
            if self.op:
                self.op = None
                self.result(P.ERROR_CANCELLED)
        elif frame_type == P.EXEC:
            word, _, arg = payload.decode('utf-8').partition(' ')
            if word == 'echo':
                self.queue.append((P.OUTPUT, arg.encode('cp850') + b'\r\n'))
                self.result(0)
            elif word == 'exit':
                self.result(int(arg))
            elif word == 'sleep':
                self.op = ('sleep', time.monotonic() + float(arg))
            elif word == 'spew':
                self.op = ('spew', int(arg))
            else:
                self.queue.append((P.OUTPUT, b"'%s' is not recognized\r\n" % word.encode()))
                self.result(1)
        elif frame_type == P.GET:
            path = payload.decode('utf-8')
            if path not in self.files:
                self.result(2)
                return
            data = self.files[path]
            self.queue.append((P.SIZE, P.u64(len(data))))
            self.op = ('get', data, 0)
        elif frame_type == P.PUT:
            size = struct.unpack('<Q', payload[:8])[0]
            path = payload[8:].decode('utf-8')
            if path.startswith('Z:'):
                self.result(3)
                return
            self.op = ('put', path, size, bytearray())
        elif frame_type == P.DATA and self.op and self.op[0] == 'put':
            self.op[3].extend(payload)
        elif frame_type == P.END and self.op and self.op[0] == 'put':
            _, path, size, data = self.op
            self.op = None
            if len(data) == size and struct.unpack('<I', payload)[0] == P.crc32(bytes(data)):
                self.files[path] = bytes(data)
                self.result(0)
            else:
                self.result(P.ERROR_CRC)

    def step(self):
        if self.queue or not self.op:
            return
        kind = self.op[0]
        if kind == 'sleep' and time.monotonic() >= self.op[1]:
            self.op = None
            self.result(0)
        elif kind == 'spew':
            n = min(self.op[1], self.chunk)
            self.queue.append((P.OUTPUT, bytes(48 + i % 10 for i in range(n))))
            left = self.op[1] - n
            self.op = ('spew', left) if left else None
            if not left:
                self.result(0)
        elif kind == 'get':
            _, data, at = self.op
            if at < len(data):
                self.queue.append((P.DATA, data[at:at + self.chunk]))
                self.op = ('get', data, at + self.chunk)
            else:
                self.op = None
                self.queue.append((P.END, P.u32(P.crc32(data))))
                self.result(0)

    def tick(self):
        now = time.monotonic()
        if not self.queue and now - self.last_heard >= self.ready_every and now - self.last_ready >= self.ready_every:
            self.write(P.READY, 0, f'proto={P.VERSION}\nversion=fake\n'.encode())
            self.last_ready = now
        if self.session is None or not self.queue:
            return
        if not self.in_flight:
            self.write(self.queue[0][0], self.tx_seq, self.queue[0][1])
            self.in_flight = True
            self.resent_this = False
            self.sent_at = self.first_sent = now
        elif now - self.sent_at >= self.RESEND:
            if now - self.first_sent >= self.GIVE_UP:
                self.reset()
                self.queue.clear()
                self.in_flight = False
                self.session = None
                return
            self.write(self.queue[0][0], self.tx_seq, self.queue[0][1])
            self.sent_at = now
            self.resent_this = True
            self.chunk = max(self.chunk // 2, 256)

    def run(self):
        self.sock.settimeout(0.005)
        while not self.stop:
            try:
                data = self.sock.recv(65536)
                if not data:
                    return
                for frame in self.decoder.feed(data):
                    self.last_heard = time.monotonic()
                    self.handle(*frame)
            except socket.timeout:
                pass
            except OSError:
                return
            self.step()
            self.tick()


class LossyRelay(threading.Thread):
    """Copies bytes from a to b, dropping or flipping each byte with the given probabilities."""

    def __init__(self, a, b, drop=0.0, flip=0.0, seed=1):
        super().__init__(daemon=True)
        self.a, self.b = a, b
        self.drop, self.flip = drop, flip
        self.rng = random.Random(seed)
        self.damaged = 0
        self.sent = 0

    def run(self):
        while True:
            try:
                data = self.a.recv(4096)
            except OSError:
                return
            if not data:
                try:
                    self.b.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                return
            out = bytearray()
            for byte in data:
                r = self.rng.random()
                if r < self.drop:
                    self.damaged += 1
                    continue
                if r < self.drop + self.flip:
                    self.damaged += 1
                    byte ^= 1 << self.rng.randrange(8)
                out.append(byte)
            self.sent += len(out)
            try:
                self.b.sendall(out)
            except OSError:
                return


def connected_pair(drop=0.0, flip=0.0, seed=1):
    """(host socket, guest, relays): the host talks to a FakeGuest through two lossy relays."""
    host, host_side = socket.socketpair()
    guest_side, guest_sock = socket.socketpair()
    up = LossyRelay(host_side, guest_side, drop, flip, seed)
    down = LossyRelay(guest_side, host_side, drop, flip, seed + 1)
    guest = FakeGuest(guest_sock)
    for t in (up, down, guest):
        t.start()
    return host, guest, (up, down)
