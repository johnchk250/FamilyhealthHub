from __future__ import annotations

"""Target-first context for gated AI clinical corrections.

The change planner should not have to rediscover a record from a long patient
history after the user says that a specific claim is wrong.  This module builds
an intentionally small, high-recall correction context from:

* explicit record/source references in the request;
* quoted phrases and clinically meaningful request tokens;
* the most recent assistant claim and its cited evidence;
* current and historical canonical rows that lexically match the correction;
* exact cited document passages plus a few relevance-ranked source passages.

It is retrieval/orchestration only.  It never changes clinical data.
"""

import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from services.entity_registry import ENTITY_SPECS
from services.record_state import current_record_clause_for_connection


REF_RE = re.compile(r"\b(?:COND|MED|TEST|VISIT|EVENT|ACTION)-\d+\b|\bDOC-\d+/TEXT-\d+\b|\bCORR-\d+\b", re.I)
DOC_REF_RE = re.compile(r"^DOC-(\d+)/TEXT-(\d+)$", re.I)
ENTITY_REF_RE = re.compile(r"^(COND|MED|TEST|VISIT|EVENT|ACTION)-(\d+)$", re.I)

# Intentionally removes conversational/maintenance vocabulary while retaining
# clinical concepts, abbreviations, medicine names and investigation names.
STOPWORDS = {
    "about", "actually", "after", "again", "also", "been", "before", "being", "but", "can", "change",
    "changed", "correct", "corrected", "correction", "could", "data", "database", "doctor", "does", "doing",
    "done", "edit", "field", "find", "fix", "from", "give", "have", "history", "into", "just", "know", "later",
    "like", "make", "medical", "modify", "need", "needs", "patient", "please", "record", "records", "should",
    "show", "specific", "status", "that", "their", "there", "these", "they", "this", "through", "update", "updated",
    "user", "using", "want", "what", "when", "where", "which", "with", "wrong", "would", "actually", "confirmed", "reported", "historically", "levels",
}

CORRECTION_WORD_RE = re.compile(
    r"\b(correct|fix|wrong|incorrect|not\s+confirmed|no\s+confirmed|never|did\s+not|was\s+not|wasn't|isn't|is\s+not|"
    r"ruled\s+out|denied|deprioriti[sz]ed|cancelled|canceled|not\s+performed|not\s+done|remove|void|replace)\b",
    re.I,
)
NEGATION_RE = re.compile(
    r"\b(no\s+(?:confirmed\s+)?history|never\s+(?:had|diagnosed|took|used|performed)|not\s+(?:confirmed|diagnosed|performed|done)|"
    r"was\s+not|wasn't|is\s+not|isn't|ruled\s+out|denied|false\s+history|no\s+hypertension\s+history)\b",
    re.I,
)


@dataclass
class CorrectionTargetContext:
    text: str
    refs: list[str]
    ref_details: dict[str, str]
    actionable_without_record_id: bool
    has_explicit_negation: bool
    prior_assistant_message_id: int | None
    candidate_count: int
    top_candidate_ref: str | None
    top_candidate_score: int
    top_candidate_type: str | None
    quoted_claims: list[str]
    terms: list[str]


def _json_list(raw: str | None) -> list:
    try:
        value = json.loads(raw or "[]")
        return value if isinstance(value, list) else []
    except (TypeError, json.JSONDecodeError):
        return []


def _quoted_claims(text: str) -> list[str]:
    values: list[str] = []
    patterns = [r'"([^"\n]{3,300})"', r"“([^”\n]{3,300})”", r"‘([^’\n]{3,300})’"]
    for pattern in patterns:
        for match in re.findall(pattern, text or ""):
            value = re.sub(r"\s+", " ", match).strip()
            if value and value not in values:
                values.append(value)
    return values[:4]


def _terms(text: str, quotes: list[str]) -> list[str]:
    joined = " ".join(quotes + [text or ""])
    raw = re.findall(r"[A-Za-z][A-Za-z0-9_./+-]{2,}", joined)
    out: list[str] = []
    for token in raw:
        low = token.casefold().strip("._/+-")
        if len(low) < 3 or low in STOPWORDS or low.isdigit():
            continue
        if low not in out:
            out.append(low)
    # Quoted text is the strongest signal, so its meaningful words are already
    # first.  Keep the list tight enough for deterministic candidate scoring.
    return out[:18]


def _record_text(record: dict[str, Any], fields: list[str]) -> str:
    return " | ".join(str(record.get(field) or "") for field in fields).casefold()


def _score_record(record: dict[str, Any], identity_field: str | None, read_fields: tuple[str, ...], terms: list[str], quotes: list[str], direct: bool) -> int:
    fields = [f for f in read_fields if f in record]
    if identity_field and identity_field not in fields:
        fields.insert(0, identity_field)
    corpus = _record_text(record, fields)
    identity = str(record.get(identity_field) or "").casefold() if identity_field else ""
    score = 100 if direct else 0
    for quote in quotes:
        q = quote.casefold()
        if q and q in corpus:
            score += 40
        else:
            q_terms = [t for t in re.findall(r"[a-z0-9]+", q) if len(t) >= 3 and t not in STOPWORDS]
            score += 4 * sum(1 for t in q_terms if t in corpus)
    for term in terms:
        if term in identity:
            score += 12
        elif term in corpus:
            score += 3
    return score


def _excerpt_for_claim(text: str, quotes: list[str], terms: list[str]) -> str:
    if not text:
        return ""
    collapsed = re.sub(r"\s+", " ", text).strip()
    low = collapsed.casefold()
    for quote in quotes:
        pos = low.find(quote.casefold())
        if pos >= 0:
            start = max(0, pos - 220)
            end = min(len(collapsed), pos + len(quote) + 360)
            return collapsed[start:end]
    best_pos = None
    for term in terms:
        pos = low.find(term)
        if pos >= 0 and (best_pos is None or pos < best_pos):
            best_pos = pos
    if best_pos is not None:
        return collapsed[max(0, best_pos - 220): min(len(collapsed), best_pos + 600)]
    return collapsed[:700]


def _direct_refs(question: str) -> list[str]:
    result: list[str] = []
    for ref in REF_RE.findall(question or ""):
        canonical = ref.upper()
        if canonical not in result:
            result.append(canonical)
    return result


def _entity_ref(entity_type: str, entity_id: int) -> str:
    spec = ENTITY_SPECS[entity_type]
    return f"{spec.ref_prefix}-{entity_id}"


def build_correction_target_context(
    c: sqlite3.Connection,
    person_ids: list[int],
    question: str,
    *,
    session_id: int | None = None,
    max_candidates: int = 24,
    max_source_passages: int = 8,
) -> CorrectionTargetContext:
    selected = {int(v) for v in person_ids}
    quotes = _quoted_claims(question)
    terms = _terms(question, quotes)
    direct_refs = _direct_refs(question)
    is_correction = bool(CORRECTION_WORD_RE.search(question or ""))
    has_negation = bool(NEGATION_RE.search(question or ""))

    prior_message = None
    prior_refs: list[str] = []
    if session_id:
        row = c.execute(
            """SELECT id,content,source_refs_json FROM ai_messages
                 WHERE session_id=? AND role='assistant' ORDER BY id DESC LIMIT 1""",
            (session_id,),
        ).fetchone()
        if row:
            prior_message = dict(row)
            prior_refs = [str(v).strip().strip("[]").upper() for v in _json_list(prior_message.get("source_refs_json"))]
            for ref in prior_refs:
                if ref not in direct_refs:
                    direct_refs.append(ref)

    claim_excerpt = _excerpt_for_claim((prior_message or {}).get("content") or "", quotes, terms)
    # If the current message is pronoun-heavy ("this is wrong"), include terms
    # from the exact previous claim excerpt so candidate lookup still succeeds.
    if claim_excerpt:
        for token in _terms(claim_excerpt, quotes):
            if token not in terms:
                terms.append(token)
            if len(terms) >= 22:
                break

    direct_entity_keys: set[tuple[str, int]] = set()
    for ref in direct_refs:
        match = ENTITY_REF_RE.fullmatch(ref)
        if not match:
            continue
        prefix, raw_id = match.groups()
        for entity_type, spec in ENTITY_SPECS.items():
            if spec.ref_prefix == prefix.upper():
                direct_entity_keys.add((entity_type, int(raw_id)))
                break

    candidates: list[tuple[int, str, dict, bool]] = []
    for entity_type, spec in ENTITY_SPECS.items():
        # Current and historical rows are both eligible for correction.  A wrong
        # classification may already have been hidden by a prior reconciliation.
        columns = {str(r[1]) for r in c.execute(f"PRAGMA table_info({spec.table})").fetchall()}
        read_fields = [f for f in spec.read_fields if f in columns and f != "person_id"]
        select_fields = ["id", "person_id"] + read_fields
        rows = c.execute(
            f"SELECT {','.join(select_fields)} FROM {spec.table} WHERE person_id IN ({','.join('?' for _ in selected)}) ORDER BY id DESC LIMIT 400",
            tuple(sorted(selected)),
        ).fetchall()
        for raw in rows:
            record = dict(raw)
            direct = (entity_type, int(record["id"])) in direct_entity_keys
            score = _score_record(record, spec.identity_field, tuple(read_fields), terms, quotes, direct)
            if score > 0:
                candidates.append((score, entity_type, record, direct))

    candidates.sort(key=lambda item: (item[0], item[3], int(item[2]["id"])), reverse=True)
    chosen = candidates[:max_candidates]

    refs: list[str] = []
    details: dict[str, str] = {}
    lines: list[str] = []
    lines.append("CORRECTION TARGET RESOLUTION (server-ranked; target-first, not broad history)")
    lines.append(f"single_person_scope={'yes' if len(selected) == 1 else 'no'} | explicit_correction={'yes' if is_correction else 'no'} | explicit_negation={'yes' if has_negation else 'no'}")
    if quotes:
        lines.append("quoted_target_claims=" + " || ".join(quotes))
    if terms:
        lines.append("clinical_anchor_terms=" + ", ".join(terms[:16]))
    if prior_message:
        msg_ref = f"AI-MSG-{int(prior_message['id'])}"
        refs.append(msg_ref)
        details[msg_ref] = "prior assistant claim · conversation context only"
        lines.append(f"prior_assistant_claim_ref=[{msg_ref}] | excerpt={claim_excerpt or '(no matching excerpt)'}")
        if prior_refs:
            lines.append("prior_assistant_cited_refs=" + ", ".join(f"[{r}]" for r in prior_refs))

    if chosen:
        lines.append("LIKELY CANONICAL TARGETS (ranked)")
        for score, entity_type, record, direct in chosen:
            ref = _entity_ref(entity_type, int(record["id"]))
            if ref not in refs:
                refs.append(ref)
            details[ref] = f"{entity_type} · correction candidate · score {score}"
            spec = ENTITY_SPECS[entity_type]
            state = "current"
            try:
                clause = current_record_clause_for_connection(c, entity_type, spec.table)
                check = c.execute(f"SELECT 1 FROM {spec.table} WHERE id=? AND {clause}", (record["id"],)).fetchone()
                state = "current" if check else "historical/voided representation"
            except Exception:
                pass
            body = " | ".join(
                f"{k}={v}" for k, v in record.items()
                if k not in {"id", "person_id"} and v not in (None, "")
            )
            lines.append(f"[{ref}] score={score} | state={state} | person_id={record.get('person_id')} | {body}")
    else:
        lines.append(
            "NO MATCHING CANONICAL ROW FOUND. This does NOT by itself justify asking the user for a record ID. "
            "If the user clearly stated the corrected clinical truth, the planner may create the appropriate canonical fact "
            "or create an internal clinical correction assertion so future summaries do not repeat the false inference."
        )

    # Add exact passages cited by the prior assistant first, then a few lexical
    # matches.  This lets the planner understand *why* an earlier answer made the
    # claim without flooding the mutation prompt with unrelated source text.
    source_rows: list[dict] = []
    seen_source_ids: set[tuple[int, int]] = set()
    for ref in direct_refs:
        match = DOC_REF_RE.fullmatch(ref)
        if not match:
            continue
        doc_id, text_id = (int(v) for v in match.groups())
        row = c.execute(
            """SELECT dts.document_id,dts.id text_source_id,dts.content,dts.kind,dts.origin,dts.verification,
                      d.title,d.date,d.primary_person_id
                 FROM document_text_sources dts JOIN documents d ON d.id=dts.document_id
                WHERE dts.document_id=? AND dts.id=?""",
            (doc_id, text_id),
        ).fetchone()
        if row:
            d = dict(row)
            source_rows.append(d)
            seen_source_ids.add((doc_id, text_id))

    if terms and len(source_rows) < max_source_passages:
        try:
            fts_query = " OR ".join(f'"{t}"' for t in terms[:8])
            placeholders = ",".join("?" for _ in selected)
            hits = c.execute(
                f"""SELECT f.document_id,f.text_source_id,dts.content,dts.kind,dts.origin,dts.verification,
                           d.title,d.date,d.primary_person_id
                      FROM document_text_fts f
                      JOIN document_text_sources dts ON dts.id=f.text_source_id
                      JOIN documents d ON d.id=f.document_id
                     WHERE document_text_fts MATCH ?
                       AND (d.primary_person_id IN ({placeholders}) OR EXISTS(
                            SELECT 1 FROM document_people dp WHERE dp.document_id=d.id AND dp.person_id IN ({placeholders})
                       ))
                     LIMIT 50""",
                (fts_query, *tuple(sorted(selected)), *tuple(sorted(selected))),
            ).fetchall()
            scored_sources: list[tuple[int, dict]] = []
            for raw in hits:
                d = dict(raw)
                key = (int(d["document_id"]), int(d["text_source_id"]))
                if key in seen_source_ids:
                    continue
                low = str(d.get("content") or "").casefold()
                score = sum(4 for t in terms if t in low)
                for quote in quotes:
                    if quote.casefold() in low:
                        score += 30
                scored_sources.append((score, d))
            scored_sources.sort(key=lambda item: item[0], reverse=True)
            for _, d in scored_sources[: max(0, max_source_passages - len(source_rows))]:
                source_rows.append(d)
        except sqlite3.OperationalError:
            pass

    if source_rows:
        lines.append("CORRECTION-RELEVANT SOURCE PASSAGES")
        for d in source_rows[:max_source_passages]:
            ref = f"DOC-{d['document_id']}/TEXT-{d['text_source_id']}"
            if ref not in refs:
                refs.append(ref)
            details[ref] = f"{d.get('date') or 'undated'} · {d.get('title') or 'document'} · correction source"
            content = re.sub(r"\s+", " ", str(d.get("content") or "")).strip()
            # Keep each mutation passage bounded; broad context follows separately.
            lines.append(f"[{ref}] {d.get('date') or 'undated'} | {d.get('title') or 'Document'}\n{content[:1800]}")

    actionable = bool(is_correction and (quotes or claim_excerpt or chosen or has_negation) and len(selected) >= 1)
    return CorrectionTargetContext(
        text="\n".join(lines),
        refs=refs,
        ref_details=details,
        actionable_without_record_id=actionable,
        has_explicit_negation=has_negation,
        prior_assistant_message_id=int(prior_message["id"]) if prior_message else None,
        candidate_count=len(chosen),
        top_candidate_ref=_entity_ref(chosen[0][1], int(chosen[0][2]["id"])) if chosen else None,
        top_candidate_score=int(chosen[0][0]) if chosen else 0,
        top_candidate_type=chosen[0][1] if chosen else None,
        quoted_claims=quotes,
        terms=terms,
    )
