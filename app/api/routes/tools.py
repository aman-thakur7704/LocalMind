"""Authorized tool discovery and execution endpoints."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.dependencies import get_app_settings, get_db, require_client
from app.auth.permissions import (
    ENDPOINT_TOOL_EXECUTE,
    ENDPOINT_TOOLS_LIST,
    AuthenticatedClient,
    validate_tool_name,
)
from app.core.config import Settings
from app.schemas.tools import (
    ToolExecuteRequest,
    ToolExecuteResponse,
    ToolInfo,
    ToolListResponse,
)
from app.tools.executor import ToolExecutor
from app.tools.registry import ToolRegistryService

router = APIRouter(prefix="/v1", tags=["tools"])


@router.get("/tools", response_model=ToolListResponse)
def list_tools(
    principal: AuthenticatedClient = Depends(require_client(ENDPOINT_TOOLS_LIST)),
    db: Session = Depends(get_db),
) -> ToolListResponse:
    """List administrator-enabled tools authorized for the authenticated client."""
    tools = ToolRegistryService(db).list_tools_for_client(principal)
    return ToolListResponse(
        data=[
            ToolInfo(
                name=tool.name,
                description=tool.description,
                input_schema=tool.input_schema,
            )
            for tool in tools
        ]
    )


@router.post("/tools/{name}", response_model=ToolExecuteResponse)
def execute_tool(
    name: str,
    payload: ToolExecuteRequest,
    request: Request,
    principal: AuthenticatedClient = Depends(require_client(ENDPOINT_TOOL_EXECUTE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> ToolExecuteResponse:
    """Execute a registered tool only if permitted for the authenticated API key."""
    safe_name = validate_tool_name(name)
    request.state.tool_name = safe_name

    executor = ToolExecutor(ToolRegistryService(db), settings)
    executed_name, result = executor.execute_for_client(
        principal=principal,
        tool_name=safe_name,
        arguments=payload.arguments,
    )
    return ToolExecuteResponse(tool=executed_name, status="ok", result=result)
