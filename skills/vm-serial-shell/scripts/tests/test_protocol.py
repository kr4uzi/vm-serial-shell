import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from vmshlib import protocol as P  # noqa: E402


class ProtocolTest(unittest.TestCase):
    def test_golden_frame(self):
        # the same vector as guest/tests/link_test.cpp: both sides must agree byte for byte
        self.assertEqual(P.encode_frame(P.EXEC, 7, b'echo\x00hi').hex(), '000758076563686f076869e503e52100')
        self.assertEqual(P.crc32(b'123456789'), 0xCBF43926)

    def test_cobs_round_trip(self):
        rng = random.Random(1)
        cases = [b'', b'\x00', b'\x00\x00', b'x' * 253, b'x' * 254, b'x' * 255, b'x' * 508, b'x' * 254 + b'\x00']
        cases += [bytes(rng.choice((0, rng.randrange(256))) for _ in range(rng.randrange(1200))) for _ in range(300)]
        for data in cases:
            encoded = P.cobs_encode(data)
            self.assertNotIn(0, encoded)
            self.assertEqual(P.cobs_decode(encoded), data)

    def test_decoder_resyncs(self):
        good = P.encode_frame(P.OUTPUT, 3, b'hello')
        bad = bytearray(P.encode_frame(P.OUTPUT, 2, b'world'))
        bad[4] ^= 0x40
        lossy = bytearray(P.encode_frame(P.DATA, 1, b'a' * 300))
        del lossy[100]
        d = P.FrameDecoder()
        frames = d.feed(b'\x13\x37garbage' + bytes(bad) + bytes(lossy) + good)
        self.assertEqual(frames, [(P.OUTPUT, 3, b'hello')])
        self.assertEqual(d.dropped, 3)

    def test_decoder_split_feeds(self):
        stream = b''.join(P.encode_frame(P.DATA, i, bytes([i]) * i) for i in range(50))
        d = P.FrameDecoder()
        frames = []
        for i in range(0, len(stream), 7):
            frames += d.feed(stream[i:i + 7])
        self.assertEqual([f[1] for f in frames], list(range(50)))

    def test_decoder_skips_overlong(self):
        d = P.FrameDecoder()
        frames = d.feed(b'\x01' * (P.MAX_ENCODED + 10) + P.encode_frame(P.ACK, 4))
        self.assertEqual(frames, [(P.ACK, 4, b'')])

    def test_parse_info(self):
        info = P.parse_info(b'proto=2\narch=x64\nlink=dropped=0 resent=1\n')
        self.assertEqual(info, {'proto': '2', 'arch': 'x64', 'link': 'dropped=0 resent=1'})


if __name__ == '__main__':
    unittest.main()
