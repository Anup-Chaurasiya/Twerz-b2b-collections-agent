# Use a dedicated non-administrator account with Log on as a service.
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)][string]$ServiceExe,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$ApprovedSHA256,
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$Checkpoint,
    [Parameter(Mandatory)][pscredential]$Account
)
$ErrorActionPreference = 'Stop'
$files = foreach ($path in @($ServiceExe, $Python, $Checkpoint)) {
    $file = Get-Item -LiteralPath $path
    if ($file.PSIsContainer -or $file.FullName -notmatch '^[A-Za-z]:\\' -or
        ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Use local files.' }
    $file.FullName
}
if ((Get-FileHash -LiteralPath $files[0] -Algorithm SHA256).Hash -ne $ApprovedSHA256) {
    throw 'Service integrity check failed.'
}
if (Get-Service -Name TwerzDaily -ErrorAction SilentlyContinue) { throw 'Review the existing installation first.' }
$command = '"{0}" "{1}" "{2}"' -f $files[0], $files[1], $files[2]
if ($PSCmdlet.ShouldProcess('TwerzDaily', 'Install automatic Windows service and start daily checks')) {
    New-Service -Name TwerzDaily -BinaryPathName $command -Credential $Account -StartupType Automatic -DisplayName 'Twerz daily invoice sync' -Description 'Read-only TallyPrime export to the paired workspace.'
    sc.exe failure TwerzDaily reset= 86400 actions= restart/60000/restart/300000/restart/900000
    if ($LASTEXITCODE) { throw 'Review service recovery settings before starting.' }
    Start-Service -Name TwerzDaily
}
