# Use a dedicated non-administrator account with Log on as a service.
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)][string]$ServiceExe,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$ApprovedSHA256,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{40}$')][string]$PublisherThumbprint,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$RuntimeSHA256,
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$Checkpoint,
    [Parameter(Mandatory)][pscredential]$Account,
    [switch]$VerifyOnly
)
$ErrorActionPreference = 'Stop'
$files = foreach ($path in @($ServiceExe, $Python, $Checkpoint)) {
    if ($path -notmatch '^[A-Za-z]:\\[^:]+$') { throw 'Absolute local paths required.' }
    $file = Get-Item -LiteralPath $path
    for ($parent = $file.Directory; $null -ne $parent; $parent = $parent.Parent) {
        if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Redirected path.' }
    }
    if ($file.PSIsContainer -or $file.FullName -notmatch '^[A-Za-z]:\\' -or
        ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Use local files.' }
    $file.FullName
}
if ((Get-FileHash -LiteralPath $files[0] -Algorithm SHA256).Hash -ne $ApprovedSHA256) {
    throw 'Service integrity check failed.'
}
foreach ($artifact in @($PSCommandPath, $files[0])) {
    $signature = Get-AuthenticodeSignature -LiteralPath $artifact
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Thumbprint -ne $PublisherThumbprint) {
        throw 'A trusted release signature from the approved publisher is required.'
    }
}
# The complete self-contained runtime must be immutable to the service account.
$runtime = (Get-Item -LiteralPath $files[1]).Directory.FullName
if (!(Test-Path -LiteralPath (Join-Path $runtime 'Lib\site-packages\twerz\tally_daily.py') -PathType Leaf)) {
    throw 'Supply the full packaged Python runtime with Twerz installed.'
}
if ($runtime -eq [IO.Path]::GetPathRoot($runtime) -or $files[2].StartsWith($runtime + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Use a dedicated runtime directory, separate from the checkpoint.'
}
$entries = Get-ChildItem -LiteralPath $runtime -Force -Recurse
if ($entries | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }) { throw 'Redirected runtime.' }
$records = foreach ($item in $entries) {
    if (!$item.PSIsContainer) {
        $relative = $item.FullName.Substring($runtime.Length + 1)
        '{0}  {1}' -f (Get-FileHash -Algorithm SHA256 -LiteralPath $item.FullName).Hash, $relative
    }
}
[string[]]$ordered = @($records)
[Array]::Sort($ordered, [StringComparer]::Ordinal)
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $bytes = [Text.Encoding]::UTF8.GetBytes(($ordered -join "`n"))
    $actual = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '')
} finally { $sha.Dispose() }
if ($actual -ne $RuntimeSHA256) { throw 'Runtime integrity check failed.' }
if ($VerifyOnly) { Write-Output 'Publisher, service and runtime verified.'; return }
if (Get-Service -Name TwerzDaily -ErrorAction SilentlyContinue) { throw 'Review the existing installation first.' }
$command = '"{0}" "{1}" "{2}"' -f $files[0], $files[1], $files[2]
if ($PSCmdlet.ShouldProcess('TwerzDaily', 'Install automatic Windows service and start daily checks')) {
    New-Service -Name TwerzDaily -BinaryPathName $command -Credential $Account -StartupType Automatic -DisplayName 'Twerz daily invoice sync' -Description 'Read-only TallyPrime export to the paired workspace.'
    sc.exe failure TwerzDaily reset= 86400 actions= restart/60000/restart/300000/restart/900000
    if ($LASTEXITCODE) { throw 'Review service recovery settings before starting.' }
    Start-Service -Name TwerzDaily
}
