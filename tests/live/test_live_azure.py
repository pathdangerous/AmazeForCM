"""Live smoke test of the real Azure OpenAI adapter (phase 7.8, task 1.3). Collected only by `pytest -m live`.

One call per agent prompt, with a small synthetic input, straight to AzureOpenAIProvider.complete() (the
no-direct-call check scans core/, apps/ and agents/ only). Assertions only: the model's text is never printed,
and nothing from the environment is read or shown here (the provider reads its own settings). An unconfigured
machine FAILS at the `provider` fixture; there is no skip.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from agents.defect_drafter import DefectDrafterAgent
from agents.discovery_assistant import DiscoveryAssistant
from agents.exception_fix import ExceptionFixAgent
from agents.report_summariser import ReportSummariserAgent
from agents.glossary_builder import GlossaryBuilderAgent
from agents.intent import IntentAgent
from agents.mapping import MappingAgent
from agents.profiler import ProfilerAgent
from agents.query_builder import QueryBuilderAgent
from agents.prompt_loader import PromptLibrary
from agents.registry import PROMPT_VERSIONS
from agents.review_summariser import ReviewSummariserAgent
from agents.rule_recommender import RuleRecommenderAgent
from agents.source_discovery import SourceDiscoveryAgent
from agents.table_extractor import TableExtractorAgent
from agents.transformation import TransformationAgent
from core.domain.defect_draft import DefectDraftInput
from core.domain.exception_fix import ExceptionFixInput, GroupToFix
from core.domain.report import ReportSummaryInput
from core.domain.transformation import ColumnToTransform, TransformationInput
from core.domain.glossary import GlossaryElementDraft
from core.domain.go_live import ReviewSummaryInput
from core.domain.mapping import ColumnToMap, GlossaryBuilderInput, MappingInput, NewColumn
from core.domain.profiling import ItemCoverage, ProfilerInput, RequirementCoverage, SourceSpec
from core.domain.query import ColumnBrief, ProductBrief, QueryBuilderInput
from core.domain.rules import RuleRecommenderInput, RuleTemplateOffer
from core.domain.sourcing import (AssistantInput, CandidateRef, ChannelRef, Coverage, ElementRef, GlossaryRef,
                                  IntentInput, SourceDiscoveryInput)
from core.steps.candidates import candidate_list
from ports.llm.azure_openai import AzureOpenAIProvider
from ports.llm.base import LLMResult
from tests.onboarded import COLUMN
from tests.test_agent_table_extractor import extraction_input

pytestmark = pytest.mark.live

MAX_CALLS = 14  # one case per agent: 12 before phase 7.25, then the DefectDrafterAgent, then (7.27) the QueryBuilderAgent
SEED = Path(__file__).resolve().parents[2] / "fixtures" / "glossary" / "enterprise_glossary.json"
GLOSSARY = [GlossaryElementDraft(**{k: e[k] for k in ("key", "name", "domain", "data_type", "definition", "aliases")})
            for e in json.loads(SEED.read_text(encoding="utf-8"))["elements"]]
FEED = uuid.uuid4()
calls: list[str] = []
latencies: list[int] = []
http_requests = 0


@pytest.fixture(scope="module")
def blobs():
    class MemoryBlobs:
        def __init__(self):
            self.rows = {}

        def put(self, key, data):
            self.rows[key] = data

        def exists(self, key):
            return key in self.rows
    return MemoryBlobs()


@pytest.fixture(scope="module")
def provider(blobs):
    live = AzureOpenAIProvider(blob_store=blobs)
    if not live.available:
        pytest.fail("Azure OpenAI is not configured; missing: " + ", ".join(live.missing()), pytrace=False)
    return live


def ask(provider, blobs, agent_cls, agent_input) -> LLMResult:
    """Render the agent's current prompt with this input and make one real call."""
    assert len(calls) < MAX_CALLS, f"the live module may make at most {MAX_CALLS} model calls"
    calls.append(agent_cls.prompt_id)
    prompt_id = agent_cls.prompt_id
    prompt = PromptLibrary().get(prompt_id)
    assert isinstance(agent_input, agent_cls.input_schema)
    result = provider.complete(prompt_id=prompt_id, prompt_version=PROMPT_VERSIONS[prompt_id],
                               messages=prompt.render(agent_input), response_schema=agent_cls.output_schema)
    global http_requests
    http_requests = provider.requests_made
    latencies.append(result.latency_ms)
    assert isinstance(result.output, agent_cls.output_schema)
    assert result.latency_ms > 0
    assert result.model_version
    assert result.raw_ref and blobs.exists(result.raw_ref)
    return result


def test_intent(provider, blobs):
    channels = [ChannelRef(channel="exchanges", visibility="public"),
                ChannelRef(channel="market_data_vendors", visibility="public"),
                ChannelRef(channel="internal_systems", visibility="private")]
    ask(provider, blobs, IntentAgent, IntentInput(
        requirement_id=uuid.uuid4(), requirement_text="open price", purpose="Desk analysis", note=None,
        elements=[ElementRef(key="open_price", name="Open price")], terms=[], channels=channels))


def test_source_discovery(provider, blobs):
    candidate = CandidateRef(
        code="syn_vendor_eod_prices", name="Synthetic vendor end-of-day prices", provider="Synthetic Vendor",
        description="Daily open and close prices.", elements=["open_price", "close_price"], other_fields=[],
        conditions={"licence": "Synthetic licence", "permitted_use": "Internal", "redistribution": "No",
                    "external_approvals": []},
        coverage=Coverage(elements=["open_price", "close_price"], terms=[], missing=[]))
    ask(provider, blobs, SourceDiscoveryAgent, SourceDiscoveryInput(
        requirement_id=uuid.uuid4(), requested_elements=["open_price", "close_price"], requested_terms=[],
        scope_visibility="public", where_to_search=["market_data_vendors"], candidates=[candidate]))


def test_discovery_assistant(provider, blobs):
    ask(provider, blobs, DiscoveryAssistant, AssistantInput(
        query="closing prices", unmatched_terms=["closing prices"],
        glossary=[GlossaryRef(key="close_price", name="Close price", aliases=["closing price"]),
                  GlossaryRef(key="open_price", name="Open price", aliases=[])]))


def test_profiler(provider, blobs):
    requirement = uuid.uuid4()
    items = [ItemCoverage(item="volume", kind="element", declared=True, column="qty", in_file=True, null_rate=0.0,
                          distinct_count=1),
             ItemCoverage(item="isin", kind="element", declared=False, column=None, in_file=False, null_rate=None,
                          distinct_count=None)]
    ask(provider, blobs, ProfilerAgent, ProfilerInput(
        feed_id=FEED, feed_code="syn_a", profile_id=uuid.uuid4(), outcome="profiled", row_count=1, columns=[COLUMN],
        detail=None, spec=SourceSpec(source_code="syn_a", elements=["volume"], other_fields=[],
                                     columns={"qty": "volume"}),
        coverage=[RequirementCoverage(requirement_id=requirement, items=items, missing=["isin"])],
        requirement_titles={requirement: "volume"}))


def test_glossary_builder(provider, blobs):
    columns = [NewColumn(name="rating", type="VARCHAR", null_rate=0.0, distinct_count=10,
                         candidates=candidate_list("rating", "VARCHAR", GLOSSARY))]
    ask(provider, blobs, GlossaryBuilderAgent, GlossaryBuilderInput(
        run_id=uuid.uuid4(), feed_id=FEED, source_code="syn_bond_terms", source_name="Bond terms",
        source_domain="security_master", domains=["pricing", "security_master"], columns=columns))


def test_mapping(provider, blobs):
    columns = [ColumnToMap(name="date", type="DATE", null_rate=0.0, distinct_count=10,
                           candidates=candidate_list("date", "DATE", GLOSSARY), current=None)]
    ask(provider, blobs, MappingAgent, MappingInput(
        feed_id=FEED, source_code="syn_bond_terms", source_name="Bond terms", source_description=None,
        columns=columns))


def test_rule_recommender(provider, blobs):
    offer = RuleTemplateOffer(template="present", rule_key="volume_present", description="Volume is present.",
                              sql="SELECT _row FROM curated WHERE volume IS NULL", element_keys=["volume"])
    ask(provider, blobs, RuleRecommenderAgent, RuleRecommenderInput(
        feed_id=FEED, feed_code="syn_x", source_name="X", elements=[], feed_templates=[offer], existing_keys=[],
        rejected_keys=[], mapping_ids=[], connector=None, history=[]))


def test_review_summariser(provider, blobs):
    load = uuid.uuid4()
    ask(provider, blobs, ReviewSummariserAgent, ReviewSummaryInput(
        feed_id=FEED, feed_code="syn_x", source_name="X", owner_id="dev-data-owner", licence="L", permitted_use="P",
        redistribution="R", mapped=[], unmapped_columns=["note"], rejected_glossary=[], rules=[],
        test_load={"load_id": load, "rows": 3, "stages": [], "flags": {}},
        pending={"glossary": 0, "mapping": 0, "rule": 0}, mapping_ids=[uuid.uuid4()], rule_ids=[uuid.uuid4()],
        test_load_id=load))


def test_the_call_count_stays_within_the_guard(provider):
    assert len(calls) <= MAX_CALLS


def test_table_extractor(provider, blobs):
    ask(provider, blobs, TableExtractorAgent, extraction_input())


def test_exception_fix(provider, blobs):
    group = GroupToFix(
        group_key="volume_at_most_100000:volume>100000", rule_key="volume_at_most_100000",
        description="Volume is at most 100000.", sql="SELECT _row FROM curated WHERE volume > 100000",
        elements=["volume"], pattern="volume above 100000", exceptions=3, source_fields={"volume": "traded_qty"})
    ask(provider, blobs, ExceptionFixAgent, ExceptionFixInput(
        feed_id=FEED, feed_code="syn_live", load_id=uuid.uuid4(), groups=[group]))


def test_report_summariser(provider, blobs):
    ask(provider, blobs, ReportSummariserAgent, ReportSummaryInput(
        subject_role="data_steward", kind="daily",
        numbers={"loads": 2, "released": 1, "held": 1, "exceptions": 3, "feeds": [{"feed": "syn_live", "rows": 150}]}))


def test_defect_drafter(provider, blobs):
    ask(provider, blobs, DefectDrafterAgent, DefectDraftInput(
        source_kind="exception_group", feed_code="syn_live", rule_key="volume_at_most_100000", element_key="volume",
        evidence={"load_id": str(uuid.uuid4()), "received_at": "2026-11-24T08:00:00+00:00", "code_version": 1,
                  "rule_key": "volume_at_most_100000", "description": "Volume is at most 100000.", "elements": ["volume"],
                  "pattern": "9", "rows_flagged": 3, "samples": [{"row_number": 4, "values": {"volume": "200000"}}],
                  "group_state": "open", "status": "open", "first_seen": "2026-11-24T08:00:00+00:00", "age_days": 2}))


def test_query_builder(provider, blobs):
    ask(provider, blobs, QueryBuilderAgent, QueryBuilderInput(
        request="Technology stocks with P/E above 20: ticker, name, sector, P/E",
        product=ProductBrief(code="syn_live", name="Security master", description="Synthetic securities and ratios."),
        columns=[ColumnBrief(key="ticker", label="Ticker", definition="Exchange ticker symbol", data_type="string",
                             unit=None, values=[]),
                 ColumnBrief(key="sector", label="Sector", definition="Industry sector", data_type="string", unit=None,
                             values=["Energy", "Technology"]),
                 ColumnBrief(key="pe", label="P/E ratio", definition="Price to earnings ratio", data_type="decimal",
                             unit=None, values=[])],
        asked_by="dev-requester"))


def test_transformation(provider, blobs):
    column = ColumnToTransform(
        source_field="ticker", element_key="ticker", element_type="string", duckdb_type="VARCHAR",
        null_count=0, row_count=3, placeholder_values=[], placeholder_count=0,
        text_date_format=None, date_format_ambiguous=False, all_empty=False, constant=False,
    )
    ask(provider, blobs, TransformationAgent, TransformationInput(
        feed_id=FEED, feed_code="syn_live", columns=[column]))
