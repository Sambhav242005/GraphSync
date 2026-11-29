"""Authenticated hosted-model settings, probe and chatbot routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.projects import authenticate
from app.chat.types import ChatReply, ChatRequest
from app.contracts.domain import ApiError
from app.providers.hosted import HostedModelService
from app.providers.settings import ModelSettingsInput, ModelSettingsView, ProviderProbe

router = APIRouter(
    prefix="/api/v1", tags=["hosted"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 409, 422, 503)},
)


def _service(request: Request) -> HostedModelService:
    return request.app.state.hosted_service


Service = Annotated[HostedModelService, Depends(_service)]


@router.get("/settings/models", response_model=ModelSettingsView)
def get_models(service: Service) -> ModelSettingsView:
    return service.settings()


@router.post("/settings/models", response_model=ModelSettingsView)
def save_models(settings: ModelSettingsInput, service: Service) -> ModelSettingsView:
    return service.save(settings)


@router.delete("/settings/models", response_model=ModelSettingsView)
def delete_models(service: Service) -> ModelSettingsView:
    return service.delete()


@router.post("/settings/models/test", response_model=ProviderProbe)
def test_models(service: Service) -> ProviderProbe:
    return service.probe()


@router.post("/chat", response_model=ChatReply)
def chat(request: ChatRequest, service: Service) -> ChatReply:
    return service.chat(request)
