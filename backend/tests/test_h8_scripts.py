"""Comprobaciones de los scripts de base de datos de H8 (setup-db.ps1 y db-update.ps1).

Casi todo es estático (se leen los archivos) o corre los scripts con -WhatIf / contra una carpeta
sin psql, que no cambian nada. La prueba contra PostgreSQL real solo corre con
`FLOWNER_TEST_DATABASE_URL` (el portátil de `tools\\`), con roles y base de nombres únicos
`flowner_h8t_*` / `flowner_h8_*` que borra al terminar.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
MAIN_SCRIPTS = ["setup-db", "db-update"]
ALL_FILES = [*MAIN_SCRIPTS, "_db"]
IS_WINDOWS = sys.platform == "win32"


def text_of(name: str) -> str:
    return (SCRIPTS / f"{name}.ps1").read_text(encoding="utf-8-sig")


def code_of(name: str) -> str:
    """El script sin la ayuda comentada (<# ... #>) ni los comentarios de línea."""
    text = re.sub(r"<#.*?#>", "", text_of(name), flags=re.DOTALL)
    return "\n".join(re.sub(r"(^|\s)#.*$", "", line) for line in text.splitlines())


def run_powershell(
    *args: str, shell_name: str = "powershell", timeout: int = 180
) -> subprocess.CompletedProcess[str]:
    shell = shutil.which(shell_name)
    if shell is None:
        pytest.skip(f"No hay {shell_name}")
    # Un PSModulePath heredado de PowerShell 7 impide que Windows PowerShell 5.1 cargue sus módulos.
    env = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
    return subprocess.run(  # noqa: S603
        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        env=env,
    )


def flat(text: str) -> str:
    """Espacios y saltos de línea normalizados: PowerShell parte las advertencias a 120 columnas."""
    return " ".join(text.split())


def run_snippet(
    tmp_path: Path, snippet: str, shell_name: str = "powershell", timeout: int = 180
) -> subprocess.CompletedProcess[str]:
    """Corre un fragmento de PowerShell (con BOM, para que lea los acentos) desde un archivo."""
    file = tmp_path / f"snippet-{uuid.uuid4().hex[:8]}.ps1"
    # La salida se pide en UTF-8: Windows PowerShell 5.1 usaría la página de códigos OEM.
    file.write_text(
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n" + snippet, encoding="utf-8-sig"
    )
    return run_powershell("-File", str(file), shell_name=shell_name, timeout=timeout)


# --- Forma de los archivos --------------------------------------------------------------------


@pytest.mark.parametrize("name", ALL_FILES)
def test_files_are_utf8_with_bom_so_windows_powershell_reads_the_accents(name):
    assert (SCRIPTS / f"{name}.ps1").read_bytes().startswith(b"\xef\xbb\xbf")


@pytest.mark.parametrize("shell_name", ["powershell", "pwsh"])
@pytest.mark.parametrize("name", ALL_FILES)
def test_files_parse_without_errors(name, shell_name):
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


@pytest.mark.parametrize("name", MAIN_SCRIPTS)
def test_main_scripts_support_whatif_ask_for_confirmation_and_use_strict_mode(name):
    text = text_of(name)
    assert "[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]" in text
    assert "Set-StrictMode -Version Latest" in text
    assert "$ErrorActionPreference = 'Stop'" in text
    assert "$PSCmdlet.ShouldProcess(" in text
    assert ". (Join-Path $PSScriptRoot '_comun.ps1')" in text
    assert ". (Join-Path $PSScriptRoot '_db.ps1')" in text
    assert "Assert-ArbolProtegido -Raiz $raiz -SoloAvisar:$soloAvisar" in text
    assert "Assert-HerramientaSegura" in text


@pytest.mark.parametrize("name", ALL_FILES)
def test_files_do_not_use_invoke_expression_or_plain_text_secrets(name):
    text = text_of(name)
    assert not re.search(r"Invoke-Expression|\biex\b", text, re.IGNORECASE)
    assert "-AsPlainText" not in text
    assert not re.search(r"password\s*=\s*['\"][^'\"$]+['\"]", text, re.IGNORECASE)


@pytest.mark.parametrize("name", ALL_FILES)
def test_files_use_sids_and_never_group_names(name):
    code = code_of(name)
    # Nada de nombres de cuenta o grupo en las llamadas a icacls ni en ningún otro lugar.
    assert not re.search(
        r"\b(BUILTIN|NT AUTHORITY)\\|\b(Everyone|Todos)\b|\"?\*?(Administrators|Administradores|"
        r"SYSTEM|Authenticated Users|Users)\"?\s*:",
        code,
    )
    assert not re.search(r"/grant:?r?\s+['\"]?(?!\*)[A-Za-z]", code)
    if name == "_db":
        assert "S-1-5-18" in code and "S-1-5-32-544" in code
        assert "/inheritance:r" in code and "/grant:r" in code
        assert "WindowsIdentity]::GetCurrent().User.Value" in code


def test_passwords_never_travel_on_the_command_line_or_the_log():
    db = text_of("_db")
    # Las contraseñas y la URL del dueño van por variables de entorno del proceso hijo...
    assert "PGPASSWORD" in db
    for variable in (
        "FLOWNER_OWNER_PASSWORD",
        "FLOWNER_APP_PASSWORD",
        "FLOWNER_BACKUP_PASSWORD",
    ):
        assert variable in db
    # ... que se restauran siempre, aunque el comando falle.
    use_env = db[db.index("function Use-Entorno") : db.index("function New-ClaveAleatoria")]
    assert "finally" in use_env and "SetEnvironmentVariable" in use_env
    # psql nunca pide la contraseña (-w), no lee ~/.psqlrc (-X) ni la recibe como argumento.
    assert "'-w', '-X'" in db
    for name in ALL_FILES:
        code = code_of(name)
        assert not re.search(r"--password|\s-W\s|PGPASSFILE", code)
        assert not re.search(r"\$env:(DATABASE_URL|PGPASSWORD|FLOWNER_\w+_PASSWORD)\s*=", code)
    # La salida de psql y alembic pasa por el filtro de secretos antes de mostrarse.
    assert "Hide-Secretos" in db[db.index("function Invoke-ProcesoNativo") :]
    # No se imprimen las contraseñas ni las URL con contraseña.
    for name in MAIN_SCRIPTS:
        code = code_of(name)
        assert not re.search(
            r"Write-(Host|Output|Warning|Verbose)[^\n]*\$(claves|claveSuper|urlDueno|url\b)", code
        )
        assert not re.search(
            r"Write-(Host|Output|Warning|Verbose)[^\n]*\$\(?\s*\$?(claves|datos)\.(Owner|App|Backup|Clave)",
            code,
        )


# --- Parámetros -------------------------------------------------------------------------------


@pytest.mark.parametrize("name", MAIN_SCRIPTS)
def test_connection_parameters_and_defaults(name):
    text = text_of(name)
    assert "[string] $PgBin = 'C:\\Program Files\\PostgreSQL\\18\\bin'" in text
    assert "[string] $PgHost = '127.0.0.1'" in text
    assert "[int] $PgPort = 5432" in text
    assert "[string] $PgSuperuser = 'postgres'" in text
    assert "[string] $DatabaseName = 'flowner'" in text
    assert "[string] $OwnerRole = 'flowner_owner'" in text
    assert "[string] $AppRole = 'flowner_app'" in text
    assert "[string] $BackupRole = 'flowner_backup'" in text
    assert "[System.Security.SecureString] $SuperuserPassword" in text
    assert "Read-Host" in text and "-AsSecureString" in text
    # El nombre de la base y de los roles se valida en minúsculas (el patrón de PowerShell no
    # distingue mayúsculas salvo con (?-i)).
    assert text.count("[ValidatePattern('(?-i)^[a-z_][a-z0-9_]{0,62}\\z')]") == 4
    # `$` deja pasar un salto de línea final; `\z` no.
    assert not re.search(r"ValidatePattern\('[^']*\$'\)", text)
    assert text.count("\\z')]") == 6
    assert "[ValidateRange(1, 65535)]" in text
    assert "[switch] $Force" in text


def test_setup_db_has_env_dir_and_db_update_reads_the_owner_file():
    setup = text_of("setup-db")
    update = text_of("db-update")
    assert "[string] $EnvDir" in setup and "[string] $EnvDir" in update
    assert "'.env.owner'" in update
    assert "Test-Path -LiteralPath $archivoOwner" in update
    assert "scripts\\setup-db.ps1" in update  # el mensaje dice cómo se crea el archivo


@pytest.mark.parametrize("name", ["setup-db", "db-update"])
@pytest.mark.parametrize("bad", ["Flowner", "flowner;drop", "flow-ner", "1flowner", "a" * 64])
def test_database_name_with_odd_characters_is_rejected_before_doing_anything(name, bad, tmp_path):
    script = SCRIPTS / f"{name}.ps1"
    result = run_snippet(
        tmp_path,
        "$ErrorActionPreference = 'Stop'\n"
        f"& '{script}' -DatabaseName '{bad}' -WhatIf -EnvDir '{tmp_path}'\n",
    )
    assert result.returncode != 0
    assert "DatabaseName" in result.stdout + result.stderr
    assert not any(tmp_path.glob(".env*"))


# --- Contenido de setup-db.ps1 ----------------------------------------------------------------


def test_setup_db_creates_the_database_with_the_builtin_collation():
    text = text_of("setup-db")
    for fragment in (
        "CREATE DATABASE",
        "TEMPLATE template0",
        "ENCODING 'UTF8'",
        "LOCALE_PROVIDER builtin",
        "BUILTIN_LOCALE 'C.UTF-8'",
        "LC_COLLATE 'C'",
        "LC_CTYPE 'C'",
    ):
        assert fragment in text, fragment


def test_setup_db_steps_run_in_the_order_the_readme_requires():
    code = code_of("setup-db")
    create = code.index("CREATE DATABASE")
    first_roles = code.index("-RolesSql $rolesSql -Claves $claves")
    migrate = code.index("'upgrade', 'head'")
    second_roles = code.index("-RolesSql $rolesSql\n", migrate)
    check = code.index("Get-ProblemasPermisos -Psql", second_roles)
    files = code.index("Write-ArchivoSeguro -Ruta $destino.Ruta")
    assert create < first_roles < migrate < second_roles < check < files
    # La contraseña de cada rol es aleatoria y se genera aquí; las URL usan el driver psycopg.
    assert code.count("New-ClaveAleatoria") >= 3
    assert "postgresql+psycopg://" in text_of("_db")
    # Las cuatro salidas pedidas, la de la app con copia previa.
    for name in (".env.owner", ".env.backup", ".env.restore", ".env.bak-"):
        assert name in text_of("setup-db")
    for key in ("BACKUP_PG_URL", "RESTORE_PG_URL", "DATABASE_URL"):
        assert key in code
    assert "Set-ClaveEnv" in code  # conserva el resto de claves (APP_ENV...)
    # La base existente con tablas se rechaza con un mensaje claro y no se usa DROP.
    assert "ya existe y tiene" in text_of("setup-db")
    assert not re.search(r"(Invoke-Super|\$sql\w*\s*=)[^\n]*\bDROP\b", code, re.IGNORECASE)


def test_setup_db_sets_passwords_only_on_the_first_roles_run():
    db = text_of("_db")
    body = db[db.index("function Invoke-RolesSql") : db.index("function Get-ProblemasPermisos")]
    assert "if ($Claves) {" in body
    assert "$variables['set_passwords'] = '1'" in body
    assert body.index("if ($Claves)") < body.index("$variables['set_passwords']")
    assert "roles.sql" in text_of("setup-db") or "sql\\roles.sql" in text_of("setup-db")


# --- db-update.ps1 ----------------------------------------------------------------------------


def test_db_update_migrates_with_the_owner_then_reapplies_roles_without_changing_passwords():
    code = code_of("db-update")
    migrate = code.index("'upgrade', 'head'")
    roles = code.index("Invoke-RolesSql -Psql")
    check = code.index("Get-ProblemasPermisos -Psql")
    assert migrate < roles < check
    # Sin -Claves: roles.sql no recibe set_passwords ni las contraseñas de los roles.
    assert "-Claves" not in code
    assert "set_passwords" not in code
    # (las FLOWNER_*_PASSWORD solo aparecen para vaciarlas en el entorno del hijo)
    assert not re.search(r"FLOWNER_\w+_PASSWORD\s*=\s*(?!\$null)\S", code)
    # DATABASE_URL del dueño solo en el entorno del hijo.
    assert "@{ DATABASE_URL = $urlDueno;" in code
    # Se niega, con un mensaje claro, si falta .env.owner.
    assert "No se encontró '$archivoOwner'" in text_of("db-update")


def test_db_update_checks_the_superuser_connection_before_migrating():
    code = code_of("db-update")
    assert code.index("'SELECT 1;'") < code.index("'upgrade', 'head'")


# --- Comprobación de audit_log ----------------------------------------------------------------


def test_audit_log_check_uses_has_table_privilege_for_update_delete_truncate_trigger():
    db = text_of("_db")
    body = db[db.index("function Get-ProblemasPermisos") : db.index("function Test-ConexionRol")]
    assert "has_table_privilege(:'app_role', 'public.audit_log', p)" in body
    assert (
        "ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'TRIGGER', 'REFERENCES']" in body
    )
    for name in ("audit_app_update", "audit_app_delete", "audit_app_truncate", "audit_app_trigger"):
        assert f"'{name}'" in body
    # Lo que debe ser verdadero: solo SELECT e INSERT en audit_log; SELECT en alembic_version.
    verdaderos = re.search(r"\$debenSerVerdaderos = @\(([^)]*)\)", body)
    assert verdaderos is not None
    assert set(re.findall(r"'(\w+)'", verdaderos.group(1))) == {
        "audit_app_select",
        "audit_app_insert",
        "version_app_select",
        "attr_app_inherit",
        "attr_copias_inherit",
        "attr_copias_createdb",
    }
    assert (
        "'audit_app_update'"
        in body[body.index("$debenSerFalsos") : body.index("$debenSerVerdaderos")]
    )
    # Cada script la corre y se niega a seguir si hay permisos de más.
    for name in MAIN_SCRIPTS:
        code = code_of(name)
        assert "Get-ProblemasPermisos" in code
        assert "Los permisos de la base no son los esperados" in code


# --- Se corren con -WhatIf o sin psql: no cambian nada ----------------------------------------

SECRET = "Secreto-De-Prueba-123456"


def whatif_snippet(script: str, tmp_path: Path, extra: str = "") -> str:
    # PgBin apunta a una carpeta vacía: no hay psql, así que nada se conecta a ningún servidor.
    empty_bin = tmp_path / "sin-psql"
    empty_bin.mkdir(exist_ok=True)
    env_dir = tmp_path / "envdir"
    env_dir.mkdir(exist_ok=True)
    return (
        f"$clave = ConvertTo-SecureString '{SECRET}' -AsPlainText -Force\n"
        f"& '{SCRIPTS / (script + '.ps1')}' -PgBin '{empty_bin}' -EnvDir '{env_dir}' "
        f"-SuperuserPassword $clave {extra}\n"
        "exit $LASTEXITCODE\n"
    )


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
@pytest.mark.parametrize("shell_name", ["powershell", "pwsh"])
@pytest.mark.parametrize("name", MAIN_SCRIPTS)
def test_whatif_changes_nothing_and_prints_no_secrets(name, shell_name, tmp_path):
    result = run_snippet(tmp_path, whatif_snippet(name, tmp_path, "-WhatIf"), shell_name=shell_name)
    output = flat(result.stdout + result.stderr)
    assert result.returncode == 0, output
    assert "What if" in output
    assert "Con -WhatIf no se cambió nada." in output
    assert SECRET not in output
    # El psql ausente se avisa con claridad, sin detener el -WhatIf.
    assert "No se encontró psql.exe" in output
    assert "-PgBin" in output
    # No se escribió ningún archivo.
    assert list((tmp_path / "envdir").iterdir()) == []


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
def test_whatif_of_setup_db_lists_every_step_and_the_four_files(tmp_path):
    result = run_snippet(tmp_path, whatif_snippet("setup-db", tmp_path, "-WhatIf"))
    output = flat(result.stdout)
    assert result.returncode == 0, output + result.stderr
    for step in (
        "Crear la base 'flowner'",
        "Crear los roles 'flowner_owner', 'flowner_app' y 'flowner_backup'",
        "alembic upgrade head",
        "Volver a aplicar los permisos de los roles tras migrar",
        ".env.owner, .env.backup y .env.restore",
    ):
        assert step in output, step


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
def test_whatif_of_db_update_lists_the_steps_and_warns_about_the_missing_owner_file(tmp_path):
    result = run_snippet(tmp_path, whatif_snippet("db-update", tmp_path, "-WhatIf"))
    output = flat(result.stdout)
    assert result.returncode == 0, output + result.stderr
    assert "alembic upgrade head" in output
    assert "roles.sql, sin cambiar contraseñas" in output
    assert ".env.owner" in output and "setup-db.ps1" in output


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
@pytest.mark.parametrize("name", MAIN_SCRIPTS)
def test_without_psql_a_real_run_stops_with_a_clear_message_before_touching_anything(
    name, tmp_path
):
    # -SoloAvisarPermisos: en esta máquina de desarrollo el árbol no está protegido. Sin psql el
    # script se detiene antes de pedir contraseñas, conectarse o escribir nada.
    result = run_snippet(tmp_path, whatif_snippet(name, tmp_path, "-SoloAvisarPermisos -Force"))
    output = flat(result.stdout + result.stderr)
    assert result.returncode != 0
    assert "No se encontró psql.exe" in output
    assert "-PgBin" in output
    assert SECRET not in output
    assert list((tmp_path / "envdir").iterdir()) == []


# --- Funciones de _db.ps1 ---------------------------------------------------------------------


def run_functions(tmp_path: Path, body: str, shell_name: str = "powershell") -> dict:
    snippet = (
        "Set-StrictMode -Version Latest\n$ErrorActionPreference = 'Stop'\n"
        f". '{SCRIPTS / '_comun.ps1'}'\n. '{SCRIPTS / '_db.ps1'}'\n"
        f"{body}\n"
    )
    result = run_snippet(tmp_path, snippet, shell_name=shell_name)
    assert result.returncode == 0, result.stdout + result.stderr
    lines = [line for line in result.stdout.splitlines() if line.startswith("{")]
    assert lines, result.stdout
    return json.loads(lines[-1])


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
@pytest.mark.parametrize("shell_name", ["powershell", "pwsh"])
def test_generated_passwords_are_32_url_safe_characters_and_unique(shell_name, tmp_path):
    data = run_functions(
        tmp_path,
        "$k = 1..200 | ForEach-Object { New-ClaveAleatoria }; "
        "@{ claves = $k } | ConvertTo-Json -Compress",
        shell_name,
    )
    keys = data["claves"]
    assert len(keys) == 200 and len(set(keys)) == 200
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{32}", key) for key in keys)


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
def test_env_helpers_keep_other_keys_replace_the_url_and_hide_secrets(tmp_path):
    data = run_functions(
        tmp_path,
        "$l = @('APP_ENV=production', '# nota', 'DATABASE_URL=sqlite:///./x.db', 'export DATABASE_URL = otra', 'PORT=8443'); "  # noqa: E501
        "$n = Set-ClaveEnv -Lineas $l -Nombre 'DATABASE_URL' -Valor 'postgresql+psycopg://a:b@h:1/d'; "  # noqa: E501
        "$m = Set-ClaveEnv -Lineas @() -Nombre 'BACKUP_PG_URL' -Valor 'v'; "
        "$u = New-UrlRol -Rol 'flowner_app' -Clave 'abc-DEF_123' -Servidor '127.0.0.1' -Puerto 5432 -Base 'flowner'; "  # noqa: E501
        "$p = Read-UrlBaseDatos -Url $u; "
        "$h = Hide-Secretos 'conexión con abc-DEF_123 y otra' @('abc-DEF_123'); "
        "@{ n = @($n); m = @($m); u = $u; p = $p; h = $h } | ConvertTo-Json -Compress -Depth 4",
    )
    assert data["n"] == [
        "APP_ENV=production",
        "# nota",
        "DATABASE_URL=postgresql+psycopg://a:b@h:1/d",
        "PORT=8443",
    ]
    assert data["m"] == ["BACKUP_PG_URL=v"]
    assert data["u"] == "postgresql+psycopg://flowner_app:abc-DEF_123@127.0.0.1:5432/flowner"
    assert data["p"] == {
        "Usuario": "flowner_app",
        "Clave": "abc-DEF_123",
        "Host": "127.0.0.1",
        "Puerto": 5432,
        "Base": "flowner",
    }
    assert "abc-DEF_123" not in data["h"] and "***" in data["h"]


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
def test_use_entorno_restores_the_variables_even_when_the_command_fails(tmp_path):
    data = run_functions(
        tmp_path,
        "$env:H8_PRUEBA = 'antes'; "
        "try { Use-Entorno @{ H8_PRUEBA = 'dentro'; H8_NUEVA = 'x' } { throw 'falla' } } catch { }; "  # noqa: E501
        "$d = Use-Entorno @{ H8_NUEVA = 'visible' } { [Environment]::GetEnvironmentVariable('H8_NUEVA') }; "  # noqa: E501
        "@{ prueba = $env:H8_PRUEBA; nueva = [Environment]::GetEnvironmentVariable('H8_NUEVA'); dentro = $d } "  # noqa: E501
        "| ConvertTo-Json -Compress",
    )
    assert data == {"prueba": "antes", "nueva": None, "dentro": "visible"}


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
@pytest.mark.parametrize("shell_name", ["powershell", "pwsh"])
def test_secret_files_are_locked_to_system_administrators_and_the_current_user(
    shell_name, tmp_path
):
    target = tmp_path / ".env.prueba"
    data = run_functions(
        tmp_path,
        f"$ruta = '{target}'; Write-ArchivoSeguro -Ruta $ruta -Contenido 'K=valor'; "
        "$sids = @((Get-Acl -LiteralPath $ruta).Access | ForEach-Object { "
        "[pscustomobject]@{ sid = $_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value; "  # noqa: E501
        "inherited = $_.IsInherited } }); "
        "@{ sids = $sids; actual = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value } "  # noqa: E501
        "| ConvertTo-Json -Compress -Depth 4",
        shell_name,
    )
    found = {entry["sid"] for entry in data["sids"]}
    assert found <= {"S-1-5-18", "S-1-5-32-544", data["actual"]}
    assert data["actual"] in found
    assert not any(entry["inherited"] for entry in data["sids"])
    raw = target.read_bytes()
    assert raw == b"K=valor"  # UTF-8 sin BOM


# --- Correcciones del validador (M1-M5, B1-B7) ------------------------------------------------------  # noqa: E501


def test_secret_files_are_written_through_a_new_temp_file_and_never_truncated_or_deleted():
    db = text_of("_db")
    body = db[db.index("function Write-ArchivoSeguro") :]
    code = re.sub(r"<#.*?#>", "", body, flags=re.DOTALL)
    assert "[Guid]::NewGuid()" in code and "CreateNew" in code
    assert "'/reset'" in code and "'/inheritance:r'" in code
    assert "Move-Item -LiteralPath $temporal -Destination $Ruta -Force" in code
    # Nunca se trunca ni se borra el destino: lo único que se borra es el temporal.
    assert "WriteAllBytes" not in code
    assert not re.search(r"Remove-Item\s+-LiteralPath\s+\$Ruta", code)
    assert "Remove-Item -LiteralPath $temporal" in code
    assert code.index("Assert-AclCerrada $temporal") < code.index("WriteAllText($temporal")
    assert code.index("WriteAllText($temporal") < code.index("Move-Item")


def test_setup_db_error_message_lists_the_files_that_were_written():
    code = code_of("setup-db")
    assert "$archivosEscritos = New-Object System.Collections.Generic.List[string]" in code
    catch = code[code.index("} catch {") :]
    assert "$archivosEscritos -join ', '" in catch
    assert "NO se escribieron" in catch


def test_setup_db_writes_the_env_files_in_the_last_step_without_asking_separately():
    code = code_of("setup-db")
    # Un solo ShouldProcess para reaplicar permisos y guardar los archivos...
    assert code.count("$PSCmdlet.ShouldProcess(") == 4
    step = code[code.index('$paso = $PSCmdlet.ShouldProcess($DatabaseName, "Volver a aplicar') :]
    first = step.index("$PSCmdlet.ShouldProcess(")
    assert ".env.owner, .env.backup y .env.restore" in step[first : first + 700]
    assert "Write-ArchivoSeguro -Ruta $destino.Ruta" in step
    # ... y si el usuario dice «No» (sin -WhatIf) se cancela explicando que las contraseñas se perderían.  # noqa: E501
    refusal = step[step.index("if (-not $paso -and -not $WhatIfPreference)") :][:600]
    assert "Cancelado" in refusal and "se perderían" in refusal


def test_setup_db_refuses_existing_roles_unless_the_explicit_switch_is_given():
    text = text_of("setup-db")
    code = code_of("setup-db")
    assert "[switch] $RotarContrasenasDeRolesExistentes" in text
    assert "-RotarContrasenasDeRolesExistentes" in text
    # -Force solo quita las confirmaciones; el interruptor nuevo es aparte.
    assert "if ($Force -and -not $WhatIfPreference) { $ConfirmPreference = 'None' }" in code
    assert "$RotarContrasenasDeRolesExistentes" in code[code.index("$rolesExistentes.Count") :]
    assert "-Force no lo cubre" in text
    assert "dejará de funcionar" in text
    assert "RotarContrasenasDeRolesExistentes" not in text_of("db-update")


@pytest.mark.parametrize("name", MAIN_SCRIPTS)
def test_system_databases_are_rejected_as_database_name(name):
    code = code_of(name)
    assert "@('postgres', 'template0', 'template1') -contains $DatabaseName" in code


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
@pytest.mark.parametrize("name", MAIN_SCRIPTS)
@pytest.mark.parametrize("database", ["postgres", "template0", "template1"])
def test_system_databases_are_rejected_before_doing_anything(name, database, tmp_path):
    script = SCRIPTS / f"{name}.ps1"
    result = run_snippet(
        tmp_path,
        "$ErrorActionPreference = 'Stop'\n"
        f"& '{script}' -DatabaseName '{database}' -WhatIf -EnvDir '{tmp_path}'\n",
    )
    assert result.returncode != 0
    assert "base del sistema de PostgreSQL" in flat(result.stdout + result.stderr)
    assert not any(tmp_path.glob(".env*"))


def test_roles_sql_restores_inherit_and_revokes_memberships_and_exits_nonzero_when_it_refuses():
    sql = (ROOT / "backend" / "sql" / "roles.sql").read_text(encoding="utf-8")
    assert sql.count("LOGIN INHERIT NOSUPERUSER") == 2
    assert "REVOKE %I FROM %I GRANTED BY %I CASCADE" in sql
    assert "r.rolname = 'pg_read_all_data'" in sql
    assert "\\quit" not in sql
    assert sql.count("RAISE EXCEPTION 'roles.sql se niega") == 4


def test_the_permission_check_also_covers_memberships_attributes_columns_and_triggers():
    db = text_of("_db")
    body = db[db.index("function Get-ProblemasPermisos") : db.index("function Test-ConexionRol")]
    for fragment in (
        "has_any_column_privilege(:'app_role', 'public.audit_log', 'UPDATE')",
        "pg_auth_members",
        "'miembro_de_app='",
        "miembro_de_copias = 'pg_read_all_data'",
        "rolsuper",
        "rolcreaterole",
        "rolcreatedb",
        "rolbypassrls",
        "pg_trigger",
        "tgenabled = 'O'",
        "NOT tgisinternal",
    ):
        assert fragment in body, fragment


def test_url_helpers_live_in_comun_and_reject_query_and_fragment():
    comun = text_of("_comun")
    for function in ("Read-UrlBaseDatos", "Get-UrlDuenoDeArchivo", "Get-LectoresAjenos"):
        assert f"function {function}" in comun
    assert "\\z')" in comun[comun.index("function Read-UrlBaseDatos") :]
    assert "[?#]" in comun[comun.index("function Get-UrlDuenoDeArchivo") :]
    # Assert-ArbolProtegido ahora también mira .env.owner y las copias .env.bak-*.
    arbol = comun[
        comun.index("function Assert-ArbolProtegido") : comun.index("function Read-ArchivoEnv")
    ]
    assert "backend\\.env.owner" in arbol and "'.env.bak-*'" in arbol


def test_db_update_documents_the_service_should_be_stopped_and_warns_about_foreign_readers():
    update = text_of("db-update")
    assert "servicio detenido" in update[: update.index("[CmdletBinding")]
    assert "Get-LectoresAjenos -Ruta $archivoOwner" in code_of("db-update")


def test_setup_db_next_steps_warn_that_the_new_env_files_are_not_readable_by_the_service():
    steps = text_of("setup-db")[text_of("setup-db").index("Siguientes pasos") :]
    for needle in (".env, .env.backup y .env.restore", "flowner-svc", "-AplicarPermisosArbol"):
        assert needle in steps


def test_setup_db_checks_psql_version_collation_and_keeps_five_backups():
    code = code_of("setup-db")
    assert "Get-VersionPsql" in code and "-lt 15" in code
    assert "'b|UTF8|C|C|C.UTF-8'" in code
    # Una base vacía con otra collation se rechaza (no solo se avisa).
    assert "no tiene la collation que exige Flowner" in code
    assert "Remove-CopiasEnvAntiguas -Carpeta $carpetaEnv -Conservar 5" in code
    assert "Get-VersionPsql" in code_of("db-update")


def test_roles_run_without_passwords_clears_the_inherited_flowner_password_variables():
    db = text_of("_db")
    body = db[db.index("function Invoke-RolesSql") : db.index("function Get-ProblemasPermisos")]
    for variable in ("FLOWNER_OWNER_PASSWORD", "FLOWNER_APP_PASSWORD", "FLOWNER_BACKUP_PASSWORD"):
        assert re.search(rf"{variable}\s*=\s*\$null", body), variable
    update = code_of("db-update")
    assert "FLOWNER_OWNER_PASSWORD = $null" in update  # el hijo de alembic tampoco las hereda


def test_update_script_uses_the_owner_file_instead_of_asking_when_it_exists():
    code = code_of("update")
    assert "$archivoOwner = Join-Path $backend '.env.owner'" in code
    assert "Get-UrlDuenoDeArchivo -Archivo $archivoOwner" in code
    use = code.index("Get-UrlDuenoDeArchivo")
    ask = code.index("Read-Host 'URL de PostgreSQL del rol dueño")
    assert use < ask
    assert "if (-not $OwnerDatabaseUrl -and (Test-Path -LiteralPath $archivoOwner" in code
    assert "-AsPlainText" not in text_of("update").replace(
        "ConvertTo-SecureString -String $clave", ""
    )


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
@pytest.mark.parametrize("shell_name", ["powershell", "pwsh"])
def test_writing_over_a_file_with_an_extra_ace_replaces_it_without_deleting_it_first(
    shell_name, tmp_path
):
    target = tmp_path / ".env"
    target.write_text("VIEJO=1\n")
    data = run_functions(
        tmp_path,
        f"$ruta = '{target}'; "
        # Como la que deja create-service-user.ps1 para flowner-svc: una ACE explícita de otra cuenta.  # noqa: E501
        "icacls $ruta /grant '*S-1-5-32-545:R' | Out-Null; "
        "$antes = @((Get-Acl -LiteralPath $ruta).Access | ForEach-Object { "
        "$_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value }); "
        "Write-ArchivoSeguro -Ruta $ruta -Contenido 'NUEVO=2'; "
        "$despues = @((Get-Acl -LiteralPath $ruta).Access | ForEach-Object { "
        "$_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value }); "
        "@{ antes = $antes; despues = $despues; actual = "
        "[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value } "
        "| ConvertTo-Json -Compress",
        shell_name,
    )
    assert "S-1-5-32-545" in data["antes"]
    assert "S-1-5-32-545" not in data["despues"]
    assert set(data["despues"]) <= {"S-1-5-18", "S-1-5-32-544", data["actual"]}
    assert target.read_text() == "NUEVO=2"
    assert [p.name for p in tmp_path.iterdir() if ".tmp-" in p.name] == []


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
def test_a_failed_replacement_keeps_the_original_and_removes_only_the_temp_file(tmp_path):
    target = tmp_path / ".env"
    target.write_text("ORIGINAL=1\n")
    # El original queda abierto sin compartir: el reemplazo final no puede hacerse.
    snippet = (
        "Set-StrictMode -Version Latest\n"
        f". '{SCRIPTS / '_comun.ps1'}'\n. '{SCRIPTS / '_db.ps1'}'\n"
        f"$ruta = '{target}'\n"
        "$bloqueo = [System.IO.File]::Open($ruta, 'Open', 'Read', 'None')\n"
        "$fallo = $false\n"
        "try { Write-ArchivoSeguro -Ruta $ruta -Contenido 'NUEVO=2' } catch { $fallo = $true }\n"
        "$bloqueo.Close()\n"
        "if (-not $fallo) { exit 3 }\n"
    )
    result = run_snippet(tmp_path, snippet)
    assert result.returncode == 0, result.stdout + result.stderr
    assert target.read_text() == "ORIGINAL=1\n"
    assert [p.name for p in tmp_path.iterdir() if ".tmp-" in p.name] == []


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
def test_url_validation_rejects_query_fragment_and_other_servers(tmp_path):
    data = run_functions(
        tmp_path,
        "$dir = '" + str(tmp_path).replace("'", "''") + "'; "
        'function Probar($url) { Set-Content -LiteralPath "$dir\\.env.owner" -Value "DATABASE_URL=$url"; '  # noqa: E501
        "(Get-UrlDuenoDeArchivo -Archivo \"$dir\\.env.owner\" -Servidor '127.0.0.1' -Puerto 5432 -Base 'flowner' -Rol 'flowner_owner').Problema }; "  # noqa: E501
        "$r = @{}; "
        "$r.ok = Probar 'postgresql+psycopg://flowner_owner:abc@127.0.0.1:5432/flowner'; "
        "$r.local = Probar 'postgresql+psycopg://flowner_owner:abc@localhost:5432/flowner'; "
        "$r.query = Probar 'postgresql+psycopg://flowner_owner:abc@127.0.0.1:5432/flowner?sslmode=disable'; "  # noqa: E501
        "$r.fragment = Probar 'postgresql+psycopg://flowner_owner:abc@127.0.0.1:5432/flowner#x'; "
        "$r.clave = Probar 'postgresql+psycopg://flowner_owner:a?b@127.0.0.1:5432/flowner'; "
        "$r.otra_base = Probar 'postgresql+psycopg://flowner_owner:abc@127.0.0.1:5432/otra'; "
        "$r.otro_rol = Probar 'postgresql+psycopg://flowner_app:abc@127.0.0.1:5432/flowner'; "
        "$r.otro_puerto = Probar 'postgresql+psycopg://flowner_owner:abc@127.0.0.1:5433/flowner'; "
        "$r.otro_host = Probar 'postgresql+psycopg://flowner_owner:abc@10.0.0.5:5432/flowner'; "
        "$r.basura = Probar 'sqlite:///x.db'; "
        "$r | ConvertTo-Json -Compress",
    )
    assert data["ok"] is None and data["local"] is None
    assert "'?' o '#'" in data["query"] and "'?' o '#'" in data["fragment"]
    assert "'?' o '#'" in data["clave"]
    for key in ("otra_base", "otro_rol", "otro_puerto", "otro_host"):
        assert "apunta a" in data[key], key
    assert "forma" in data["basura"]


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
def test_foreign_readers_and_old_backups_helpers(tmp_path):
    folder = tmp_path / "carpeta"
    folder.mkdir()
    names = [f".env.bak-20260101-0000{n:02d}" for n in range(8)]
    for name in names:
        (folder / name).write_text("x")
    (folder / ".env.bak-notas").write_text("x")  # no sigue el patrón: no se toca
    (folder / ".env").write_text("x")
    secret = tmp_path / ".env.owner"
    secret.write_text("x")
    data = run_functions(
        tmp_path,
        f"$f = '{folder}'; $s = '{secret}'; "
        "$a = @(Get-LectoresAjenos -Ruta $s); "
        "Write-ArchivoSeguro -Ruta $s -Contenido 'x'; "
        "$b = @(Get-LectoresAjenos -Ruta $s); "
        "icacls $s /grant '*S-1-5-32-545:R' | Out-Null; "
        "$c = @(Get-LectoresAjenos -Ruta $s); "
        "$borradas = @(Remove-CopiasEnvAntiguas -Carpeta $f -Conservar 5); "
        "@{ cerrado = $b; ajeno = $c; borradas = $borradas } | ConvertTo-Json -Compress",
    )
    assert data["cerrado"] == [] or data["cerrado"] is None
    assert "S-1-5-32-545" in (data["ajeno"] if isinstance(data["ajeno"], list) else [data["ajeno"]])
    assert sorted(data["borradas"]) == sorted(names[:3])
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [*names[3:], ".env.bak-notas", ".env"]
    )


@pytest.mark.skipif(not IS_WINDOWS, reason="Los scripts son de Windows")
def test_db_update_whatif_warns_about_a_wrong_owner_url_and_foreign_readers(tmp_path):
    env_dir = tmp_path / "envdir"
    env_dir.mkdir()
    owner = env_dir / ".env.owner"
    owner.write_text(
        "DATABASE_URL=postgresql+psycopg://flowner_owner:abc@127.0.0.1:5432/flowner?sslmode=x\n"
    )
    snippet = whatif_snippet("db-update", tmp_path, "-WhatIf")
    result = run_snippet(tmp_path, snippet)
    output = flat(result.stdout + result.stderr)
    assert result.returncode == 0, output
    assert "lleva '?' o '#'" in output
    # Con una URL buena y una ACE ajena, avisa de los lectores ajenos.
    owner.write_text("DATABASE_URL=postgresql+psycopg://flowner_owner:abc@127.0.0.1:5432/flowner\n")
    subprocess.run(  # noqa: S603
        ["icacls", str(owner), "/grant", "*S-1-5-32-545:R"],  # noqa: S607
        capture_output=True,
        check=True,
    )
    result = run_snippet(tmp_path, snippet)
    output = flat(result.stdout + result.stderr)
    assert result.returncode == 0, output
    assert "puede ser leído por otras identidades" in output and "S-1-5-32-545" in output
    assert "lleva '?' o '#'" not in output


# --- Contra PostgreSQL real (portátil de pruebas) ---------------------------------------------

PG_URL = os.environ.get("FLOWNER_TEST_DATABASE_URL", "")
PSQL = ROOT / "tools" / "postgres" / "bin" / "psql.exe"
needs_pg = pytest.mark.skipif(
    not (IS_WINDOWS and PG_URL.startswith("postgresql") and PSQL.is_file()),
    reason="Hace falta FLOWNER_TEST_DATABASE_URL (portátil de tools\\) y Windows",
)


def _psql(url: str, database: str, sql: str, password: str) -> subprocess.CompletedProcess[str]:
    parts = urlsplit(url)
    env = {**os.environ, "PGPASSWORD": password}
    return subprocess.run(  # noqa: S603
        [
            str(PSQL),
            "-w",
            "-X",
            "-h",
            parts.hostname or "127.0.0.1",
            "-p",
            str(parts.port or 5432),
            "-U",
            unquote(parts.username or ""),
            "-d",
            database,
            "-At",
            "-c",
            sql,
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=env,
    )


@needs_pg
def test_setup_db_then_db_update_against_the_portable_postgres(tmp_path):
    parts = urlsplit(PG_URL)
    superuser = unquote(parts.username or "")
    super_password = unquote(parts.password or "")
    port = parts.port or 5432
    suffix = uuid.uuid4().hex[:8]
    database = f"flowner_h8_s{suffix}"
    roles = {
        "owner": f"flowner_h8t_o{suffix}",
        "app": f"flowner_h8t_a{suffix}",
        "backup": f"flowner_h8t_b{suffix}",
    }
    env_dir = tmp_path / "env"
    env_dir.mkdir()
    (env_dir / ".env").write_text("APP_ENV=development\nDATABASE_URL=sqlite:///x.db\nPORT=9000\n")
    # Con una ACE explícita de otra cuenta, como la que deja create-service-user.ps1 para flowner-svc.  # noqa: E501
    subprocess.run(  # noqa: S603
        ["icacls", str(env_dir / ".env"), "/grant", "*S-1-5-32-545:R"],  # noqa: S607
        capture_output=True,
        check=True,
    )
    arguments = (
        f"-PgBin '{PSQL.parent}' -PgPort {port} -PgSuperuser '{superuser}' -DatabaseName '{database}' "  # noqa: E501
        f"-OwnerRole '{roles['owner']}' -AppRole '{roles['app']}' -BackupRole '{roles['backup']}' "
        f"-EnvDir '{env_dir}' -SuperuserPassword $clave -SoloAvisarPermisos -Force"
    )
    prelude = "$clave = ConvertTo-SecureString $env:H8_SUPERUSER_PW -AsPlainText -Force\n"
    previous = os.environ.get("H8_SUPERUSER_PW")
    os.environ["H8_SUPERUSER_PW"] = super_password
    try:
        setup = run_snippet(
            tmp_path,
            prelude + f"& '{SCRIPTS / 'setup-db.ps1'}' {arguments}\nexit $LASTEXITCODE\n",
            timeout=300,
        )
        out = setup.stdout + setup.stderr
        assert setup.returncode == 0, out
        assert "Permisos comprobados" in out

        # Archivos: las cuatro URL, la clave de la app en .env y el resto de claves intactas.
        owner_env = (env_dir / ".env.owner").read_text(encoding="utf-8")
        app_env = (env_dir / ".env").read_text(encoding="utf-8")
        assert "PORT=9000" in app_env and "APP_ENV=development" in app_env
        assert f"DATABASE_URL=postgresql+psycopg://{roles['app']}:" in app_env
        assert f"DATABASE_URL=postgresql+psycopg://{roles['owner']}:" in owner_env
        assert "BACKUP_PG_URL=postgresql+psycopg://" + roles["backup"] in (
            env_dir / ".env.backup"
        ).read_text("utf-8")
        assert "RESTORE_PG_URL=postgresql+psycopg://" + roles["backup"] in (
            env_dir / ".env.restore"
        ).read_text("utf-8")
        assert list(env_dir.glob(".env.bak-*"))
        for name in (".env", ".env.owner", ".env.backup", ".env.restore"):
            acl = run_snippet(
                tmp_path,
                "(Get-Acl -LiteralPath '" + str(env_dir / name) + "').Access | ForEach-Object { "
                "$_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value }",  # noqa: E501
            )
            assert "S-1-5-32-545" not in acl.stdout, name
            assert "S-1-5-18" in acl.stdout, name
        passwords = [
            urlsplit(line.split("=", 1)[1]).password
            for text in (owner_env, app_env)
            for line in text.splitlines()
            if line.startswith("DATABASE_URL=")
        ]
        assert all(passwords) and not any(password in out for password in passwords)
        assert super_password not in out

        # La app se conecta con su rol y no puede tocar audit_log; las tablas son del dueño.
        app_url = next(
            line.split("=", 1)[1]
            for line in app_env.splitlines()
            if line.startswith("DATABASE_URL=")
        ).replace("postgresql+psycopg", "postgresql")
        app_password = urlsplit(app_url).password or ""
        for sql in (
            "UPDATE audit_log SET action = 'x'",
            "DELETE FROM audit_log",
            "TRUNCATE audit_log",
        ):
            denied = _psql(app_url, database, sql, app_password)
            assert denied.returncode != 0 and "permission denied" in denied.stderr.lower(), sql
        assert (
            _psql(app_url, database, "SELECT count(*) FROM audit_log", app_password).returncode == 0
        )
        owners = _psql(
            PG_URL,
            database,
            "SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname='public'",
            super_password,
        )
        assert owners.stdout.split() == [roles["owner"]]

        # Una segunda ejecución de setup-db se niega: la base ya tiene tablas.
        again = run_snippet(
            tmp_path,
            prelude + f"& '{SCRIPTS / 'setup-db.ps1'}' {arguments}\nexit $LASTEXITCODE\n",
            timeout=300,
        )
        assert again.returncode != 0 and "ya existe y tiene" in again.stdout + again.stderr

        # db-update: con una deriva de permisos (audit_log editable) los reaplica y deja todo bien.
        drift = _psql(
            PG_URL,
            database,
            f'GRANT UPDATE, DELETE, TRUNCATE ON audit_log TO "{roles["app"]}"',
            super_password,
        )
        assert drift.returncode == 0, drift.stderr
        update = run_snippet(
            tmp_path,
            prelude + f"& '{SCRIPTS / 'db-update.ps1'}' {arguments}\nexit $LASTEXITCODE\n",
            timeout=300,
        )
        update_out = update.stdout + update.stderr
        assert update.returncode == 0, update_out
        assert "Base de datos actualizada" in update_out
        assert not any(password in update_out for password in passwords)
        denied = _psql(app_url, database, "UPDATE audit_log SET action = 'x'", app_password)
        assert denied.returncode != 0

        # Más deriva: la app miembro de un rol de escritura y sin INHERIT. db-update la corrige...
        drift = _psql(
            PG_URL,
            database,
            f'GRANT pg_write_all_data TO "{roles["app"]}"; ALTER ROLE "{roles["app"]}" NOINHERIT',
            super_password,
        )
        assert drift.returncode == 0, drift.stderr
        update = run_snippet(
            tmp_path,
            prelude + f"& '{SCRIPTS / 'db-update.ps1'}' {arguments}\nexit $LASTEXITCODE\n",
            timeout=300,
        )
        assert update.returncode == 0, update.stdout + update.stderr
        members = _psql(
            PG_URL,
            database,
            f"SELECT count(*) FROM pg_auth_members am JOIN pg_roles m ON m.oid = am.member "  # noqa: S608
            f"WHERE m.rolname = '{roles['app']}'",
            super_password,
        )
        assert members.stdout.strip() == "0"
        # ... pero un disparador de audit_log desactivado lo detecta y no lo da por bueno.
        off = _psql(
            PG_URL,
            database,
            "ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_truncate",
            super_password,
        )
        assert off.returncode == 0, off.stderr
        update = run_snippet(
            tmp_path,
            prelude + f"& '{SCRIPTS / 'db-update.ps1'}' {arguments}\nexit $LASTEXITCODE\n",
            timeout=300,
        )
        assert update.returncode != 0
        assert "disparadores" in flat(update.stdout + update.stderr)
        _psql(
            PG_URL,
            database,
            "ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_truncate",
            super_password,
        )

        # Un clúster con los roles ya creados: otra base nueva se niega salvo con el interruptor.
        second_env = tmp_path / "env2"
        second_env.mkdir()
        database2 = f"{database}b"
        arguments2 = arguments.replace(
            f"-DatabaseName '{database}'", f"-DatabaseName '{database2}'"
        )
        arguments2 = arguments2.replace(f"-EnvDir '{env_dir}'", f"-EnvDir '{second_env}'")
        refused = run_snippet(
            tmp_path,
            prelude + f"& '{SCRIPTS / 'setup-db.ps1'}' {arguments2}\nexit $LASTEXITCODE\n",
            timeout=300,
        )
        refused_out = flat(refused.stdout + refused.stderr)
        assert refused.returncode != 0
        assert "Ya existen en el clúster los roles" in refused_out
        assert (
            "-RotarContrasenasDeRolesExistentes" in refused_out
            and "-Force no lo cubre" in refused_out
        )
        assert list(second_env.iterdir()) == []
        exists = _psql(
            PG_URL,
            "postgres",
            f"SELECT count(*) FROM pg_database WHERE datname = '{database2}'",  # noqa: S608
            super_password,
        )
        assert exists.stdout.strip() == "0"
        rotated = run_snippet(
            tmp_path,
            prelude
            + f"& '{SCRIPTS / 'setup-db.ps1'}' {arguments2} -RotarContrasenasDeRolesExistentes\n"
            "exit $LASTEXITCODE\n",
            timeout=300,
        )
        rotated_out = flat(rotated.stdout + rotated.stderr)
        assert rotated.returncode == 0, rotated_out
        assert "dejará de funcionar" in rotated_out
        assert (second_env / ".env.owner").is_file()
        assert super_password not in rotated_out
    finally:
        _psql(
            PG_URL,
            "postgres",
            f'DROP DATABASE IF EXISTS "{database}b" WITH (FORCE)',
            super_password,
        )
        if previous is None:
            os.environ.pop("H8_SUPERUSER_PW", None)
        else:
            os.environ["H8_SUPERUSER_PW"] = previous
        _psql(
            PG_URL, "postgres", f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)', super_password
        )
        for role in roles.values():
            _psql(PG_URL, "postgres", f'DROP ROLE IF EXISTS "{role}"', super_password)
