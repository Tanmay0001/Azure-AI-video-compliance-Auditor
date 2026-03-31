import json
import os
import logging
import re
from typing import Dict, Any

from langchain_openai import AzureChatOpenAI, AzureOpenAIEmbeddings
from langchain_community.vectorstores import AzureSearch
from langchain_core.messages import SystemMessage, HumanMessage

# Import state schema
from backend.src.graph.state import VideoAuditState, Compliance

# Import service
from backend.src.services.video_indexer import VideoIndexerService

# Configure logger
logger = logging.getLogger("brand-guardian")
logging.basicConfig(level=logging.INFO)


# ==================== NODE 1: INDEXER ====================
def index_video_node(state: VideoAuditState) -> Dict[str, Any]:
    """
    Downloads the YouTube video, uploads to Azure Blob, then to Video Indexer.
    """
    video_url = state.get("video_url")
    video_id_input = state.get("video_id", "vid_demo")
    logger.info(f"----[Node: Indexer] Processing: {video_url}")

    local_filename = "temp_video.mp4"

    try:
        vi_service = VideoIndexerService()

        if "youtube.com" in video_url or "youtu.be" in video_url:
            local_path = vi_service.download_youtube_video(video_url, output_path=local_filename)
        else:
            raise Exception("Please provide a valid YouTube URL for this test.")

        # Upload to Blob + trigger Video Indexer
        azure_video_id = vi_service.upload_video(local_path, video_name=video_id_input)
        logger.info(f"Upload Success. Azure Video ID: {azure_video_id}")

        # Cleanup local file
        if os.path.exists(local_path):
            os.remove(local_path)

        # Wait and extract
        raw_insights = vi_service.wait_for_processing(azure_video_id)
        clean_data = vi_service.extract_data(raw_insights)

        logger.info("---[Node: Indexer] Extraction Complete---")
        return clean_data

    except Exception as e:
        logger.error(f"Video Indexer Failed: {e}")
        return {
            "errors": [str(e)],
            "final_status": "FAIL",
            "transcript": "",
            "ocr_text": [],
            "video_metadata": {}
        }


# ==================== NODE 2: AUDITOR ====================
def audio_content_node(state: VideoAuditState) -> Dict[str, Any]:
    """
    Performs RAG-based compliance audit using transcript + OCR.
    """
    logger.info("---[Node: Auditor] Querying Knowledge Base & LLM")

    transcript = state.get("transcript", "")
    if not transcript:
        logger.warning("No transcript available. Skipping audit.....")
        return {
            "final_status": "FAIL",
            "final_report": "Audit Skipped because the video processing failed (No Transcript)."
        }

    try:
        # Initialize LLM and Vector Store
        llm = AzureChatOpenAI(
            azure_deployment=os.getenv("AZURE_OPENAI_CHAT_DEPLOYMENT"),
            openai_api_version=os.getenv("AZURE_OPENAI_API_VERSION"),
            temperature=0.0
        )

        embeddings = AzureOpenAIEmbeddings(
            azure_deployment="text-embedding-3-small",
            openai_api_version=os.getenv("AZURE_OPENAI_API_VERSION"),
            azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT"),
            api_key=os.getenv("AZURE_OPENAI_API_KEY"),
        )

        vector_store = AzureSearch(
            azure_search_endpoint=os.getenv("AZURE_SEARCH_ENDPOINT"),
            azure_search_key=os.getenv("AZURE_SEARCH_API_KEY"),
            index_name=os.getenv("AZURE_SEARCH_INDEX_NAME"),
            embedding_function=embeddings.embed_query,
        )

        # RAG Retrieval
        ocr_text = state.get("ocr_text", [])
        query_text = f"{transcript} {' '.join(ocr_text)}"
        docs = vector_store.similarity_search(query_text, k=3)
        retrieved_rules = "\n\n".join([doc.page_content for doc in docs])

        # System Prompt
        system_prompt = f"""
You are a senior brand compliance auditor.
OFFICIAL REGULATORY RULES:
{retrieved_rules}

INSTRUCTIONS:
1. Analyze the Transcript and On-Screen Text (OCR) below.
2. Identify ANY violations of the rules.
3. Return strictly JSON in the following format:

{{
    "compliance_results": [
        {{
            "category": "Claim Validation",
            "severity": "CRITICAL",
            "description": "Explanation of the violation..."
        }}
    ],
    "status": "FAIL",
    "final_report": "Summary of findings..."
}}

If no violations are found, set "status" to "PASS" and "compliance_results" to [].
"""

        user_message = f"""
VIDEO_METADATA: {state.get('video_metadata', {})}
TRANSCRIPT: {transcript}
ON-SCREEN TEXT (OCR): {ocr_text}
"""

        response = llm.invoke([
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_message)
        ])

        content = response.content.strip()

        # Clean JSON if wrapped in markdown
        if "```" in content:
            match = re.search(r"```(?:json)?\s*(.*?)\s*```", content, re.DOTALL)
            if match:
                content = match.group(1)

        audit_data = json.loads(content.strip())

        return {
            "compliance": audit_data.get("compliance_results", []),
            "final_status": audit_data.get("status", "FAIL"),
            "final_report": audit_data.get("final_report", "No report generated")
        }

    except Exception as e:
        logger.error(f"System Error in Auditor Node: {str(e)}")
        if 'response' in locals():
            logger.error(f"Raw LLM response: {getattr(response, 'content', 'No response')}")
        return {
            "errors": [str(e)],
            "final_status": "FAIL",
            "final_report": "Error occurred during compliance audit."
        }