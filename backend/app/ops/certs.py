"""Autoridad certificadora propia y certificado del servidor, para HTTPS dentro de la VPN.

    python -m app.ops.certs --host-ip 10.8.0.1 [--dns flowner.interno] [--out certs] [--force]

Crea en la carpeta de salida (por omisión `certs\\` en la raíz del proyecto):

- `flowner-ca.crt`: certificado de la autoridad (5 años). Es lo único que se reparte a los PC
  del equipo para que confíen en el servidor.
- `ca-key.pem`: clave privada de la autoridad. Solo sirve para emitir certificados nuevos: debe
  guardarse aparte (fuera del servidor) una vez emitido el del servidor; el servicio no la lee.
- `server.crt` y `server.key`: certificado (1 año, con la IP y los nombres en el SAN) y clave
  del servidor, que usa uvicorn.

Las claves se guardan sin cifrar (el servicio arranca solo) pero con permisos solo para el
usuario actual: `icacls` sin herencia en Windows y modo 600 en el resto. Se niega a sobrescribir
sin `--force`. Nunca imprime claves.
"""

import argparse
import getpass
import ipaddress
import os
import re
import subprocess  # nosec B404
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric.types import CertificateIssuerPrivateKeyTypes
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app import clock
from app.config import PROJECT_ROOT

CA_VALID_DAYS = 5 * 365
SERVER_VALID_DAYS = 365
ALGORITHMS = ("ecdsa", "rsa")
CA_FILE = "flowner-ca.crt"
CA_KEY_FILE = "ca-key.pem"
SERVER_CERT_FILE = "server.crt"
SERVER_KEY_FILE = "server.key"
_DNS_NAME = re.compile(
    r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)


class CertError(Exception):
    """Error de uso con mensaje en español, listo para mostrarse."""


@dataclass(frozen=True)
class CertFiles:
    ca_cert: Path
    ca_key: Path
    server_cert: Path
    server_key: Path


def _new_key(algorithm: str) -> ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey:
    if algorithm == "rsa":
        return rsa.generate_private_key(public_exponent=65537, key_size=3072)
    return ec.generate_private_key(ec.SECP256R1())


def _signature_hash() -> hashes.SHA256:
    return hashes.SHA256()


def validate_inputs(
    host_ip: str, dns_names: Sequence[str]
) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, list[str]]:
    try:
        address = ipaddress.ip_address(host_ip)
    except ValueError as error:
        raise CertError(f"«{host_ip}» no es una dirección IP válida.") from error
    if address.is_unspecified or address.is_multicast:
        raise CertError("La IP del servidor debe ser una dirección concreta, no 0.0.0.0 ni ::.")
    names = []
    for name in dns_names:
        if not _DNS_NAME.match(name):
            raise CertError(f"«{name}» no es un nombre DNS válido.")
        names.append(name.lower())
    return address, names


def _host_network(
    host_ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    return ipaddress.ip_network(host_ip)  # /32 o /128: solo esa dirección


def name_constraints(
    host_ip: ipaddress.IPv4Address | ipaddress.IPv6Address, dns_names: Sequence[str]
) -> x509.NameConstraints:
    """Lo único que esta autoridad puede certificar: la IP del servidor (/32) y los nombres DNS
    dados. Si le roban la clave no sirve para suplantar otros sitios en los PC del equipo.

    Sin nombres DNS se excluye todo el espacio DNS (subárbol vacío), no solo se omite.
    """
    permitted: list[x509.GeneralName] = [x509.IPAddress(_host_network(host_ip))]
    permitted.extend(x509.DNSName(name) for name in dns_names)
    excluded = None if dns_names else [x509.DNSName("")]
    return x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=excluded)


def generate_authority(
    algorithm: str = "ecdsa",
    *,
    host_ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None,
    dns_names: Sequence[str] = (),
) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey]:
    """Crea la autoridad: 5 años, `pathlen:0`, solo firma de certificados y, si se da la IP,
    con `NameConstraints` críticas (solo esa IP y esos nombres).
    """
    key = _new_key(algorithm)
    now = clock.now()
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Flowner"),
            x509.NameAttribute(NameOID.COMMON_NAME, "Flowner CA"),
        ]
    )
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=CA_VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
    )
    if host_ip is not None:
        builder = builder.add_extension(name_constraints(host_ip, dns_names), critical=True)
    return builder.sign(key, _signature_hash()), key


def issue_server_certificate(
    ca_cert: x509.Certificate,
    ca_key: CertificateIssuerPrivateKeyTypes,
    host_ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    dns_names: Sequence[str],
    algorithm: str = "ecdsa",
) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey]:
    """Crea el certificado del servidor: 1 año, SAN con la IP y los nombres, solo `serverAuth`."""
    key = _new_key(algorithm)
    now = clock.now()
    # Sin nombres DNS el CN no es un nombre de host (OpenSSL lo compararía con las restricciones DNS
    # de la autoridad); la identidad del servidor es la IP del SAN.
    common_name = dns_names[0] if dns_names else "Flowner servidor"
    san: list[x509.GeneralName] = [x509.IPAddress(host_ip)]
    san.extend(x509.DNSName(name) for name in dns_names)
    builder = (
        x509.CertificateBuilder()
        .subject_name(
            x509.Name(
                [
                    x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Flowner"),
                    x509.NameAttribute(NameOID.COMMON_NAME, common_name),
                ]
            )
        )
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=SERVER_VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=algorithm == "rsa",
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
    )
    return builder.sign(ca_key, _signature_hash()), key


def _certificate_pem(certificate: x509.Certificate) -> bytes:
    return certificate.public_bytes(serialization.Encoding.PEM)


def _key_pem(key: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _icacls() -> str:
    return str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "icacls.exe")


def _account() -> str:
    user = getpass.getuser()
    domain = os.environ.get("USERDOMAIN")
    return f"{domain}\\{user}" if domain else user


def restrict_to_current_user(path: Path) -> None:
    """Deja el archivo o la carpeta accesible solo para el usuario actual, sin permisos
    heredados. Si no se logra, lanza `CertError` (quien llama borra lo que haya escrito).
    """
    if os.name == "nt":
        grant = f"{_account()}:(OI)(CI)F" if path.is_dir() else f"{_account()}:(F)"
        # Lista fija de argumentos y sin shell: nada de lo que escribe el usuario se interpreta.
        result = subprocess.run(  # noqa: S603  # nosec B603
            [_icacls(), str(path), "/inheritance:r", "/grant:r", grant],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise CertError(
                f"No se pudieron restringir los permisos de «{path.name}» con icacls. "
                "No se guardó ninguna clave: corrige los permisos y vuelve a intentarlo."
            )
    else:
        path.chmod(0o700 if path.is_dir() else 0o600)


def _prepare_folder(folder: Path) -> None:
    """Crea la carpeta (si no existe) y la restringe ANTES de escribir ninguna clave."""
    folder.mkdir(parents=True, exist_ok=True)
    restrict_to_current_user(folder)


def _write(path: Path, data: bytes, *, private: bool, force: bool) -> None:
    if private:
        # Se crea ya sin permisos para el resto (en POSIX) y se acota con icacls en Windows; si
        # icacls falla el archivo se borra y se aborta: una clave nunca queda con permisos de más.
        descriptor = os.open(
            path,
            os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if force else os.O_EXCL),
            0o600,
        )
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
            restrict_to_current_user(path)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    else:
        with path.open("wb" if force else "xb") as handle:
            handle.write(data)


def _remove_written(paths: Sequence[Path]) -> None:
    for path in paths:
        path.unlink(missing_ok=True)


def create_certificates(
    host_ip: str,
    dns_names: Sequence[str] = (),
    out_dir: Path | None = None,
    *,
    algorithm: str = "ecdsa",
    force: bool = False,
    ca_key_out: Path | None = None,
) -> CertFiles:
    """Crea la autoridad y el certificado del servidor y los guarda en `out_dir`.

    `ca_key_out` es una carpeta distinta para `ca-key.pem` (por ejemplo, un disco externo): la
    clave de la autoridad no tiene por qué estar en el servidor.
    """
    if algorithm not in ALGORITHMS:
        raise CertError(f"Algoritmo no admitido: {algorithm}. Usa ecdsa o rsa.")
    address, names = validate_inputs(host_ip, dns_names)
    target = Path(out_dir) if out_dir is not None else PROJECT_ROOT / "certs"
    key_folder = Path(ca_key_out) if ca_key_out is not None else target
    files = CertFiles(
        ca_cert=target / CA_FILE,
        ca_key=key_folder / CA_KEY_FILE,
        server_cert=target / SERVER_CERT_FILE,
        server_key=target / SERVER_KEY_FILE,
    )
    existing = [
        str(p)
        for p in (files.ca_cert, files.ca_key, files.server_cert, files.server_key)
        if p.exists()
    ]
    if existing and not force:
        raise CertError(
            f"Ya existen {', '.join(existing)}. Usa --force para reemplazarlos "
            "(los PC tendrán que volver a instalar flowner-ca.crt)."
        )

    ca_cert, ca_key = generate_authority(algorithm, host_ip=address, dns_names=names)
    server_cert, server_key = issue_server_certificate(ca_cert, ca_key, address, names, algorithm)

    # Las carpetas se restringen antes de escribir ninguna clave; las claves van primero y los
    # certificados (que no son secretos) al final.
    _prepare_folder(target)
    if key_folder != target:
        _prepare_folder(key_folder)
    written: list[Path] = []
    try:
        for path, data in (
            (files.ca_key, _key_pem(ca_key)),
            (files.server_key, _key_pem(server_key)),
        ):
            written.append(path)
            _write(path, data, private=True, force=force)
        for path, data in (
            (files.ca_cert, _certificate_pem(ca_cert)),
            (files.server_cert, _certificate_pem(server_cert)),
        ):
            written.append(path)
            _write(path, data, private=False, force=force)
    except BaseException:
        _remove_written(written)
        raise
    return files


def _constraints_of(ca_cert: x509.Certificate) -> x509.NameConstraints | None:
    try:
        return ca_cert.extensions.get_extension_for_class(x509.NameConstraints).value
    except x509.ExtensionNotFound:
        return None


def _check_within_constraints(
    constraints: x509.NameConstraints | None,
    host_ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    names: Sequence[str],
) -> None:
    """La autoridad solo puede certificar lo que sus `NameConstraints` permiten: si el nuevo
    certificado se saldría de ellas, los PC lo rechazarían; se avisa antes de emitirlo.
    """
    if constraints is None:
        return
    permitted = constraints.permitted_subtrees or []
    networks = [g.value for g in permitted if isinstance(g, x509.IPAddress)]
    allowed_dns = [g.value.lower() for g in permitted if isinstance(g, x509.DNSName)]
    if networks and not any(host_ip in network for network in networks):
        raise CertError(
            f"La IP {host_ip} está fuera de lo que permite la autoridad ({networks[0]}): "
            "hay que crear una autoridad nueva (sin --renew-server)."
        )
    for name in names:
        if not any(name == base or name.endswith("." + base) for base in allowed_dns):
            raise CertError(
                f"El nombre «{name}» no está permitido por la autoridad: hay que crear una "
                "autoridad nueva (sin --renew-server)."
            )


def renew_server_certificate(
    host_ip: str,
    dns_names: Sequence[str],
    out_dir: Path | None,
    *,
    ca_cert_path: Path,
    ca_key_path: Path,
    algorithm: str = "ecdsa",
) -> CertFiles:
    """Emite un certificado y una clave NUEVOS del servidor con la autoridad existente.

    La autoridad no cambia (los PC no tienen que reinstalar nada). Reemplaza `server.crt` y
    `server.key` en `out_dir`.
    """
    if algorithm not in ALGORITHMS:
        raise CertError(f"Algoritmo no admitido: {algorithm}. Usa ecdsa o rsa.")
    address, names = validate_inputs(host_ip, dns_names)
    try:
        ca_cert = x509.load_pem_x509_certificate(Path(ca_cert_path).read_bytes())
        loaded = serialization.load_pem_private_key(Path(ca_key_path).read_bytes(), password=None)
    except (OSError, ValueError, TypeError) as error:
        raise CertError(
            f"No se pudo leer la autoridad ({type(error).__name__}): revisa --ca-cert y --ca-key."
        ) from error
    if not isinstance(loaded, ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey):
        raise CertError("La clave de la autoridad no es ECDSA ni RSA.")
    public = serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    if loaded.public_key().public_bytes(*public) != ca_cert.public_key().public_bytes(*public):
        raise CertError("La clave de la autoridad no corresponde a su certificado.")
    if ca_cert.not_valid_after_utc <= clock.now():
        raise CertError("La autoridad está vencida: hay que crear una nueva (sin --renew-server).")
    _check_within_constraints(_constraints_of(ca_cert), address, names)

    target = Path(out_dir) if out_dir is not None else PROJECT_ROOT / "certs"
    files = CertFiles(
        ca_cert=Path(ca_cert_path),
        ca_key=Path(ca_key_path),
        server_cert=target / SERVER_CERT_FILE,
        server_key=target / SERVER_KEY_FILE,
    )
    server_cert, server_key = issue_server_certificate(ca_cert, loaded, address, names, algorithm)
    _prepare_folder(target)
    written: list[Path] = []
    try:
        written.append(files.server_key)
        _write(files.server_key, _key_pem(server_key), private=True, force=True)
        written.append(files.server_cert)
        _write(files.server_cert, _certificate_pem(server_cert), private=False, force=True)
    except BaseException:
        _remove_written(written)
        raise
    return files


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.ops.certs",
        description="Crea la autoridad propia y el certificado HTTPS del servidor de Flowner.",
    )
    parser.add_argument(
        "--host-ip", required=True, help="IP del servidor en la VPN, p. ej. 10.8.0.1"
    )
    parser.add_argument(
        "--dns", action="append", default=[], help="nombre DNS adicional (repetible)"
    )
    parser.add_argument(
        "--out", type=Path, default=None, help="carpeta de salida (por omisión certs)"
    )
    parser.add_argument(
        "--ca-key-out",
        type=Path,
        default=None,
        help="carpeta donde se escribe ca-key.pem, fuera del servidor (p. ej. un disco externo)",
    )
    parser.add_argument("--algorithm", choices=ALGORITHMS, default="ecdsa")
    parser.add_argument("--force", action="store_true", help="sobrescribir archivos existentes")
    parser.add_argument(
        "--renew-server",
        action="store_true",
        help="emite un certificado nuevo del servidor con la autoridad existente "
        "(no cambia la autoridad); requiere --ca-cert y --ca-key",
    )
    parser.add_argument(
        "--ca-cert", type=Path, default=None, help="flowner-ca.crt (--renew-server)"
    )
    parser.add_argument("--ca-key", type=Path, default=None, help="ca-key.pem (--renew-server)")
    args = parser.parse_args(argv)

    try:
        if args.renew_server:
            if args.ca_cert is None or args.ca_key is None:
                raise CertError("--renew-server necesita --ca-cert y --ca-key.")
            if args.ca_key_out is not None:
                raise CertError("--ca-key-out no se usa con --renew-server.")
            files = renew_server_certificate(
                args.host_ip,
                args.dns,
                args.out,
                ca_cert_path=args.ca_cert,
                ca_key_path=args.ca_key,
                algorithm=args.algorithm,
            )
            print(f"Certificado del servidor renovado en «{files.server_cert.parent}».")
            print("- La autoridad no cambió: los PC del equipo no tienen que hacer nada.")
            print("- Reinicia el servicio para que use el certificado nuevo.")
            return 0
        files = create_certificates(
            args.host_ip,
            args.dns,
            args.out,
            algorithm=args.algorithm,
            force=args.force,
            ca_key_out=args.ca_key_out,
        )
    except CertError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(
            f"Error: no se pudo escribir en la carpeta de salida ({error.strerror}).",
            file=sys.stderr,
        )
        return 1

    print(f"Certificados creados en «{files.server_cert.parent}».")
    print(f"- Repartir a los PC del equipo: {files.ca_cert.name}")
    print(f"- Usa el servidor: {files.server_cert.name} y {files.server_key.name}")
    if files.ca_key.parent == files.server_cert.parent:
        print(
            f"- SACA {files.ca_key.name} del servidor (a un disco externo o a otro equipo): solo "
            "sirve para emitir certificados y el servidor no la necesita. Para evitarlo la "
            "próxima vez usa --ca-key-out <carpeta>. El arranque (preflight) falla mientras "
            "siga junto al certificado del servidor."
        )
    else:
        print(
            f"- {files.ca_key.name} quedó en «{files.ca_key.parent}»: guárdala fuera del servidor."
        )
    print("- Para renovar el certificado del servidor sin cambiar la autoridad: --renew-server.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
