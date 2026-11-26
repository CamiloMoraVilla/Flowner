<#
.SYNOPSIS
    Prueba de restauración: restaura la última copia en una base temporal y comprueba que está bien.

.DESCRIPTION
    Llama a `python -m app.ops.restore --test-latest` (desde backend\). La copia se restaura en una
    base temporal (en PostgreSQL, `flowner_restoretest_<fecha>`; en SQLite, un archivo temporal) que
    se borra al terminar. Se comprueba: revisión de Alembic al día, disparadores de audit_log,
    que una fila de auditoría no se puede editar ni borrar, claves foráneas íntegras y conteos de
    usuarios, tareas y clientes. El resultado queda en el estado de las copias (lo que ve el líder).
    Se hace una vez al mes (ver schedule-backups.ps1). Salida 0 = todo bien; 1 = algo falló.
    En PostgreSQL, RESTORE_PG_URL debe ser un rol que pueda crear bases de datos.
    Entorno propio de la tarea: RESTORE_PG_URL (un rol que cree bases) NO va en backend\.env, que lee
    también el servidor web. Se pone en backend\.env.restore (por omisión; otra ruta con -EnvFile),
    con permisos solo para flowner-svc y Administradores; junto con BACKUP_DIR, PG_BIN_DIR y
    STATUS_FILE si hace falta. Este script lo carga en el entorno de su propio proceso (solo esas
    variables, nunca se imprimen) antes de llamar a Python.
    Con -WhatIf no hace nada: solo dice qué haría.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\test-restore.ps1
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateNotNullOrEmpty()]
    [string] $EnvFile
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot '_comun.ps1')

$raiz = Split-Path -Parent $PSScriptRoot
$python = Join-Path $raiz 'backend\.venv\Scripts\python.exe'
$backend = Join-Path $raiz 'backend'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    Write-Error "No se encontró el entorno de Python en '$python'. Crea el entorno virtual primero."
    exit 1
}

if ($PSCmdlet.ShouldProcess('la última copia de seguridad', 'Restaurarla en una base temporal y comprobarla')) {
    if (-not $EnvFile) { $EnvFile = Join-Path $backend '.env.restore' }
    $cargadas = @(Import-ArchivoEnv -Archivo $EnvFile)
    if ($cargadas.Count -gt 0) { Write-Host "Entorno de la prueba cargado de '$EnvFile': $($cargadas -join ', ')." }
    Push-Location -LiteralPath $backend
    try {
        & $python -m app.ops.restore --test-latest
        $codigo = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($codigo -ne 0) {
        Write-Warning "La prueba de restauración terminó con código $codigo."
    }
    exit $codigo
}
