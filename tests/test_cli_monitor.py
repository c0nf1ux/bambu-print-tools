"""`monitor` run as a real subprocess against real network endpoints.

The hardware test is opt-in: set BAMBU_PRINTER_CONFIG to a printer config
JSON. It only reads status.
"""
import datetime
import ipaddress
import json
import os
import socket
import ssl
import subprocess
import sys
import threading

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def _write_self_signed_cert(path):
    """Same kind of certificate a printer serves: self-signed, no CA."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + cert.public_bytes(serialization.Encoding.PEM)
    )


@pytest.fixture
def silent_tls_port(tmp_path):
    """A TLS server that completes the handshake, reads, and never replies."""
    pem = tmp_path / "server.pem"
    _write_self_signed_cert(pem)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    listener = socket.create_server(("127.0.0.1", 0))
    held = []

    def hold(raw):
        try:
            conn = context.wrap_socket(raw, server_side=True)
            held.append(conn)
            while conn.recv(4096):
                pass
        except OSError:
            pass

    def accept():
        while True:
            try:
                raw, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=hold, args=(raw,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    yield listener.getsockname()[1]
    listener.close()
    for conn in held:
        conn.close()


def _run_monitor(config_path, seconds):
    return subprocess.run(
        [sys.executable, "-m", "bambu_print_tools", "monitor", str(config_path), "--seconds", str(seconds)],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_monitor_fails_loudly_when_connection_is_never_acknowledged(tmp_path, silent_tls_port):
    config = tmp_path / "printer.json"
    config.write_text(
        json.dumps(
            {"ip": "127.0.0.1", "mqtt_port": silent_tls_port, "access_code": "unused", "serial": "unused"}
        )
    )

    result = _run_monitor(config, seconds=2)

    assert result.returncode != 0
    assert "did not acknowledge the connection" in result.stderr


@pytest.mark.skipif(
    not os.environ.get("BAMBU_PRINTER_CONFIG"),
    reason="needs a real printer: set BAMBU_PRINTER_CONFIG",
)
def test_monitor_prints_state_from_a_real_printer():
    result = _run_monitor(os.environ["BAMBU_PRINTER_CONFIG"], seconds=8)

    assert result.returncode == 0, result.stderr
    states = [json.loads(line) for line in result.stdout.splitlines()]
    assert any("gcode_state" in state for state in states), result.stdout
