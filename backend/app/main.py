import logging

import uvicorn
from fastapi import FastAPI

app = FastAPI()

@app.get("/")
async def root():
    return {"message": "Hello World"}

if __name__ == "__main__":
    logging.info("Starting server")
    uvicorn.run('app.main:app', host="0.0.0.0", port=8000)