"""Integrated modules (Home Assistant, Ollama, n8n, AnythingLLM, Mem0, OpenHands, Whisper, Browser Use, Kokoro, PS4 tools).

Importing this package registers every module adapter and its tools with the central orchestrator.
"""
from modules.manager import manager  # noqa: F401
from modules import (anythingllm, browser_use, home_assistant, mem0_memory, n8n, ollama, openhands,  # noqa: F401
                     whisper_stt, kokoro_tts, ps4_tools, admin, google_workspace, apple_icloud, hexstrike)
