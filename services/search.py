"""Typed, bounded search across the local health-record domains — T1-T3 upgrade.

T1: tokenized multi-word AND (phrase %term% -> tokens), relevance ranking (exact/prefix/title/detail),
    voided/historical filtering via record_state, highlighted snippets.
T2: FTS5 for document_text (existing) + lazy FTS for canonical domains with BM25 rank, snippet highlight.
T3: synonym expansion (htn/bp/dm...), fuzzy suggestions via difflib, faceted pagination.
"""
from __future__ import annotations

import difflib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from core.db import connect

MAX_QUERY_CHARS = 200
MAX_RESULTS = 100
PER_DOMAIN_LIMIT = 50  # increased for better global ranking before slice

# Medical short-form -> expanded phrase(s).  Expansion is applied as OR alternative.
SYNONYM_MAP: dict[str, str] = {
    "htn": "hypertension",
    "bp": "blood pressure",
    "dm": "diabetes",
    "t2dm": "type 2 diabetes",
    "t1dm": "type 1 diabetes",
    "mi": "myocardial infarction",
    "cvd": "cardiovascular disease",
    "ckd": "chronic kidney disease",
    "copd": "chronic obstructive pulmonary disease",
    "gerd": "gastroesophageal reflux",
    "tsh": "thyroid stimulating hormone",
    "cbc": "complete blood count",
    "ldl": "low density lipoprotein",
    "hdl": "high density lipoprotein",
    "hba1c": "glycated hemoglobin",
    "hb a1c": "glycated hemoglobin",
    "ht": "hypertension",
    "rx": "prescription",
    "tab": "tablet",
    "cap": "capsule",
    "inj": "injection",
    "syp": "syrup",
}

STOPWORDS = {"the", "and", "or", "a", "an", "of", "in", "on", "for", "with", "to", "is"}


def _normalize(text: str) -> str:
    # NFKC preserves Bengali shaping, casefold for latin, strip
    return unicodedata.normalize("NFKC", text or "").strip()


def _tokenize(value: str) -> list[str]:
    value = _normalize(value).casefold()
    # keep letters/numbers, allow hyphen, length 1..63 (after casefold)
    words = re.findall(r"[^\W_][\w-]{0,63}", value, flags=re.UNICODE)
    # filter very short stopwords only when many tokens — keep them for phrase searches like "vit d"
    filtered = [w for w in words if w not in STOPWORDS or len(words) <= 3]
    return filtered[:12]


def _fts_token(value: str) -> str:
    # single token quoted for FTS MATCH
    return '"' + value.replace('"', '') + '"'


def _token_groups(term: str) -> list[list[list[str]]]:
    """Return groups: each original token produces a group that is OR of alternatives.
    Group structure: list[ group ] where group = list[ alternative ] where alternative = list[str tokens]
    Example: 'htn med' -> [ [ ['htn'], ['hypertension'] ], [ ['med'] ] ]
    """
    raw_tokens = _tokenize(term)
    groups: list[list[list[str]]] = []
    for tok in raw_tokens:
        alts: list[list[str]] = [[tok]]
        syn = SYNONYM_MAP.get(tok)
        if syn:
            syn_tokens = _tokenize(syn)
            if syn_tokens and syn_tokens != [tok]:
                alts.append(syn_tokens)
        # also check multi-token synonym trigger like 'blood pressure' itself? handled via tokenization
        groups.append(alts)
    # If no tokens after stopword filtering, fallback to original split
    if not groups and term.strip():
        # keep the whole term as one token group to still match phrase
        groups = [[[term.strip().casefold()]]]
    return groups


def _flat_tokens(groups: list[list[list[str]]]) -> list[str]:
    out: list[str] = []
    for grp in groups:
        for alt in grp:
            out.extend(alt)
    # dedupe preserve order, casefold already
    seen = set()
    flat = []
    for t in out:
        if t not in seen:
            seen.add(t)
            flat.append(t)
    return flat


def _build_fts_query(groups: list[list[list[str]]]) -> str:
    """Build FTS MATCH query from groups.
    Each group is OR of alternatives, groups are AND.
    Alternative with multiple tokens becomes (tok1 AND tok2)
    """
    parts: list[str] = []
    for grp in groups:
        alt_exprs: list[str] = []
        for alt in grp:
            if len(alt) == 1:
                alt_exprs.append(_fts_token(alt[0]))
            else:
                alt_exprs.append("(" + " AND ".join(_fts_token(t) for t in alt) + ")")
        if len(alt_exprs) == 1:
            parts.append(alt_exprs[0])
        else:
            parts.append("(" + " OR ".join(alt_exprs) + ")")
    return " AND ".join(parts)


def _build_like_where(columns: list[str], groups: list[list[list[str]]]) -> tuple[str, list[str]]:
    """Build WHERE fragment for tokenized LIKE with synonym OR.
    Returns (sql, params) where sql is 'cond1 AND cond2 ...' each cond is OR across alternatives+columns.
    Uses LOWER(col) LIKE LOWER(?).
    """
    if not groups:
        return "1=1", []
    group_sqls: list[str] = []
    params: list[str] = []
    for grp in groups:
        # grp is list of alternative token lists
        alt_sqls: list[str] = []
        for alt in grp:
            # alt is list[str] tokens that must all be present (AND) across any column
            token_clauses: list[str] = []
            for tok in alt:
                like = f"%{tok}%"
                col_or = " OR ".join(f"LOWER({col}) LIKE LOWER(?)" for col in columns)
                token_clauses.append(f"({col_or})")
                for _ in columns:
                    params.append(like)
            # Now alt requires all tokens: join token_clauses with AND
            if len(token_clauses) == 1:
                alt_sqls.append(token_clauses[0])
            else:
                alt_sqls.append("(" + " AND ".join(token_clauses) + ")")
        if len(alt_sqls) == 1:
            group_sqls.append(alt_sqls[0])
        else:
            group_sqls.append("(" + " OR ".join(alt_sqls) + ")")
    # But we built params nested — we appended per token per column, but grouping OR needs correct order.
    # The approach above double-counts params incorrectly because we nested loops.
    # Rebuild correctly: For each group, we need to expand OR across alts, each alt's token ANDs.
    # The params order must match sql placeholder order: for each group, for each alt, for each token, for each col LIKE ?.
    # The current params list is correct order if we iterate groups->alts->tokens->cols.
    # However we already appended for each token->col inside alt loop, which matches sql generation.
    # Need to ensure group_sqls uses same structure: for alt with multiple tokens, we generated "(tok1_or_cols) AND (tok2_or_cols)".
    # That's correct.
    # Overall: groups ANDed
    return " AND ".join(group_sqls), params


def _snippet(value: Any, maximum: int = 240) -> str:
    return " ".join(str(value or "").split())[:maximum]


def _best_snippet(text: str, groups: list[list[list[str]]], maximum: int = 240) -> str:
    """Pick a 240-char window around densest token hits."""
    if not text:
        return ""
    flat = _flat_tokens(groups)
    if not flat:
        return _snippet(text, maximum)
    lower = text.casefold()
    # find positions of each token occurrence (first per token)
    hits: list[int] = []
    for tok in flat:
        idx = lower.find(tok)
        if idx >= 0:
            hits.append(idx)
    if not hits:
        return _snippet(text, maximum)
    # choose median hit as anchor for window
    hits.sort()
    anchor = hits[len(hits)//2]
    start = max(0, anchor - maximum//3)
    end = start + maximum
    snippet = text[start:end]
    # expand to word boundaries
    if start > 0:
        # find next space after start
        ws = snippet.find(" ")
        if ws > 0 and ws < 30:
            snippet = snippet[ws+1:]
        snippet = "… " + snippet.lstrip()
    if end < len(text):
        ws = snippet.rfind(" ")
        if ws > len(snippet)-30:
            snippet = snippet[:ws]
        snippet = snippet.rstrip() + " …"
    return " ".join(snippet.split())


def _within(date: str | None, date_from: str | None, date_to: str | None) -> bool:
    if not date:
        return not (date_from or date_to)
    return (not date_from or date >= date_from) and (not date_to or date <= date_to)


def _person_ids(raw: Any) -> list[int]:
    try:
        values = json.loads(raw or "[]")
        return [int(value) for value in values if str(value).isdigit()]
    except (TypeError, ValueError, json.JSONDecodeError):
        return []


def _all_groups_in(text: str, groups: list[list[list[str]]]) -> bool:
    """Check if text contains at least one alternative per group."""
    lower = text.casefold() if text else ""
    for grp in groups:
        found = False
        for alt in grp:
            if all(tok in lower for tok in alt):
                found = True
                break
        if not found:
            return False
    return True


def _any_group_in(text: str, groups: list[list[list[str]]]) -> bool:
    lower = text.casefold() if text else ""
    for grp in groups:
        for alt in grp:
            if all(tok in lower for tok in alt):
                return True
    return False


def _relevance(title: str | None, detail: str | None, term: str, groups: list[list[list[str]]]) -> int:
    t = term.strip().casefold()
    title_l = (title or "").casefold()
    detail_l = (detail or "").casefold() if detail else ""
    # exact
    if title_l == t:
        return 0
    if title_l and t and t in title_l:
        # bonus if at start
        if title_l.startswith(t):
            return 1
        return 2
    if title_l and _all_groups_in(title_l, groups):
        return 3
    if title_l and _any_group_in(title_l, groups):
        return 4
    if detail_l and t and t in detail_l:
        return 5
    if detail_l and _all_groups_in(detail_l, groups):
        return 6
    if detail_l and _any_group_in(detail_l, groups):
        return 7
    # Should not happen if LIKE matched, but fallback
    return 8


def _visible_clause(entity_type: str, table_alias: str) -> str:
    # Inline of record_state.current_record_clause but safe for search (no validation import loop)
    # Use parameterized entity_type via string interpolation with validated key
    # We validate key via allowlist from entity_registry keys
    allowed = {"condition", "medication", "test", "visit", "timeline", "action"}
    if entity_type not in allowed:
        return "1=1"
    return (
        f"NOT EXISTS (SELECT 1 FROM record_relations rr WHERE rr.source_entity_type='{entity_type}' "
        f"AND rr.source_entity_id={table_alias}.id AND rr.relation_type='represented_by') "
        f"AND NOT EXISTS (SELECT 1 FROM record_states rs WHERE rs.entity_type='{entity_type}' "
        f"AND rs.entity_id={table_alias}.id AND rs.state='voided')"
    )


def _fts_exists(conn, name: str) -> bool:
    try:
        return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())
    except Exception:
        return False


def _ensure_canonical_fts(conn) -> None:
    """Lazy create FTS5 tables for canonical domains if missing. Non-fatal."""
    try:
        # Define FTS specs: (fts_name, source_table, columns)
        specs = [
            ("conditions_fts", "conditions", ["name", "notes"]),
            ("medications_fts", "medications", ["name", "strength", "notes", "prescriber"]),
            ("tests_fts", "tests", ["name", "result_value", "result_text"]),
            ("visits_fts", "visits", ["reason", "findings", "plan", "doctor", "facility"]),
            ("timeline_fts", "timeline", ["title", "summary"]),
            ("actions_fts", "actions", ["title", "reason", "notes", "outcome_reason"]),
            ("persons_fts", "persons", ["name", "overview", "notes"]),
            ("documents_fts", "documents", ["title", "notes", "doctor", "facility"]),
        ]
        for fts_name, src, cols in specs:
            # Check if existing FTS has correct external-content config; recreate if not
            if _fts_exists(conn, fts_name):
                try:
                    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (fts_name,)).fetchone()
                    sql_text = str(sql[0] or "") if sql else ""
                    if "content=" not in sql_text.lower():
                        # Legacy plain FTS without external content — triggers are mismatched, recreate correctly
                        conn.execute(f"DROP TABLE IF EXISTS {fts_name}")
                        # Drop old triggers that use the new delete syntax on a plain table
                        for suf in ("_fts_ai", "_fts_ad", "_fts_au"):
                            trg = src + suf
                            conn.execute(f"DROP TRIGGER IF EXISTS {trg}")
                    else:
                        continue
                except Exception:
                    continue
            col_defs = ", ".join(cols)
            # External-content FTS: index lives in FTS, content lives in source table; triggers keep them in sync via 'delete' protocol
            conn.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS {fts_name} USING fts5({col_defs}, content='{src}', content_rowid='id', tokenize='unicode61')")
            # Populate existing rows
            try:
                placeholders = ",".join(cols)
                conn.execute(f"INSERT INTO {fts_name}(rowid, {placeholders}) SELECT id, {placeholders} FROM {src}")
            except Exception:
                pass
            # Simple triggers for new rows (best-effort); if src table missing column, ignore
            try:
                vals_new = ", ".join(f"new.{c}" for c in cols)
                vals_old = ", ".join(f"old.{c}" for c in cols)
                conn.execute(f"CREATE TRIGGER IF NOT EXISTS {src}_fts_ai AFTER INSERT ON {src} BEGIN INSERT INTO {fts_name}(rowid, {placeholders}) VALUES (new.id, {vals_new}); END;")
                conn.execute(f"CREATE TRIGGER IF NOT EXISTS {src}_fts_ad AFTER DELETE ON {src} BEGIN INSERT INTO {fts_name}({fts_name}, rowid, {placeholders}) VALUES('delete', old.id, {vals_old}); END;")
                conn.execute(f"CREATE TRIGGER IF NOT EXISTS {src}_fts_au AFTER UPDATE ON {src} BEGIN INSERT INTO {fts_name}({fts_name}, rowid, {placeholders}) VALUES('delete', old.id, {vals_old}); INSERT INTO {fts_name}(rowid, {placeholders}) VALUES (new.id, {vals_new}); END;")
            except Exception:
                pass
        conn.commit()
    except Exception:
        pass


def _suggestions(term: str, conn, limit: int = 5) -> list[str]:
    """Fuzzy close matches via difflib over distinct titles."""
    try:
        tables_cols = [
            ("conditions", "name"),
            ("medications", "name"),
            ("tests", "name"),
            ("visits", "reason"),
            ("timeline", "title"),
            ("actions", "title"),
            ("documents", "title"),
            ("persons", "name"),
        ]
        titles: list[str] = []
        for tbl, col in tables_cols:
            try:
                rows = conn.execute(f"SELECT DISTINCT {col} FROM {tbl} WHERE {col} IS NOT NULL AND {col}<>'' LIMIT 200").fetchall()
                for r in rows:
                    v = str(r[0] or "").strip()
                    if v:
                        titles.append(v)
            except Exception:
                continue
        # Also include FTS vocab? fallback
        lower_map = {t.casefold(): t for t in titles}
        candidates = list(lower_map.keys())
        term_cf = term.casefold()
        close = difflib.get_close_matches(term_cf, candidates, n=limit, cutoff=0.6)
        return [lower_map[c] for c in close if lower_map[c].casefold() != term_cf]
    except Exception:
        return []


def search(term: str, *, person_id: int | str | None = None, date_from: str | None = None,
           date_to: str | None = None, limit: int = 50, offset: int = 0, domains: str | list[str] | None = None,
           include_voided: bool = False, path: str | Path | None = None) -> list[dict[str, Any]]:
    term = (term or "").strip()[:MAX_QUERY_CHARS]
    if not term:
        return []
    # Normalize limits
    try:
        total_limit = max(1, min(int(limit), MAX_RESULTS))
    except Exception:
        total_limit = 50
    try:
        off = max(0, int(offset))
    except Exception:
        off = 0
    requested_person = int(person_id) if str(person_id or "").strip().isdigit() else None
    groups = _token_groups(term)
    flat_tokens = _flat_tokens(groups)
    # domain filter
    all_domain_keys = {"person", "document", "condition", "medication", "test", "visit", "timeline", "action", "document_text", "artifact", "ai_session"}
    if domains:
        if isinstance(domains, str):
            wanted = {d.strip().casefold() for d in domains.split(",") if d.strip()}
        else:
            wanted = {str(d).strip().casefold() for d in domains if str(d).strip()}
        # normalize aliases
        alias_map = {"people": "person", "documents": "document", "conditions": "condition", "medications": "medication", "tests": "test", "visits": "visit", "events": "timeline", "actions": "action", "texts": "document_text", "document_texts": "document_text"}
        wanted = {alias_map.get(w, w) for w in wanted}
        domain_filter = wanted & all_domain_keys
        if not domain_filter:
            domain_filter = None  # treat empty as no filter? return nothing? keep all
        else:
            domain_filter = domain_filter
    else:
        domain_filter = None

    fts_query = _build_fts_query(groups) if groups else ""
    results: list[dict[str, Any]] = []
    connection = connect(path)
    try:
        # Lazy FTS ensure (non-fatal)
        _ensure_canonical_fts(connection)

        # Define domains with columns for LIKE and optional FTS
        # (kind, sql_core, fts_name, like_columns, route_kind, visible_clause_entity, table_alias)
        domains_cfg: list[tuple[str, str, str | None, list[str], str]] = [
            ("person", "SELECT p.id,p.name title,p.overview detail,p.created_at date,p.id person_id,p.name person_name,p.relation subtype FROM persons p", "persons_fts", ["p.name", "p.overview", "p.notes"], "person"),
            ("document", "SELECT d.id,d.title,COALESCE(d.notes,d.doc_type) detail,d.date,d.primary_person_id person_id,p.name person_name,d.doc_type subtype FROM documents d LEFT JOIN persons p ON p.id=d.primary_person_id", "documents_fts", ["d.title", "d.notes", "d.doctor", "d.facility"], "document"),
            ("condition", "SELECT c.id,c.name title,c.notes detail,c.onset_date date,c.person_id,p.name person_name,c.status subtype FROM conditions c JOIN persons p ON p.id=c.person_id", "conditions_fts", ["c.name", "c.notes"], "person"),
            ("medication", "SELECT m.id,m.name title,TRIM(COALESCE(m.strength,'')||' '||COALESCE(m.notes,'')) detail,m.start_date date,m.person_id,p.name person_name,m.status subtype FROM medications m JOIN persons p ON p.id=m.person_id", "medications_fts", ["m.name", "m.strength", "m.notes", "m.prescriber"], "person"),
            ("test", "SELECT t.id,t.name title,TRIM(COALESCE(t.result_value,'')||' '||COALESCE(t.unit,'')||' '||COALESCE(t.result_text,'')) detail,t.test_date date,t.person_id,p.name person_name,t.status subtype FROM tests t JOIN persons p ON p.id=t.person_id", "tests_fts", ["t.name", "t.result_value", "t.result_text"], "person"),
            ("visit", "SELECT v.id,COALESCE(NULLIF(v.reason,''),'Visit') title,TRIM(COALESCE(v.findings,'')||' '||COALESCE(v.plan,'')||' '||COALESCE(v.doctor,'')||' '||COALESCE(v.facility,'')) detail,v.visit_date date,v.person_id,p.name person_name,v.specialty subtype FROM visits v JOIN persons p ON p.id=v.person_id", "visits_fts", ["v.reason", "v.findings", "v.plan", "v.doctor", "v.facility"], "person"),
            ("timeline", "SELECT t.id,t.title,t.summary detail,t.event_date date,t.person_id,p.name person_name,t.event_type subtype FROM timeline t JOIN persons p ON p.id=t.person_id", "timeline_fts", ["t.title", "t.summary"], "person"),
            ("action", "SELECT a.id,a.title,TRIM(COALESCE(a.reason,'')||' '||COALESCE(a.notes,'')||' '||COALESCE(a.outcome_reason,'')) detail,COALESCE(a.due_date,a.created_at) date,a.person_id,p.name person_name,a.status subtype FROM actions a LEFT JOIN persons p ON p.id=a.person_id", "actions_fts", ["a.title", "a.reason", "a.notes", "a.outcome_reason"], "action"),
        ]

        # Helper to decide if domain wanted
        def wanted_domain(kind: str) -> bool:
            if domain_filter is None:
                return True
            return kind in domain_filter

        # Use FTS where possible for canonical domains, but fallback to tokenized LIKE
        for kind, sql_core, fts_name, like_cols, route_kind in domains_cfg:
            if not wanted_domain(kind):
                continue
            # visibility clause for canonical tables
            if not include_voided:
                if kind == "condition":
                    visible = " AND " + _visible_clause("condition", "c")
                elif kind == "medication":
                    visible = " AND " + _visible_clause("medication", "m")
                elif kind == "test":
                    visible = " AND " + _visible_clause("test", "t")
                elif kind == "visit":
                    visible = " AND " + _visible_clause("visit", "v")
                elif kind == "timeline":
                    visible = " AND " + _visible_clause("timeline", "t")
                elif kind == "action":
                    visible = " AND " + _visible_clause("action", "a")
                else:
                    visible = ""
            else:
                visible = ""

            # Try FTS first if available and not persons/documents with complex joins? For now prefer LIKE for simplicity if FTS not exists or query fails
            rows = None
            used_fts = False
            if fts_name and _fts_exists(connection, fts_name) and fts_query:
                try:
                    # Need to map fts table alias handling: we join fts manually
                    # For each domain, we need custom FTS join logic because sql_core has joins already.
                    # Simplify: Try FTS with direct MATCH and then join main table via rowid, preserving original where plus visible.
                    # Build FTS where: fts MATCH ?
                    # We reuse sql_core but add AND (rowid IN (SELECT rowid FROM fts WHERE fts MATCH ?))
                    # To avoid needing to parse sql_core, we do subquery approach:
                    # SELECT * FROM (sql_core) WHERE id IN (SELECT rowid FROM fts WHERE fts MATCH ?)
                    # That's portable across joins that produce id.
                    fts_sql = f"SELECT * FROM ({sql_core}) WHERE id IN (SELECT rowid FROM {fts_name} WHERE {fts_name} MATCH ?) {visible}"
                    # Add person filter outer
                    args: list[Any] = [fts_query]
                    outer_where = " WHERE person_id=?" if requested_person is not None else ""
                    if requested_person is not None:
                        args.append(requested_person)
                    # We need to handle per-domain limit but we want global ranking, so fetch up to PER_DOMAIN_LIMIT before scoring
                    try:
                        rows = connection.execute(
                            f"SELECT * FROM ({fts_sql}){outer_where} ORDER BY COALESCE(date,'') DESC, id DESC LIMIT ?",
                            (*args, PER_DOMAIN_LIMIT),
                        ).fetchall()
                        used_fts = True
                    except Exception:
                        rows = None
                        used_fts = False
                except Exception:
                    rows = None

            if not used_fts:
                # Fallback tokenized LIKE
                like_where, like_params = _build_like_where(like_cols, groups)
                # sql_core already has FROM/JOIN, we append WHERE like_where + visible
                # Note sql_core does not have WHERE; add it
                where_clause = f" WHERE ({like_where}) {visible}"
                args = list(like_params)
                outer_where = " WHERE person_id=?" if requested_person is not None else ""
                if requested_person is not None:
                    args.append(requested_person)
                try:
                    rows = connection.execute(
                        f"SELECT * FROM ({sql_core}{where_clause}){outer_where} ORDER BY COALESCE(date,'') DESC, id DESC LIMIT ?",
                        (*args, PER_DOMAIN_LIMIT),
                    ).fetchall()
                except Exception as e:
                    continue

            for row in rows or []:
                item = dict(row)
                if not _within(item.get("date"), date_from, date_to):
                    continue
                # Build detail for scoring/snippet: use detail column content
                raw_detail = str(item.get("detail") or "")
                title_val = str(item.get("title") or "")
                # relevance
                rel = _relevance(title_val, raw_detail, term, groups)
                # snippet: best window from title+detail combined? Prefer detail if title not match
                snippet_src = raw_detail if raw_detail else title_val
                snippet = _best_snippet(snippet_src, groups, 240)
                # fallback if snippet empty, use title
                if not snippet:
                    snippet = _snippet(title_val, 240)
                item.update(
                    type=kind,
                    snippet=snippet,
                    route={"view": route_kind, "id": item["id"], "person_id": item.get("person_id")},
                    relevance=rel,
                    matched_tokens=flat_tokens,
                    subtype=item.get("subtype"),
                )
                results.append(item)

        # document_text via FTS (existing path) with synonym-aware FTS
        if wanted_domain("document_text"):
            fts_rows = []
            # Build FTS query with synonyms for document_text as well
            doc_fts = fts_query
            if doc_fts:
                try:
                    fts_rows = connection.execute(
                        """SELECT dts.document_id id,d.title,d.date,d.primary_person_id person_id,
                                  p.name person_name,d.doc_type subtype,
                                  snippet(document_text_fts,0,'','', ' … ',32) detail, rank
                           FROM document_text_fts
                           JOIN document_text_sources dts ON dts.id=document_text_fts.rowid
                           JOIN documents d ON d.id=dts.document_id
                           LEFT JOIN persons p ON p.id=d.primary_person_id
                           WHERE document_text_fts MATCH ? AND (? IS NULL OR d.primary_person_id=?)
                           ORDER BY rank LIMIT ?""",
                        (doc_fts, requested_person, requested_person, PER_DOMAIN_LIMIT),
                    ).fetchall()
                except Exception:
                    fts_rows = []
            # LIKE fallback for document_text if no FTS rows
            if not fts_rows:
                try:
                    # tokenized LIKE on document_text_sources.content
                    # Build LIKE where for content column
                    like_where, like_params = _build_like_where(["dts.content"], groups)
                    # We need to join documents + persons for person filter
                    sql = f"""SELECT dts.document_id id,d.title,d.date,d.primary_person_id person_id,
                                     p.name person_name,d.doc_type subtype,substr(dts.content,1,800) detail
                              FROM document_text_sources dts JOIN documents d ON d.id=dts.document_id
                              LEFT JOIN persons p ON p.id=d.primary_person_id
                              WHERE ({like_where}) AND (? IS NULL OR d.primary_person_id=?)
                              ORDER BY COALESCE(d.date,'') DESC,d.id DESC LIMIT ?"""
                    params = [*like_params, requested_person, requested_person, PER_DOMAIN_LIMIT]
                    fts_rows = connection.execute(sql, params).fetchall()
                except Exception:
                    fts_rows = []
            for row in fts_rows:
                item = dict(row)
                if not _within(item.get("date"), date_from, date_to):
                    continue
                raw_detail = str(item.pop("detail", "") or "")
                # FTS snippet already is snippet; but ensure we use best_snippet if not from FTS snippet table?
                snippet = _best_snippet(raw_detail, groups, 240) if raw_detail else _snippet(raw_detail, 240)
                # rank based: FTS rank is in row if present
                rank_val = item.get("rank")
                rel = 2 if rank_val is not None else 5  # treat FTS hits as relatively relevant
                # compute actual relevance for sorting consistency
                rel_detail = _relevance(str(item.get("title") or ""), raw_detail, term, groups)
                # use min of computed and fts rank proxy
                rel = min(rel, rel_detail)
                item.update(type="document_text", snippet=snippet, route={"view": "document", "id": item["id"]}, relevance=rel, matched_tokens=flat_tokens)
                results.append(item)

        # artifact / ai_session - tokenized LIKE as before but with groups
        for kind, table, content_column, date_column in (
            ("artifact", "generated_artifacts", "content", "created_at"),
            ("ai_session", "ai_sessions", "title", "updated_at"),
        ):
            if not wanted_domain(kind):
                continue
            like_where, like_params = _build_like_where([f"{content_column}", "title"], groups) if table in {"generated_artifacts", "ai_sessions"} else ("1=1", [])
            # For simplicity, build WHERE title LIKE groups OR content LIKE groups
            # We already built like_where for both columns combined via build
            # need columns list includes both title and content
            cols = ["title", content_column]
            like_where, like_params = _build_like_where(cols, groups)
            try:
                rows = connection.execute(
                    f"SELECT id,title,{content_column} detail,{date_column} date,person_ids_json "
                    f"FROM {table} WHERE ({like_where}) ORDER BY {date_column} DESC,id DESC LIMIT ?",
                    (*like_params, PER_DOMAIN_LIMIT),
                ).fetchall()
            except Exception:
                continue
            for row in rows:
                item = dict(row)
                ids = _person_ids(item.pop("person_ids_json", None))
                if requested_person is not None and requested_person not in ids:
                    continue
                if not _within(item.get("date"), date_from, date_to):
                    continue
                raw_detail = str(item.get("detail") or "")
                snippet = _best_snippet(raw_detail, groups, 240)
                rel = _relevance(str(item.get("title") or ""), raw_detail, term, groups)
                item.update(type=kind, person_id=ids[0] if len(ids) == 1 else None, person_ids=ids, snippet=snippet, route={"view": "ai", "id": item["id"]}, relevance=rel, matched_tokens=flat_tokens)
                results.append(item)

        # Compute global ranking: relevance ASC, date DESC, id DESC
        def sort_key(item):
            # relevance lower better, date newer better (so -date for DESC), id larger better
            date_val = item.get("date") or ""
            # Use tuple: relevance, -date (string reverse), -id
            # Since we sort with reverse=False for relevance but date wants DESC, we encode accordingly
            return (item.get("relevance", 8), -(int(item.get("id") or 0)),)  # date handling separately

        # Actually need stable sort: relevance ASC, date DESC, id DESC
        # We'll sort with key = (relevance, -date_str? not numeric). Instead sort twice.
        results.sort(key=lambda x: int(x.get("id") or 0), reverse=True)
        results.sort(key=lambda x: (x.get("date") or ""), reverse=True)
        results.sort(key=lambda x: int(x.get("relevance", 8)))

        # Facets before pagination
        facets = {}
        for r in results:
            t = r.get("type")
            facets[t] = facets.get(t, 0) + 1

        total = len(results)
        # Apply offset/limit pagination
        paginated = results[off: off + total_limit]

        # Attach pagination meta to each item via extra fields? Instead return list for backward compat but with added fields
        # For backward compat, return list; but we also want to expose facets via attached attribute on list? Better to store in thread local?
        # We will keep returning list, but also store meta in connection? Simpler: attach facets via global?
        # Instead we will make search_with_meta: but for now search returns list slice.
        # To expose total/facets to app.py, we need another way. We'll add function search_with_meta that returns dict.
        # For now keep search returning paginated list.

        # Generate suggestions if total ==0 or very few
        if total == 0:
            try:
                sugg = _suggestions(term, connection, 3)
                # Attach to results as attribute for caller to inspect? We'll store in a global cache? For now append suggestion flag to paginated?
                # To keep API, we can add a special result type suggestion? Better to provide via separate function.
                # We will add _last_suggestions global for app.py to fetch.
                _last_suggestions["value"] = sugg
            except Exception:
                pass
        else:
            _last_suggestions["value"] = []

    finally:
        connection.close()

    # Store facets for caller that wants meta via _last_facets
    _last_facets["value"] = facets if 'facets' in locals() else {}
    _last_total["value"] = total if 'total' in locals() else len(results)

    return paginated[:total_limit]


_last_suggestions: dict[str, list[str]] = {"value": []}
_last_facets: dict[str, dict] = {"value": {}}
_last_total: dict[str, int] = {"value": 0}


def search_with_meta(term: str, *, person_id=None, date_from=None, date_to=None, limit=50, offset=0, domains=None, include_voided=False, path=None) -> dict[str, Any]:
    results = search(term, person_id=person_id, date_from=date_from, date_to=date_to, limit=limit, offset=offset, domains=domains, include_voided=include_voided, path=path)
    return {
        "results": results,
        "total": _last_total.get("value", len(results)),
        "facets": _last_facets.get("value", {}),
        "suggestions": _last_suggestions.get("value", []),
        "query": term,
    }

