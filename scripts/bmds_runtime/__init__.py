"""Implementação de referência do BMDS-MD 0.1."""

from .core import BMDSDocument, BMDSError, ValidationResult, validate_file

__all__ = ["BMDSDocument", "BMDSError", "ValidationResult", "validate_file"]
__version__ = "0.1.0"
