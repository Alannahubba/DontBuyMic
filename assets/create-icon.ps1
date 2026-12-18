$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$sizes = @(16, 24, 32, 48, 64, 128, 256)
$images = @()
foreach ($size in $sizes) {
    $bitmap = [System.Drawing.Bitmap]::new($size, $size)
    $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
    $graphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $graphics.Clear([System.Drawing.Color]::Transparent)
    $graphics.ScaleTransform(($size / 256.0), ($size / 256.0))
    $background = [System.Drawing.Drawing2D.GraphicsPath]::new()
    $background.AddArc(4, 4, 88, 88, 180, 90)
    $background.AddArc(164, 4, 88, 88, 270, 90)
    $background.AddArc(164, 164, 88, 88, 0, 90)
    $background.AddArc(4, 164, 88, 88, 90, 90)
    $background.CloseFigure()
    $blue = [System.Drawing.SolidBrush]::new([System.Drawing.ColorTranslator]::FromHtml('#2563EB'))
    $graphics.FillPath($blue, $background)
    $capsule = [System.Drawing.Drawing2D.GraphicsPath]::new()
    $capsule.AddArc(106, 46, 44, 44, 180, 180)
    $capsule.AddArc(106, 108, 44, 44, 0, 180)
    $capsule.CloseFigure()
    $graphics.FillPath([System.Drawing.Brushes]::White, $capsule)
    $pen = [System.Drawing.Pen]::new([System.Drawing.Color]::White, 12)
    $pen.StartCap = [System.Drawing.Drawing2D.LineCap]::Round
    $pen.EndCap = [System.Drawing.Drawing2D.LineCap]::Round
    $graphics.DrawLine($pen, 83, 116, 83, 133)
    $graphics.DrawLine($pen, 173, 116, 173, 133)
    $graphics.DrawArc($pen, 83, 88, 90, 90, 0, 180)
    $graphics.DrawLine($pen, 128, 178, 128, 208)
    $graphics.DrawLine($pen, 105, 208, 151, 208)
    $stream = [System.IO.MemoryStream]::new()
    $bitmap.Save($stream, [System.Drawing.Imaging.ImageFormat]::Png)
    $images += ,($stream.ToArray())
    if ($size -eq 256) { $bitmap.Save((Join-Path $PSScriptRoot 'DontBuyMic.png'), [System.Drawing.Imaging.ImageFormat]::Png) }
    $stream.Dispose()
    $pen.Dispose()
    $capsule.Dispose()
    $blue.Dispose()
    $background.Dispose()
    $graphics.Dispose()
    $bitmap.Dispose()
}
$file = [System.IO.File]::Create((Join-Path $PSScriptRoot 'DontBuyMic.ico'))
$writer = [System.IO.BinaryWriter]::new($file)
try {
    $writer.Write([uint16]0)
    $writer.Write([uint16]1)
    $writer.Write([uint16]$sizes.Count)
    $offset = 6 + 16 * $sizes.Count
    for ($i = 0; $i -lt $sizes.Count; $i++) {
        $dimension = if ($sizes[$i] -eq 256) { 0 } else { $sizes[$i] }
        $writer.Write([byte]$dimension)
        $writer.Write([byte]$dimension)
        $writer.Write([byte]0)
        $writer.Write([byte]0)
        $writer.Write([uint16]1)
        $writer.Write([uint16]32)
        $writer.Write([uint32]$images[$i].Length)
        $writer.Write([uint32]$offset)
        $offset += $images[$i].Length
    }
    foreach ($bytes in $images) { $writer.Write([byte[]]$bytes) }
} finally { $writer.Dispose(); $file.Dispose() }
