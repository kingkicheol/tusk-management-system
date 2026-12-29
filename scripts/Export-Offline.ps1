param(
    [ValidateSet('linux/amd64', 'linux/arm64')]
    [string]$Platform = 'linux/amd64'
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$releaseVersion = [System.IO.File]::ReadAllText((Join-Path $projectRoot 'VERSION')).Trim()
if ($releaseVersion -notmatch '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$') {
    throw 'VERSION must contain a stable MAJOR.MINOR.PATCH version.'
}
$exportDirectory = Join-Path $projectRoot 'offline-package'
$payloadDirectory = Join-Path $exportDirectory 'tms-deploy'
$archiveFile = Join-Path $exportDirectory ('tms-v' + $releaseVersion + '-' + $Platform.Replace('/', '-') + '.tar')
$imageName = 'tusk-management-system:' + $releaseVersion

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    # A newly installed Docker Desktop may not be on an already open terminal's PATH.
    if ([System.Environment]::OSVersion.Platform -eq [System.PlatformID]::Win32NT) {
        $dockerBinDirectories = @(
            (Join-Path $env:LOCALAPPDATA 'Programs/DockerDesktop/resources/bin'),
            (Join-Path $env:ProgramFiles 'Docker/Docker/resources/bin')
        )
        foreach ($dockerBinDirectory in $dockerBinDirectories) {
            if (Test-Path -LiteralPath (Join-Path $dockerBinDirectory 'docker.exe')) {
                $env:PATH = $dockerBinDirectory + [System.IO.Path]::PathSeparator + $env:PATH
                break
            }
        }
    }
    Get-Command docker -ErrorAction Stop | Out-Null
}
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
    @('OFFLINE.md', 'README.md'),
    @('VERSION', 'VERSION'),
    @('CHANGELOG.md', 'CHANGELOG.md'),
    @('updater/agent.py', 'updater-agent.py'),
    @('updater/package.py', 'updater-package.py'),
    @('scripts/install-updater.sh', 'install-updater.sh')
)) {
    $content = [System.IO.File]::ReadAllText((Join-Path $projectRoot $entry[0])).Replace("`r`n", "`n").Replace("`r", "`n")
    if ($entry[1] -eq 'compose.yaml') {
        if (-not $content.Contains('tusk-management-system:latest')) { throw 'Unexpected image reference in compose.offline.yaml.' }
        $content = $content.Replace('tusk-management-system:latest', $imageName)
    }
    [System.IO.File]::WriteAllText((Join-Path $payloadDirectory $entry[1]), $content, $utf8NoBom)
}
[System.IO.File]::WriteAllText((Join-Path $payloadDirectory 'platform.txt'), $Platform + "`n", [System.Text.Encoding]::ASCII)

$payloadFiles = @('tms-image.tar', 'compose.yaml', '.env.example', 'platform.txt', 'install.sh', 'README.md', 'VERSION', 'CHANGELOG.md', 'updater-agent.py', 'updater-package.py', 'install-updater.sh')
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
