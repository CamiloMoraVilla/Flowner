<#
.SYNOPSIS
    Hace la copia de seguridad de la base de datos de Flowner en el disco externo.

.DESCRIPTION
    Llama a `python -m app.ops.backup` (desde backend\) y devuelve su código de salida:
      0 = copia hecha y verificada
      1 = la copia falló
      2 = BACKUP_DIR no sirve (falta, no existe, no se puede escribir o está en la unidad del sistema)
    La configuración sale de las variables de entorno o de backend\.env (BACKUP_DIR, PG_BIN_DIR,
    BACKUP_PG_URL...). Las copias van solo a un disco externo; el script nunca usa otra carpeta.
    Entorno propio de la tarea: las credenciales de la copia (BACKUP_PG_URL, y BACKUP_DIR, PG_BIN_DIR,
    STATUS_FILE) NO van en backend\.env, que lee también el servidor web. Se ponen en
    backend\.env.backup (por omisión; otra ruta con -EnvFile), con permisos solo para flowner-svc y
    Administradores. Este script lo carga en el entorno de su propio proceso (solo esas variables,
    nunca se imprimen) antes de llamar a Python. schedule-backups.ps1 avisa si el archivo es legible
    por otros usuarios.
    Con -WhatIf no hace nada: solo dice qué haría.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\backup.ps1
    powershell -ExecutionPolicy Bypass -File scripts\backup.ps1 -WhatIf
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

if ($PSCmdlet.ShouldProcess('la base de datos de Flowner', 'Hacer la copia de seguridad en BACKUP_DIR')) {
    if (-not $EnvFile) { $EnvFile = Join-Path $backend '.env.backup' }
    $cargadas = @(Import-ArchivoEnv -Archivo $EnvFile)
    if ($cargadas.Count -gt 0) { Write-Host "Entorno de la copia cargado de '$EnvFile': $($cargadas -join ', ')." }
    Push-Location -LiteralPath $backend
    try {
        & $python -m app.ops.backup
        $codigo = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($codigo -ne 0) {
        Write-Warning "La copia de seguridad terminó con código $codigo."
    }
    exit $codigo
}
