# start_services.ps1
# Starts all OrderFlow Sentinel services in separate terminal windows
# Run this from the OrderFlowSentinel project root

$root = $PSScriptRoot
Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  OrderFlow Sentinel — Starting Up" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

$services = @(
    @{ name="Sentinel Core";       port=9000; module="sentinel.api" },
    @{ name="API Gateway";         port=8001; module="simulator.services.api_gateway" },
    @{ name="OMS Service";         port=8002; module="simulator.services.oms_service" },
    @{ name="Inventory Service";   port=8003; module="simulator.services.inventory_service" },
    @{ name="Inventory Fallback";  port=8013; module="simulator.services.inventory_service"; env="INVENTORY_INSTANCE=fallback" },
    @{ name="Payment Service";     port=8004; module="simulator.services.payment_service" },
    @{ name="Provisioning Service";port=8005; module="simulator.services.provisioning_service" },
    @{ name="Notification Service";port=8006; module="simulator.services.notification_service" },
    @{ name="Fault Injector";      port=8010; module="simulator.fault_injector" }
)

foreach ($svc in $services) {
    $cmd = "py -m uvicorn $($svc.module):app --host 0.0.0.0 --port $($svc.port)"
    if ($svc.env) {
        $kv = $svc.env.Split("=")
        $cmd = "`$env:$($kv[0])='$($kv[1])'; $cmd"
    }
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root'; $cmd" -WindowStyle Normal
    Write-Host "  Started: $($svc.name) → http://localhost:$($svc.port)" -ForegroundColor Green
    Start-Sleep -Milliseconds 300
}

Write-Host ""
Write-Host "All services started!" -ForegroundColor Green
Write-Host ""
Write-Host "Useful URLs:" -ForegroundColor Yellow
Write-Host "  Sentinel API   : http://localhost:9000/docs"
Write-Host "  API Gateway    : http://localhost:8001/docs"
Write-Host "  Fault Injector : http://localhost:8010/docs"
Write-Host "  Dashboard API  : http://localhost:9000/dashboard/metrics"
Write-Host ""
Write-Host "To start the order producer, run:" -ForegroundColor Yellow
Write-Host "  py -m simulator.order_producer"
Write-Host ""
Write-Host "To inject a fault, run:" -ForegroundColor Yellow
Write-Host "  .\inject_fault.ps1"
Write-Host ""
