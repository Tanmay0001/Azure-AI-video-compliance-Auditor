# fastapi

import uuid
import logging
from fastapi import FastAPI, HTTPException

from pydantic import BaseModel
from typing import List, Optional

# load environment variables
from dotenv import load_dotenv
load_dotenv(override=True)

# initialize telemetry
from backend.src.api.telemetry import setup_telemetry
setup_telemetry()

# import workflow graph
from backend.src.graph.workflow import app as compilance_grapph

# configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("api-server")

# create fast api
app = FastAPI(
    title="Brand gUardian AI API",
    description="APi for auditing video aginst the brans compilance rules.",
    version="1.0.0"
)

# define data model (pydantic)

class AuditRequest(BaseModel):
    '''Define the expected structure of incoming API requests
    Example valid request:
    {"video_url":"https://youtu.be/abc123"}
    Invalid : 422 error
    {"valid_url": 12345}
    '''

    video_url: str


class ComiplinaceIssue(BaseModel):
    cataegiry: str
    severity: str
    description: str


class AuditResponse(BaseModel):
    session_id: str
    video_id: str
    compilance_result: List[ComiplinaceIssue]


# define the main endpoint

@app.post("/audit", response_model=AuditResponse)
async def audit_video(request: AuditRequest):
    '''
    Main API endpoint that triggers the compliance audit workflow
    '''
    session_id = str(uuid.uuid4())
    video_id_short = f"vid_{session_id[:8]}"

    logger.info(f"Received the Audit Request : {request.video_url} (Session : {session_id})")

    # graph inputs
    initial_inputs = {
    "video_url": request.video_url,
    "video_id": video_id_short,
    "compliance": [],        # was "compilance_results" — must match state schema
    "errors": []
    }

    try:
        final_state = compilance_grapph.invoke(initial_inputs)

        return AuditResponse(
            session_id=session_id,
            video_id=final_state.get("video_id"),
            # compilance_result=final_state.get("compilance_results", [])
            compilance_result=final_state.get("compliance", [])
        )

    except Exception as e:
        logger.error(f"Audit Failed : {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Workflow Execution Failed : {str(e)}"
        )


# health check endpoint

@app.get("/health")
def health_check():
    '''
    Endpoint to verify if API is working or not
    '''
    return {"status": "healthy", "service": "Brand Guardian AI"}