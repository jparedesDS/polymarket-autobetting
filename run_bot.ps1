# Intenta encontrar Python si no esta en PATH (por si no marcaste "Add to PATH")
$pythonPaths = @(
    "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python310\python.exe",
    "C:\Python312\python.exe",
    "C:\Python311\python.exe",
    "C:\Program Files\Python312\python.exe",
    "C:\Program Files\Python311\python.exe"
)

$pythonExe = $null
if (Get-Command python -ErrorAction SilentlyContinue) {
    $pythonExe = "python"
} else {
    foreach ($path in $pythonPaths) {
        if (Test-Path $path) {
            $pythonExe = $path
            Write-Host "Usando Python en: $path"
            break
        }
    }
}

if (-not $pythonExe) {
    Write-Host ""
    Write-Host "Python no esta instalado o no esta en el PATH." -ForegroundColor Red
    Write-Host "Abre INSTALAR_PYTHON.md y sigue los pasos para instalar Python." -ForegroundColor Yellow
    Write-Host "Importante: marca 'Add python.exe to PATH' al instalar." -ForegroundColor Yellow
    exit 1
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $scriptDir

# Crear venv si no existe
if (-not (Test-Path "venv\Scripts\Activate.ps1")) {
    Write-Host "Creando entorno virtual (venv)..."
    & $pythonExe -m venv venv
    if ($LASTEXITCODE -ne 0) { exit 1 }
}

# Activar venv e instalar dependencias si hace falta
$activate = Join-Path $scriptDir "venv\Scripts\Activate.ps1"
if (Test-Path $activate) {
    . $activate
    $pipList = pip list 2>$null
    if ($pipList -notmatch "py-clob-client") {
        Write-Host "Instalando dependencias..."
        pip install -r requirements.txt
    }
    Write-Host "Iniciando bot..."
    python scripts/place_45.py
} else {
    Write-Host "No se pudo crear el entorno virtual. Instala Python y anade al PATH." -ForegroundColor Red
    exit 1
}
