"""Inference module - Multi-tier pipeline."""
from procureflash.inference.tier1_extractor import Tier1Extractor, ExtractionResult, extract_document
from procureflash.inference.tier2_reasoner import Tier2Reasoner, VerdictResult, StreamingVerdict, reason_clause
from procureflash.inference.tier3_escalation import Tier3Escalation, EscalationStrategy, generate_strategy
from procureflash.inference.router import InferenceRouter, PipelineResult, process_document

__all__ = [
    "Tier1Extractor",
    "ExtractionResult",
    "extract_document",
    "Tier2Reasoner",
    "VerdictResult",
    "StreamingVerdict",
    "reason_clause",
    "Tier3Escalation",
    "EscalationStrategy",
    "generate_strategy",
    "InferenceRouter",
    "PipelineResult",
    "process_document",
]