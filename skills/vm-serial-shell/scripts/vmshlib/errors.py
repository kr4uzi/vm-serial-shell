"""Errors and the exit codes vmsh.py ends with."""

# Windows errors a RESULT may carry, with a short explanation
WINDOWS_ERRORS = {
    1: 'incorrect function', 2: 'file not found', 3: 'path not found', 5: 'access denied',
    13: 'invalid data', 23: 'size or CRC mismatch: data was lost on the way', 32: 'file in use',
    87: 'invalid parameter', 112: 'disk full', 123: 'invalid file name', 170: 'pesh is busy',
    183: 'already exists', 206: 'file name too long', 1223: 'cancelled',
}


def describe_windows_error(code):
    text = WINDOWS_ERRORS.get(code)
    return f'Windows error {code}' + (f' ({text})' if text else '')


class VmshError(Exception):
    """vmsh could not do its job: no connection, no answer, protocol mismatch. Exit code 125."""
    exit_code = 125


class NoGuest(VmshError):
    """No pesh answered the handshake."""


class ProtocolMismatch(VmshError):
    """The guest's pesh speaks another protocol version."""


class LinkLost(VmshError):
    """The connection closed, or the guest stopped answering."""


class OperationTimeout(VmshError):
    """The command or transfer did not finish within --timeout (it was cancelled). Exit code 124."""
    exit_code = 124


class RemoteError(VmshError):
    """The guest reported a Windows error for a transfer. Exit code 1."""
    exit_code = 1

    def __init__(self, what, code):
        super().__init__(f'{what} failed: {describe_windows_error(code)}')
        self.code = code
