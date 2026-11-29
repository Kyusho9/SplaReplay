# Read one local contact sheet with the Windows OCR language packs.
param([Parameter(Mandatory=$true)][string]$ImagePath)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$fileType = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$streamType = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$ocrType = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$resultType = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Await-Operation($op, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    $task.Wait()
    return $task.Result
}
$chinese = $ocrType::AvailableRecognizerLanguages | Where-Object {
    $_.LanguageTag -like 'zh-Hans*' -or $_.LanguageTag -eq 'zh-CN'
} | Select-Object -First 1
$engine = if ($chinese) { $ocrType::TryCreateFromLanguage($chinese) } else { $ocrType::TryCreateFromUserProfileLanguages() }
if (-not $engine) { throw 'No local Windows OCR language pack is available.' }
$file = Await-Operation ($fileType::GetFileFromPathAsync($ImagePath)) $fileType
$stream = Await-Operation ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) $streamType
try {
    $decoder = Await-Operation ($decoderType::CreateAsync($stream)) $decoderType
    $bitmap = Await-Operation ($decoder.GetSoftwareBitmapAsync()) $bitmapType
    try {
        $result = Await-Operation ($engine.RecognizeAsync($bitmap)) $resultType
        $rows = New-Object 'System.Collections.Generic.List[object]'
        foreach ($line in $result.Lines) {
            if ($line.Words.Count -eq 0) { continue }
            $word = $line.Words[0].BoundingRect
            $rows.Add(@($line.Text, (($word.Y + $word.Height / 2.0) / $bitmap.PixelHeight)))
        }
        [Console]::WriteLine((ConvertTo-Json -InputObject ($rows.ToArray()) -Depth 3 -Compress))
    } finally { $bitmap.Dispose() }
} finally { $stream.Dispose() }
