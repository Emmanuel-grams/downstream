"""A small FTP server for the tests: a login (or anonymous), SIZE, MDTM, REST, passive RETR."""

from __future__ import annotations

import socket
import socketserver
import threading


class _Handler(socketserver.StreamRequestHandler):
    def reply(self, line: str) -> None:
        self.wfile.write((line + "\r\n").encode("utf-8"))

    def handle(self):
        srv = self.server
        with srv.lock:
            srv.connections += 1
        self.reply("220 Test FTP ready")
        user, logged_in, rest, passive = "", False, 0, None
        try:
            while True:
                raw = self.rfile.readline()
                if not raw:
                    return
                line = raw.decode("utf-8", "replace").strip()
                cmd, _, arg = line.partition(" ")
                cmd = cmd.upper()
                if cmd == "USER":
                    user = arg
                    self.reply("331 Password, please")
                elif cmd == "PASS":
                    logged_in = srv.login is None and user == "anonymous" or (user, arg) == srv.login
                    self.reply("230 In" if logged_in else "530 Login incorrect")
                elif not logged_in:
                    self.reply("530 Log in first")
                elif cmd == "TYPE":
                    self.reply("200 Type set")
                elif cmd in ("SIZE", "MDTM"):
                    data = srv.files.get(arg)
                    if data is None:
                        self.reply("550 No such file")
                    else:
                        self.reply(f"213 {len(data)}" if cmd == "SIZE" else "213 20240506070810")
                elif cmd == "REST":
                    if not srv.rest:
                        self.reply("502 REST not implemented")
                        continue
                    rest = int(arg)
                    self.reply(f"350 Restarting at {rest}")
                elif cmd in ("PASV", "EPSV"):
                    if passive is not None:
                        passive.close()
                    passive = socket.socket()
                    passive.bind(("127.0.0.1", 0))
                    passive.listen(1)
                    port = passive.getsockname()[1]
                    if cmd == "EPSV":
                        self.reply(f"229 Entering Extended Passive Mode (|||{port}|)")
                    else:
                        self.reply(f"227 Entering Passive Mode (127,0,0,1,{port >> 8},{port & 255})")
                elif cmd == "RETR":
                    data = srv.files.get(arg)
                    if data is None or passive is None:
                        self.reply("550 No such file")
                        continue
                    with srv.lock:
                        srv.retrieved.append((arg, rest))
                    self.reply("150 Opening data connection")
                    conn, _ = passive.accept()
                    passive.close()
                    passive = None
                    try:
                        for i in range(rest, len(data), 16384):
                            conn.sendall(data[i:i + 16384])
                        self.reply("226 Transfer complete")
                    except OSError:
                        self.reply("426 Transfer aborted")
                    finally:
                        conn.close()
                    rest = 0
                elif cmd == "QUIT":
                    self.reply("221 Bye")
                    return
                else:
                    self.reply("502 Not implemented")
        except (ConnectionError, OSError):
            pass
        finally:
            if passive is not None:
                passive.close()


class FtpServer:
    def __init__(self, files: dict[str, bytes], login: tuple[str, str] | None = None, rest: bool = True):
        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        s = self.server
        s.files, s.login, s.rest = files, login, rest
        s.lock, s.connections, s.retrieved = threading.Lock(), 0, []
        self.port = s.server_address[1]
        self._thread = threading.Thread(target=s.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def url(self, path: str, login: str = "") -> str:
        return f"ftp://{login + '@' if login else ''}127.0.0.1:{self.port}{path}"
