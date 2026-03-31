import operator
from typing import Annotated, List, Dict, Optional, Any, TypedDict


class Compliance(TypedDict):
    """Single compliance violation"""
    category: str
    description: str
    severity: str
    timestamp: Optional[str]


class VideoAuditState(TypedDict):
    # Input parameters
    video_url: str
    video_id: str

    # Ingestion and extraction data
    local_file_path: Optional[str]
    video_metadata: Dict[str, Any]
    transcript: Optional[str]
    ocr_text: List[str]

    # Analysis output
    compliance: Annotated[List[Compliance], operator.add]

    # Final deliverables
    final_status: str   # PASS | FAIL
    final_report: str

    # System observability
    errors: Annotated[List[str], operator.add]