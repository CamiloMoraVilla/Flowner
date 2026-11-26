"""Comprobaciones estáticas de los scripts de Windows y las plantillas de WireGuard de H7.

No ejecutan los scripts: solo los leen y, si hay PowerShell, los pasan por su analizador sintáctico
(sin correrlos). Los scripts crean usuarios, reglas de cortafuegos y tareas programadas.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
NAMES = [
    "create-service-user",
    "install-service",
    "serve",
    "firewall",
    "update",
    "backup",
    "restore",
    "test-restore",
    "schedule-backups",
    "pg-test",
]
# Los que cambian el sistema deben pedir confirmación y soportar -WhatIf.
SYSTEM_CHANGING = [
    "create-service-user",
    "install-service",
    "firewall",
    "update",
    "schedule-backups",
]
# Todos los archivos .ps1 de H7 (incluye las funciones comunes, que no se ejecutan solas).
ALL_FILES = [*NAMES, "_comun"]


def text_of(name: str) -> str:
    return (SCRIPTS / f"{name}.ps1").read_text(encoding="utf-8-sig")


@pytest.mark.parametrize("name", NAMES)
def test_scripts_support_whatif_and_use_strict_mode(name):
    text = text_of(name)
    assert "SupportsShouldProcess" in text
    assert "Set-StrictMode -Version Latest" in text
    assert "$ErrorActionPreference = 'Stop'" in text
    assert "$PSCmdlet.ShouldProcess(" in text


@pytest.mark.parametrize("name", SYSTEM_CHANGING)
def test_system_changing_scripts_ask_for_confirmation(name):
    assert "ConfirmImpact = 'High'" in text_of(name)


@pytest.mark.parametrize("name", ALL_FILES)
def test_scripts_do_not_use_invoke_expression_or_hide_secrets_in_plain_text(name):
    text = text_of(name)
    assert not re.search(r"Invoke-Expression|\biex\b", text, re.IGNORECASE)
    assert "-AsPlainText" not in text.replace(
        "ConvertTo-SecureString -String $clave -AsPlainText -Force", ""
    )
    assert not re.search(r"password\s*=\s*['\"][^'\"$]+['\"]", text, re.IGNORECASE)


@pytest.mark.parametrize("name", ALL_FILES)
def test_scripts_are_utf8_with_bom_so_windows_powershell_reads_the_accents(name):
    assert (SCRIPTS / f"{name}.ps1").read_bytes().startswith(b"\xef\xbb\xbf")


@pytest.mark.parametrize("shell_name", ["powershell", "pwsh"])
@pytest.mark.parametrize("name", ALL_FILES)
def test_scripts_parse_without_errors(name, shell_name):
    shell = shutil.which(shell_name)
    if shell is None:
        pytest.skip(f"No hay {shell_name}")
    path = str(SCRIPTS / f"{name}.ps1").replace("'", "''")
    command = (
        "$errors = $null; $tokens = $null; "
        f"[void][System.Management.Automation.Language.Parser]::ParseFile('{path}', "
        "[ref]$tokens, [ref]$errors); "
        "if ($errors.Count -gt 0) { $errors | ForEach-Object { $_.Message }; exit 1 }"
    )
    result = subprocess.run(  # noqa: S603
        [shell, "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_firewall_defaults_are_the_vpn_subnet_and_port_8443():
    text = text_of("firewall")
    assert "$AllowedSubnet = '10.8.0.0/24'" in text
    assert "$Port = 8443" in text
    assert "Protocol      = 'TCP'" in text and "RemoteAddress = $AllowedSubnet" in text
    assert "LocalPort     = $Port" in text
    assert "no se abre a ninguna otra red" in text.lower()
    assert "0.0.0.0/0" not in text


def test_service_user_is_never_an_administrator():
    text = text_of("create-service-user")
    assert "Add-LocalGroupMember -Group 'Administrators'" not in text
    assert "Administradores" in text  # solo como quien conserva acceso, no como grupo de la cuenta
    assert "fuera del repositorio" in text


def test_install_service_runs_serve_as_the_service_user_with_restart():
    text = text_of("install-service")
    assert "-AtStartup" in text
    assert "-RestartCount" in text
    assert "serve.ps1" in text
    assert "-RunLevel Limited" in text


def test_update_script_backs_up_before_migrating_and_checks_health():
    text = text_of("update")
    assert text.index("backup.ps1") < text.index("alembic upgrade head")
    assert "app.ops.serve --health" in text
    assert "git reset --hard" in text and "alembic downgrade" in text


def test_update_script_reapplies_roles_after_migrating_and_rechecks_with_the_preflight():
    text = text_of("update")
    migrate = text.index("alembic upgrade head' $backend")
    roles = text.index("        Invoke-RolesSql")
    build = text.index("npm run build' $frontend")
    assert migrate < roles < text.index("        Test-Preflight") < build
    for variable in (
        "FLOWNER_OWNER_PASSWORD",
        "FLOWNER_APP_PASSWORD",
        "FLOWNER_BACKUP_PASSWORD",
        "PGPASSWORD",
    ):
        assert variable in text
    assert "app.ops.preflight" in text
    assert "sql\\roles.sql" in text
    assert "-w " in text  # psql nunca se queda esperando una contraseña


# --- WireGuard ------------------------------------------------------------------------------------

WG = ROOT / "docs" / "wireguard"


def test_wireguard_templates_have_no_real_keys():
    key = re.compile(r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=")
    for name in ("servidor.conf.plantilla", "cliente.conf.plantilla", "README.md"):
        text = (WG / name).read_text(encoding="utf-8")
        assert not key.search(text), f"{name} parece traer una clave de WireGuard"
        assert not re.search(r"^PrivateKey\s*=\s*(?!<)\S+", text, re.MULTILINE), name


def test_wireguard_templates_use_the_vpn_subnet_and_placeholders():
    server = (WG / "servidor.conf.plantilla").read_text(encoding="utf-8")
    client = (WG / "cliente.conf.plantilla").read_text(encoding="utf-8")
    assert "Address = 10.8.0.1/24" in server and "<CLAVE_PRIVADA_DEL_SERVIDOR>" in server
    assert "<CLAVE_PRIVADA_DEL_CLIENTE>" in client and "AllowedIPs = 10.8.0.1/32" in client
    assert len(re.findall(r"^\[Peer\]", server, re.MULTILINE)) == 4


# --- Controles de la ola 3 (Fix-B) ---------------------------------------------------------------


def run_powershell(*args: str, shell_name: str = "powershell") -> subprocess.CompletedProcess[str]:
    shell = shutil.which(shell_name)
    if shell is None:
        pytest.skip(f"No hay {shell_name}")
    # Un PSModulePath heredado de PowerShell 7 impide que Windows PowerShell 5.1 cargue sus módulos.
    env = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
    return subprocess.run(  # noqa: S603
        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", *args],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=env,
    )


@pytest.mark.parametrize(
    "name", ["create-service-user", "install-service", "schedule-backups", "update"]
)
def test_scripts_that_install_or_update_check_the_project_tree_first(name):
    text = text_of(name)
    assert ". (Join-Path $PSScriptRoot '_comun.ps1')" in text
    assert "Assert-ArbolProtegido -Raiz $raiz -SoloAvisar:$WhatIfPreference" in text


def test_common_functions_check_the_wide_groups_by_sid_and_the_key_paths():
    text = text_of("_comun")
    for sid in ("S-1-5-11", "S-1-5-32-545", "S-1-1-0"):
        assert sid in text
    for path in (
        "scripts",
        "backend\\app",
        "backend\\.venv\\Scripts",
        "frontend\\dist",
        "backend\\.env",
    ):
        assert f"'{path}'" in text, path
    assert "function Assert-ArbolProtegido" in text
    assert "-AplicarPermisosArbol" in text  # el mensaje explica cómo arreglarlo
    assert "C:\\Flowner" in text


def test_service_user_script_works_by_sid_in_any_windows_language():
    text = text_of("create-service-user")
    for sid in ("S-1-5-32-544", "S-1-5-18", "S-1-5-32-545"):
        assert sid in text
    assert "BUILTIN\\Administrators" not in text
    assert "SYSTEM:$" not in text and '"SYSTEM:' not in text
    assert "-Group 'Users'" not in text and "-Group 'Administrators'" not in text
    assert "Add-LocalGroupMember -SID" in text and "Remove-LocalGroupMember -SID" in text
    # Sin SilentlyContinue que oculte fallos reales (solo la limpieza de la carpeta temporal).
    assert text.count("SilentlyContinue") <= 1


def test_service_user_script_denies_logon_and_grants_batch_and_protects_the_tree():
    text = text_of("create-service-user")
    for right in (
        "SeBatchLogonRight",
        "SeDenyInteractiveLogonRight",
        "SeDenyNetworkLogonRight",
        "SeDenyRemoteInteractiveLogonRight",
    ):
        assert right in text
    assert "secedit.exe" in text
    assert "[switch] $AplicarPermisosArbol" in text
    assert "(OI)(CI)F" in text and "(OI)(CI)RX" in text
    assert "'/inheritance:r'" in text


def test_install_service_uses_full_powershell_path_ten_retries_and_refuses_admins():
    text = text_of("install-service")
    assert "Get-RutaPowerShell" in text
    assert "-Execute 'powershell.exe'" not in text
    assert "-RestartCount 10" in text
    assert "Test-CuentaEsAdministradora" in text


def test_serve_waits_for_the_vpn_address_and_postgres_and_rotates_logs():
    text = text_of("serve")
    assert "$esperaMaximaSegundos = 300" in text
    assert "Test-IpEnInterfaz" in text and "Test-PuertoAbierto" in text
    assert "serve-err" in text and "yyyyMMdd-HHmmss" in text
    assert "$registrosAConservar = 5" in text
    assert ".old" not in text
    assert "PYTHONDONTWRITEBYTECODE" in text


def test_firewall_validates_private_subnet_and_binds_the_rule_locally():
    text = text_of("firewall")
    assert "Get-NetFirewallProfile -All" in text
    assert "Test-EsRedPrivada" in text and "$prefijo -lt 16" in text
    assert "LocalAddress" in text and "InterfaceAlias" in text
    assert "python" in text.lower() and "Get-NetFirewallApplicationFilter" in text


@pytest.mark.parametrize("subnet", ["128.0.0.0/1", "8.8.0.0/16", "172.16.0.0/12", "10.0.0.0/8"])
def test_firewall_rejects_public_or_too_wide_subnets_without_changing_anything(subnet):
    result = run_powershell(
        "-File", str(SCRIPTS / "firewall.ps1"), "-AllowedSubnet", subnet, "-WhatIf"
    )
    assert result.returncode != 0
    assert "no se acepta" in result.stderr + result.stdout


def test_firewall_pattern_rejects_the_whole_internet():
    result = run_powershell(
        "-File", str(SCRIPTS / "firewall.ps1"), "-AllowedSubnet", "0.0.0.0/0", "-WhatIf"
    )
    assert result.returncode != 0


def test_update_script_rolls_back_data_before_code_and_distinguishes_failures():
    text = text_of("update")
    rollback = text[text.index("Volviendo atrás...") :]
    assert rollback.index("alembic downgrade $revisionPrevia") < rollback.index(
        "git reset --hard $previo"
    )
    assert "$detenido" in text and "$tocado" in text
    # Si no se tocó nada, solo se vuelve a arrancar el servidor.
    assert "antes de cambiar nada" in text
    assert "'Caido'" in text and "'NoVerificable'" in text and "flowner-ca.crt" in text
    assert "Con -NoPull el código no vuelve" in text


def test_update_script_uses_resolved_absolute_tool_paths():
    text = text_of("update")
    for tool in ("git.exe", "npm.cmd", "psql.exe"):
        assert f"Resolve-Herramienta '{tool}'" in text
    assert "Get-RutaPowerShell" in text and "Assert-HerramientaSegura" in text
    assert not re.search(r"&\s+(git|npm|psql)\b", text)
    assert not re.search(r"&\s+powershell(\.exe)?\b", text)


def test_restore_script_never_prints_the_password_of_the_url():
    text = text_of("restore")
    assert "Get-UrlEnmascarada" in text
    assert "ShouldProcess($TargetUrl" not in text
    assert "Restaurar '$File' en '$TargetUrl'" not in text
    assert "ValidatePattern('^(postgresql" not in text  # su mensaje de error repetiría la URL


@pytest.mark.parametrize("separator", ["/", ""])
def test_restore_whatif_and_errors_do_not_leak_the_password(separator):
    secret = f"Cl4v3{separator}Sup3rSecreta"
    url = f"postgresql+psycopg://flowner_owner:{secret}@127.0.0.1:5432/destino"
    result = run_powershell(
        "-File", str(SCRIPTS / "restore.ps1"), "-File", "x.dump", "-TargetUrl", url, "-WhatIf"
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "Sup3rSecreta" not in output and "Cl4v3" not in output
    assert "***" in output


def test_schedule_backups_uses_full_powershell_path_and_checks_backup_dir_acl():
    text = text_of("schedule-backups")
    assert "Get-RutaPowerShell" in text
    assert "-Execute 'powershell.exe'" not in text
    assert "BACKUP_DIR" in text and "-AplicarPermisosCopias" in text
    assert "S-1-5-32-544" in text and "S-1-5-18" in text
    for needle in (".env.backup", ".env.restore", "BACKUP_PG_URL", "RESTORE_PG_URL", "BitLocker"):
        assert needle in text, needle


def test_backup_scripts_load_their_own_environment_file_without_printing_values():
    for name, env in (("backup", ".env.backup"), ("test-restore", ".env.restore")):
        text = text_of(name)
        assert "Import-ArchivoEnv" in text and env in text
        assert "$EnvFile" in text


def test_pg_test_validates_database_names_before_dropping():
    text = text_of("pg-test")
    assert "^flowner_[a-z0-9_]+$" in text
    assert text.index("^flowner_[a-z0-9_]+$") < text.index("DROP DATABASE")


def test_ps_helpers_parse_urls_without_exposing_passwords_and_detect_writable_folders(tmp_path):
    common = str(SCRIPTS / "_comun.ps1").replace("'", "''")
    folder = str(tmp_path).replace("'", "''")
    snippet = f"""
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. '{common}'
Get-UrlEnmascarada 'postgresql://u:pa/ss@w@h:1/db'
(Get-DestinoBaseDatos 'postgresql+psycopg://u:p%40@10.0.0.5:5433/x').Puerto
'antes=' + @(Get-ProblemasAcl -Ruta '{folder}').Count
& icacls.exe '{folder}' /grant '*S-1-5-11:(OI)(CI)M' | Out-Null
'despues=' + @(Get-ProblemasAcl -Ruta '{folder}').Count
"""
    result = run_powershell("-Command", snippet)
    assert result.returncode == 0, result.stdout + result.stderr
    lines = result.stdout.split()
    assert "postgresql://u:***@h:1/db" in lines
    assert "5433" in lines
    assert "antes=0" in lines and "despues=1" in lines
