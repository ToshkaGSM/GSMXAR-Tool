# Local-only OCR of the user-supplied SSH login note. Never print the note.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asyncResult = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq "AsTask" -and $_.IsGenericMethod -and $_.GetParameters().Length -eq 1 -and $_.GetGenericArguments().Length -eq 1 } | Select-Object -First 1
function Read-AsyncOperation($operation, $type) {
    $task = $asyncResult.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.Wait(5000) | Out-Null
    $task.Result
}
function Read-ServerNote {
    $null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
    $null=[Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
    $null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
    $null=[Windows.Graphics.Imaging.BitmapTransform,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
    $null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
    $null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
    $null=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
    $path=Join-Path $env:TEMP 'codex-clipboard-8861d0ea-4c6e-4112-89a3-d6b4a60d7384.png'
    $note=Read-AsyncOperation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
    $source=Read-AsyncOperation ($note.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    try {
        $decoder=Read-AsyncOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($source)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $null=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
        $reader=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('en-US'))
        if(!$reader){$reader=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()}
        foreach($size in 3,4,5,2,1,6,7,8) {
            $transform=New-Object Windows.Graphics.Imaging.BitmapTransform
            $transform.ScaledWidth=$decoder.PixelWidth*$size
            $transform.ScaledHeight=$decoder.PixelHeight*$size
            $bounds=New-Object Windows.Graphics.Imaging.BitmapBounds
            $bounds.X=264*$size
            $bounds.Y=6*$size
            $bounds.Width=134*$size
            $bounds.Height=23*$size
            $transform.Bounds=$bounds
            $process=$decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,[Windows.Graphics.Imaging.BitmapAlphaMode]::Ignore,$transform,[Windows.Graphics.Imaging.ExifOrientationMode]::IgnoreExifOrientation,[Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage)
            $bitmap=Read-AsyncOperation $process ([Windows.Graphics.Imaging.SoftwareBitmap])
            $result=Read-AsyncOperation ($reader.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            $bitmap.Dispose()
            $raw=($result.Text -replace '\s','') -replace '(?i)^.*?client[-–—]',''
            if($raw.Length -gt 0 -and $raw.Length -lt 24) { $raw }
        }
    } finally { $source.Dispose() }
}
