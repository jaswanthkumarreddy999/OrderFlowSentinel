# simulator/order_producer.py
# Continuously generates random orders and sends them to the API Gateway

import asyncio, httpx, uuid, random, time
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from simulator.config import SERVICE_URLS, ORDER_INTERVAL

CUSTOMERS = ["CUST_001", "CUST_002", "CUST_003"]
PRODUCTS  = ["PROD_001", "PROD_002", "PROD_003"]
ADDRESSES = [
    "123 Main St, Mumbai 400001",
    "456 Oak Ave, Delhi 110001",
    "789 Pine Rd, Bangalore 560001",
    "bad-address-no-postcode",       # intentionally malformed (for reject scenario)
    "321 Elm St, Chennai 600001",
]


async def send_order(client: httpx.AsyncClient) -> dict:
    order = {
        "customer_id": random.choice(CUSTOMERS),
        "product_id":  random.choice(PRODUCTS),
        "quantity":    random.randint(1, 3),
        "address":     random.choice(ADDRESSES),
    }
    try:
        resp = await client.post(
            f"{SERVICE_URLS['api_gateway']}/order",
            json=order,
            timeout=30.0
        )
        return resp.json()
    except Exception as e:
        return {"error": str(e)}


async def run():
    print(f"[ORDER PRODUCER] Starting — sending an order every {ORDER_INTERVAL}s")
    print(f"[ORDER PRODUCER] Target: {SERVICE_URLS['api_gateway']}/order\n")
    count = 0
    async with httpx.AsyncClient() as client:
        while True:
            count += 1
            result = await send_order(client)
            order_id = result.get("order_id", "???")
            status = result.get("result", {}).get("status", result.get("error", "unknown"))
            ts = time.strftime("%H:%M:%S")
            print(f"  [{ts}] Order #{count:04d}  ID={order_id}  status={status}")
            await asyncio.sleep(ORDER_INTERVAL)


if __name__ == "__main__":
    asyncio.run(run())
