"""A small SOCKS5 proxy for the tests: no sign-in, or a username and password; CONNECT only."""

from __future__ import annotations

import socket
import socketserver
import struct
import threading


def _recv(sock, n):
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("closed")
        data += chunk
    return data


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        srv, sock = self.server, self.request
        try:
            _, n = _recv(sock, 2)
            methods = _recv(sock, n)
            want = 2 if srv.credentials else 0
            if want not in methods:
                sock.sendall(b"\x05\xff")
                return
            sock.sendall(bytes([5, want]))
            if want == 2:
                _, ulen = _recv(sock, 2)
                user = _recv(sock, ulen).decode()
                (plen,) = _recv(sock, 1)
                password = _recv(sock, plen).decode()
                ok = (user, password) == srv.credentials
                sock.sendall(b"\x01" + (b"\x00" if ok else b"\x01"))
                if not ok:
                    return
            _, cmd, _, kind = _recv(sock, 4)
            if kind == 1:
                host = socket.inet_ntoa(_recv(sock, 4))
            elif kind == 4:
                host = socket.inet_ntop(socket.AF_INET6, _recv(sock, 16))
            else:
                (length,) = _recv(sock, 1)
                host = _recv(sock, length).decode()
            (port,) = struct.unpack(">H", _recv(sock, 2))
            with srv.lock:
                srv.seen.append((kind, host, port))
            try:
                target = socket.create_connection((host, port), timeout=10)
            except OSError:
                sock.sendall(b"\x05\x05\x00\x01" + bytes(6))  # connection refused
                return
            sock.sendall(b"\x05\x00\x00\x01" + bytes(6))
            self._relay(sock, target)
        except (ConnectionError, OSError):
            pass

    @staticmethod
    def _relay(a, b):
        def pump(src, dst):
            try:
                while True:
                    data = src.recv(65536)
                    if not data:
                        break
                    dst.sendall(data)
            except OSError:
                pass
            finally:
                for s in (src, dst):
                    try:
                        s.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

        other = threading.Thread(target=pump, args=(b, a), daemon=True)
        other.start()
        pump(a, b)
        other.join(10)
        b.close()


class SocksServer:
    def __init__(self, credentials: tuple[str, str] | None = None):
        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        self.server.credentials = credentials
        self.server.lock = threading.Lock()
        self.server.seen = []
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    @property
    def seen(self):
        with self.server.lock:
            return list(self.server.seen)
