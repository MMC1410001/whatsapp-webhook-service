from fastapi import FastAPI
from whatsapp import router as whatsapp_router
from flow import router as flow_router
from dotenv import load_dotenv
import uvicorn
import os

# Load environment variables
load_dotenv()

app = FastAPI()

# Include routers
app.include_router(whatsapp_router)
app.include_router(flow_router) 

if __name__ == "__main__":
    port = int(os.getenv("PORT", 8017))
    uvicorn.run(app, host="0.0.0.0", port=port)



