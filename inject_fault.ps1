# inject_fault.ps1
# Interactive fault injection menu for demos

$injector = "http://localhost:8010"

function Show-Menu {
    Write-Host ""
    Write-Host "========================================" -ForegroundColor Red
    Write-Host "  OrderFlow Sentinel — Fault Injector" -ForegroundColor Red
    Write-Host "========================================" -ForegroundColor Red
    Write-Host ""
    Write-Host "  [1] Payment Gateway Timeout (HTTP 504)"    -ForegroundColor Yellow
    Write-Host "  [2] Payment Internal Error (HTTP 500)"     -ForegroundColor Yellow
    Write-Host "  [3] Inventory Unavailable (HTTP 503)"      -ForegroundColor Yellow
    Write-Host "  [4] Inventory Rate Limit (HTTP 429)"       -ForegroundColor Yellow
    Write-Host "  [5] Address Validation Failure (fixable)"  -ForegroundColor Yellow
    Write-Host "  [6] OMS Processing Delay (SLA breach)"     -ForegroundColor Yellow
    Write-Host "  [7] Payment Processing Delay (SLA breach)" -ForegroundColor Yellow
    Write-Host "  [8] OMS Internal Error (HTTP 500)"         -ForegroundColor Yellow
    Write-Host ""
    Write-Host "  [C] Clear ALL faults (back to normal)"     -ForegroundColor Green
    Write-Host "  [Q] Quit"                                  -ForegroundColor Gray
    Write-Host ""
}

$scenarios = @{
    "1" = "payment_504"
    "2" = "payment_500"
    "3" = "inventory_503"
    "4" = "inventory_429"
    "5" = "provisioning_address"
    "6" = "oms_delay"
    "7" = "payment_delay"
    "8" = "oms_500"
}

while ($true) {
    Show-Menu
    $choice = Read-Host "  Choose an option"

    if ($choice -eq "Q" -or $choice -eq "q") { break }

    if ($choice -eq "C" -or $choice -eq "c") {
        try {
            $resp = Invoke-RestMethod -Uri "$injector/clear_all" -Method POST
            Write-Host "  ✓ All faults cleared!" -ForegroundColor Green
        } catch {
            Write-Host "  ✗ Could not reach fault injector. Is it running?" -ForegroundColor Red
        }
        continue
    }

    if ($scenarios.ContainsKey($choice)) {
        $scenario = $scenarios[$choice]
        try {
            $resp = Invoke-RestMethod -Uri "$injector/inject/$scenario" -Method POST
            Write-Host ""
            Write-Host "  ✓ Fault injected: $scenario" -ForegroundColor Red
            Write-Host "  → $($resp.description)" -ForegroundColor Red
            Write-Host ""
            Write-Host "  Watch the Sentinel dashboard to see detection + resolution!" -ForegroundColor Cyan
        } catch {
            Write-Host "  ✗ Could not reach fault injector. Is it running?" -ForegroundColor Red
        }
    } else {
        Write-Host "  Invalid option." -ForegroundColor Gray
    }
}
