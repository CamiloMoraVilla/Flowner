"""`python -m app.ops.certs`: autoridad propia y certificado del servidor."""

import ipaddress
import os
import stat
from datetime import timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID

from app.ops import certs
from app.ops.certs import CertError, create_certificates


def load(path: Path) -> x509.Certificate:
    return x509.load_pem_x509_certificate(path.read_bytes())


@pytest.fixture
def issued(tmp_path: Path) -> certs.CertFiles:
    return create_certificates("10.8.0.1", ["flowner.interno"], tmp_path / "certs")


def test_creates_the_four_files(issued):
    for path in (issued.ca_cert, issued.ca_key, issued.server_cert, issued.server_key):
        assert path.is_file() and path.stat().st_size > 0
    assert issued.ca_key.name == "ca-key.pem" and issued.ca_cert.name == "flowner-ca.crt"
    assert issued.server_cert.name == "server.crt" and issued.server_key.name == "server.key"


def test_authority_is_a_five_year_ca_limited_to_signing_certificates(issued, fake_clock):
    ca = load(issued.ca_cert)
    constraints = ca.extensions.get_extension_for_class(x509.BasicConstraints)
    assert constraints.critical
    assert constraints.value.ca is True and constraints.value.path_length == 0
    usage = ca.extensions.get_extension_for_class(x509.KeyUsage).value
    assert usage.key_cert_sign is True
    assert not any(
        (usage.digital_signature, usage.key_encipherment, usage.crl_sign, usage.key_agreement)
    )
    lifetime = ca.not_valid_after_utc - fake_clock.now()
    assert timedelta(days=5 * 365 - 1) < lifetime <= timedelta(days=5 * 365 + 1)
    assert ca.issuer == ca.subject


def test_server_certificate_is_signed_by_the_authority(issued):
    ca, server = load(issued.ca_cert), load(issued.server_cert)
    assert server.issuer == ca.subject
    server.verify_directly_issued_by(ca)  # lanza si la firma no es de la autoridad
    constraints = server.extensions.get_extension_for_class(x509.BasicConstraints).value
    assert constraints.ca is False


def test_server_certificate_has_the_ip_and_names_in_the_san_and_only_server_auth(issued):
    server = load(issued.server_cert)
    san = server.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert san.get_values_for_type(x509.IPAddress) == [ipaddress.ip_address("10.8.0.1")]
    assert san.get_values_for_type(x509.DNSName) == ["flowner.interno"]
    eku = server.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert list(eku) == [ExtendedKeyUsageOID.SERVER_AUTH]


def test_server_certificate_lasts_one_year(issued, fake_clock):
    server = load(issued.server_cert)
    lifetime = server.not_valid_after_utc - fake_clock.now()
    assert timedelta(days=364) < lifetime <= timedelta(days=366)


def test_the_authority_key_is_separate_and_does_not_match_the_server_key(issued):
    ca_key = serialization.load_pem_private_key(issued.ca_key.read_bytes(), None)
    server_key = serialization.load_pem_private_key(issued.server_key.read_bytes(), None)
    assert isinstance(ca_key, ec.EllipticCurvePrivateKey)
    assert ca_key.public_key().public_numbers() != server_key.public_key().public_numbers()
    assert (
        load(issued.ca_cert).public_key().public_numbers() == ca_key.public_key().public_numbers()
    )
    assert (
        load(issued.server_cert).public_key().public_numbers()
        == server_key.public_key().public_numbers()
    )


def test_certificate_files_never_contain_private_keys(issued):
    assert b"PRIVATE KEY" not in issued.ca_cert.read_bytes()
    assert b"PRIVATE KEY" not in issued.server_cert.read_bytes()
    assert b"BEGIN PRIVATE KEY" in issued.server_key.read_bytes()


def test_refuses_to_overwrite_without_force(tmp_path, issued):
    before = issued.server_key.read_bytes()
    with pytest.raises(CertError, match="--force"):
        create_certificates("10.8.0.1", [], issued.server_key.parent)
    assert issued.server_key.read_bytes() == before


def test_force_replaces_everything(tmp_path, issued):
    before = issued.server_cert.read_bytes()
    create_certificates("10.8.0.9", [], issued.server_key.parent, force=True)
    assert issued.server_cert.read_bytes() != before
    san = load(issued.server_cert).extensions.get_extension_for_class(x509.SubjectAlternativeName)
    assert san.value.get_values_for_type(x509.IPAddress) == [ipaddress.ip_address("10.8.0.9")]


def test_partial_existing_files_also_block_without_force(tmp_path):
    folder = tmp_path / "certs"
    folder.mkdir()
    (folder / "server.key").write_text("x")
    with pytest.raises(CertError, match="server.key"):
        create_certificates("10.8.0.1", [], folder)
    assert (folder / "server.key").read_text() == "x"


@pytest.mark.parametrize("bad", ["", "no-es-ip", "300.1.1.1", "10.8.0", "0.0.0.0", "::"])  # noqa: S104
def test_rejects_bad_ips(tmp_path, bad):
    with pytest.raises(CertError):
        create_certificates(bad, [], tmp_path / "c")
    assert not (tmp_path / "c").exists()


@pytest.mark.parametrize("bad", ["", "con espacio", "-malo.com", "a..b", "x" * 300, "a_b.com"])
def test_rejects_bad_dns_names(tmp_path, bad):
    with pytest.raises(CertError, match="DNS"):
        create_certificates("10.8.0.1", [bad], tmp_path / "c")


def test_rejects_unknown_algorithm(tmp_path):
    with pytest.raises(CertError, match="Algoritmo"):
        create_certificates("10.8.0.1", [], tmp_path / "c", algorithm="dsa")


def test_rsa_option_uses_3072_bit_keys(tmp_path):
    files = create_certificates("10.8.0.1", [], tmp_path / "c", algorithm="rsa")
    key = serialization.load_pem_private_key(files.server_key.read_bytes(), None)
    ca_key = serialization.load_pem_private_key(files.ca_key.read_bytes(), None)
    assert isinstance(key, rsa.RSAPrivateKey) and key.key_size == 3072
    assert isinstance(ca_key, rsa.RSAPrivateKey) and ca_key.key_size == 3072
    usage = load(files.server_cert).extensions.get_extension_for_class(x509.KeyUsage).value
    assert usage.digital_signature and usage.key_encipherment


@pytest.mark.skipif(os.name == "nt", reason="los permisos POSIX no aplican en Windows")
def test_private_keys_are_mode_600_on_posix(issued):
    for key in (issued.ca_key, issued.server_key):
        assert stat.S_IMODE(key.stat().st_mode) == 0o600


@pytest.mark.skipif(os.name != "nt", reason="icacls solo existe en Windows")
def test_private_keys_have_no_inherited_permissions_on_windows(issued):
    import subprocess

    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    for key in (issued.ca_key, issued.server_key):
        out = subprocess.run(  # noqa: S603
            [str(Path(system_root) / "System32" / "icacls.exe"), str(key)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        assert "(I)" not in out, out  # ninguna entrada heredada
        assert "Everyone" not in out and "BUILTIN\\Users" not in out


def test_cli_prints_instructions_without_keys(tmp_path, capsys):
    code = certs.main(["--host-ip", "10.8.0.1", "--dns", "a.interno", "--out", str(tmp_path / "c")])
    out = capsys.readouterr().out
    assert code == 0
    assert "flowner-ca.crt" in out and "PRIVATE KEY" not in out


def test_cli_exit_codes(tmp_path, capsys):
    folder = str(tmp_path / "c")
    assert certs.main(["--host-ip", "10.8.0.1", "--out", folder]) == 0
    assert certs.main(["--host-ip", "10.8.0.1", "--out", folder]) == 2
    assert "--force" in capsys.readouterr().err
    assert certs.main(["--host-ip", "0.0.0.0", "--out", str(tmp_path / "d")]) == 2  # noqa: S104
    assert certs.main(["--host-ip", "10.8.0.1", "--out", folder, "--force"]) == 0


# --- Fix-A 9: NameConstraints, carpeta restringida, clave aparte, renovación ----------


def _verifies(ca: x509.Certificate, leaf: x509.Certificate, subject) -> bool:
    from cryptography.x509.verification import PolicyBuilder, Store, VerificationError

    verifier = PolicyBuilder().store(Store([ca])).build_server_verifier(subject)
    try:
        verifier.verify(leaf, [])
    except VerificationError:
        return False
    return True


def test_authority_has_critical_name_constraints_for_the_host_ip_and_names(issued):
    ca = load(issued.ca_cert)
    extension = ca.extensions.get_extension_for_class(x509.NameConstraints)
    assert extension.critical
    permitted = extension.value.permitted_subtrees
    assert x509.IPAddress(ipaddress.ip_network("10.8.0.1/32")) in permitted
    assert x509.DNSName("flowner.interno") in permitted
    assert len(permitted) == 2


def test_the_server_certificate_verifies_but_the_authority_cannot_vouch_for_anything_else(issued):
    ca, server = load(issued.ca_cert), load(issued.server_cert)
    assert _verifies(ca, server, x509.IPAddress(ipaddress.ip_address("10.8.0.1")))
    # Con la clave robada de la autoridad no se puede certificar otra IP ni otro sitio.
    ca_key = serialization.load_pem_private_key(issued.ca_key.read_bytes(), None)
    for address, names in (("10.8.0.2", []), ("10.8.0.1", ["banco.example.com"])):
        bad_ip = ipaddress.ip_address(address)
        leaf, _ = certs.issue_server_certificate(ca, ca_key, bad_ip, names)
        subject = x509.DNSName(names[0]) if names else x509.IPAddress(bad_ip)
        assert not _verifies(ca, leaf, subject), (address, names)


def test_without_dns_names_the_whole_dns_space_is_excluded(tmp_path):
    files = create_certificates("10.8.0.1", [], tmp_path / "c")
    extension = load(files.ca_cert).extensions.get_extension_for_class(x509.NameConstraints)
    assert extension.value.excluded_subtrees == [x509.DNSName("")]


def test_the_folder_is_restricted_before_any_key_is_written(tmp_path, monkeypatch):
    folder = tmp_path / "certs"
    events: list[tuple[str, str]] = []
    real = certs.restrict_to_current_user

    def spy(path: Path) -> None:
        # Al restringir la carpeta todavía no existe ninguna clave dentro.
        if path.is_dir():
            events.append(("dir", ",".join(sorted(p.name for p in path.iterdir()))))
        else:
            events.append(("file", path.name))
        real(path)

    monkeypatch.setattr(certs, "restrict_to_current_user", spy)
    create_certificates("10.8.0.1", [], folder)
    assert events[0] == ("dir", "")
    assert [name for kind, name in events if kind == "file"] == ["ca-key.pem", "server.key"]


def test_if_icacls_fails_the_key_is_deleted_and_nothing_is_left(tmp_path, monkeypatch):
    folder = tmp_path / "certs"

    def fail_on_files(path: Path) -> None:
        if not path.is_dir():
            raise CertError("icacls falló")

    monkeypatch.setattr(certs, "restrict_to_current_user", fail_on_files)
    with pytest.raises(CertError, match="icacls"):
        create_certificates("10.8.0.1", [], folder)
    assert list(folder.iterdir()) == []  # ni claves ni certificados


@pytest.mark.skipif(os.name != "nt", reason="icacls solo existe en Windows")
def test_the_certs_folder_has_no_inherited_permissions_on_windows(issued):
    import subprocess

    out = subprocess.run(  # noqa: S603
        [certs._icacls(), str(issued.server_key.parent)], capture_output=True, text=True, check=True
    ).stdout
    assert "(I)" not in out, out
    assert "Everyone" not in out and "BUILTIN\\Users" not in out


def test_ca_key_out_writes_the_authority_key_elsewhere(tmp_path):
    files = create_certificates(
        "10.8.0.1", ["a.interno"], tmp_path / "certs", ca_key_out=tmp_path / "externo" / "claves"
    )
    assert files.ca_key == tmp_path / "externo" / "claves" / "ca-key.pem"
    assert files.ca_key.is_file()
    assert not (tmp_path / "certs" / "ca-key.pem").exists()
    assert sorted(p.name for p in (tmp_path / "certs").iterdir()) == [
        "flowner-ca.crt",
        "server.crt",
        "server.key",
    ]


def test_cli_recommends_moving_the_authority_key_out(tmp_path, capsys):
    assert certs.main(["--host-ip", "10.8.0.1", "--out", str(tmp_path / "c")]) == 0
    assert "--ca-key-out" in capsys.readouterr().out
    args = ["--host-ip", "10.8.0.1", "--out", str(tmp_path / "d")]
    assert certs.main([*args, "--ca-key-out", str(tmp_path / "k")]) == 0
    assert "guárdala fuera del servidor" in capsys.readouterr().out
    assert (tmp_path / "k" / "ca-key.pem").is_file()


def test_renew_server_issues_a_new_certificate_without_touching_the_authority(issued):
    ca_before = issued.ca_cert.read_bytes()
    ca_key_before = issued.ca_key.read_bytes()
    server_before = issued.server_cert.read_bytes()
    key_before = issued.server_key.read_bytes()
    files = certs.renew_server_certificate(
        "10.8.0.1",
        ["flowner.interno"],
        issued.server_cert.parent,
        ca_cert_path=issued.ca_cert,
        ca_key_path=issued.ca_key,
    )
    assert issued.ca_cert.read_bytes() == ca_before
    assert issued.ca_key.read_bytes() == ca_key_before
    assert files.server_cert.read_bytes() != server_before
    assert files.server_key.read_bytes() != key_before
    ca, server = load(issued.ca_cert), load(files.server_cert)
    server.verify_directly_issued_by(ca)
    assert _verifies(ca, server, x509.IPAddress(ipaddress.ip_address("10.8.0.1")))


def test_renew_server_refuses_what_the_authority_cannot_certify(issued):
    with pytest.raises(CertError, match="fuera de lo que permite"):
        certs.renew_server_certificate(
            "10.8.0.77",
            [],
            issued.server_cert.parent,
            ca_cert_path=issued.ca_cert,
            ca_key_path=issued.ca_key,
        )
    with pytest.raises(CertError, match="no está permitido"):
        certs.renew_server_certificate(
            "10.8.0.1",
            ["otro.example.com"],
            issued.server_cert.parent,
            ca_cert_path=issued.ca_cert,
            ca_key_path=issued.ca_key,
        )


def test_renew_server_refuses_a_key_that_does_not_match_the_authority(issued, tmp_path):
    other = create_certificates("10.8.0.1", [], tmp_path / "otra")
    with pytest.raises(CertError, match="no corresponde"):
        certs.renew_server_certificate(
            "10.8.0.1",
            [],
            issued.server_cert.parent,
            ca_cert_path=issued.ca_cert,
            ca_key_path=other.ca_key,
        )


def test_cli_renew_server(issued, capsys):
    folder = str(issued.server_cert.parent)
    args = ["--host-ip", "10.8.0.1", "--dns", "flowner.interno", "--out", folder]
    assert certs.main([*args, "--renew-server"]) == 2  # faltan --ca-cert y --ca-key
    assert "--ca-cert" in capsys.readouterr().err
    code = certs.main(
        [*args, "--renew-server", "--ca-cert", str(issued.ca_cert), "--ca-key", str(issued.ca_key)]
    )
    out = capsys.readouterr().out
    assert code == 0 and "La autoridad no cambió" in out and "PRIVATE KEY" not in out


@pytest.mark.parametrize("dns", [[], ["localhost"]])
def test_openssl_accepts_the_certificate_under_the_name_constraints(tmp_path, dns):
    """Un handshake real con la autoridad restringida (OpenSSL aplica las restricciones)."""
    import socket
    import ssl
    import threading

    files = create_certificates("127.0.0.1", dns, tmp_path / "c")
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(files.server_cert, files.server_key)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def serve() -> None:
        connection, _ = listener.accept()
        try:
            server.wrap_socket(connection, server_side=True).recv(1)
        except OSError:
            pass

    threading.Thread(target=serve, daemon=True).start()
    client = ssl.create_default_context(cafile=str(files.ca_cert))
    with (
        socket.create_connection(("127.0.0.1", listener.getsockname()[1])) as sock,
        client.wrap_socket(sock, server_hostname="127.0.0.1") as tls,
    ):
        assert tls.version()
    listener.close()
