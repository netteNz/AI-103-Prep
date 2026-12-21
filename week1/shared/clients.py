"""Keyless client factories. No API keys anywhere: Entra ID tokens via DefaultAzureCredential."""

from __future__ import annotations

from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from openai import OpenAI

from .config import Settings

# Entra audience for every /openai/v1 route: project (used by AIProjectClient.get_openai_client())
# and resource (https://<res>.openai.azure.com/openai/v1/). Learn: "Tokens must be issued with scope
# https://ai.azure.com/.default". The legacy https://cognitiveservices.azure.com audience is still
# accepted on the resource route, but the project route requires ai.azure.com.
FOUNDRY_SCOPE = "https://ai.azure.com/.default"


def get_project_client(settings: Settings) -> AIProjectClient:
    return AIProjectClient(endpoint=settings.project_endpoint, credential=DefaultAzureCredential())


def get_openai_client(settings: Settings, project_client: AIProjectClient | None = None) -> OpenAI:
    """OpenAI client bound to the project (base_url = <project endpoint>/openai/v1, scope ai.azure.com)."""
    return (project_client or get_project_client(settings)).get_openai_client()


def get_plain_openai_client(settings: Settings) -> OpenAI:
    """Plain `openai.OpenAI` against the resource-level v1 endpoint, token provider as api_key.

    Same Entra identity and audience as the project client; only the route differs
    (no project scoping, so no project-level features like Evals / agents).
    """
    token_provider = get_bearer_token_provider(DefaultAzureCredential(), FOUNDRY_SCOPE)
    return OpenAI(
        base_url=f"https://{settings.account}.openai.azure.com/openai/v1/",
        api_key=token_provider,
    )
