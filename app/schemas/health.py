"""Health check response schema."""

from pydantic import BaseModel


class OllamaHealthInfo(BaseModel):
    reachable: bool


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str
    ollama: OllamaHealthInfo
