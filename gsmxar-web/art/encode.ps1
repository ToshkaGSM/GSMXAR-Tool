# Package the RGBA renders from art/model.py. Run from gsmxar-web.
param([string]$Ffmpeg='ffmpeg', [string]$Prefix='x3')
$ErrorActionPreference='Stop'
$parts=[ordered]@{ base='frame'; lid='lid'; nfc='shield'; detail='board' }
foreach ($part in $parts.Keys) {
    $source="renders/$Prefix-$part.png"
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "Missing $source" }
    foreach ($small in @($false, $true)) {
        $size=if ($small) {820} else {1760}
        $suffix=if ($small) {'-s'} else {''}
        $jpegQuality=if ($small) {88} else {91}
        $asset="site/assets/x3-$($parts[$part])$suffix.webp"
        & $Ffmpeg -v error -nostdin -y -i $source -vf "format=bgra,scale=${size}:-2:flags=lanczos,format=bgra" -frames:v 1 -c:v libwebp -compression_level 6 -quality $jpegQuality $asset
        if ($LASTEXITCODE -ne 0) { throw "Error encoding $source" }
        Write-Output "$asset $((Get-Item -LiteralPath $asset).Length)"
    }
}
