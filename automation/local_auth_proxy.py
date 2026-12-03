'''Local HTTP proxy without auth — forwards to upstream with Proxy-Authorization.'''

from __future__ import annotations
import base64
import socket
import threading

def _bidirectional_relay(a: 'socket.socket', b: 'socket.socket', running) -> 'None':
    '''Threaded relay — faster than select() for large pages (Discord, hCaptcha).'''

    def pump(src: 'socket.socket', dst: 'socket.socket') -> 'None':
        try:
            while running():
                chunk = src.recv(262144)
                if not chunk:
                    break
                dst.sendall(chunk)
        except OSError:
            pass
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            return

    left = threading.Thread(target=pump, args=(a, b), daemon=True)
    right = threading.Thread(target=pump, args=(b, a), daemon=True)
    left.start()
    right.start()
    left.join()
    right.join()

class LocalAuthProxyForwarder:
    '''Chrome → 127.0.0.1 (no auth) → Nettify (Basic auth on CONNECT/HTTP).'''

    def __init__(self, upstream_host: 'str', upstream_port: 'int', username: 'str', password: 'str'):
        self.upstream = upstream_host, int(upstream_port)
        token = base64.b64encode(f'{username}:{password}'.encode('utf-8')).decode('ascii')
        self._auth_line = f'Proxy-Authorization: Basic {token}\r\n'.encode('ascii')
        self._sock = None
        self._running = False
        self._accept_thread = None
        self.port = 0

    def _tunnel(self, client: 'socket.socket', upstream: 'socket.socket') -> 'None':
        _bidirectional_relay(client, upstream, (lambda: self._running))

    def _handle_client(self, client: 'socket.socket') -> 'None':
        upstream = None
        try:
            client.settimeout(90.0)
            request = b''
            while b'\r\n\r\n' not in request and len(request) < 131072:
                chunk = client.recv(8192)
                if not chunk:
                    try:
                        client.close()
                    except OSError:
                        pass
                    if upstream:
                        try:
                            upstream.close()
                        except OSError:
                            pass
                        return
                    return
                request += chunk
        except OSError:
            pass
        try:
            first_line = request.split(b'\r\n', 1)[0].decode('latin-1', errors='replace')
            parts = first_line.split()
            if len(parts) < 2:
                try:
                    client.close()
                except OSError:
                    pass
                if upstream:
                    try:
                        upstream.close()
                    except OSError:
                        pass
                    return
                return
        except OSError:
            pass
        try:
            method = parts[0].upper()
            upstream = socket.create_connection(self.upstream, timeout=60)
            upstream.settimeout(90.0)
            if method == 'CONNECT':
                target = parts[1]
                connect_req = f'CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n'.encode('ascii') + self._auth_line + b'\r\n'
                upstream.sendall(connect_req)
                response = b''
                while b'\r\n\r\n' not in response and len(response) < 65536:
                    chunk = upstream.recv(4096)
                    if not chunk:
                        break
                    response += chunk
                if not response:
                    try:
                        client.close()
                    except OSError:
                        pass
                    if upstream:
                        try:
                            upstream.close()
                        except OSError:
                            pass
                        return
                    return
                client.sendall(response)
                status_line = response.split(b'\r\n', 1)[0]
                if b' 200 ' not in status_line:
                    try:
                        client.close()
                    except OSError:
                        pass
                    if upstream:
                        try:
                            upstream.close()
                        except OSError:
                            pass
                        return
                    return
                client.settimeout(None)
                upstream.settimeout(None)
                self._tunnel(client, upstream)
                try:
                    client.close()
                except OSError:
                    pass
                if upstream:
                    try:
                        upstream.close()
                    except OSError:
                        pass
                    return
                return
        except OSError:
            pass
        try:
            head, rest = request.split(b'\r\n', 1)
            upstream.sendall(head + b'\r\n' + self._auth_line + rest)
            self._tunnel(client, upstream)
        except OSError:
            pass
        try:
            client.close()
        except OSError:
            pass
        if upstream:
            try:
                upstream.close()
            except OSError:
                return

    def start(self) -> 'int':
        if self._running:
            return self.port
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(('127.0.0.1', 0))
        self._sock.listen(256)
        self.port = int(self._sock.getsockname()[1])
        self._running = True
        def accept_loop() -> 'None':
            assert self._sock is not None
            while self._running:
                try:
                    self._sock.settimeout(1.0)
                    client, _addr = self._sock.accept()
                except socket.timeout:
                    pass
                except OSError:
                    return
                threading.Thread(target=self._handle_client, args=(client,), daemon=True).start()

        self._accept_thread = threading.Thread(target=accept_loop, daemon=True)
        self._accept_thread.start()
        return self.port

    def stop(self) -> 'None':
        self._running = False
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None


def _recv_exact(sock: 'socket.socket', size: 'int') -> 'bytes':
    data = b''
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise OSError('short read')
        data += chunk
    return data

class LocalSocks5Forwarder:
    '''Chrome → local SOCKS5 (no auth) → Nettify SOCKS5 (username/password).'''

    def __init__(self, upstream_host: 'str', upstream_port: 'int', username: 'str', password: 'str'):
        self.upstream_host = upstream_host
        self.upstream_port = int(upstream_port)
        self.username = username
        self.password = password
        self._sock = None
        self._running = False
        self.port = 0

    def _connect_upstream(self, dest_host: 'str', dest_port: 'int') -> 'socket.socket':
        import socks
        upstream = socks.socksocket()
        upstream.set_proxy(socks.SOCKS5, self.upstream_host, self.upstream_port, True, self.username, self.password)
        upstream.settimeout(90.0)
        upstream.connect((dest_host, int(dest_port)))
        return upstream

    def _tunnel(self, client: 'socket.socket', upstream: 'socket.socket') -> 'None':
        _bidirectional_relay(client, upstream, (lambda: self._running))

    def _handle_client(self, client: 'socket.socket') -> 'None':
        upstream = None
        try:
            client.settimeout(90.0)
            header = _recv_exact(client, 2)
            if header[0] != 5:
                try:
                    client.close()
                except OSError:
                    pass
                if upstream:
                    try:
                        upstream.close()
                    except OSError:
                        pass
                    return
                return
        except OSError:
            try:
                client.sendall(b'\x05\x01\x00\x01\x00\x00\x00\x00\x00\x00')
            except OSError:
                pass
        try:
            methods = _recv_exact(client, header[1])
            if b'\x00' not in methods:
                client.sendall(b'\x05\xff')
                try:
                    client.close()
                except OSError:
                    pass
                if upstream:
                    try:
                        upstream.close()
                    except OSError:
                        pass
                    return
                return
        except OSError:
            try:
                client.sendall(b'\x05\x01\x00\x01\x00\x00\x00\x00\x00\x00')
            except OSError:
                pass
        try:
            client.sendall(b'\x05\x00')
            req = _recv_exact(client, 4)
            if req[0] != 5 or req[1] != 1:
                try:
                    client.close()
                except OSError:
                    pass
                if upstream:
                    try:
                        upstream.close()
                    except OSError:
                        pass
                    return
                return
        except OSError:
            try:
                client.sendall(b'\x05\x01\x00\x01\x00\x00\x00\x00\x00\x00')
            except OSError:
                pass
        try:
            atyp = req[3]
            if atyp == 1:
                addr = _recv_exact(client, 4)
                host = '.'.join((str(b) for b in addr))
            elif atyp == 3:
                length = _recv_exact(client, 1)[0]
                host = _recv_exact(client, length).decode('utf-8', errors='replace')
            elif atyp == 4:
                addr = _recv_exact(client, 16)
                host = socket.inet_ntop(socket.AF_INET6, addr)
            else:
                try:
                    client.close()
                except OSError:
                    pass
                if upstream:
                    try:
                        upstream.close()
                    except OSError:
                        pass
                    return
                return
        except OSError:
            try:
                client.sendall(b'\x05\x01\x00\x01\x00\x00\x00\x00\x00\x00')
            except OSError:
                pass
        try:
            port_bytes = _recv_exact(client, 2)
            dest_port = int.from_bytes(port_bytes, 'big')
            upstream = self._connect_upstream(host, dest_port)
            reply = b'\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00'
            client.sendall(reply)
            client.settimeout(None)
            upstream.settimeout(None)
            self._tunnel(client, upstream)
        except OSError:
            try:
                client.sendall(b'\x05\x01\x00\x01\x00\x00\x00\x00\x00\x00')
            except OSError:
                pass
        try:
            client.close()
        except OSError:
            pass
        if upstream:
            try:
                upstream.close()
            except OSError:
                return

    def start(self) -> 'int':
        if self._running:
            return self.port
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(('127.0.0.1', 0))
        self._sock.listen(256)
        self.port = int(self._sock.getsockname()[1])
        self._running = True
        def accept_loop() -> 'None':
            assert self._sock is not None
            while self._running:
                try:
                    self._sock.settimeout(1.0)
                    client, _addr = self._sock.accept()
                except socket.timeout:
                    pass
                except OSError:
                    return
                threading.Thread(target=self._handle_client, args=(client,), daemon=True).start()

        threading.Thread(target=accept_loop, daemon=True).start()
        return self.port

    def stop(self) -> 'None':
        self._running = False
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None


