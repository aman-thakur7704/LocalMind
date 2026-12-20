"""Administrator-controlled tool registry synchronized with SQLite."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.permissions import AuthenticatedClient, validate_tool_name
from app.core.exceptions import ToolNotFoundError
from app.database.entities import ToolConfig
from app.tools.builtin_tools import BUILTIN_HANDLERS, BUILTIN_TOOLS, ToolSpec


class ToolRegistryService:
    """Manages registered tools in SQLite mapped strictly to allowlisted handlers."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def sync_builtin_tools(self) -> None:
        """Register built-in safe tools without overriding admin enable/disable choices."""
        changed = False
        for spec in BUILTIN_TOOLS.values():
            existing = self._session.execute(
                select(ToolConfig).where(ToolConfig.name == spec.name)
            ).scalar_one_or_none()
            if existing is None:
                self._session.add(
                    ToolConfig(
                        name=spec.name,
                        description=spec.description,
                        input_schema=spec.input_schema,
                        handler_key=spec.handler_key,
                        is_enabled=True,
                    )
                )
                changed = True
            else:
                if (
                    existing.description != spec.description
                    or existing.input_schema != spec.input_schema
                    or existing.handler_key != spec.handler_key
                ):
                    existing.description = spec.description
                    existing.input_schema = spec.input_schema
                    existing.handler_key = spec.handler_key
                    changed = True
        if changed:
            self._session.commit()

    def list_tools_for_client(self, principal: AuthenticatedClient) -> list[ToolConfig]:
        """Return enabled, handler-backed tools permitted for the client key."""
        if not principal.allowed_tools:
            return []
        stmt = (
            select(ToolConfig)
            .where(ToolConfig.is_enabled.is_(True))
            .order_by(ToolConfig.name.asc())
        )
        all_enabled = list(self._session.execute(stmt).scalars().all())
        return [
            tool
            for tool in all_enabled
            if tool.name in principal.allowed_tools
            and tool.handler_key in BUILTIN_HANDLERS
        ]

    def get_enabled_tool(self, tool_name: str) -> ToolConfig:
        """Fetch an enabled tool config backed by a known allowlisted handler."""
        cleaned = validate_tool_name(tool_name)
        record = self._session.execute(
            select(ToolConfig).where(
                ToolConfig.name == cleaned,
                ToolConfig.is_enabled.is_(True),
            )
        ).scalar_one_or_none()
        if record is None or record.handler_key not in BUILTIN_HANDLERS:
            raise ToolNotFoundError(
                f"Tool '{cleaned}' is not registered or enabled.",
                error_code="tool_not_found",
            )
        return record

    def get_tool_spec(self, tool_config: ToolConfig) -> ToolSpec:
        """Resolve a DB tool entry strictly to its code-allowlisted handler."""
        spec = BUILTIN_HANDLERS.get(tool_config.handler_key)
        if spec is None:
            raise ToolNotFoundError(
                f"Tool '{tool_config.name}' has no authorized handler.",
                error_code="tool_handler_missing",
            )
        return spec
