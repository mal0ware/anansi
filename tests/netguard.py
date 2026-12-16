"""Make any real network or subprocess call in the test suite fail loudly.

Every test module calls install() at import. After that:

- connecting a socket anywhere but loopback raises NetworkBlocked
- resolving any hostname other than localhost raises NetworkBlocked
- starting any subprocess (yt-dlp, curl, the clipboard tools) raises NetworkBlocked,
  whether through subprocess, os.system or os.popen

Tests that need yt-dlp patch subprocess.run / subprocess.Popen on the
engine module with a fake that reads tests/fixtures; the guard sits under
that patch and comes back when the patch is undone.
"""

from __future__ import annotations

import os
import socket
import subprocess


class NetworkBlocked(AssertionError):
    """Raised when a test tries to reach the network or spawn a process."""


_LOCAL = {"127.0.0.1", "::1", "localhost", "0.0.0.0", ""}
_installed = False


def _check_addr(address) -> None:
    host = address[0] if isinstance(address, tuple) else address
    if str(host) not in _LOCAL:
        raise NetworkBlocked(f"test tried to connect to {address!r}; the network is off in tests")


def install() -> None:
    global _installed
    if _installed:
        return
    _installed = True

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo

    def connect(self, address):
        _check_addr(address)
        return real_connect(self, address)

    def connect_ex(self, address):
        _check_addr(address)
        return real_connect_ex(self, address)

    def getaddrinfo(host, *args, **kwargs):
        h = host.decode() if isinstance(host, bytes) else host
        if h not in _LOCAL and h is not None:
            raise NetworkBlocked(f"test tried to resolve {host!r}; the network is off in tests")
        return real_getaddrinfo(host, *args, **kwargs)

    class BlockedPopen:
        def __init__(self, args, *a, **kw):
            raise NetworkBlocked(f"test tried to run {args!r}; patch it with a fixture fake")

    def blocked_shell(cmd, *a, **kw):
        raise NetworkBlocked(f"test tried to run {cmd!r}; patch it with a fixture fake")

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.getaddrinfo = getaddrinfo
    subprocess.Popen = BlockedPopen
    os.system = blocked_shell
    os.popen = blocked_shell
