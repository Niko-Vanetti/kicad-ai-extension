# Prueba de humo de KiCad AI en Windows: abre los programas con una
# configuración limpia y un PATH sin nada del entorno de compilación. Falla si
# alguno se cierra solo o no muestra su ventana.
#
# Uso: kicad\prueba_humo.ps1 -Arbol "C:\k\KiCad AI" -Capturas capturas
#
# SPDX-License-Identifier: GPL-3.0-or-later
param(
    [Parameter(Mandatory)][string]$Arbol,
    [Parameter(Mandatory)][string]$Capturas
)
$ErrorActionPreference = "Stop"
$bin = (Resolve-Path (Join-Path $Arbol "bin")).Path
New-Item -ItemType Directory -Force $Capturas | Out-Null
$config = Join-Path ([IO.Path]::GetTempPath()) ("kicad-ai-humo-" + [Guid]::NewGuid())
New-Item -ItemType Directory $config | Out-Null
$antes = $env:Path
$env:KICAD_CONFIG_HOME = $config
$env:KICAD_AI_NO_UPDATES = "1"
$env:Path = "$env:SystemRoot\System32;$env:SystemRoot;$env:SystemRoot\System32\WindowsPowerShell\v1.0"
Add-Type -AssemblyName System.Windows.Forms, System.Drawing

try {
    & (Join-Path $bin "kicad-cli.exe") version
    if ($LASTEXITCODE -ne 0) { throw "kicad-cli no arranca" }
    & (Join-Path $bin "python.exe") -c "import wx, pcbnew, numpy, ssl, sqlite3; print('pcbnew', pcbnew.Version(), 'wx', wx.version())"
    if ($LASTEXITCODE -ne 0) { throw "Python no carga pcbnew o wx" }

    # Las bibliotecas no van dentro: el índice está y una de cada se baja y queda en su sitio.
    $env:KICAD_CACHE_HOME = Join-Path $config "cache"
    Push-Location (Join-Path $bin "scripting\plugins\org.niko.kicad-ai")
    try {
        & (Join-Path $bin "python.exe") -c "from kicad_ai import bibliotecas as b; assert b.active(); print([b.use(b.path_of(k, n)).stat().st_size for k, n in (('symbols', 'Device'), ('footprints', 'Resistor_SMD'))])"
        if ($LASTEXITCODE -ne 0) { throw "No se pudo bajar una biblioteca" }
    } finally { Pop-Location }

    foreach ($nombre in "kicad", "pcbnew", "eeschema") {
        $p = Start-Process (Join-Path $bin "$nombre.exe") -PassThru
        $limite = (Get-Date).AddSeconds(60)
        do {
            Start-Sleep 1
            $p.Refresh()
            if ($p.HasExited) { throw "$nombre se cerró solo (código $('{0:X8}' -f $p.ExitCode))" }
        } until ($p.MainWindowTitle -or (Get-Date) -gt $limite)
        if (-not $p.MainWindowTitle) { throw "$nombre no mostró su ventana" }
        Start-Sleep 8
        $p.Refresh()
        if ($p.HasExited) { throw "$nombre se cerró solo (código $('{0:X8}' -f $p.ExitCode))" }
        Write-Host "$nombre abre: $($p.MainWindowTitle)"
        try {
            $zona = [Windows.Forms.Screen]::PrimaryScreen.Bounds
            $foto = New-Object Drawing.Bitmap $zona.Width, $zona.Height
            [Drawing.Graphics]::FromImage($foto).CopyFromScreen($zona.Location, [Drawing.Point]::Empty, $zona.Size)
            $foto.Save((Join-Path (Resolve-Path $Capturas).Path "$nombre.png"))
        } catch { Write-Host "Sin captura de ${nombre}: $_" }
        Stop-Process -Id $p.Id -Force
        $p.WaitForExit()
    }
} finally {
    $env:Path = $antes
    Remove-Item -Recurse -Force $config -ErrorAction SilentlyContinue
}
