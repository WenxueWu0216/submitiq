"""Pipeline variants. Each variant is one row of docs/experiment_log.md.

    baseline    classify -> text/OCR -> one Claude call returns JSON (+ decision)
    v1_tables   + deterministic table-aware parsing of SOVs and loss runs
    v2_tooluse  per-document extraction: layout parsers + Claude tool use with strict schemas
                (LLM on SOV / loss runs only when the table parser fails its own checks)
    v3a_consistency_raw   + cross-document consistency checks, exact matching
    v3_consistency        + entity normalization and full value normalization
    v4_confidence         + field confidence, validation and review routing
    v5_rules              + deterministic appetite rules engine + cited triage summary  (= final)
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from pathlib import Path

from . import consistency
from .assemble import assemble, extraction_from_record
from .classify import classify
from .confidence import score_and_route
from .coerce import coerce_submission
from .documents import Document, load_package
from .extract import baseline as baseline_extract
from .extract.application_form import extract_application_form
from .extract.email_parser import extract_email_headers
from .extract.llm_decision import decide as llm_decide
from .extract.llm_docs import extract_with_llm
from .extract.loss_run import extract_loss_run
from .extract.sov import extract_sov
from .extract.types import DocExtraction
from .fields import flatten
from .llm import LLMClient, get_client
from .llm.base import call_record
from .result import PipelineResult
from .rules_engine import RulesEngine
from .runstate import RunState
from .schema import Submission
from .summary import summarize


@dataclass(frozen=True)
class PipelineConfig:
    name: str
    extraction: str = "baseline"        # baseline | per_doc
    tables: bool = False                # 4a: table-aware SOV / loss-run parsing
    llm_tables: str = "fallback"        # 4b: LLM on SOV/loss runs: fallback (parser failed) | always | never
    normalization: str = "basic"        # basic | full (4c)
    consistency: bool = False           # 4c: cross-document checks
    confidence: bool = False            # 4d: confidence scoring + routing
    decision: str = "llm"               # llm | rules (Stage 5)
    summary: bool = False               # Stage 5: triage summary


VARIANTS: dict[str, PipelineConfig] = {
    "baseline": PipelineConfig("baseline"),
    "v1_tables": PipelineConfig("v1_tables", tables=True),
    "v2_tooluse": PipelineConfig("v2_tooluse", extraction="per_doc", tables=True),
    "v3a_consistency_raw": PipelineConfig("v3a_consistency_raw", extraction="per_doc", tables=True, consistency=True),
    "v3_consistency": PipelineConfig("v3_consistency", extraction="per_doc", tables=True, consistency=True,
                                     normalization="full"),
    "v4_confidence": PipelineConfig("v4_confidence", extraction="per_doc", tables=True, consistency=True,
                                    normalization="full", confidence=True),
    "v5_rules": PipelineConfig("v5_rules", extraction="per_doc", tables=True, consistency=True,
                               normalization="full", confidence=True, decision="rules", summary=True),
}
ORDER = list(VARIANTS)
VARIANTS["final"] = PipelineConfig(**{**asdict(VARIANTS[ORDER[-1]]), "name": "final"})


class NullPipeline:
    """Predicts nothing. Used to sanity-check the harness (F1 must be 0)."""
    name = "null"

    def run(self, pkg: Path) -> PipelineResult:
        res = PipelineResult(submission_id=pkg.name, pipeline=self.name, record=Submission(submission_id=pkg.name))
        res.timings_ms["total"] = 0.0
        return res


class Pipeline:
    def __init__(self, cfg: PipelineConfig, llm: LLMClient):
        self.cfg = cfg
        self.llm = llm

    # The steps below are the Step Functions states in infra/ (classify -> extract -> validate
    # -> rules -> summarize). Locally they run back to back; on AWS each runs in its own Lambda
    # and the RunState is persisted between them (see submitiq/runstate.py).
    def run(self, pkg: Path) -> PipelineResult:
        st = self.start(pkg)
        for step in (self.classify, self.extract, self.validate, self.decide, self.summarize):
            step(st)
        return self.finish(st)

    def start(self, pkg: Path) -> RunState:
        sub_id = pkg.name
        st = RunState(pkg=pkg, res=PipelineResult(submission_id=sub_id, pipeline=self.cfg.name,
                                                  record=Submission(submission_id=sub_id)))
        st.t_start = time.perf_counter()
        return st

    def _docs(self, st: RunState) -> list[Document]:
        if st.docs is None:
            st.docs = load_package(st.pkg)
            for d in st.docs:
                d.doc_type = st.res.doc_types.get(d.name, d.doc_type)
        return st.docs

    def classify(self, st: RunState) -> None:
        res = st.res
        docs = self._docs(st)
        res.timings_ms["text_extraction"] = sum(d.timings_ms.get("text", 0.0) for d in docs)
        res.timings_ms["ocr"] = sum(d.timings_ms.get("ocr", 0.0) for d in docs)
        t0 = time.perf_counter()
        for d in docs:
            d.doc_type, _, _ = classify(d, self.llm, res.llm_calls)
            res.doc_types[d.name] = d.doc_type
        res.timings_ms["classify"] = (time.perf_counter() - t0) * 1000

    def extract(self, st: RunState) -> None:
        res, docs = st.res, self._docs(st)
        t0 = time.perf_counter()
        extractions: list[DocExtraction] = []
        if self.cfg.extraction == "baseline":
            extractions += self._extract_baseline(docs, res)
        else:
            extractions += self._extract_per_doc(docs, res)
        if self.cfg.tables:
            extractions += self._extract_tables(docs)
            if self.cfg.extraction == "per_doc":
                extractions += self._llm_table_fallback(docs, extractions, res)
        res.record, res.provenance = assemble(res.submission_id, extractions)
        st.extractions = extractions
        res.timings_ms["extract"] = (time.perf_counter() - t0) * 1000

    def validate(self, st: RunState) -> None:
        res, extractions = st.res, st.extractions
        t0 = time.perf_counter()
        values = flatten(res.record)
        if self.cfg.consistency:
            conflicts = consistency.check(res.provenance, values, extractions, self.cfg.normalization)
            if not self.cfg.confidence:
                res.review_reasons += conflicts
                res.needs_review = res.needs_review or bool(conflicts)
        if self.cfg.confidence:
            needs, reasons = score_and_route(res.provenance, values, extractions, self._docs(st))
            res.review_reasons += reasons
            res.needs_review = res.needs_review or needs
        res.timings_ms["validate"] = (time.perf_counter() - t0) * 1000

    def decide(self, st: RunState) -> None:
        res = st.res
        t0 = time.perf_counter()
        if self.cfg.extraction != "baseline" and self.cfg.decision == "llm":
            req, resp, outcome = llm_decide(res.record, self.llm)
            res.llm_calls.append(call_record(req, resp))
            if outcome:
                res.decision.outcome, res.decision.source = outcome, "llm"  # type: ignore[assignment]
        elif self.cfg.decision == "rules":
            res.decision = RulesEngine().evaluate(res.record, res.provenance)
        if res.decision.outcome is None:
            res.degraded_reasons.append("no appetite decision (model unavailable)")
        res.timings_ms["decision"] = (time.perf_counter() - t0) * 1000

    def summarize(self, st: RunState) -> None:
        if not self.cfg.summary:
            return
        res = st.res
        t0 = time.perf_counter()
        req, resp, text, source, valid = summarize(res.record, res.decision, res.provenance, self.llm)
        res.llm_calls.append(call_record(req, resp))
        res.summary, res.summary_source, res.summary_citations_valid = text, source, valid
        if not resp.ok:
            res.degraded_reasons.append("narrative summary model unavailable; template summary used")
        res.timings_ms["summary"] = (time.perf_counter() - t0) * 1000

    def finish(self, st: RunState) -> PipelineResult:
        res = st.res
        if st.t_start is not None:
            # Wall-clock of everything except OCR, which is reported at its originally measured cost.
            res.timings_ms["other"] = max(0.0, (time.perf_counter() - st.t_start) * 1000 - sum(res.timings_ms.values()))
        return res

    # ------------------------------------------------------------------ baseline
    def _extract_baseline(self, docs: list[Document], res: PipelineResult) -> list[DocExtraction]:
        req, resp, parsed = baseline_extract.run(docs, self.llm)
        res.llm_calls.append(call_record(req, resp))
        if parsed is None:
            res.needs_review = True
            res.review_reasons.append(f"extraction model returned no usable output ({resp.error or 'unparseable'})")
            return []
        rec, errors = coerce_submission(parsed.get("record") or {}, res.submission_id, mode="basic")
        res.errors += errors
        decision = parsed.get("appetite_decision")
        if decision in ("accept", "refer", "decline"):
            res.decision.outcome = decision
            res.decision.source = "llm"
        return [extraction_from_record(rec, "(package)", "package", "llm:baseline", 0.6)]

    # ------------------------------------------------------------------ 4a tables
    def _extract_tables(self, docs: list[Document]) -> list[DocExtraction]:
        out = []
        mode = self.cfg.normalization
        for d in docs:
            if d.doc_type == "sov":
                out.append(extract_sov(d, mode=mode))
            elif d.doc_type == "loss_run":
                out.append(extract_loss_run(d, mode=mode))
        return out

    # ------------------------------------------------------------------ 4b per document
    def _llm(self, doc: Document, res: PipelineResult) -> list[DocExtraction]:
        req, resp, ex = extract_with_llm(doc, self.llm, self.cfg.normalization)
        res.llm_calls.append(call_record(req, resp))
        if ex is None:
            res.degraded_reasons.append(f"{doc.name}: LLM extraction unavailable ({resp.error or 'no tool call'})")
            return []
        return [ex]

    def _extract_per_doc(self, docs: list[Document], res: PipelineResult) -> list[DocExtraction]:
        out: list[DocExtraction] = []
        for d in docs:
            if d.doc_type == "application":
                form = extract_application_form(d, mode=self.cfg.normalization)
                out.append(form)
                if not form.ok:
                    res.review_reasons.append(f"{d.name}: {form.note}")
                out += self._llm(d, res)
            elif d.doc_type == "email":
                out.append(extract_email_headers(d))
                out += self._llm(d, res)
        return out

    def _llm_table_fallback(self, docs: list[Document], extractions: list[DocExtraction],
                            res: PipelineResult) -> list[DocExtraction]:
        """Spend an LLM call on a schedule only when the deterministic parser could not vouch for it."""
        if self.cfg.llm_tables == "never":
            return []
        by_doc = {e.doc: e for e in extractions if e.extractor.startswith("table_parser")}
        out: list[DocExtraction] = []
        for d in docs:
            if d.doc_type not in ("sov", "loss_run"):
                continue
            parsed = by_doc.get(d.name)
            failed = parsed is None or not parsed.ok or any(not v.passed for v in parsed.validations)
            if self.cfg.llm_tables == "always" or failed:
                out += self._llm(d, res)
        return out


def build_pipeline(name: str, backend: str = "replay"):
    if name == "null":
        return NullPipeline()
    if name == "langgraph":
        from .agent.graph import SubmitIQAgent
        return SubmitIQAgent(backend)
    if name not in VARIANTS:
        raise ValueError(f"unknown pipeline {name!r}; choose from {sorted(VARIANTS)}")
    return Pipeline(VARIANTS[name], get_client(backend))
