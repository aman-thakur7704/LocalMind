"""Client registration and management service."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, ResourceNotFoundError, ValidationError
from app.database.entities import Client


class ClientService:
    """Handles CRUD operations for registered LocalMind API clients."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_client(
        self,
        *,
        name: str,
        description: str | None = None,
        contact_email: str | None = None,
    ) -> Client:
        """Register a new external client."""
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValidationError("Client name must not be empty.")

        existing = self._session.execute(
            select(Client).where(Client.name == cleaned_name)
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError(
                f"Client with name '{cleaned_name}' already exists.",
                error_code="client_already_exists",
            )

        client = Client(
            name=cleaned_name,
            description=description.strip() if description else None,
            contact_email=contact_email.strip() if contact_email else None,
            is_active=True,
        )
        self._session.add(client)
        self._session.commit()
        self._session.refresh(client)
        return client

    def get_client(self, client_id: str) -> Client:
        """Fetch a client by ID or raise ResourceNotFoundError."""
        client = self._session.get(Client, client_id)
        if client is None:
            raise ResourceNotFoundError(
                f"Client '{client_id}' was not found.", error_code="client_not_found"
            )
        return client

    def list_clients(self, *, include_inactive: bool = True) -> list[Client]:
        """Return registered clients ordered by creation timestamp."""
        stmt = select(Client).order_by(Client.created_at.desc())
        if not include_inactive:
            stmt = stmt.where(Client.is_active.is_(True))
        return list(self._session.execute(stmt).scalars().all())
