param([Parameter(Mandatory = $true)][string]$CaptureDirectory, [string[]]$Names, [string]$Focus)

$ErrorActionPreference = 'Stop'
$null = [Reflection.Assembly]::LoadWithPartialName('System.Runtime.WindowsRuntime')
$null = [Reflection.Assembly]::LoadWithPartialName('System.Drawing')
$null = [Reflection.Assembly]::LoadWithPartialName('System.Web.Extensions')
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]

$getTask = [System.WindowsRuntimeSystemExtensions].GetMethods().Where({
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Length -eq 1
}, 'First')[0]

function Wait-Result($Operation, [type]$ResultType) {
    $task = $getTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $task.GetAwaiter().GetResult()
}

function Read-Words($Image, $Engine, [int]$Scale, [int]$Left = 0) {
    $memory = [System.IO.MemoryStream]::new()
    try {
        $Image.Save($memory, [System.Drawing.Imaging.ImageFormat]::Png)
        $memory.Position = 0
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($memory)
        $decoder = Wait-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Wait-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Wait-Result ($Engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        foreach ($line in $result.Lines) {
            foreach ($word in $line.Words) {
                $rect = $word.BoundingRect
                @{ text = $word.Text; x = $Left + ($rect.X + $rect.Width / 2) / $Scale; y = ($rect.Y + $rect.Height / 2) / $Scale }
            }
        }
    } finally {
        if ($bitmap) { $bitmap.Dispose() }
        $memory.Dispose()
    }
}

function Remove-LinkUnderlines($Image) {
    $graphics = [System.Drawing.Graphics]::FromImage($Image)
    try {
        for ($y = 30; $y -lt $Image.Height - 1; $y++) {
            $run = 0
            for ($x = 0; $x -lt $Image.Width; $x += 2) {
                if ($Image.GetPixel($x, $y).R -lt 135) { $run++ } else { $run = 0 }
                if ($run -ge 18) {
                    $brush = [System.Drawing.SolidBrush]::new($Image.GetPixel($Image.Width - 1, $y + 1))
                    try { $graphics.FillRectangle($brush, 0, $y, $Image.Width, 1) }
                    finally { $brush.Dispose() }
                    break
                }
            }
        }
    } finally {
        $graphics.Dispose()
    }
}

$engines = @{}
foreach ($tag in @('en-US', 'ru')) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($tag))
    if (!$engine) { throw "Windows OCR language missing: $tag" }
    $engines[$tag] = $engine
}

$frames = @{}
foreach ($file in [IO.Directory]::GetFiles($CaptureDirectory)) {
    if ([IO.Path]::GetExtension($file) -notin @('.jpeg', '.bmp')) { continue }
    $name = [IO.Path]::GetFileNameWithoutExtension($file)
    if ($Names -and $name -notin $Names) { continue }
    $source = [System.Drawing.Bitmap]::new($file)
    $scaled = [System.Drawing.Bitmap]::new($source, 3840, 2160)
    try {
        if ($source.Width -ne 1920 -or $source.Height -ne 1080) { throw "Expected a 1920x1080 capture: $file" }
        $frame = @{}
        foreach ($tag in @('en-US', 'ru')) {
            $frame[$tag] = @(Read-Words $scaled $engines[$tag] 2)
        }
        if ($Focus -in @('fitment', 'analogues')) {
            $left, $width = if ($Focus -eq 'fitment') { 32, 628 } else { 430, 165 }
            $area = [System.Drawing.Rectangle]::new($left, 0, $width, 1052)
            $crop = $source.Clone($area, $source.PixelFormat)
            Remove-LinkUnderlines $crop
            $enlarged = [System.Drawing.Bitmap]::new($crop, $width * 3, 3156)
            try {
                $frame['link_crop'] = @(Read-Words $enlarged $engines['en-US'] 3 $left)
            } finally {
                $enlarged.Dispose()
                $crop.Dispose()
            }
        }
        if ($Focus -eq 'analogues') {
            # Sample blank gutter inside the analogue table for alternating row fills.
            $frame['row_gutter'] = @(
                for ($y = 0; $y -lt 1052; $y++) {
                    $pixel = $source.GetPixel(308, $y)
                    if ($pixel.R -ge 248 -and $pixel.G -ge 244 -and $pixel.R -gt $pixel.G + 1) { 1 }
                    elseif ($pixel.R -ge 235 -and $pixel.R -le 248 -and [Math]::Abs($pixel.R - $pixel.G) -le 2) { 2 }
                    else { 0 }
                }
            )
        }
        $frames[$name] = $frame
    } finally {
        $scaled.Dispose()
        $source.Dispose()
    }
}

[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$serializer = [System.Web.Script.Serialization.JavaScriptSerializer]::new()
[Console]::WriteLine($serializer.Serialize($frames))
