"""Dependency container and FastAPI request/WebSocket accessors."""

from __future__ import annotations

import os
from dataclasses import dataclass

from fastapi import Request, WebSocket

from app.agent import DummySessionAgent, SessionAgent, create_session_agent
from app.config import Settings
from app.services import (
    AgentOrchestrator,
    GradiumVoiceService,
    LivePropertyIntelService,
    PropertyIntelProvider,
    VoiceMemoProcessor,
    VoiceTranscriptionProvider,
)
from app.store import LocalObjectStore, SQLiteStore
from app.ws import WsHub


@dataclass
class AppContainer:
    """Holds all singleton backend services bound to a FastAPI app instance."""

    settings: Settings
    store: SQLiteStore
    object_store: LocalObjectStore
    hub: WsHub
    property_service: PropertyIntelProvider | None
    voice_service: VoiceTranscriptionProvider | None
    voice_processor: VoiceMemoProcessor
    orchestrator: AgentOrchestrator

    @classmethod
    def build(
        cls,
        *,
        settings: Settings | None = None,
        agent: SessionAgent | None = None,
        property_service: PropertyIntelProvider | None = ...,  # type: ignore[assignment]
        voice_service: VoiceTranscriptionProvider | None = ...,  # type: ignore[assignment]
    ) -> AppContainer:
        resolved_settings = settings or Settings.from_env()
        resolved_settings.data_dir.mkdir(parents=True, exist_ok=True)
        store = SQLiteStore(resolved_settings.db_path)
        object_store = LocalObjectStore(resolved_settings.media_dir)
        hub = WsHub()
        agent_mode = os.getenv("RSC_AGENT_MODE", "live").strip().lower()
        resolved_agent: SessionAgent = (
            agent
            if agent is not None
            else (DummySessionAgent() if agent_mode == "dummy" else create_session_agent())
        )
        resolved_property_service: PropertyIntelProvider | None = (
            LivePropertyIntelService() if property_service is ... else property_service
        )
        resolved_voice_service: VoiceTranscriptionProvider | None = (
            GradiumVoiceService(
                api_key=resolved_settings.gradium_api_key,
                base_url=resolved_settings.gradium_base_url,
                model_name=resolved_settings.gradium_stt_model,
                default_language=resolved_settings.gradium_language,
            )
            if voice_service is ...
            else voice_service
        )
        voice_processor = VoiceMemoProcessor(
            store=store,
            object_store=object_store,
            provider=resolved_voice_service,
            default_language=resolved_settings.gradium_language,
        )
        orchestrator = AgentOrchestrator(
            store=store,
            object_store=object_store,
            hub=hub,
            agent=resolved_agent,
            property_service=resolved_property_service,
            auto_enrich_property=resolved_settings.auto_enrich_property,
            voice_processor=voice_processor,
            auto_transcribe_voice_memos=resolved_settings.auto_transcribe_voice_memos,
        )
        return cls(
            settings=resolved_settings,
            store=store,
            object_store=object_store,
            hub=hub,
            property_service=resolved_property_service,
            voice_service=resolved_voice_service,
            voice_processor=voice_processor,
            orchestrator=orchestrator,
        )

    def close(self) -> None:
        self.store.close()


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


def get_ws_container(websocket: WebSocket) -> AppContainer:
    return websocket.app.state.container
