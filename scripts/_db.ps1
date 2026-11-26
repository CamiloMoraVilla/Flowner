<#
.SYNOPSIS
    Funciones comunes de setup-db.ps1 y db-update.ps1 (se cargan con "punto y espacio").

.DESCRIPTION
    No se ejecuta solo: los dos scripts lo cargan, después de _comun.ps1, con
        . (Join-Path $PSScriptRoot '_db.ps1')
    No cambia nada en el sistema por sí mismo: solo define funciones. Las contraseñas viajan por
    variables de entorno del proceso hijo (Use-Entorno las restaura en un finally), nunca por la
    línea de comandos, y toda la salida de los programas pasa por Hide-Secretos antes de mostrarse.

    Funciones: ConvertTo-TextoPlano, Use-Entorno, New-ClaveAleatoria, Hide-Secretos,
    Invoke-ProcesoNativo, Invoke-Psql, Invoke-RolesSql, Get-ProblemasPermisos, Test-ConexionRol,
    New-UrlRol, Set-ClaveEnv, Write-ArchivoSeguro, Get-VersionPsql, Remove-CopiasEnvAntiguas.
    La lectura y validación de .env.owner (Read-UrlBaseDatos, Get-UrlDuenoDeArchivo,
    Get-LectoresAjenos) vive en _comun.ps1 porque también la usa update.ps1.
#>

# SID de las cuentas que conservan acceso a los archivos con contraseñas.
$script:SidSistema = 'S-1-5-18'
$script:SidAdministradores = 'S-1-5-32-544'

function ConvertTo-TextoPlano([System.Security.SecureString] $segura) {
    return [System.Net.NetworkCredential]::new('', $segura).Password
}

function Use-Entorno([hashtable] $variables, [scriptblock] $comando) {
    # Las variables solo existen en el entorno de ESTE proceso mientras corre el comando (un valor
    # $null borra la variable). Se restauran siempre, aunque el comando falle. Devuelve lo que
    # devuelva el comando.
    $anteriores = @{}
    try {
        foreach ($nombre in $variables.Keys) {
            $anteriores[$nombre] = [Environment]::GetEnvironmentVariable($nombre)
            [Environment]::SetEnvironmentVariable($nombre, $variables[$nombre])
        }
        return (& $comando)
    } finally {
        foreach ($nombre in $anteriores.Keys) {
            [Environment]::SetEnvironmentVariable($nombre, $anteriores[$nombre])
        }
    }
}

function New-ClaveAleatoria {
    # 24 bytes aleatorios -> 32 caracteres base64 "url-safe" (A-Z a-z 0-9 - _), sin relleno: sirven
    # tal cual dentro de una URL de conexión.
    $bytes = New-Object byte[] 24
    $generador = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generador.GetBytes($bytes) } finally { $generador.Dispose() }
    return ([Convert]::ToBase64String($bytes)).Replace('+', '-').Replace('/', '_')
}

function Hide-Secretos([AllowEmptyString()] [string] $texto, [string[]] $secretos) {
    # Defensa en profundidad: aunque ningún programa debería imprimir una contraseña, si lo hiciera
    # se tapa antes de llegar a la consola.
    foreach ($secreto in @($secretos)) {
        if ($secreto -and $secreto.Length -ge 8) { $texto = $texto.Replace($secreto, '***') }
    }
    return $texto
}

function Invoke-ProcesoNativo {
    <# Corre un programa con el entorno indicado y devuelve @{ Codigo; Lineas } (salida estándar y de
       errores, ya sin contraseñas). No lanza errores por el código de salida: lo decide quien llama. #>
    param(
        [Parameter(Mandatory)] [string] $Ejecutable,
        [string[]] $Argumentos = @(),
        [Parameter(Mandatory)] [string] $Directorio,
        [hashtable] $Entorno = @{},
        [string] $Entrada
    )
    $secretos = @($Entorno.Values | Where-Object { $_ } | ForEach-Object { "$_" })
    $anterior = $ErrorActionPreference
    # Con 'Stop', Windows PowerShell 5.1 convierte cualquier línea de la salida de errores en una
    # excepción; aquí el resultado se decide por el código de salida.
    $ErrorActionPreference = 'Continue'
    Push-Location -LiteralPath $Directorio
    try {
        $resultado = Use-Entorno $Entorno {
            if ($Entrada) {
                $crudo = @($Entrada | & $Ejecutable @Argumentos 2>&1)
            } else {
                $crudo = @(& $Ejecutable @Argumentos 2>&1)
            }
            [pscustomobject] @{ Codigo = $LASTEXITCODE; Crudo = $crudo }
        }
    } finally {
        Pop-Location
        $ErrorActionPreference = $anterior
    }
    $lineas = @()
    foreach ($linea in $resultado.Crudo) {
        $texto = "$linea".TrimEnd()
        $lineas += (Hide-Secretos $texto $secretos)
    }
    return @{ Codigo = [int] $resultado.Codigo; Lineas = $lineas }
}

function Invoke-Psql {
    <# psql sin leer ~/.psqlrc (-X), sin pedir contraseña (-w) y con ON_ERROR_STOP. El SQL va por la
       entrada estándar (-Sql) o de un archivo (-Archivo); las variables de psql (-v) y las
       contraseñas (PGPASSWORD y otras, en -Entorno) nunca van en la línea de comandos de secretos. #>
    param(
        [Parameter(Mandatory)] [string] $Psql,
        [Parameter(Mandatory)] [string] $Servidor,
        [Parameter(Mandatory)] [int] $Puerto,
        [Parameter(Mandatory)] [string] $Usuario,
        [Parameter(Mandatory)] [string] $Base,
        [string] $Sql,
        [string] $Archivo,
        [hashtable] $Variables = @{},
        [hashtable] $Entorno = @{},
        [Parameter(Mandatory)] [string] $Directorio
    )
    $argumentos = @('-w', '-X', '-h', $Servidor, '-p', "$Puerto", '-U', $Usuario, '-d', $Base, '-v', 'ON_ERROR_STOP=1')
    foreach ($nombre in $Variables.Keys) { $argumentos += @('-v', "$nombre=$($Variables[$nombre])") }
    $entrada = $null
    if ($Archivo) {
        $argumentos += @('-q', '-f', $Archivo)
    } else {
        $argumentos += @('-A', '-t', '-f', '-')
        $entrada = $Sql
    }
    return (Invoke-ProcesoNativo -Ejecutable $Psql -Argumentos $argumentos -Directorio $Directorio -Entorno $Entorno -Entrada $entrada)
}

function Invoke-RolesSql {
    <# backend\sql\roles.sql como superusuario. Con -Claves (hashtable Owner/App/Backup) crea los roles
       que falten y cambia las contraseñas (-v set_passwords=1); sin -Claves solo reaplica permisos y
       no toca ninguna contraseña. Devuelve el resultado de Invoke-Psql. #>
    param(
        [Parameter(Mandatory)] [string] $Psql,
        [Parameter(Mandatory)] [string] $Servidor,
        [Parameter(Mandatory)] [int] $Puerto,
        [Parameter(Mandatory)] [string] $Superusuario,
        [Parameter(Mandatory)] [string] $ClaveSuperusuario,
        [Parameter(Mandatory)] [string] $Base,
        [Parameter(Mandatory)] [string] $RolDueno,
        [Parameter(Mandatory)] [string] $RolApp,
        [Parameter(Mandatory)] [string] $RolCopias,
        [Parameter(Mandatory)] [string] $RolesSql,
        [hashtable] $Claves
    )
    $variables = @{ dbname = $Base; owner_role = $RolDueno; app_role = $RolApp; backup_role = $RolCopias }
    # Sin -Claves se vacían las FLOWNER_*_PASSWORD que el proceso hubiera heredado: así roles.sql no
    # puede cambiar ninguna contraseña por accidente.
    $entorno = @{
        PGPASSWORD              = $ClaveSuperusuario
        FLOWNER_OWNER_PASSWORD  = $null
        FLOWNER_APP_PASSWORD    = $null
        FLOWNER_BACKUP_PASSWORD = $null
    }
    if ($Claves) {
        $variables['set_passwords'] = '1'
        $entorno['FLOWNER_OWNER_PASSWORD'] = $Claves.Owner
        $entorno['FLOWNER_APP_PASSWORD'] = $Claves.App
        $entorno['FLOWNER_BACKUP_PASSWORD'] = $Claves.Backup
    }
    return (Invoke-Psql -Psql $Psql -Servidor $Servidor -Puerto $Puerto -Usuario $Superusuario -Base $Base `
            -Archivo $RolesSql -Variables $variables -Entorno $entorno -Directorio (Split-Path -Parent $RolesSql))
}

function Get-ProblemasPermisos {
    <# Comprueba con has_table_privilege() que la app NO puede UPDATE/DELETE/TRUNCATE/TRIGGER sobre
       audit_log (ni sobre ninguna de sus columnas, ni crear objetos en el esquema ni editar
       alembic_version), que sí puede SELECT/INSERT en audit_log, que los disparadores de audit_log
       existen y están activos, que la app no es miembro de ningún rol y copias solo de
       pg_read_all_data, que ni la app ni el dueño tienen atributos especiales (superusuario, crear
       roles o bases, saltarse RLS, replicación) y que ninguna tabla es de otro dueño.
       Devuelve una lista de textos (vacía = bien). #>
    param(
        [Parameter(Mandatory)] [string] $Psql,
        [Parameter(Mandatory)] [string] $Servidor,
        [Parameter(Mandatory)] [int] $Puerto,
        [Parameter(Mandatory)] [string] $Superusuario,
        [Parameter(Mandatory)] [string] $ClaveSuperusuario,
        [Parameter(Mandatory)] [string] $Base,
        [Parameter(Mandatory)] [string] $RolDueno,
        [Parameter(Mandatory)] [string] $RolApp,
        [Parameter(Mandatory)] [string] $RolCopias,
        [Parameter(Mandatory)] [string] $Directorio
    )
    $sql = @'
SELECT 'audit_app_' || lower(p) || '=' || has_table_privilege(:'app_role', 'public.audit_log', p)::text
  FROM unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'TRIGGER', 'REFERENCES']) AS p
UNION ALL
SELECT 'audit_app_columnas_update=' || has_any_column_privilege(:'app_role', 'public.audit_log', 'UPDATE')::text
UNION ALL
SELECT 'audit_copias_' || lower(p) || '=' || has_table_privilege(:'backup_role', 'public.audit_log', p)::text
  FROM unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'TRIGGER']) AS p
UNION ALL
SELECT 'version_app_' || lower(p) || '=' || has_table_privilege(:'app_role', 'public.alembic_version', p)::text
  FROM unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'TRIGGER']) AS p
UNION ALL
SELECT 'esquema_app_create=' || has_schema_privilege(:'app_role', 'public', 'CREATE')::text
UNION ALL
SELECT 'tablas_de_otro_dueno=' || count(*)::text
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
   AND pg_get_userbyid(c.relowner) <> :'owner_role'
UNION ALL
SELECT 'miembro_de_app=' || count(*)::text
  FROM pg_auth_members am JOIN pg_roles m ON m.oid = am.member WHERE m.rolname = :'app_role'
UNION ALL
SELECT 'miembro_de_copias=' || COALESCE(string_agg(DISTINCT r.rolname::text, ',' ORDER BY r.rolname::text), '')
  FROM pg_auth_members am JOIN pg_roles m ON m.oid = am.member JOIN pg_roles r ON r.oid = am.roleid
 WHERE m.rolname = :'backup_role'
UNION ALL
SELECT 'attr_' || w.cual || '_' || a.k || '=' || a.v::text
  FROM (VALUES ('app', :'app_role'), ('dueno', :'owner_role'), ('copias', :'backup_role')) AS w(cual, nombre)
  JOIN pg_roles r ON r.rolname = w.nombre
  CROSS JOIN LATERAL (VALUES ('super', r.rolsuper), ('createrole', r.rolcreaterole), ('createdb', r.rolcreatedb),
                             ('bypassrls', r.rolbypassrls), ('replication', r.rolreplication), ('inherit', r.rolinherit)) AS a(k, v)
UNION ALL
SELECT 'disparadores_audit_activos=' || (count(*) FILTER (WHERE tgenabled = 'O'))::text
  FROM pg_trigger WHERE tgrelid = 'public.audit_log'::regclass AND NOT tgisinternal
UNION ALL
SELECT 'disparadores_audit_otros=' || (count(*) FILTER (WHERE tgenabled <> 'O'))::text
  FROM pg_trigger WHERE tgrelid = 'public.audit_log'::regclass AND NOT tgisinternal;
'@
    $resultado = Invoke-Psql -Psql $Psql -Servidor $Servidor -Puerto $Puerto -Usuario $Superusuario -Base $Base `
        -Sql $sql -Variables @{ owner_role = $RolDueno; app_role = $RolApp; backup_role = $RolCopias } `
        -Entorno @{ PGPASSWORD = $ClaveSuperusuario } -Directorio $Directorio
    if ($resultado.Codigo -ne 0) {
        return @("No se pudieron comprobar los permisos de audit_log (psql terminó con código $($resultado.Codigo)): $($resultado.Lineas -join ' ')")
    }
    $valores = @{}
    foreach ($linea in $resultado.Lineas) {
        if ($linea -match '^(?<k>[a-z_]+)=(?<v>[A-Za-z0-9_,]*)$') { $valores[$Matches['k']] = $Matches['v'] }
    }
    $problemas = New-Object System.Collections.Generic.List[string]
    $debenSerFalsos = @(
        'audit_app_update', 'audit_app_delete', 'audit_app_truncate', 'audit_app_trigger', 'audit_app_references',
        'audit_app_columnas_update',
        'audit_copias_insert', 'audit_copias_update', 'audit_copias_delete', 'audit_copias_truncate', 'audit_copias_trigger',
        'version_app_insert', 'version_app_update', 'version_app_delete', 'version_app_truncate', 'version_app_trigger',
        'esquema_app_create',
        'attr_app_super', 'attr_app_createrole', 'attr_app_createdb', 'attr_app_bypassrls', 'attr_app_replication',
        'attr_dueno_super', 'attr_dueno_createrole', 'attr_dueno_createdb', 'attr_dueno_bypassrls', 'attr_dueno_replication',
        'attr_copias_super', 'attr_copias_createrole', 'attr_copias_bypassrls', 'attr_copias_replication'
    )
    $debenSerVerdaderos = @('audit_app_select', 'audit_app_insert', 'version_app_select', 'attr_app_inherit', 'attr_copias_inherit', 'attr_copias_createdb')
    $debenSerIguales = @{ tablas_de_otro_dueno = '0'; miembro_de_app = '0'; miembro_de_copias = 'pg_read_all_data'; disparadores_audit_otros = '0' }
    foreach ($clave in $debenSerFalsos) {
        if (-not $valores.ContainsKey($clave)) { $problemas.Add("No se pudo leer la comprobación '$clave'.") }
        elseif ($valores[$clave] -ne 'false') { $problemas.Add("Permiso de más: la comprobación '$clave' dio '$($valores[$clave])' y debía ser 'false'.") }
    }
    foreach ($clave in $debenSerVerdaderos) {
        if (-not $valores.ContainsKey($clave)) { $problemas.Add("No se pudo leer la comprobación '$clave'.") }
        elseif ($valores[$clave] -ne 'true') { $problemas.Add("Falta un permiso: la comprobación '$clave' dio '$($valores[$clave])' y debía ser 'true'.") }
    }
    foreach ($clave in $debenSerIguales.Keys) {
        if (-not $valores.ContainsKey($clave)) { $problemas.Add("No se pudo leer la comprobación '$clave'.") }
        elseif ($valores[$clave] -ne $debenSerIguales[$clave]) { $problemas.Add("La comprobación '$clave' dio '$($valores[$clave])' y debía ser '$($debenSerIguales[$clave])'.") }
    }
    if (-not $valores.ContainsKey('disparadores_audit_activos')) { $problemas.Add("No se pudo leer la comprobación 'disparadores_audit_activos'.") }
    elseif ($valores['disparadores_audit_activos'] -notmatch '^\d+$' -or [int] $valores['disparadores_audit_activos'] -lt 1) {
        $problemas.Add('Los disparadores que protegen audit_log no existen o no están activos.')
    }
    return @($problemas)
}

function Test-ConexionRol {
    <# $true si el rol puede conectarse a la base con esa contraseña (comprueba contraseña y pg_hba). #>
    param(
        [Parameter(Mandatory)] [string] $Psql,
        [Parameter(Mandatory)] [string] $Servidor,
        [Parameter(Mandatory)] [int] $Puerto,
        [Parameter(Mandatory)] [string] $Rol,
        [Parameter(Mandatory)] [string] $Clave,
        [Parameter(Mandatory)] [string] $Base,
        [Parameter(Mandatory)] [string] $Directorio
    )
    $resultado = Invoke-Psql -Psql $Psql -Servidor $Servidor -Puerto $Puerto -Usuario $Rol -Base $Base `
        -Sql 'SELECT current_user;' -Entorno @{ PGPASSWORD = $Clave } -Directorio $Directorio
    return ($resultado.Codigo -eq 0 -and @($resultado.Lineas | Where-Object { $_ -eq $Rol }).Count -gt 0)
}

function New-UrlRol {
    <# postgresql+psycopg://rol:clave@host:puerto/base. Las claves son url-safe (New-ClaveAleatoria); las
       de roles anteriores se codifican por si acaso. #>
    param(
        [Parameter(Mandatory)] [string] $Rol,
        [Parameter(Mandatory)] [string] $Clave,
        [Parameter(Mandatory)] [string] $Servidor,
        [Parameter(Mandatory)] [int] $Puerto,
        [Parameter(Mandatory)] [string] $Base
    )
    $hostUrl = $Servidor
    if ($hostUrl.Contains(':') -and -not $hostUrl.StartsWith('[')) { $hostUrl = "[$hostUrl]" }
    $claveUrl = [System.Uri]::EscapeDataString($Clave)
    return "postgresql+psycopg://${Rol}:${claveUrl}@${hostUrl}:${Puerto}/${Base}"
}

function Set-ClaveEnv {
    <# Devuelve las líneas de un .env con NOMBRE=valor puesto: reemplaza la línea de esa clave (sin tocar
       el resto, comentarios incluidos) o la agrega al final. #>
    param(
        [AllowEmptyCollection()] [string[]] $Lineas = @(),
        [Parameter(Mandatory)] [string] $Nombre,
        [Parameter(Mandatory)] [string] $Valor
    )
    $patron = '^\s*(?:export\s+)?' + [regex]::Escape($Nombre) + '\s*='
    $nuevas = New-Object System.Collections.Generic.List[string]
    $puesta = $false
    foreach ($linea in @($Lineas)) {
        if ($linea -match $patron) {
            if (-not $puesta) { $nuevas.Add("$Nombre=$Valor"); $puesta = $true }
        } else {
            $nuevas.Add($linea)
        }
    }
    if (-not $puesta) { $nuevas.Add("$Nombre=$Valor") }
    return @($nuevas)
}

function Write-ArchivoSeguro {
    <# Escribe un archivo de texto (UTF-8 sin BOM) con permisos solo para SYSTEM (S-1-5-18),
       Administradores (S-1-5-32-544) y el usuario actual, sin herencia (icacls por SID, sin nombres de
       grupo). Primero deja el archivo vacío y cierra sus permisos y DESPUÉS escribe el contenido, así
       la contraseña nunca existe con permisos heredados. #>
    param(
        [Parameter(Mandatory)] [string] $Ruta,
        [Parameter(Mandatory)] [AllowEmptyString()] [string] $Contenido
    )
    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    if (-not (Test-Path -LiteralPath $icacls -PathType Leaf)) { throw "No se encontró '$icacls'." }
    $sidActual = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $permitidos = @($script:SidSistema, $script:SidAdministradores, $sidActual)
    $concesiones = @("*${script:SidSistema}:F", "*${script:SidAdministradores}:F", "*${sidActual}:F")

    function Invoke-Icacls([string] $objetivo, [string[]] $argumentos) {
        $anterior = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try { $salida = @(& $icacls $objetivo @argumentos 2>&1) } finally { $ErrorActionPreference = $anterior }
        if ($LASTEXITCODE -ne 0) { throw "icacls no pudo cambiar los permisos de '$objetivo' (código $LASTEXITCODE): $($salida -join ' ')" }
    }
    function Assert-AclCerrada([string] $objetivo) {
        # Ninguna otra identidad (ni heredada) puede entrar.
        foreach ($regla in (Get-Acl -LiteralPath $objetivo).Access) {
            $sid = $regla.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value
            if ($permitidos -notcontains $sid -or $regla.IsInherited) {
                throw "Los permisos de '$objetivo' no quedaron cerrados (hay acceso para $sid)."
            }
        }
    }

    # Siempre en un archivo temporal NUEVO de la misma carpeta: el original (que puede tener permisos
    # propios, como la lectura de flowner-svc) nunca se trunca ni se borra; solo se reemplaza al final,
    # cuando el temporal ya está completo y con los permisos cerrados. Si algo falla, solo se borra el
    # temporal.
    $nombre = Split-Path -Leaf $Ruta
    $temporal = Join-Path (Split-Path -Parent $Ruta) ("$nombre.tmp-" + [Guid]::NewGuid().ToString('N').Substring(0, 8))
    try {
        $flujo = [System.IO.File]::Open($temporal, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        $flujo.Close()
        Invoke-Icacls $temporal @('/reset')
        Invoke-Icacls $temporal (@('/inheritance:r', '/grant:r') + $concesiones)
        Assert-AclCerrada $temporal
        [System.IO.File]::WriteAllText($temporal, $Contenido, (New-Object System.Text.UTF8Encoding($false)))
        Move-Item -LiteralPath $temporal -Destination $Ruta -Force -ErrorAction Stop
        # El destino toma los permisos del temporal; se repite y se comprueba por si el sistema de
        # archivos los hubiera conservado del anterior.
        Invoke-Icacls $Ruta @('/reset')
        Invoke-Icacls $Ruta (@('/inheritance:r', '/grant:r') + $concesiones)
        Assert-AclCerrada $Ruta
    } finally {
        if (Test-Path -LiteralPath $temporal) { Remove-Item -LiteralPath $temporal -Force -ErrorAction SilentlyContinue }
    }
}

function Get-VersionPsql {
    <# Versión mayor de psql.exe (entero) o $null si no se pudo leer. #>
    param([Parameter(Mandatory)] [string] $Psql, [Parameter(Mandatory)] [string] $Directorio)
    $r = Invoke-ProcesoNativo -Ejecutable $Psql -Argumentos @('--version') -Directorio $Directorio
    if ($r.Codigo -ne 0) { return $null }
    foreach ($linea in $r.Lineas) {
        if ($linea -match '(\d+)(?:\.\d+)*') { return [int] $Matches[1] }
    }
    return $null
}

function Remove-CopiasEnvAntiguas {
    <# Conserva solo las -Conservar copias .env.bak-AAAAMMDD-HHMMSS más recientes de una carpeta. #>
    param([Parameter(Mandatory)] [string] $Carpeta, [int] $Conservar = 5)
    $copias = @(Get-ChildItem -LiteralPath $Carpeta -Force -File -Filter '.env.bak-*' |
            Where-Object { $_.Name -match '^\.env\.bak-\d{8}-\d{6}$' } |
            Sort-Object Name -Descending)
    $sobran = @($copias | Select-Object -Skip $Conservar)
    foreach ($copia in $sobran) { Remove-Item -LiteralPath $copia.FullName -Force }
    return @($sobran | ForEach-Object { $_.Name })
}
