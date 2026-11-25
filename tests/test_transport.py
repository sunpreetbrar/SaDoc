from __future__ import annotations

import json
import socket
import socketserver
import threading
import urllib.error
import urllib.request

import pytest

from sarvam_doctor.probe.errors import classify_exception, classify_http_error, classify_ws_error


class _HTTPHandler(socketserver.StreamRequestHandler):
    response_body = b"{}"
    response_status = 200
    response_content_type = "application/json"
    delay_s = 0.0

    def handle(self):
        if self.delay_s:
            import time

            time.sleep(self.delay_s)
        self.rfile.readline()
        while self.rfile.readline() not in (b"\r\n", b"\n", b""):
            pass
        body = self.response_body
        response = (
            f"HTTP/1.1 {self.response_status} test\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Content-Type: {self.response_content_type}\r\n"
            "Connection: close\r\n\r\n"
        ).encode() + body
        self.wfile.write(response)


class _HTTPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


def _http_result(status: int, body: object, *, timeout: float = 1.0):
    if isinstance(body, bytes):
        encoded = body
    else:
        encoded = json.dumps(body).encode()
    handler = type(
        "Handler",
        (_HTTPHandler,),
        {"response_status": status, "response_body": encoded},
    )
    with _HTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_address[1]}/probe"
            )
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    return response.status, response.read()
            except urllib.error.HTTPError as exc:
                return exc.code, exc.read()
        finally:
            server.shutdown()
            thread.join(timeout=2)


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, {"message": "bad key"}, "invalid_api_key"),
        (403, {"message": "service not enabled"}, "forbidden"),
        (402, {"error": {"code": "insufficient_quota_error"}}, "insufficient_quota"),
        (429, {"error": {"code": "model_rate_limit_exceeded_error"}}, "model_rate_limit"),
        (500, {"message": "server"}, "server_error"),
        (422, {"message": "invalid model"}, "bad_request"),
        (422, {"message": "invalid voice"}, "bad_request"),
    ],
)
def test_local_http_transport_reaches_provider_classification(status, body, expected):
    actual_status, actual_body = _http_result(status, body)
    error = classify_http_error(
        actual_status,
        actual_body,
        api_key="transport-secret",
    )
    assert error.kind == expected
    assert error.http_status == status
    assert "transport-secret" not in error.message


def test_local_http_transport_malformed_response_is_safe():
    status, body = _http_result(500, b"not-json")
    error = classify_http_error(status, body)
    assert error.kind == "server_error"
    assert error.message.startswith("HTTP 500")


def test_local_http_transport_timeout_is_classified():
    handler = type(
        "SlowHandler",
        (_HTTPHandler,),
        {"response_status": 200, "response_body": b"{}", "delay_s": 0.2},
    )
    with _HTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_address[1]}/probe"
            )
            with pytest.raises((TimeoutError, socket.timeout, urllib.error.URLError)) as raised:
                urllib.request.urlopen(request, timeout=0.01)
        finally:
            server.shutdown()
            thread.join(timeout=2)
    error = classify_exception(raised.value)
    assert error.kind in {"timeout", "connection"}


def _websocket_handshake(*, status: int, payload: bytes = b"") -> tuple[int, bytes]:
    ready = threading.Event()
    result: dict[str, object] = {}

    def serve(server: socketserver.TCPServer):
        connection, _ = server.get_request()
        with connection:
            request = b""
            while b"\r\n\r\n" not in request:
                request += connection.recv(4096)
            if status == 101:
                response = (
                    b"HTTP/1.1 101 Switching Protocols\r\n"
                    b"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                    b"Sec-WebSocket-Accept: test\r\n\r\n"
                )
            else:
                response = (
                    f"HTTP/1.1 {status} Provider Error\r\n"
                    f"Content-Length: {len(payload)}\r\n\r\n"
                ).encode() + payload
            connection.sendall(response)
            result["status"] = int(status)
            ready.set()

    with socketserver.TCPServer(("127.0.0.1", 0), None) as server:
        thread = threading.Thread(target=serve, args=(server,), daemon=True)
        thread.start()
        with socket.create_connection(server.server_address, timeout=1) as client:
            client.sendall(
                b"GET /realtime HTTP/1.1\r\n"
                b"Host: localhost\r\nUpgrade: websocket\r\n"
                b"Connection: Upgrade\r\n"
                b"Sec-WebSocket-Key: test\r\nSec-WebSocket-Version: 13\r\n\r\n"
            )
            response = client.recv(4096)
        ready.wait(1)
        thread.join(timeout=1)
    header, _, body = response.partition(b"\r\n\r\n")
    actual_status = int(header.split(b" ", 2)[1])
    return actual_status, body


def test_local_websocket_transport_successful_connection():
    status, _ = _websocket_handshake(status=101)
    assert status == 101


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, {"message": "bad key"}, "invalid_api_key"),
        (403, {"message": "service not enabled"}, "forbidden"),
    ],
)
def test_local_websocket_handshake_errors_are_classified(status, body, expected):
    actual_status, actual_body = _websocket_handshake(
        status=status, payload=json.dumps(body).encode()
    )
    error = classify_ws_error(
        status=actual_status,
        payload=actual_body,
        api_key="transport-secret",
    )
    assert error.kind == expected
    assert error.http_status == status
