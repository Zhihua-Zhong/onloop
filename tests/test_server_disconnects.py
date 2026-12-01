"""A client that goes away mid-request leaves no traceback in onloopd's log (the guided run's log held a full
ConnectionResetError traceback many times a minute, from the browser closing its polls and streams)."""

import socket
import struct
import sys
import threading
import time

from onloop.daemon import server as srv
from onloop.overlay.ledger import Ledger


def reset(port: int, partial: bytes) -> None:
    """Send part of a request, then close with a reset (SO_LINGER 0), as a browser tab that closes does."""
    s = socket.create_connection((srv.HOST, port), timeout=5)
    s.sendall(partial)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    s.close()


def test_a_client_reset_mid_request_is_counted_and_never_printed(tmp_path, capfd):
    led = Ledger(tmp_path / "ledger.db")
    server = srv.make_server(led, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        for _ in range(5):
            reset(port, b"GET /api/home HTTP/1.1\r\nHost: localhost:%d\r\n" % port)
        end = time.monotonic() + 5
        while sys.platform == "win32" and server.disconnects < 5 and time.monotonic() < end:
            time.sleep(0.05)
        err = capfd.readouterr().err
        assert "Traceback" not in err and "ConnectionResetError" not in err
        if sys.platform == "win32":  # elsewhere a reset may read as a plain end of the stream
            assert server.disconnects == 5
    finally:
        server.shutdown()
        server.server_close()
        led.close()


def test_any_other_error_in_a_handler_is_still_reported(tmp_path, capfd):
    led = Ledger(tmp_path / "ledger.db")
    server = srv.make_server(led, port=0)
    try:
        try:
            raise ValueError("a real failure")
        except ValueError:
            server.handle_error(None, ("127.0.0.1", 1))  # scan:allow - the loopback address
        assert "ValueError: a real failure" in capfd.readouterr().err and server.disconnects == 0
    finally:
        server.server_close()
        led.close()
