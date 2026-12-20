$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo = 'realseezz/Reistant'
$InstallDir = Join-Path $env:LOCALAPPDATA 'Reistant'
$TempDir = Join-Path $env:TEMP ("reistant_setup_" + [guid]::NewGuid().ToString('N').Substring(0, 8))

Write-Host "=== Reistant Online Setup ===" -ForegroundColor Cyan
Write-Host "Target: $InstallDir"

function Get-PythonCommand {
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        try {
            $ver = & py -3 -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')" 2>$null
            if ($ver -and ([version]$ver -ge [version]'3.10')) {
                $exe = & py -3 -c "import sys; print(sys.executable)" 2>$null
                if ($exe -and (Test-Path $exe)) { return $exe }
            }
        } catch {}
    }
    foreach ($cmd in @('python', 'python3')) {
        $found = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($found) {
            try {
                $ver = & $found.Source -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')" 2>$null
                if ($ver -and ([version]$ver -ge [version]'3.10')) {
                    return $found.Source
                }
            } catch {}
        }
    }
    $localPy = Get-ChildItem -Path (Join-Path $env:LOCALAPPDATA 'Programs\Python') -Filter 'python.exe' -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty FullName
    if ($localPy) { return $localPy }
    return $null
}

$PythonExe = Get-PythonCommand
if (-not $PythonExe) {
    Write-Host "Python 3.10+ not found. Installing Python 3.12 via winget..." -ForegroundColor Yellow
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "Python 3.10+ is required and winget is unavailable. Please install Python 3.10+ from python.org and re-run setup."
    }
    & winget install --id Python.Python.3.12 -e --source winget --accept-package-agreements --accept-source-agreements
    $env:PATH = [System.Environment]::GetEnvironmentVariable('PATH', 'Machine') + ';' + [System.Environment]::GetEnvironmentVariable('PATH', 'User')
    $PythonExe = Get-PythonCommand
    if (-not $PythonExe) {
        throw "Python installation completed, but python.exe was not found. Please restart your terminal or PC and re-run setup."
    }
}
Write-Host "Using Python: $PythonExe"

New-Item -ItemType Directory -Path $TempDir -Force | Out-Null
try {
    $Headers = @{
        'User-Agent' = 'Reistant-Setup/1.0'
        'Accept'     = 'application/vnd.github+json'
    }
    $DownloadUrl = $null
    $VersionLabel = 'main'
    try {
        $Releases = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases?per_page=15" -Headers $Headers -TimeoutSec 15
        $Release = $Releases | Where-Object {
            (-not $_.draft) -and ($_.tag_name -and ($_.tag_name -notmatch '^setup'))
        } | Select-Object -First 1
        if ($Release) {
            if ($Release.tag_name) { $VersionLabel = $Release.tag_name }
            if ($Release.assets) {
                $zipAsset = $Release.assets | Where-Object { $_.name -like '*.zip' } | Select-Object -First 1
                if ($zipAsset) { $DownloadUrl = $zipAsset.browser_download_url }
            }
            if (-not $DownloadUrl -and $Release.zipball_url) {
                $DownloadUrl = $Release.zipball_url
            }
        }
    } catch {
        Write-Host "Could not query GitHub releases; falling back to latest main branch..." -ForegroundColor Yellow
    }
    if (-not $DownloadUrl) {
        $DownloadUrl = "https://github.com/$Repo/archive/refs/heads/main.zip"
    }

    Write-Host "Downloading Reistant ($VersionLabel)..."
    $ZipPath = Join-Path $TempDir 'reistant.zip'
    Invoke-WebRequest -Uri $DownloadUrl -Headers @{ 'User-Agent' = 'Reistant-Setup/1.0' } -OutFile $ZipPath -TimeoutSec 60

    $ExtractDir = Join-Path $TempDir 'extracted'
    Expand-Archive -LiteralPath $ZipPath -DestinationPath $ExtractDir -Force

    if (Test-Path (Join-Path $ExtractDir 'main.py')) {
        $SrcRoot = $ExtractDir
    } else {
        $SrcRoot = Get-ChildItem -LiteralPath $ExtractDir -Directory | Where-Object { Test-Path (Join-Path $_.FullName 'main.py') } | Select-Object -First 1 -ExpandProperty FullName
    }
    if (-not $SrcRoot) {
        throw "Downloaded archive does not contain main.py."
    }

    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        ($_.Name -match '^pythonw?\.exe$') -and ($_.CommandLine -match 'Reistant[\\/]main\.py')
    } | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
    $LegacyStorage = Join-Path $InstallDir 'storage'
    $PersistentStorage = Join-Path (Join-Path $env:APPDATA 'Reistant') 'storage'
    if (Test-Path -LiteralPath $LegacyStorage) {
        New-Item -ItemType Directory -Path $PersistentStorage -Force | Out-Null
        Get-ChildItem -LiteralPath $LegacyStorage -Recurse -File -Force | ForEach-Object {
            if ($_.Name -eq '.gitkeep') { return }
            $rel = $_.FullName.Substring($LegacyStorage.Length).TrimStart('\', '/')
            $targetFile = Join-Path $PersistentStorage $rel
            if (-not (Test-Path -LiteralPath $targetFile)) {
                $targetDir = Split-Path -Parent $targetFile
                if ($targetDir -and -not (Test-Path -LiteralPath $targetDir)) {
                    New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
                }
                Copy-Item -LiteralPath $_.FullName -Destination $targetFile -Force
            }
        }
    }
    $Excluded = @('storage', '.git', '.venv', 'venv', '__pycache__', 'AGENTS.md', 'PLAN.md')
    Get-ChildItem -LiteralPath $SrcRoot -Force | ForEach-Object {
        if ($Excluded -contains $_.Name) { return }
        $dest = Join-Path $InstallDir $_.Name
        if ($_.PSIsContainer) {
            Copy-Item -LiteralPath $_.FullName -Destination $InstallDir -Recurse -Force
        } else {
            Copy-Item -LiteralPath $_.FullName -Destination $dest -Force
        }
    }

    $VenvDir = Join-Path $InstallDir '.venv'
    if (-not (Test-Path (Join-Path $VenvDir 'Scripts\python.exe'))) {
        Write-Host "Creating virtual environment..."
        & $PythonExe -m venv $VenvDir
    }
    $VenvPip = Join-Path $VenvDir 'Scripts\pip.exe'
    $VenvPythonW = Join-Path $VenvDir 'Scripts\pythonw.exe'
    $ReqFile = Join-Path $InstallDir 'requirements.txt'

    Write-Host "Installing dependencies..."
    & $VenvPip install --disable-pip-version-check --quiet -r $ReqFile

    $WshShell = New-Object -ComObject WScript.Shell
    $DesktopLnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Reistant.lnk'
    $StartMenuLnk = Join-Path ([Environment]::GetFolderPath('Programs')) 'Reistant.lnk'
    $AppIconIco = Join-Path $InstallDir 'assets\icons\app_icon.ico'
    foreach ($lnkPath in @($DesktopLnk, $StartMenuLnk)) {
        $sc = $WshShell.CreateShortcut($lnkPath)
        $sc.TargetPath = $VenvPythonW
        $sc.Arguments = "`"$InstallDir\main.py`""
        $sc.WorkingDirectory = $InstallDir
        $sc.Description = 'Reistant Desktop Utility'
        if (Test-Path -LiteralPath $AppIconIco) {
            $sc.IconLocation = "$AppIconIco,0"
        }
        $sc.Save()
    }

    Write-Host "Installation complete! Launching Reistant..." -ForegroundColor Green
    Start-Process -FilePath $VenvPythonW -ArgumentList "`"$InstallDir\main.py`"" -WorkingDirectory $InstallDir
}
finally {
    Remove-Item -LiteralPath $TempDir -Recurse -Force -ErrorAction SilentlyContinue
}
