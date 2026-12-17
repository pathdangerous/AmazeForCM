"""The rule templates offered to the RuleRecommenderAgent (phase 6 plan, assumption 7; phase 5 note 3).

For each mapped element at most five templates that fit its type, and for the feed one `one_row_per_key` rule;
never the glossary, never the SQL of the feed's other rules. The SQL reads the table `curated` and returns the
`_row` of every row that breaks the rule (assumption 5). The mock agent turns each offer into a rule as it is.

present        a string or date/datetime element has a value
not_negative   an integer or decimal element is zero or more
in_whole_lots  the traded volume is a multiple of 100
not_in_future  a datetime element is not later than now
one_row_per_key an identifier and the price date together appear once
fixed_length   (phase 7.42) an identifier of known length has that many characters (a blank passes)
one_row_per    (phase 7.42) each security identifier a feed with no price date maps appears once (blanks excluded)
one_identifier (phase 7.42b) a row has an ISIN, a CUSIP or a CINS: the ones the feed maps, at least two; blank flags
exists_in_feed (phase 7.32b) a value of the element is in another feed's released data; offered to people only
               (core/steps/rule_references.py), never in the agent's input
"""

from __future__ import annotations

from core.domain.rules import MAX_TEMPLATES, RuleReference, RuleTemplateOffer
from core.engine.curate import quoted

IDENTIFIERS = ("instrument_id", "isin", "cusip", "sedol", "figi", "ticker")
LOT_ELEMENTS = ("volume",)
KEY_DATE = "price_date"
# Phase 7.42, T2 (plan assumptions A4 to A6)
FIXED_LENGTHS = {"figi": 12, "isin": 12, "cusip": 9, "sedol": 7, "issuer_lei": 20}
ONE_ROW_PER = ("figi", "id_bb_unique", "isin", "cusip", "parsekyable_des")  # a security master's own identifiers
CODE_ELEMENTS = ("market_sector",)
ONE_OF_IDENTIFIERS = {"isin": "an ISIN", "cusip": "a CUSIP", "id_cins": "a CINS"}  # phase 7.42b, in this order


def is_identifier_or_code(key: str) -> bool:
    """An element whose number is a label, not a quantity: never offered not_negative."""
    return (key in IDENTIFIERS or key in FIXED_LENGTHS or key in ONE_ROW_PER or key in CODE_ELEMENTS
            or key.startswith("id_") or key.endswith("_id"))


def _words(key: str) -> str:
    return key.replace("_", " ").capitalize()


def _select(where: str) -> str:
    return f"SELECT _row FROM curated WHERE {where}"


def element_offers(key: str, data_type: str, *, complete: bool | None = None) -> list[RuleTemplateOffer]:
    """The templates that fit this element's type, in a fixed order, at most MAX_TEMPLATES. complete (7.42): whether the
    element's column has no empty cell in the feed's latest profile; None (not known) keeps the old offer."""
    column, offers = quoted(key), []

    def offer(template: str, suffix: str, description: str, sql: str) -> None:
        offers.append(RuleTemplateOffer(template=template, rule_key=f"{key}_{suffix}", description=description,
                                        sql=sql, element_keys=[key]))

    if data_type in ("string", "date", "datetime") and complete is not False:
        offer("present", "present", f"{_words(key)} is present.", _select(f"{column} IS NULL"))
    if data_type == "string" and key in FIXED_LENGTHS:
        n = FIXED_LENGTHS[key]
        offer("fixed_length", "fixed_length", f"{_words(key)} has {n} characters.",
              _select(f"{column} IS NOT NULL AND length({column}) <> {n}"))
    if data_type in ("integer", "decimal") and not is_identifier_or_code(key):
        offer("not_negative", "not_negative", f"{_words(key)} is not negative.", _select(f"{column} < 0"))
    if data_type == "integer" and key in LOT_ELEMENTS:
        offer("in_whole_lots", "in_whole_lots", f"{_words(key)} is a multiple of 100.", _select(f"{column} % 100 <> 0"))
    if data_type == "datetime":
        offer("not_in_future", "not_in_future", f"{_words(key)} is not in the future.",
              _select(f"{column} > CAST(current_timestamp AS TIMESTAMP)"))
    return offers[:MAX_TEMPLATES]


def exists_in_feed_offer(ref: RuleReference) -> RuleTemplateOffer:
    """"<element> exists in <feed code>": a non-empty value not among the referenced feed's values is flagged (an empty one
    is the `present` template's)."""
    column = quoted(ref.element_key)
    return RuleTemplateOffer(
        template="exists_in_feed", rule_key=f"{ref.element_key}_exists_in_{ref.feed_code}",
        description=f"{_words(ref.element_key)} exists in {ref.feed_code}.",
        sql=_select(f"{column} IS NOT NULL AND {column} NOT IN (SELECT value FROM {quoted(ref.table)})"),
        element_keys=[ref.element_key], references=[ref])


def one_identifier_offer(element_keys: list[str]) -> list[RuleTemplateOffer]:
    """(7.42b) A row has at least one of the ISIN, CUSIP and CINS the feed maps (blank: empty or only spaces). Offered when
    the feed maps two or more of them; the description names only the mapped ones."""
    mapped = [k for k in ONE_OF_IDENTIFIERS if k in element_keys]
    if len(mapped) < 2:
        return []
    names = [ONE_OF_IDENTIFIERS[k] for k in mapped]
    blank = " AND ".join(f"({quoted(k)} IS NULL OR trim({quoted(k)}) = '')" for k in mapped)
    return [RuleTemplateOffer(
        template="one_identifier", rule_key="one_identifier",
        description=f"Every row has {', '.join(names[:-1])} or {names[-1]}.", sql=_select(blank), element_keys=mapped)]


def feed_offers(element_keys: list[str]) -> list[RuleTemplateOffer]:
    """A feed with no price date that maps any of ONE_ROW_PER (7.42): one_row_per each of them, a blank never repeats.
    Otherwise one row per key: the first identifier the feed maps, with the price date when it maps one. Both end with
    one_identifier (7.42b) when the feed maps two or more of the ISIN, CUSIP and CINS."""
    own = [k for k in ONE_ROW_PER if k in element_keys]
    if own and KEY_DATE not in element_keys:
        return [RuleTemplateOffer(
            template="one_row_per", rule_key=f"one_row_per_{k}", description=f"There is one row per {_words(k).lower()}.",
            sql=f"SELECT _row FROM (SELECT _row, count(*) OVER (PARTITION BY {quoted(k)}) AS n FROM curated "
                f"WHERE {quoted(k)} IS NOT NULL) WHERE n > 1", element_keys=[k]) for k in own
        ] + one_identifier_offer(element_keys)
    identifier = next((k for k in IDENTIFIERS if k in element_keys), None)
    if identifier is None:  # no ISIN or CUSIP is mapped, so never two of the three
        return []
    keys = [identifier] + ([KEY_DATE] if KEY_DATE in element_keys else [])
    partition = ", ".join(quoted(k) for k in keys)
    sql = f"SELECT _row FROM (SELECT _row, count(*) OVER (PARTITION BY {partition}) AS n FROM curated) WHERE n > 1"
    return [RuleTemplateOffer(template="one_row_per_key", rule_key="one_row_per_" + "_and_".join(keys),
                              description=f"There is one row per {' and '.join(_words(k).lower() for k in keys)}.",
                              sql=sql, element_keys=keys)] + one_identifier_offer(element_keys)
