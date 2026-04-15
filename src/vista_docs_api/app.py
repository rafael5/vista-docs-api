"""FastAPI read-only server over vista-docs frontmatter.db.

Endpoints:
  GET /stats                   overall corpus statistics
  GET /packages                list app_codes with latest-doc counts
  GET /packages/{code}         package detail + its latest docs
  GET /docs/{id}               single doc: frontmatter + body + sections + refs
  GET /search                  hybrid: FTS5 over doc_sections_fts
  GET /files/{n}               docs referencing FileMan file N
  GET /keys/{k}                docs referencing security key K
  GET /routines/{name}         docs referencing M routine NAME
  GET /globals/{name}          docs referencing VistA global NAME
  GET /codes/{system}/{code}   docs referencing terminology code
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse

from .db import DEFAULT_DB, connect, rows_to_dicts

log = logging.getLogger(__name__)

MDI = Path("/home/rafael/data/vista-docs/md-img")

app = FastAPI(
    title="vista-docs API",
    description="Read-only semantic index over the VDL md-img corpus.",
    version="0.1.0",
)


def _require_doc(con, doc_id: int) -> dict:
    row = con.execute("SELECT * FROM v_doc_enriched WHERE doc_id=?", (doc_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"doc_id {doc_id} not found")
    return dict(row)


# ------------------------------- /stats ---------------------------------
@app.get("/stats")
def stats() -> dict[str, Any]:
    con = connect()
    totals = con.execute("""
        SELECT
          (SELECT COUNT(*) FROM documents)           AS n_docs,
          (SELECT COUNT(*) FROM documents WHERE is_latest=1) AS n_latest,
          (SELECT COUNT(DISTINCT app_code) FROM documents)   AS n_apps,
          (SELECT COUNT(*) FROM doc_sections)        AS n_sections,
          (SELECT COUNT(DISTINCT file_number) FROM doc_file_refs)     AS n_files,
          (SELECT COUNT(DISTINCT security_key) FROM doc_security_keys) AS n_keys,
          (SELECT COUNT(DISTINCT routine) FROM doc_routines) AS n_routines,
          (SELECT COUNT(DISTINCT global_name) FROM doc_globals) AS n_globals,
          (SELECT COUNT(DISTINCT option_name) FROM doc_options) AS n_options,
          (SELECT COUNT(DISTINCT rpc_name) FROM doc_rpcs)    AS n_rpcs,
          (SELECT COUNT(DISTINCT code) FROM doc_codes)       AS n_codes,
          (SELECT AVG(quality_score) FROM documents) AS avg_quality
    """).fetchone()
    return {"db_path": str(DEFAULT_DB), **dict(totals)}


# ------------------------------- /packages ------------------------------
@app.get("/packages")
def packages() -> list[dict]:
    con = connect()
    rows = con.execute("""
        SELECT app_code, app_name, section,
               n_latest_docs, total_words, ROUND(avg_quality,1) AS avg_quality
          FROM v_app_latest
         ORDER BY app_code
    """).fetchall()
    return rows_to_dicts(rows)


@app.get("/packages/{code}")
def package_detail(code: str) -> dict:
    con = connect()
    header = con.execute("""
        SELECT app_code, app_name, section, n_latest_docs, avg_quality
          FROM v_app_latest WHERE app_code=?
    """, (code,)).fetchone()
    if header is None:
        raise HTTPException(404, f"package {code} not found")
    latest = con.execute("""
        SELECT doc_id, title, doc_type, doc_layer, patch_id, patch_num_int,
               word_count, quality_score, pub_date, rel_path
          FROM v_group_latest
         WHERE app_code=?
         ORDER BY quality_score DESC, title
    """, (code,)).fetchall()
    file_refs = con.execute("""
        SELECT f.file_number, COUNT(DISTINCT f.doc_id) n_docs
          FROM doc_file_refs f JOIN documents d USING(doc_id)
         WHERE d.app_code=?
         GROUP BY f.file_number ORDER BY n_docs DESC LIMIT 25
    """, (code,)).fetchall()
    return {
        **dict(header),
        "latest_docs": rows_to_dicts(latest),
        "top_file_refs": rows_to_dicts(file_refs),
    }


# ------------------------------- /docs/{id} -----------------------------
@app.get("/docs/{doc_id}")
def doc_detail(doc_id: int, include_body: bool = True) -> dict:
    con = connect()
    doc = _require_doc(con, doc_id)
    sections = con.execute("""
        SELECT section_id, parent_section_id, level, seq, heading, anchor, word_count
          FROM doc_sections WHERE doc_id=? ORDER BY seq
    """, (doc_id,)).fetchall()
    files = con.execute("SELECT file_number FROM doc_file_refs WHERE doc_id=? ORDER BY file_number",
                         (doc_id,)).fetchall()
    keys = con.execute("SELECT security_key FROM doc_security_keys WHERE doc_id=? ORDER BY 1",
                         (doc_id,)).fetchall()
    routines = con.execute("SELECT DISTINCT routine FROM doc_routines WHERE doc_id=? ORDER BY 1",
                           (doc_id,)).fetchall()
    globals_ = con.execute("SELECT global_name FROM doc_globals WHERE doc_id=? ORDER BY 1",
                            (doc_id,)).fetchall()
    options = con.execute("SELECT option_name FROM doc_options WHERE doc_id=? ORDER BY 1",
                           (doc_id,)).fetchall()
    rpcs = con.execute("SELECT rpc_name FROM doc_rpcs WHERE doc_id=? ORDER BY 1",
                        (doc_id,)).fetchall()
    codes = con.execute("SELECT system, code FROM doc_codes WHERE doc_id=? ORDER BY 1,2",
                         (doc_id,)).fetchall()
    body = None
    if include_body:
        try:
            body = (MDI / doc["rel_path"]).read_text(encoding="utf-8")
        except OSError as e:
            log.warning("body read failed for %s: %s", doc["rel_path"], e)
    return {
        **doc,
        "sections": rows_to_dicts(sections),
        "files": [r["file_number"] for r in files],
        "keys": [r["security_key"] for r in keys],
        "routines": [r["routine"] for r in routines],
        "globals": [r["global_name"] for r in globals_],
        "options": [r["option_name"] for r in options],
        "rpcs": [r["rpc_name"] for r in rpcs],
        "codes": [{"system": r["system"], "code": r["code"]} for r in codes],
        "body": body,
    }


# ------------------------------- /search --------------------------------
@app.get("/search")
def search(
    q: str = Query(..., min_length=2),
    pkg: str | None = None,
    mode: str = Query("body", pattern="^(body|heading|both)$"),
    limit: int = Query(25, ge=1, le=200),
) -> dict:
    # Build the FTS MATCH string based on mode
    if mode == "heading":
        match_expr = f'heading:({q})'
    elif mode == "body":
        match_expr = f'body:({q})'
    else:
        match_expr = q
    sql = """
        SELECT d.app_code, d.title, d.doc_id, d.is_latest, d.quality_score,
               s.section_id, s.heading,
               snippet(doc_sections_fts, 1, '[[', ']]', ' … ', 14) AS snippet,
               rank
          FROM doc_sections_fts
          JOIN doc_sections s ON s.section_id = doc_sections_fts.rowid
          JOIN documents   d ON d.doc_id = s.doc_id
         WHERE doc_sections_fts MATCH ?
    """
    params: list[Any] = [match_expr]
    if pkg:
        sql += " AND d.app_code = ?"
        params.append(pkg)
    sql += " ORDER BY rank LIMIT ?"
    params.append(limit)
    con = connect()
    try:
        rows = con.execute(sql, params).fetchall()
    except Exception as e:
        raise HTTPException(400, f"FTS query error: {e}") from e
    return {"query": q, "mode": mode, "pkg": pkg, "count": len(rows),
            "results": rows_to_dicts(rows)}


# --- coverage endpoints: which docs reference <entity> --------------------
def _coverage(sql: str, *params) -> list[dict]:
    con = connect()
    rows = con.execute(sql, params).fetchall()
    return rows_to_dicts(rows)


@app.get("/files/{n}")
def coverage_file(n: str) -> dict:
    rows = _coverage("""
        SELECT DISTINCT d.doc_id, d.app_code, d.title, d.is_latest,
               d.quality_score, d.rel_path
          FROM doc_file_refs f JOIN documents d USING(doc_id)
         WHERE f.file_number=? ORDER BY d.quality_score DESC
    """, n)
    return {"file_number": n, "n_docs": len(rows), "docs": rows}


@app.get("/keys/{k}")
def coverage_key(k: str) -> dict:
    rows = _coverage("""
        SELECT DISTINCT d.doc_id, d.app_code, d.title, d.is_latest,
               d.quality_score, d.rel_path
          FROM doc_security_keys sk JOIN documents d USING(doc_id)
         WHERE sk.security_key=? ORDER BY d.quality_score DESC
    """, k)
    return {"security_key": k, "n_docs": len(rows), "docs": rows}


@app.get("/routines/{name}")
def coverage_routine(name: str) -> dict:
    rows = _coverage("""
        SELECT DISTINCT d.doc_id, d.app_code, d.title, d.is_latest,
               d.quality_score, r.tag, r.full_ref
          FROM doc_routines r JOIN documents d USING(doc_id)
         WHERE r.routine=? ORDER BY d.quality_score DESC
    """, name)
    return {"routine": name, "n_docs": len({r['doc_id'] for r in rows}),
            "docs": rows}


@app.get("/globals/{name}")
def coverage_global(name: str) -> dict:
    rows = _coverage("""
        SELECT DISTINCT d.doc_id, d.app_code, d.title, d.is_latest,
               d.quality_score, d.rel_path
          FROM doc_globals g JOIN documents d USING(doc_id)
         WHERE g.global_name=? ORDER BY d.quality_score DESC
    """, name)
    return {"global": name, "n_docs": len(rows), "docs": rows}


@app.get("/codes/{system}/{code}")
def coverage_code(system: str, code: str) -> dict:
    rows = _coverage("""
        SELECT DISTINCT d.doc_id, d.app_code, d.title, d.is_latest,
               d.quality_score, d.rel_path
          FROM doc_codes c JOIN documents d USING(doc_id)
         WHERE c.system=? AND c.code=? ORDER BY d.quality_score DESC
    """, system.upper(), code)
    return {"system": system.upper(), "code": code, "n_docs": len(rows),
            "docs": rows}


# ------------------------------- /health --------------------------------
@app.get("/health")
def health() -> JSONResponse:
    try:
        con = connect()
        con.execute("SELECT 1").fetchone()
        return JSONResponse({"status": "ok", "db": str(DEFAULT_DB)})
    except Exception as e:  # pragma: no cover
        return JSONResponse({"status": "error", "error": str(e)}, status_code=503)
