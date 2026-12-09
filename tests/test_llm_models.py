"""The typed tool-output models match the tool schemas, and every recorded answer validates."""
import json
from pathlib import Path

import pytest
from pydantic import BaseModel

from submitiq.extract.llm_docs import MODELS, TOOLS, parse_tool_output
from submitiq.extract.llm_models import Cited

REPLAY = Path(__file__).resolve().parents[1] / "fixtures" / "replay"


def _props(schema: dict) -> dict:
    if "anyOf" in schema:
        schema = next(s for s in schema["anyOf"] if s.get("type") != "null")
    if schema.get("type") == "array":
        return _props(schema["items"])
    return schema.get("properties", {})


def _check(model: type[BaseModel], schema: dict, where: str) -> None:
    props = _props(schema)
    if set(props) == {"value", "page", "evidence"}:
        return
    missing = set(props) - set(model.model_fields)
    assert not missing, f"{where}: model lacks {missing}"
    for name, sub in props.items():
        ann = model.model_fields[name].annotation
        inner = [a for a in getattr(ann, "__args__", (ann,)) if a is not type(None)]
        target = inner[0] if inner else ann
        if getattr(target, "__origin__", None) is list:
            target = target.__args__[0]
        if isinstance(target, type) and issubclass(target, BaseModel) and not issubclass(target, Cited):
            _check(target, sub, f"{where}.{name}")


@pytest.mark.parametrize("doc_type", sorted(TOOLS))
def test_model_covers_tool_schema(doc_type):
    _check(MODELS[doc_type], TOOLS[doc_type]["input_schema"], doc_type)


def test_every_recorded_answer_validates():
    n = 0
    for doc_type in TOOLS:
        for f in sorted((REPLAY / f"extract_{doc_type}").glob("*.json")):
            data = json.loads(f.read_text())["response"]["tool_input"]
            parse_tool_output(doc_type, data)
            n += 1
    assert n > 70


def test_mistyped_value_is_kept_for_the_domain_coercer():
    c = Cited[float].model_validate({"value": "$1.2M", "page": "2", "evidence": "TIV $1.2M"})
    assert c.value is None and c.raw_value == "$1.2M" and c.best == "$1.2M" and c.page == 2
