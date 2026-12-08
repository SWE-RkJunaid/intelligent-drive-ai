"""Run the backend: ``python -m app``."""

import errno
import socket
import sys

import uvicorn

from app.core.config import load_settings
from app.main import create_app


def port_in_use(host: str, port: int) -> bool:
    family, kind, protocol, _name, address = socket.getaddrinfo(
        host, port, type=socket.SOCK_STREAM
    )[0]
    with socket.socket(family, kind, protocol) as probe:
        # Matches the server: a recently closed port counts as free.
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(address)
        except OSError as error:
            return error.errno == errno.EADDRINUSE
    return False


def main() -> None:
    settings = load_settings()
    host, port = settings.server.host, settings.server.port
    # Fail before the app starts, so no trip is recorded and no sensor is opened.
    if port_in_use(host, port):
        sys.exit(f"Port {port} on {host} is already in use. Try: make run PORT={port + 1}")
    uvicorn.run(
        create_app(settings),
        host=host,
        port=port,
        log_config=None,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
