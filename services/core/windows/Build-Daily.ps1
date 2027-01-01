# Run only on the release workstation. No certificate is included or created.
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)][string]$OutputDirectory,
    [Parameter(Mandatory)][string]$RuntimeDirectory,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{40}$')][string]$PublisherThumbprint
)
$ErrorActionPreference = 'Stop'
$runtime = (Get-Item -LiteralPath $RuntimeDirectory).FullName
if (!(Test-Path -LiteralPath (Join-Path $runtime 'Lib\site-packages\twerz\tally_daily.py') -PathType Leaf)) {
    throw 'Missing installed connector.'
}
if (Test-Path -LiteralPath $OutputDirectory) { throw 'Select a new build directory.' }
if (!$PSCmdlet.ShouldProcess($OutputDirectory, 'Build and sign daily service and installer')) { return }
$cert = Get-Item -LiteralPath "Cert:\CurrentUser\My\$PublisherThumbprint"
if (!$cert.HasPrivateKey) { throw 'Release signing key unavailable.' }
$out = New-Item -ItemType Directory -Path $OutputDirectory
$service = Join-Path $out.FullName 'TwerzDaily.exe'
$installer = Join-Path $out.FullName 'Install-Daily.ps1'
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'Install-Daily.ps1') -Destination $installer
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /r:System.ServiceProcess.dll "/out:$service" (Join-Path $PSScriptRoot 'TwerzDaily.cs')
if ($LASTEXITCODE) { throw 'Service build failed.' }
foreach ($artifact in @($service,$installer)) {
    $signature = Set-AuthenticodeSignature -LiteralPath $artifact -Certificate $cert -HashAlgorithm SHA256
    if ($signature.Status -ne 'Valid') { throw 'Check code signing certificate and trust.' }
}
$records = foreach ($item in Get-ChildItem -LiteralPath $runtime -Force -Recurse) {
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Redirected runtime.' }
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
[pscustomobject]@{
    PublisherThumbprint = $PublisherThumbprint
    ApprovedSHA256 = (Get-FileHash -LiteralPath $service).Hash
    InstallerSHA256 = (Get-FileHash -LiteralPath $installer).Hash
    RuntimeSHA256 = $actual
}
