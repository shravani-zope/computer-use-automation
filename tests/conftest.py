from __future__ import annotations

import threading

import pytest

from apps.core_servicing.server import serve


@pytest.fixture(scope="session")
def app_url() -> str:
    httpd = serve("127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[:2]
    url = f"http://{host}:{port}"
    yield url
    httpd.shutdown()
