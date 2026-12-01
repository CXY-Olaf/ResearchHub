"""Ports are shared configuration; never take a port owned by another project."""
import socket

from backend.app.settings import NETWORK
from scripts.desktop import free_port


def test_ports_use_requested_frontend_and_distinct_development_backend():
    assert NETWORK['web_port'] == 5201
    assert NETWORK['dev_api_port'] == 5202


def test_launcher_prefers_requested_port_and_leaves_busy_port_alone():
    with socket.socket() as owned:
        owned.bind(('127.0.0.1', 0))
        busy = owned.getsockname()[1]
        assert free_port(busy) != busy
        assert owned.getsockname()[1] == busy
    assert free_port(busy) == busy
