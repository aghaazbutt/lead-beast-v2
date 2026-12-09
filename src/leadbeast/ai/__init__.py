"""AI adapters — Groq, Gemini, Ollama behind one ModelClient interface."""

from leadbeast.ai.client import ModelClient, get_model_client
from leadbeast.ai.extract import ExtractedField, extract_fields

__all__ = ["ExtractedField", "ModelClient", "extract_fields", "get_model_client"]
