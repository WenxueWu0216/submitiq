"""Common output of every per-document extractor (typed pydantic models)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..result import Candidate, Citation


class _Positional(BaseModel):
    """Accept positional arguments in field order, so `Validation("name", True, "detail")` still works."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        names = list(type(self).model_fields)
        if len(args) > len(names):
            raise TypeError(f"{type(self).__name__} takes at most {len(names)} positional arguments")
        for name, value in zip(names, args):
            if name in kwargs:
                raise TypeError(f"{type(self).__name__} got multiple values for {name!r}")
            kwargs[name] = value
        super().__init__(**kwargs)


class Validation(_Positional):
    name: str                 # e.g. sov_total_reconciles
    passed: bool
    detail: str
    paths: list[str] = Field(default_factory=list)


class DocExtraction(_Positional):
    model_config = ConfigDict(validate_assignment=False)

    doc: str
    doc_type: str
    extractor: str
    candidates: dict[str, Candidate] = Field(default_factory=dict)   # flattened path -> candidate
    claim_numbers: dict[str, str] = Field(default_factory=dict)      # claim key -> printed claim number
    validations: list[Validation] = Field(default_factory=list)
    names: list[tuple[str, Citation]] = Field(default_factory=list)  # insured names as printed
    stated: dict[str, Candidate] = Field(default_factory=dict)       # stated totals (not record fields)
    ok: bool = True
    note: str = ""

    def add(self, path: str, value, citation: Citation, confidence: float) -> None:
        """confidence here is reading quality (1.0 = text layer, else OCR confidence)."""
        if value is None:
            return
        self.candidates[path] = Candidate(value=value, extractor=self.extractor, citation=citation, confidence=confidence)
