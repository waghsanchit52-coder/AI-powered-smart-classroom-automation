"""Production WSGI entrypoint for Smart Classroom 2.0 (Waitress / Flask fallback)."""

from __future__ import annotations

import atexit
import os
import socket

from app import create_app


def _detect_lan_ip() -> str:
    """Return the host's primary LAN IPv4 address for display."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


application = create_app(start_pipeline=True)
atexit.register(application.config["PIPELINE"].stop)


def main() -> None:
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "5000"))
    threads = int(os.environ.get("WAITRESS_THREADS", "24"))
    lan_ip = _detect_lan_ip()

    print(f"Smart Classroom 2.0 production server starting on http://127.0.0.1:{port}")
    if lan_ip != "127.0.0.1":
        print(f"LAN access (same Wi-Fi/hotspot): http://{lan_ip}:{port}")

    try:
        from waitress import serve

        serve(
            application,
            host=host,
            port=port,
            threads=threads,
            channel_timeout=120,
            ident="SmartClassroom2",
        )
    except ImportError:
        print("Waitress not installed; falling back to Flask threaded server.")
        application.run(host=host, port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
