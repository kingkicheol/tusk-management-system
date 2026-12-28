param(
    [ValidateSet('linux/amd64', 'linux/arm64')]
    [string]$Platform = 'linux/amd64'
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$exportDirectory = Join-Path $projectRoot 'offline-package'
$payloadDirectory = Join-Path $exportDirectory 'tms-deploy'
$archiveFile = Join-Path $exportDirectory ('tms-deploy-' + $Platform.Replace('/', '-') + '.tar')
$imageName = 'tusk-management-system:latest'

Get-Command docker -ErrorAction Stop | Out-Null
Get-Command tar -ErrorAction Stop | Out-Null
$dockerOS = & docker info --format '{{.OSType}}'
if ($LASTEXITCODE -ne 0) { throw 'Docker is not running. Start Docker Desktop and retry.' }
if ($dockerOS.Trim() -ne 'linux') { throw 'Switch Docker Desktop to Linux containers before building.' }

Write-Host "Building $imageName for $Platform (internet required)..."
& docker build --platform $Platform --tag $imageName $projectRoot
if ($LASTEXITCODE -ne 0) { throw 'Image build failed. No deployment package was exported.' }

$builtPlatform = & docker image inspect --format '{{.Os}}/{{.Architecture}}' $imageName
if ($LASTEXITCODE -ne 0 -or $builtPlatform.Trim() -ne $Platform) {
    throw 'The local image does not match the requested server platform.'
}

New-Item -ItemType Directory -Path $payloadDirectory -Force | Out-Null
& docker image save --output (Join-Path $payloadDirectory 'tms-image.tar') $imageName
if ($LASTEXITCODE -ne 0) { throw 'Image export failed. Do not deploy this package.' }

$utf8NoBom = [System.Text.UTF8Encoding]::new($false)
foreach ($entry in @(
    @('compose.offline.yaml', 'compose.yaml'),
    @('.env.example', '.env.example'),
    @('scripts/install-offline.sh', 'install.sh'),
    @('OFFLINE.md', 'README.md')
)) {
    $content = [System.IO.File]::ReadAllText((Join-Path $projectRoot $entry[0])).Replace("`r`n", "`n").Replace("`r", "`n")
    [System.IO.File]::WriteAllText((Join-Path $payloadDirectory $entry[1]), $content, $utf8NoBom)
}
[System.IO.File]::WriteAllText((Join-Path $payloadDirectory 'platform.txt'), $Platform + "`n", [System.Text.Encoding]::ASCII)

$payloadFiles = @('tms-image.tar', 'compose.yaml', '.env.example', 'platform.txt', 'install.sh', 'README.md')
$checksums = foreach ($filename in $payloadFiles) {
    $digest = (Get-FileHash -LiteralPath (Join-Path $payloadDirectory $filename) -Algorithm SHA256).Hash.ToLowerInvariant()
    "$digest  $filename"
}
[System.IO.File]::WriteAllText((Join-Path $payloadDirectory 'SHA256SUMS'), ($checksums -join "`n") + "`n", [System.Text.Encoding]::ASCII)

# Explicit members prevent old .env files or unrelated staging files from entering the archive.
$archiveMembers = @($payloadFiles + 'SHA256SUMS' | ForEach-Object { 'tms-deploy/' + $_ })
& tar -cf ($archiveFile + '.tmp') -C $exportDirectory -- @archiveMembers
if ($LASTEXITCODE -ne 0) { throw 'Creating the deployment TAR failed.' }
Move-Item -LiteralPath ($archiveFile + '.tmp') -Destination $archiveFile -Force
Write-Host "Single-file deployment package exported: $archiveFile"
Write-Host 'Transfer this TAR to Ubuntu, extract it, then run: cd tms-deploy; sudo bash install.sh'
Write-Host 'Local instance data and .env secrets are not included.'
