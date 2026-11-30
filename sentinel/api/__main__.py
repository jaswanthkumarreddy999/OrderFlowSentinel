# Run Sentinel on its own:  py -m sentinel.api
import uvicorn

if __name__ == "__main__":
    uvicorn.run("sentinel.api:app", host="0.0.0.0", port=9000, reload=False)
