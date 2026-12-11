"""Typed pydantic models for what the extraction tools return.

The tool schemas sent to the model (llm_docs.TOOLS) are unchanged, so prompts and
recorded answers stay valid. Each tool answer is validated into one of these models
before it is mapped onto record paths; a value the model typed wrongly fails here
instead of travelling further as an untyped dict.

The models are built from the same field specs as the tool schemas
(llm_docs.APP_INSURED, SOV_LOC, ...), so the two cannot drift apart;
tests/test_llm_models.py checks that every property of every tool schema is a
field of its model and that every recorded answer validates.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Generic, Literal, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model, field_validator, model_validator

T = TypeVar("T")


class Cited(BaseModel, Generic[T]):
    """One extracted value with the page it was read from and a verbatim quote."""
    model_config = ConfigDict(extra="ignore")

    value: Optional[T] = None
    page: Optional[int] = None
    evidence: Optional[str] = None
    # A value that did not fit the declared type (e.g. "03/15/2025" for a date). It is kept, not dropped:
    # coerce.parse_value has the domain rules (US dates, "$1.2M", OCR fixes) and decides whether it survives.
    raw_value: Optional[Any] = Field(default=None, exclude=True)

    @model_validator(mode="wrap")
    @classmethod
    def _keep_mistyped(cls, data: Any, handler: Any) -> Any:
        try:
            return handler(data)
        except ValidationError:
            if not isinstance(data, dict) or "value" not in data:
                raise
            out = handler({**data, "value": None})
            out.raw_value = data["value"]
            return out

    @property
    def best(self) -> Any:
        """The typed value, else the raw one for the domain coercer."""
        return self.value if self.value is not None else self.raw_value

    @field_validator("page", mode="before")
    @classmethod
    def _page(cls, v: Any) -> Any:
        # Models sometimes answer "3" or 3.0 for a page; anything else is dropped rather than failing the document.
        if isinstance(v, str) and v.strip().isdigit():
            return int(v)
        if isinstance(v, float) and v.is_integer():
            return int(v)
        return v if isinstance(v, int) else None


_KINDS: dict[str, Any] = {"str": str, "num": float, "int": int, "bool": bool, "date": date}


def _leaf_type(kind: str, enums: dict[str, list[str]]) -> Any:
    if kind.startswith("enum:"):
        return Cited[Literal[tuple(enums[kind.split(":", 1)[1]])]]  # type: ignore[misc]
    return Cited[_KINDS[kind]]


def group_model(name: str, spec: dict[str, str], enums: dict[str, list[str]], **extra: Any) -> type[BaseModel]:
    """A model with one Cited[...] field per spec entry (all optional: a missing group is an empty group)."""
    fields: dict[str, Any] = {k: (Optional[_leaf_type(kind, enums)], None) for k, kind in spec.items()}
    fields.update(extra)
    return create_model(name, __config__=ConfigDict(extra="ignore"), **fields)


def build_models(enums: dict[str, list[str]], specs: dict[str, dict[str, str]]) -> dict[str, type[BaseModel]]:
    """One output model per document type. Called once from llm_docs with its specs."""
    insured = group_model("ApplicationInsured", specs["APP_INSURED"], enums)
    broker = group_model("ApplicationBroker", specs["APP_BROKER"], enums)
    policy = group_model("ApplicationPolicy", specs["APP_POLICY"], enums)
    coverage = group_model("ApplicationCoverage", specs["APP_COVERAGE"], enums)
    premises = group_model("Premises", specs["PREMISES"], enums, loc_number=(Optional[int], None))
    application = create_model(
        "ApplicationExtraction", __config__=ConfigDict(extra="ignore"),
        insured=(Optional[insured], None), broker=(Optional[broker], None), policy=(Optional[policy], None),
        coverage=(Optional[coverage], None), stated_total_tiv=(Optional[Cited[float]], None),
        stated_location_count=(Optional[Cited[int]], None), premises=(list[premises], Field(default_factory=list)))
    email = group_model("EmailExtraction", specs["EMAIL"], enums)
    claim = group_model("LossRunClaim", specs["CLAIM"], enums)
    period = create_model("LossRunPeriod", __config__=ConfigDict(extra="ignore"),
                          policy_year=(Optional[int], None), earned_premium=(Optional[Cited[float]], None),
                          claims=(list[claim], Field(default_factory=list)))
    loss_run = create_model("LossRunExtraction", __config__=ConfigDict(extra="ignore"),
                            carrier=(Optional[Cited[str]], None), insured_name=(Optional[Cited[str]], None),
                            policy_years=(list[period], Field(default_factory=list)))
    sov_loc = group_model("SovLocation", specs["SOV_LOC"], enums, loc_number=(Optional[int], None))
    sov = create_model("SovExtraction", __config__=ConfigDict(extra="ignore"),
                       insured_name=(Optional[Cited[str]], None), stated_total_tiv=(Optional[Cited[float]], None),
                       locations=(list[sov_loc], Field(default_factory=list)))
    return {"application": application, "email": email, "loss_run": loss_run, "sov": sov}


class DocClassification(BaseModel):
    """Output of the classify step for one document."""
    doc: str
    doc_type: Literal["application", "loss_run", "sov", "email", "other"]
    confidence: float = Field(ge=0.0, le=1.0)
    method: Literal["rules", "llm", "rules-low"]
