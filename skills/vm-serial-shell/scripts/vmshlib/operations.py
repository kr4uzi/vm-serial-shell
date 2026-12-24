"""Commands and file transfers on top of a Link."""
import codecs
import os
import struct
import sys
import time

from . import protocol as P
from .errors import LinkLost, OperationTimeout, RemoteError, VmshError

DEFAULT_CHUNK = 4096   # upload bytes per frame, at most (the link makes frames smaller while they get lost)


def output_decoder(link, encoding=None):
    """An incremental decoder for command output: the given encoding, else the guest's OEM code page."""
    name = encoding or 'cp' + link.info.get('oemcp', '437')
    try:
        return codecs.getincrementaldecoder(name)('replace')
    except LookupError:
        return codecs.getincrementaldecoder('latin-1')()


def cancel(link, wait=5.0):
    """Stops the guest's current operation. With the link in step: CANCEL, then the RESULT. After an interrupted
    send the sequence numbers may disagree, so: a new handshake, which aborts the operation too."""
    deadline = time.monotonic() + wait
    try:
        if link.consistent:
            link.send(P.CANCEL, b'', deadline)
            while True:
                frame_type, _ = link.receive(deadline)
                if frame_type == P.RESULT:
                    return
        else:
            link.handshake(deadline)
    except (VmshError, OSError):
        pass


def run_command(link, command, deadline=None, raw=False, encoding=None, out=None):
    """Runs a cmd.exe command line in the guest, streams its output to out, returns its exit code."""
    out = out or sys.stdout
    decoder = None if raw else output_decoder(link, encoding)
    try:
        link.send(P.EXEC, command.encode('utf-8'), deadline)
        while True:
            frame_type, payload = link.receive(deadline)
            if frame_type == P.OUTPUT:
                if raw:
                    out.buffer.write(payload)
                    out.buffer.flush()
                else:
                    out.write(decoder.decode(payload))
                    out.flush()
            elif frame_type == P.RESULT:
                if decoder:
                    out.write(decoder.decode(b'', final=True))
                    out.flush()
                return struct.unpack('<I', payload[:4])[0]
    except (OperationTimeout, KeyboardInterrupt):
        cancel(link)
        raise


def get_file(link, remote, local, deadline=None, out=None):
    """Copies a guest file to local ('-' = stdout). Returns the byte count. The local file appears only when complete."""
    to_stdout = local == '-'
    part = None if to_stdout else local + '.vmsh-part'
    sink = (out or sys.stdout).buffer if to_stdout else open(part, 'wb')
    size = received = crc = 0
    guest_crc = None
    try:
        link.send(P.GET, remote.encode('utf-8'), deadline)
        while True:
            frame_type, payload = link.receive(deadline)
            if frame_type == P.SIZE:
                size = struct.unpack('<Q', payload)[0]
            elif frame_type == P.DATA:
                sink.write(payload)
                received += len(payload)
                crc = P.crc32(payload, crc)
            elif frame_type == P.END:
                guest_crc = struct.unpack('<I', payload)[0]
            elif frame_type == P.RESULT:
                code = struct.unpack('<I', payload[:4])[0]
                if code:
                    raise RemoteError(f'get {remote}', code)
                break
        if received != size or crc != guest_crc:
            raise VmshError(f'get {remote}: {received} of {size} bytes arrived, CRC {crc:08x}, guest says '
                            + ('nothing' if guest_crc is None else f'{guest_crc:08x}'))
        if not to_stdout:
            sink.close()
            os.replace(part, local)
        else:
            sink.flush()
        return received
    except (OperationTimeout, KeyboardInterrupt):
        cancel(link)
        raise
    finally:
        if not to_stdout:
            sink.close()
            if os.path.exists(part):
                os.unlink(part)


def put_file(link, local, remote, deadline=None, chunk=DEFAULT_CHUNK):
    """Copies a local file to the guest. Returns the byte count. The guest deletes a partial file on any failure."""
    link.max_chunk = link.chunk = max(link.MIN_CHUNK, min(chunk, P.MAX_DATA))
    size = os.path.getsize(local)
    crc = 0
    try:
        link.send(P.PUT, P.u64(size) + remote.encode('utf-8'), deadline)
        with open(local, 'rb') as f:
            while True:
                early = link.poll()   # the guest may refuse at once (path, access) or fail on the way (disk full)
                if early and early[0] == P.RESULT:
                    raise RemoteError(f'put {remote}', struct.unpack('<I', early[1][:4])[0])
                data = f.read(link.chunk)
                if not data:
                    break
                crc = P.crc32(data, crc)
                link.send(P.DATA, data, deadline)
        link.send(P.END, P.u32(crc), deadline)
        while True:
            frame_type, payload = link.receive(deadline)
            if frame_type == P.RESULT:
                code = struct.unpack('<I', payload[:4])[0]
                if code:
                    raise RemoteError(f'put {remote}', code)
                return size
    except (OperationTimeout, KeyboardInterrupt):
        cancel(link)
        raise
