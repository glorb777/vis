param(
    [Parameter(Mandatory=$true)][string]$ImagePath,
    [Parameter(Mandatory=$true)][string]$OutputPath
)
$ErrorActionPreference = 'Stop'

function Await-WinRT($Operation, [Type]$ResultType) {
    $method = [System.WindowsRuntimeSystemExtensions].GetMethods() |
        Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } |
        Select-Object -First 1
    if (-not $method) { throw 'WinRT async bridge is unavailable.' }
    $task = $method.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $task.Wait()
    return $task.Result
}

$stream = $null
$bitmap = $null
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] > $null
    [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime] > $null
    [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime] > $null
    [Windows.Storage.Streams.DataWriter, Windows.Storage.Streams, ContentType=WindowsRuntime] > $null
    [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] > $null
    [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime] > $null
    [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] > $null
    [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime] > $null
    [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] > $null

    $language = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages |
        Where-Object { $_.LanguageTag -like 'ru*' } | Select-Object -First 1
    if (-not $language) { throw 'Russian OCR language is not installed in Windows.' }
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)
    if (-not $engine) { throw 'Windows OCR engine is unavailable.' }
    $phase = 'read image'
    # Use ordinary local file I/O and an in-memory WinRT stream. StorageFile's
    # broker may deny app-private workspace directories despite normal read access.
    $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $writer = New-Object Windows.Storage.Streams.DataWriter($stream)
    $writer.WriteBytes([IO.File]::ReadAllBytes([IO.Path]::GetFullPath($ImagePath)))
    $stored = Await-WinRT ($writer.StoreAsync()) ([uint32])
    $writer.DetachStream() > $null
    $writer.Dispose()
    $stream.Seek(0)
    $phase = 'decode image'
    $decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $phase = 'read bitmap'
    $bitmap = Await-WinRT ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)) ([Windows.Graphics.Imaging.SoftwareBitmap])
    if ($bitmap.PixelWidth -gt [Windows.Media.Ocr.OcrEngine]::MaxImageDimension -or $bitmap.PixelHeight -gt [Windows.Media.Ocr.OcrEngine]::MaxImageDimension) { throw 'Page dimensions exceed local OCR limits.' }
    $phase = 'recognize text'
    $result = Await-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    $text = ($result.Lines | ForEach-Object { $_.Text }) -join "`n"
    $payload = @{text=$text; language=$language.LanguageTag} | ConvertTo-Json -Compress
    [IO.File]::WriteAllText($OutputPath, $payload, (New-Object System.Text.UTF8Encoding($false)))
}
catch {
    $messages = @($_.Exception.Message)
    $inner = $_.Exception.InnerException
    while ($inner) { $messages += $inner.Message; $inner = $inner.InnerException }
    $payload = @{error=($phase + ': ' + ($messages -join ' / '))} | ConvertTo-Json -Compress
    [IO.File]::WriteAllText($OutputPath, $payload, (New-Object System.Text.UTF8Encoding($false)))
    exit 1
}
finally {
    if ($bitmap) { $bitmap.Dispose() }
    if ($stream) { $stream.Dispose() }
}
