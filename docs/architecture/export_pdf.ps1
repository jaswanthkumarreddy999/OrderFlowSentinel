# docs/architecture/export_pdf.ps1
# Exports docs/OrderFlow_Sentinel_Architecture_Document.pdf from the .docx with Word,
# filling in the table of contents on the way. Only exports: on this PC Word hangs
# when it *saves* a Word file, so the .docx itself is written by build_docx.py.
#
#   py docs/architecture/build_docx.py
#   powershell -ExecutionPolicy Bypass -File docs/architecture/export_pdf.ps1
#   py docs/architecture/build_docx.py        (again, if the page numbers changed)

$docs = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$src  = Join-Path $docs "OrderFlow_Sentinel_Architecture_Document.docx"
$pdf  = Join-Path $docs "OrderFlow_Sentinel_Architecture_Document.pdf"
$tmp  = Join-Path $env:TEMP "orderflow_arch_export.pdf"

$job = Start-Job -ArgumentList $src, $tmp {
    param($src, $tmp)
    $w = New-Object -ComObject Word.Application
    $w.Visible = $true
    $w.DisplayAlerts = 0
    try {
        $d = $w.Documents.Open($src, $false, $true)
        $d.TablesOfContents | ForEach-Object { $_.Update() }
        $d.ExportAsFixedFormat($tmp, 17)
        "pages: " + $d.ComputeStatistics(2)
        $d.Close($false)
    } finally { $w.Quit() }
}
if (Wait-Job $job -Timeout 90) {
    Receive-Job $job
    Copy-Item $tmp $pdf -Force
    "saved $pdf"
} else {
    Stop-Job $job
    Get-Process WINWORD -ErrorAction SilentlyContinue |
        Where-Object { $_.StartTime -gt (Get-Date).AddMinutes(-3) } | Stop-Process -Force
    "Word did not finish within 90 s; nothing was changed."
}
