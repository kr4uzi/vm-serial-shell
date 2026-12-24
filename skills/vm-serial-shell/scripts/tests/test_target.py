import os
import shlex
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from vmshlib import target  # noqa: E402


class TargetTest(unittest.TestCase):
    def test_explicit(self):
        self.assertEqual(target.resolve('/tmp/x.sock'), ('unix', '/tmp/x.sock'))
        self.assertEqual(target.resolve('unix:x.sock'), ('unix', 'x.sock'))
        self.assertEqual(target.resolve('tcp:localhost:4555'), ('tcp', ('localhost', 4555)))
        self.assertEqual(target.resolve('tcp::4555'), ('tcp', ('localhost', 4555)))

    def test_prlctl(self):
        text = ("  cdrom0 (+) sata:1 image='/x.iso'\n"
                "  serial0 (+) socket='/Users/me/vm/com1.sock' mode=server\n"
                "  serial1 (+) socket='/Users/me/vm/com2.sock' mode=client\n")
        self.assertEqual(target.parse_prlctl(text, 1), '/Users/me/vm/com1.sock')
        self.assertEqual(target.parse_prlctl(text, 2), '/Users/me/vm/com2.sock')
        self.assertIsNone(target.parse_prlctl(text, 3))

    def test_qemu(self):
        argv = shlex.split('qemu-system-x86_64 -name guest=pe,debug-threads=on -m 3G '
                           '-chardev socket,id=s0,path=/vm/com1.sock,server=on,wait=off -serial chardev:s0 '
                           '-serial unix:/vm/com2.sock,server=on,wait=off -serial tcp::4555,server=on '
                           '-chardev socket,id=s3,host=127.0.0.1,port=4556,server=on '
                           '-device isa-serial,chardev=s3')
        self.assertEqual(target.qemu_name(argv), 'pe')
        self.assertEqual(target.parse_qemu_serial(argv, 1), ('unix', '/vm/com1.sock'))
        self.assertEqual(target.parse_qemu_serial(argv, 2), ('unix', '/vm/com2.sock'))
        self.assertEqual(target.parse_qemu_serial(argv, 3), ('tcp', ('localhost', 4555)))
        self.assertEqual(target.parse_qemu_serial(argv, 4), ('tcp', ('127.0.0.1', 4556)))
        self.assertIsNone(target.parse_qemu_serial(argv, 5))
        self.assertEqual(target.qemu_name(['qemu', '-name', 'plain']), 'plain')


if __name__ == '__main__':
    unittest.main()
