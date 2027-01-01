# Rebuild with the pinned source and the VS2022 x64 toolchain. Everything under build/.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot/../..").Path
$work = Join-Path $root 'build/v3-engine'
$source = Join-Path $work 'src'
$pin = '1c2f23ef263eaeba1aefd7cced2fc767defb9985'
$cmake = Join-Path $work 'dev/cmake/data/bin/cmake.exe'
function Invoke-BuildStep([string]$program, [string[]]$arguments) {
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw "Failed to run $program ($LASTEXITCODE)" }
}
New-Item -ItemType Directory -Force -Path $work | Out-Null
if (!(Test-Path -LiteralPath $source)) {
    Invoke-BuildStep git @('clone','--no-checkout','--filter=blob:none','https://github.com/Evarentha/UniFlash-Core.git',$source)
    Invoke-BuildStep git @('-C',$source,'checkout','--detach',$pin)
}
if (((git -C $source rev-parse HEAD) -ne $pin) -or (git -C $source status --porcelain)) {
    throw 'The source must be a clean checkout of the pinned UniFlash-Core revision.'
}
if (!(Test-Path -LiteralPath $cmake)) {
    Invoke-BuildStep python @('-m','pip','install','--only-binary=:all:','--target',"$work/dev",'cmake==4.2.3')
}
Invoke-BuildStep $cmake @('-S',$PSScriptRoot,'-B',"$work/out",'-G','Visual Studio 17 2022','-A','x64',"-DUNIFLASH_SOURCE=$($source.Replace('\','/'))")
Invoke-BuildStep $cmake @('--build',"$work/out",'--config','Release','--target','pac-check','sprd-stock','--parallel','4')
Invoke-BuildStep "$work/out/Release/sprd-stock.exe" @('--version')
