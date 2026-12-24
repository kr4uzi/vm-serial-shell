"""The wire protocol shared with the guest (guest/src/protocol.hpp, frame.cpp); described in references/protocol.md.

A frame on the wire is  0x00 COBS(type u8 | seq u8 | payload | CRC-32 u32 LE of type..payload) 0x00.
COBS removes every 0x00 from the frame, so 0x00 always marks a boundary: after a lost or corrupted byte one frame
fails its CRC and the receiver is back in step at the next 0x00."""
import struct
import zlib

VERSION = 2

# link frames: not sequenced, never acknowledged
HELLO, HELLO_ACK, ACK, PING, PONG, READY = 1, 2, 3, 4, 5, 6
# messages: sequenced per direction, stop-and-wait, acknowledged by ACK
EXEC, GET, PUT, DATA, END, CANCEL, OUTPUT, SIZE, RESULT = (ord(c) for c in 'XGPDECOSR')

NAMES = {HELLO: 'HELLO', HELLO_ACK: 'HELLO_ACK', ACK: 'ACK', PING: 'PING', PONG: 'PONG', READY: 'READY',
         EXEC: 'EXEC', GET: 'GET',
         PUT: 'PUT', DATA: 'DATA', END: 'END', CANCEL: 'CANCEL', OUTPUT: 'OUTPUT', SIZE: 'SIZE', RESULT: 'RESULT'}

MAX_ENCODED = 70000          # a longer frame is garbage
MAX_DATA = 64 * 1024         # data bytes per frame the host may send (the guest accepts up to MAX_ENCODED)

ERROR_CANCELLED = 1223       # RESULT of a cancelled operation
ERROR_CRC = 23               # RESULT of an upload whose size or CRC did not match
ERROR_BUSY = 170


def is_message(frame_type):
    return frame_type >= 0x41


def crc32(data, crc=0):
    return zlib.crc32(data, crc) & 0xFFFFFFFF


def u32(value):
    return struct.pack('<I', value)


def u64(value):
    return struct.pack('<Q', value)


def cobs_encode(data):
    out = bytearray(b'\x01')
    code_at, code = 0, 1
    for b in data:
        if b:
            out.append(b)
            code += 1
            if code < 0xFF:
                continue
        out[code_at] = code       # a zero, or a full block of 254 non-zero bytes
        code_at = len(out)
        out.append(1)
        code = 1
    out[code_at] = code
    return bytes(out)


def cobs_decode(encoded):
    out = bytearray()
    i, n = 0, len(encoded)
    while i < n:
        code = encoded[i]
        i += 1
        if code == 0 or i + code - 1 > n:
            raise ValueError('bad COBS block')
        out += encoded[i:i + code - 1]
        i += code - 1
        if code < 0xFF and i < n:
            out.append(0)
    return bytes(out)


def encode_frame(frame_type, seq, payload=b''):
    raw = bytes((frame_type, seq & 0xFF)) + payload
    return b'\x00' + cobs_encode(raw + u32(crc32(raw))) + b'\x00'


def decode_frame(encoded):
    """(type, seq, payload) of the bytes between two delimiters, or None if they are no valid frame."""
    try:
        raw = cobs_decode(encoded)
    except ValueError:
        return None
    if len(raw) < 6 or struct.unpack('<I', raw[-4:])[0] != crc32(raw[:-4]):
        return None
    return raw[0], raw[1], raw[2:-4]


class FrameDecoder:
    """Splits a byte stream into frames; drops what fails its CRC (counted in .dropped)."""

    def __init__(self):
        self.buffer = bytearray()
        self.discarding = False
        self.dropped = 0

    def feed(self, data):
        frames = []
        start = 0
        while True:
            end = data.find(b'\x00', start)
            piece = data[start:] if end < 0 else data[start:end]
            if not self.discarding:
                self.buffer += piece
                if len(self.buffer) > MAX_ENCODED:   # no delimiter for too long: skip to the next one
                    self.buffer.clear()
                    self.discarding = True
                    self.dropped += 1
            if end < 0:
                return frames
            if not self.discarding and self.buffer:
                frame = decode_frame(bytes(self.buffer))
                if frame is None:
                    self.dropped += 1
                else:
                    frames.append(frame)
            self.buffer.clear()
            self.discarding = False
            start = end + 1


def parse_info(text):
    """The "key=value" lines of a HELLO_ACK as a dict."""
    info = {}
    for line in text.decode('utf-8', 'replace').splitlines():
        key, sep, value = line.partition('=')
        if sep:
            info[key.strip()] = value.strip()
    return info
