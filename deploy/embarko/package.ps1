[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string] $OutputPath
)

$ErrorActionPreference = 'Stop'
$repository = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$outputFile = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
$buildRoot = Join-Path ([IO.Path]::GetTempPath()) ('graphsync-embarko-' + [guid]::NewGuid())
$source = Join-Path $buildRoot 'source'
$bundle = Join-Path $buildRoot 'bundle'
$snapshotArchive = Join-Path $buildRoot 'source.tar'

try {
    New-Item -ItemType Directory -Path $source, $bundle | Out-Null
    $frontendFiles = @(git -C $repository ls-tree -r --name-only HEAD -- frontend | Where-Object {
        $_ -notmatch '^frontend/(tests/|playwright\.config\.)'
    })
    if ($LASTEXITCODE -ne 0 -or !$frontendFiles.Count) { throw 'Could not read committed frontend files.' }
    git -C $repository archive --output=$snapshotArchive HEAD -- @frontendFiles backend/app backend/main.py backend/requirements.txt deploy/embarko
    if ($LASTEXITCODE -ne 0) { throw 'Could not archive the committed GraphSync revision.' }
    tar -xf $snapshotArchive -C $source
    if ($LASTEXITCODE -ne 0) { throw 'Could not extract the GraphSync source bundle.' }

    Get-ChildItem (Join-Path $source 'frontend') -Force | Copy-Item -Destination $bundle -Recurse
    Copy-Item (Join-Path $source 'backend') -Destination $bundle -Recurse
    Copy-Item (Join-Path $source 'deploy/embarko/railpack.json') -Destination $bundle
    $scripts = New-Item -ItemType Directory -Path (Join-Path $bundle 'scripts')
    Copy-Item (Join-Path $source 'deploy/embarko/embarko-start.mjs') -Destination $scripts.FullName

    $manifest = Join-Path $bundle 'package.json'
    $package = Get-Content -Raw -LiteralPath $manifest | ConvertFrom-Json
    $package.scripts.start = 'node scripts/embarko-start.mjs'
    [IO.File]::WriteAllText($manifest, ($package | ConvertTo-Json -Depth 10))

    tar -czf $outputFile -C $bundle .
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Embarko archive.' }
    Get-Item -LiteralPath $outputFile
} finally {
    if (Test-Path -LiteralPath $buildRoot) {
        $resolvedRoot = (Resolve-Path -LiteralPath $buildRoot).Path
        $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
        if ($resolvedRoot.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase) -and
            (Split-Path -Leaf $resolvedRoot) -match '^graphsync-embarko-[0-9a-f-]{36}$') {
            Remove-Item -LiteralPath $resolvedRoot -Recurse -Force
        }
    }
}
