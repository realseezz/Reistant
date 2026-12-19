$ErrorActionPreference = 'Stop'

$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutExe = Join-Path $Here 'Reistant-Setup.exe'
$SedPath = Join-Path $env:TEMP 'reistant_setup.sed'

$SedContent = @"
[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=0
HideExtractAnimation=1
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=%InstallPrompt%
DisplayLicense=%DisplayLicense%
FinishMessage=%FinishMessage%
TargetName=%TargetName%
FriendlyName=%FriendlyName%
AppLaunched=%AppLaunched%
PostInstallCmd=%PostInstallCmd%
AdminQuietInstCmd=%AdminQuietInstCmd%
UserQuietInstCmd=%UserQuietInstCmd%
SourceFiles=SourceFiles
[Strings]
InstallPrompt=
DisplayLicense=
FinishMessage=
TargetName=$OutExe
FriendlyName=Reistant Setup
AppLaunched=cmd /c Reistant-Setup.bat
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
FILE0=Reistant-Setup.bat
FILE1=install_reistant.ps1
[SourceFiles]
SourceFiles0=$Here
[SourceFiles0]
%FILE0%=
%FILE1%=
"@

[System.IO.File]::WriteAllText($SedPath, $SedContent, [System.Text.Encoding]::ASCII)
& iexpress.exe /N $SedPath | Out-Null
Remove-Item -LiteralPath $SedPath -Force -ErrorAction SilentlyContinue

if (-not (Test-Path $OutExe)) {
    throw "Failed to build $OutExe"
}
Write-Host "Built: $OutExe"
