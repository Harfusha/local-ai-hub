"""Bounded explicit retrieval over a manually populated structural E5 shadow."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import sqlite3
import struct
from typing import Any, TypeGuard

from . import embedding_contracts, reranker_contracts
from .cache import stable_hash
from .rag_structural_index import _MAX_BYTES, _embedding_text, _encode, _read_source, _sha, _verify_encoder
from .rag_structural_spans import STRUCTURAL_CONTEXT_PROTOCOL
from .rag_structural_store import _validate_shadow_identity
from .sqlite_support import connect_sqlite

_MAX_ROWS = 4096
# One existing BGE admitted rerank: at most 4 windows per candidate and 64 total.
_RERANK_CANDIDATES = 16


@dataclass(frozen=True)
class _Candidate:
    path: str
    chunk_no: int
    raw: str
    context: str
    source_sha: str
    raw_sha: str
    start_char: int
    end_char: int
    start_byte: int
    end_byte: int
    vector: tuple[float, ...]

    @property
    def retrieval_text(self) -> str:
        return self.context + self.raw


def _digest(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _relative(value: object) -> TypeGuard[str]:
    return (isinstance(value, str) and bool(value) and "\\" not in value and ":" not in value
            and not any(ord(char) < 32 for char in value)
            and not any(part in {"", ".", ".."} for part in value.split("/")))


def _vector(blob: Any, dimension: int) -> tuple[float, ...]:
    try:
        if isinstance(blob, (bytes, memoryview)) and len(blob) == dimension * 4:
            vector = struct.unpack(f"={dimension}f", blob)
        elif isinstance(blob, str):
            values = json.loads(blob)
            if not isinstance(values, list) or any(type(v) not in (int,float) for v in values):
                raise ValueError("invalid vector values")
            vector = tuple(float(v) for v in values)
        else:
            raise ValueError("invalid vector storage")
        if (len(vector) != dimension or not all(math.isfinite(v) for v in vector)
                or not math.isclose(math.fsum(v*v for v in vector), 1.0, rel_tol=0.01)):
            raise ValueError("invalid vector norm or dimension")
        return vector
    except (ValueError, TypeError, OverflowError, struct.error) as error:
        raise RuntimeError("shadow vector integrity differs") from error


def _publication(con: Any, workspace: str) -> tuple[int, str, str | None]:
    scope = stable_hash({"workspace": workspace})
    keys = ("workspace_index_generation:" + scope, "workspace_publication:" + scope,
            "structural_embedding_space:" + scope)
    values = dict(con.execute("SELECT key,value FROM rag_meta WHERE key IN (?,?,?)", keys))
    try:
        generation = int(values[keys[0]])
        publication = values[keys[1]]
        space = values.get(keys[2])
        if (generation <= 0 or not isinstance(publication,str)
                or re.fullmatch(rf"{generation}:[a-f0-9]{{32}}", publication) is None
                or (space is not None and not _digest(space))):
            raise ValueError("invalid metadata")
        return generation, publication, space
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError("shadow publication unavailable or invalid") from error


def _bounded(con: sqlite3.Connection, sql: str, workspace: str) -> list[tuple[Any, ...]]:
    rows = con.execute(sql, (workspace, _MAX_ROWS + 1)).fetchall()
    if len(rows) > _MAX_ROWS:
        raise RuntimeError("bounded manual shadow row limit exceeded; no partial ranking")
    return rows


def _snapshot(store: Any, root: Path, workspace: str) -> tuple[tuple[int, str, str | None], list[_Candidate]]:
    identity = store._storage_variant_identity
    with closing(connect_sqlite(store.db_path, read_only=True, wal=False)) as con:
        con.execute("BEGIN")
        _validate_shadow_identity(con, store.identity_json, store.index_fingerprint)
        publication = _publication(con, workspace)
        space = publication[2]
        files = _bounded(con, "SELECT path,size,content_hash,source_hash,route_id,chunk_count FROM files "
                             "WHERE workspace=? ORDER BY path LIMIT ?", workspace)
        owners = _bounded(con, "SELECT root,path FROM project_file_owners WHERE workspace=? ORDER BY path LIMIT ?", workspace)
        chunks = _bounded(con, """SELECT c.path,c.chunk_no,c.content_hash,c.text,c.embedding,c.embedding_space,
                                  s.protocol,s.source_sha256,s.start_char,s.end_char,s.start_byte,s.end_byte,
                                  s.raw_sha256,s.context,s.context_sha256,s.retrieval_sha256,cas.chunk_text,cas.embedding_blob
                                  FROM chunks c LEFT JOIN rag_structural_spans s
                                    ON s.workspace=c.workspace AND s.path=c.path AND s.chunk_no=c.chunk_no
                                  LEFT JOIN files f ON f.workspace=c.workspace AND f.path=c.path
                                  LEFT JOIN content_rag_chunks cas ON cas.content_hash=f.content_hash
                                    AND cas.embedding_space=c.embedding_space AND cas.chunk_index=c.chunk_no
                                  WHERE c.workspace=? ORDER BY c.path,c.chunk_no LIMIT ?""", workspace)
        side_count = con.execute("SELECT COUNT(*) FROM (SELECT 1 FROM rag_structural_spans WHERE workspace=? LIMIT ?)",
                                 (workspace,_MAX_ROWS+1)).fetchone()[0]
        if side_count!=len(chunks) or (chunks and space is None):
            raise RuntimeError("shadow structural metadata/space incomplete")
        if not files or owners != [(str(root), row[0]) for row in files]:
            raise RuntimeError("shadow recorded file/root ownership differs")
    grouped: dict[str, list[tuple[Any, ...]]] = {row[0]: [] for row in files}
    for chunk in chunks:
        if chunk[0] not in grouped:
            raise RuntimeError("shadow chunk missing recorded original file")
        grouped[chunk[0]].append(chunk)
    candidates = []
    for path, size, file_hash, source_sha, route, count in files:
        rows = grouped[path]
        if (not _relative(path) or type(size) is not int or not 0 <= size <= _MAX_BYTES
                or not _digest(source_sha) or not _digest(file_hash) or route!=STRUCTURAL_CONTEXT_PROTOCOL
                or type(count) is not int or count!=len(rows)):
            raise RuntimeError("shadow recorded file metadata differs")
        raw_parts = []
        input_shas = []
        char_end = byte_end = 0
        for expected, chunk in enumerate(rows):
            (_, number, chunk_hash, raw, vector, chunk_space, protocol, span_source,
             start_char, end_char, start_byte, end_byte, raw_sha, context, context_sha, retrieval_sha,
             cas_text, cas_vector) = chunk
            if (type(number) is not int or number!=expected or not isinstance(raw,str)
                    or not 0 < len(raw) <= 4500 or "\x00" in raw or not isinstance(context,str)
                    or any(type(v) is not int for v in (start_char,end_char,start_byte,end_byte))
                    or start_char!=char_end or start_byte!=byte_end
                    or end_char-start_char!=len(raw)
                    or protocol!=STRUCTURAL_CONTEXT_PROTOCOL or span_source!=source_sha or chunk_space!=space):
                raise RuntimeError("shadow raw span identity or offsets differ")
            raw_bytes = raw.encode("utf-8")
            retrieval = context+raw
            normalized = _embedding_text(retrieval)
            input_sha = _sha(("passage: "+normalized).encode("utf-8"))
            if (end_byte-start_byte!=len(raw_bytes) or _sha(raw_bytes)!=raw_sha
                    or _sha(context.encode("utf-8"))!=context_sha or _sha(retrieval.encode("utf-8"))!=retrieval_sha
                    or chunk_hash!=stable_hash({"protocol":STRUCTURAL_CONTEXT_PROTOCOL,"file":file_hash,
                                               "embedding_input_sha256":input_sha,"chunk":number})
                    or cas_text!=normalized or cas_vector!=vector):
                raise RuntimeError("shadow raw/context/CAS integrity differs")
            raw_parts.append(raw_bytes)
            input_shas.append(input_sha)
            char_end,byte_end=end_char,end_byte
            candidates.append(_Candidate(path,number,raw,context,source_sha,raw_sha,start_char,end_char,
                                         start_byte,end_byte,_vector(vector,identity["dimension"])))
        actual_hash=stable_hash({"protocol":STRUCTURAL_CONTEXT_PROTOCOL,"identity":identity,"path":path,
                                 "source_sha256":source_sha,"embedding_inputs":input_shas})
        if byte_end!=size or _sha(b"".join(raw_parts))!=source_sha or actual_hash!=file_hash:
            raise RuntimeError("shadow file bytes or input identity differs")
    return publication,candidates


def _cosine(left: tuple[float,...],right: tuple[float,...]) -> float:
    return math.fsum(a*b for a,b in zip(left,right))/(math.sqrt(math.fsum(a*a for a in left))*math.sqrt(math.fsum(b*b for b in right)))


def _reranker_route(store: Any, reranker: Any) -> tuple[str,str]:
    _verify_encoder(store,reranker)  # Same isolated config and cache contract.
    models=reranker.config["models"]
    backend=str(models.get("reranker_backend","")).casefold()
    device=str(models.get("reranker_device","")).casefold()
    if (models.get("reranker")!=reranker_contracts.BGE_RERANKER
            or models.get("reranker_revision")!=reranker_contracts.BGE_REVISION
            or getattr(reranker,"model_name",None)!=reranker_contracts.BGE_RERANKER
            or backend not in {"torch","openvino","onnx-cpu","onnx-cuda","onnx-directml"}
            or not re.fullmatch(r"cpu|cuda(?::[0-9]+)?|(?:gpu|npu)(?:\.[0-9]+)?",device)
            or getattr(reranker,"max_length",None)!=512):
        raise ValueError("exact stock BGE shadow reranker route/512 cap required")
    return backend,device


def _raw_window(candidate: _Candidate, window: Any) -> tuple[dict[str,Any] | None,bool]:
    if not isinstance(window,dict):
        raise RuntimeError("shadow rerank window unavailable")
    start,end=window.get("start_char"),window.get("end_char")
    if (type(start) is not int or type(end) is not int or not 0<=start<end<=len(candidate.retrieval_text)
            or window.get("coordinate_space")!="stored_candidate_text"
            or window.get("protocol")!=reranker_contracts.WINDOW_PROTOCOL):
        raise RuntimeError("shadow rerank window coordinates invalid")
    context_len=len(candidate.context)
    if end<=context_len:
        return None,True
    raw_start=max(0,start-context_len)
    raw_end=end-context_len
    return {"text":candidate.raw[raw_start:raw_end],
            "start_char":candidate.start_char+raw_start,"end_char":candidate.start_char+raw_end,
            "start_byte":candidate.start_byte+len(candidate.raw[:raw_start].encode("utf-8")),
            "end_byte":candidate.start_byte+len(candidate.raw[:raw_end].encode("utf-8")),
            "coordinate_space":"original_source","protocol":reranker_contracts.WINDOW_PROTOCOL},False


def search_manual_workspace(store: Any, root: Path | str, query: str, *, embedding_model: Any,
                            reranker: Any=None, top_k: int=8) -> dict[str,Any]:
    """Exact bounded semantic ranking with optional stock BGE window rerank."""
    if (not isinstance(query,str) or not query.strip() or "\x00" in query
            or type(top_k) is not int or not 1<=top_k<=_RERANK_CANDIDATES):
        raise ValueError("valid nonempty query and top_k 1–16 required")
    canonical=Path(root).resolve(strict=True)
    workspace=store.workspace_id(str(canonical))
    _verify_encoder(store,embedding_model)
    route=_reranker_route(store,reranker) if reranker is not None else None
    publication,candidates=_snapshot(store,canonical,workspace)
    normalized=_embedding_text(query)
    tokenizer=embedding_contracts.local_e5_tokenizer()
    if len(tokenizer.encode("query: "+normalized,add_special_tokens=True,truncation=False))>store._storage_variant_identity["max_seq_length"]:
        raise ValueError("query token budget exceeded; not truncated")
    results=[]
    if candidates:
        space,vectors=_encode(embedding_model,[normalized],store._storage_variant_identity,query=True)
        if space!=publication[2]:
            raise RuntimeError("shadow query embedding space differs from recorded documents")
        query_vector=_vector(vectors[0],store._storage_variant_identity["dimension"])
        ranked=sorted(((candidate,_cosine(candidate.vector,query_vector)) for candidate in candidates),
                      key=lambda pair:(-pair[1],pair[0].path,pair[0].chunk_no))
        selected: list[tuple[_Candidate, float, float | None, dict[str, Any] | None, bool]] = [
            (candidate, score, None, None, False) for candidate, score in ranked[:top_k]
        ]
        if route is not None:
            shortlist=ranked[:_RERANK_CANDIDATES]
            rr=reranker_contracts.windowed_rerank(reranker,query,[c.retrieval_text for c,_ in shortlist],
                                                 top_k=None,priority=3,allow_cpu_fallback=False)
            if (not isinstance(rr,dict) or rr.get("success") is not True
                    or any(rr.get(flag) for flag in ("outcome_unknown","cleanup_unconfirmed","timed_out","cancelled","in_progress"))
                    or rr.get("model")!=reranker_contracts.BGE_RERANKER
                    or str(rr.get("backend","")).casefold()!=route[0] or str(rr.get("device","")).casefold()!=route[1]):
                raise RuntimeError("shadow stock BGE reranking unavailable or observed route differs")
            reranked=rr.get("results")
            if not isinstance(reranked,list) or len(reranked)!=len(shortlist):
                raise RuntimeError("shadow reranking coverage incomplete")
            selected=[]
            seen=set()
            for row in reranked:
                index,score=row.get("index"),row.get("score")
                if (type(index) is not int or not 0<=index<len(shortlist) or index in seen
                        or type(score) not in (int,float) or not math.isfinite(score)):
                    raise RuntimeError("shadow reranking coverage invalid")
                seen.add(index)
                candidate,semantic=shortlist[index]
                window,context_only=_raw_window(candidate,row.get("rerank_window"))
                selected.append((candidate,semantic,float(score),window,context_only))
            selected=selected[:top_k]
        verified={}
        for candidate,semantic,rerank_score,window,context_only in selected:
            if candidate.path not in verified:
                raw,_=_read_source(canonical,canonical.joinpath(*candidate.path.split("/")))
                verified[candidate.path]=(raw,_sha(raw))
            raw,current_sha=verified[candidate.path]
            if current_sha!=candidate.source_sha or raw[candidate.start_byte:candidate.end_byte]!=candidate.raw.encode("utf-8"):
                raise RuntimeError("shadow selected source changed; no stale evidence returned")
            results.append({"path":candidate.path,"chunk_no":candidate.chunk_no,"text":candidate.raw,
                            "source_sha256":candidate.source_sha,"raw_sha256":candidate.raw_sha,
                            "start_char":candidate.start_char,"end_char":candidate.end_char,
                            "start_byte":candidate.start_byte,"end_byte":candidate.end_byte,
                            "source_current_verified":True,"semantic_score":semantic,
                            **({"rerank_score":rerank_score,"rerank_window":window,
                                "rerank_context_only":context_only} if rerank_score is not None else {})})
    with closing(connect_sqlite(store.db_path,read_only=True,wal=False)) as con:
        con.execute("BEGIN")
        if _publication(con,workspace)!=publication:
            raise RuntimeError("shadow publication changed during retrieval; no stale result returned")
    return {"workspace":workspace,"generation":publication[0],"embedding_space":publication[2],
            "coverage":"recorded_manual_shadow","whole_source_current_verified":False,
            "scored_chunks":len(candidates),"query_embedding_verified":bool(candidates),
            "reranked":bool(candidates and reranker is not None),
            "reranked_candidates":min(len(candidates),_RERANK_CANDIDATES) if reranker is not None else 0,
            **({"reranker_identity":{"model":reranker_contracts.BGE_RERANKER,
                                      "revision":reranker_contracts.BGE_REVISION,
                                      "backend":route[0],"device":route[1]}}
               if candidates and route is not None else {}),
            "results":results}


def managed_query(store: Any, query: str, *, lexical_only: bool) -> str:
    if not isinstance(query, str) or not query.strip() or "\x00" in query:
        raise ValueError("nonempty structural query required")
    normalized = _embedding_text(query)
    if not lexical_only:
        tokenizer = embedding_contracts.local_e5_tokenizer()
        if len(tokenizer.encode("query: " + normalized, add_special_tokens=True, truncation=False)) > store._managed_structural_identity["max_seq_length"]:
            raise ValueError("structural query token budget exceeded")
    return normalized


SEMANTIC_VARIANT_PROTOCOL = "structural-natural-question-maxcos-v1"
_QUESTION_START = {
    "cs": frozenset({"jak", "jaký", "jaká", "jaké", "jakou", "jakým", "který", "která", "které", "kterou",
                     "co", "kdo", "kde", "kdy", "proč", "kolik"}),
    "en": frozenset({"how", "what", "which", "who", "where", "when", "why", "is", "are", "does", "do", "can", "could", "would", "should"}),
}


def managed_question_variant(query: str, language: str | None) -> str | None:
    """Alternate only for plain natural-language questions.

    Retain the raw query. A single terminal question mark is the only
    difference; never normalize paths, code/operator punctuation or symbols.
    Missing language may establish variant intent, never a model route label.
    """
    if not isinstance(query, str) or not re.fullmatch(r"[^\W_]+(?:[ \t]+[^\W_]+){2,}\?", query):
        return None
    first = query.split(maxsplit=1)[0].casefold()
    if language is None:
        if sum(first in starts for starts in _QUESTION_START.values()) != 1:
            return None
    elif (not isinstance(language, str)
          or first not in _QUESTION_START.get(language.strip().casefold(), ())):
        # The existing route normalizes case/space, not BCP-47 base locale.
        # Explicit unsupported language must not be reinterpreted.
        return None
    return query[:-1]


def managed_variant_vectors(value: Any, dimension: int) -> list[list[float]] | None:
    """Both vectors must be complete, finite, normalized and same dimension."""
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        return None
    result = []
    try:
        for vector in value:
            if (not isinstance(vector, (tuple, list)) or len(vector) != dimension
                    or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector)):
                return None
            values = [float(v) for v in vector]
            norm = math.sqrt(sum(v * v for v in values))
            if not math.isfinite(norm) or not math.isclose(norm, 1.0, rel_tol=.01):
                return None
            result.append(values)
    except (OverflowError, TypeError, ValueError):
        return None
    return result


def managed_candidates(store: Any, workspace: str, items: list[dict[str, Any]]) -> list[tuple[_Candidate, Path]]:
    """Verify only bounded candidate rows; no whole-index content hash pass."""
    from .rag_structural_index import managed_chunk_hash
    identity = store._managed_structural_identity
    selected = []
    with closing(store._connect()) as con:
        con.execute("BEGIN")
        space = store._stored_workspace_embedding_space(con, workspace)
        for item in items:
            path, number = item.get("path"), item.get("chunk_no")
            if not _relative(path) or type(number) is not int or number < 0:
                raise RuntimeError("invalid managed source occurrence")
            rows = con.execute("""SELECT c.content_hash,c.text,c.embedding,c.embedding_space,
                    f.source_hash,f.size,f.language,f.route_id,f.chunk_count,o.root,
                    s.protocol,s.source_sha256,s.start_char,s.end_char,s.start_byte,s.end_byte,
                    s.raw_sha256,s.context,s.context_sha256,s.retrieval_sha256,cas.chunk_text,cas.embedding_blob
                    FROM chunks c JOIN files f ON f.workspace=c.workspace AND f.path=c.path
                    JOIN project_file_owners o ON o.workspace=c.workspace AND o.path=c.path
                    JOIN rag_structural_spans s ON s.workspace=c.workspace AND s.path=c.path AND s.chunk_no=c.chunk_no
                    JOIN content_rag_chunks cas ON cas.content_hash=f.content_hash AND cas.embedding_space=c.embedding_space AND cas.chunk_index=c.chunk_no
                    WHERE c.workspace=? AND c.path=? AND c.chunk_no=? LIMIT 2""", (workspace,path,number)).fetchall()
            if len(rows) != 1:
                raise RuntimeError("managed evidence missing or ambiguous")
            (chunk_hash,raw,blob,chunk_space,source_sha1,size,language,route,count,root,
             protocol,source_sha,start,end,start_byte,end_byte,raw_sha,context,context_sha,retrieval_sha,cas_text,cas_blob) = rows[0]
            if (not isinstance(raw,str) or not raw or len(raw)>4500 or "\x00" in raw or not isinstance(context,str)
                    or not isinstance(language,str) or not isinstance(route,str) or not isinstance(root,str)
                    or any(type(v) is not int for v in (size,count,start,end,start_byte,end_byte))
                    or not 0 <= start < end or not 0 <= start_byte < end_byte <= size <= _MAX_BYTES
                    or end-start != len(raw) or number >= count or protocol != STRUCTURAL_CONTEXT_PROTOCOL
                    or not _digest(source_sha) or not isinstance(source_sha1,str)
                    or re.fullmatch(r"[a-f0-9]{40}",source_sha1) is None
                    or chunk_hash != item.get("content_hash") or item.get("text",raw) != raw):
                raise RuntimeError("managed recorded evidence differs")
            raw_bytes = raw.encode("utf-8")
            retrieval = context+raw
            norm = _embedding_text(retrieval)
            if (end_byte-start_byte != len(raw_bytes) or _sha(raw_bytes)!=raw_sha
                    or _sha(context.encode("utf-8"))!=context_sha or _sha(retrieval.encode("utf-8"))!=retrieval_sha
                    or chunk_hash!=managed_chunk_hash(identity,path,language,route,_sha(("passage: "+norm).encode("utf-8")))
                    or cas_text!=norm or cas_blob!=blob):
                raise RuntimeError("managed contextual evidence differs")
            # Lexical fallback is allowed for independent valid raw evidence,
            # not for missing/corrupt provenance. Only semantic results require
            # the recorded query space to match this candidate's space.
            if "embedding_score" in item and chunk_space != space:
                raise RuntimeError("managed semantic evidence space differs")
            _vector(blob,identity["dimension"])
            canonical=Path(root)
            if store.workspace_id(root)!=workspace:
                raise RuntimeError("managed workspace owner differs")
            selected.append((_Candidate(path,number,raw,context,source_sha,raw_sha,start,end,start_byte,end_byte,()),canonical))
    return selected


def managed_reranker_route(reranker: Any) -> tuple[str,str] | None:
    models = getattr(reranker, "config", {}).get("models", {})
    backend = str(models.get("reranker_backend", "")).casefold()
    device = str(models.get("reranker_device", "")).casefold()
    if (models.get("reranker") != reranker_contracts.BGE_RERANKER
            or models.get("reranker_revision") != reranker_contracts.BGE_REVISION
            or getattr(reranker,"model_name",None) != reranker_contracts.BGE_RERANKER
            or getattr(reranker,"max_length",None) != 512
            or backend not in {"torch","openvino","onnx-cpu","onnx-cuda","onnx-directml"}
            or not re.fullmatch(r"cpu|cuda(?::[0-9]+)?|(?:gpu|npu)(?:\.[0-9]+)?",device)):
        return None
    return backend,device


def verify_managed_results(store: Any, workspace: str, result: dict[str, Any], generation: int,
                           publication: str | None, *, deadline: float | None = None,
                           cancel_event: Any = None) -> dict[str, Any]:
    """Same exact current raw evidence check for fresh and cached results."""
    from .rag_search_helpers import _search_limit_reached
    items=result.get("results", [])
    if not items:
        return {**result,"whole_source_current_verified":False}
    if publication is None or _search_limit_reached(deadline,cancel_event):
        raise RuntimeError("managed publication unavailable")
    selected=managed_candidates(store,workspace,items)
    # Retain exact rank positions, but read each unique original once and
    # discard its bytes before reading the next file (bounded 200-result page).
    grouped: dict[tuple[Path, str], list[tuple[int, _Candidate]]] = {}
    for index,(candidate,root) in enumerate(selected):
        grouped.setdefault((root,candidate.path),[]).append((index,candidate))
    output: list[dict[str, Any] | None] = [None] * len(items)
    for (root,path),group in grouped.items():
        if _search_limit_reached(deadline,cancel_event):
            raise RuntimeError("managed evidence deadline")
        raw,_ = _read_source(root,root.joinpath(*path.split("/")))
        text,sha = raw.decode("utf-8"),_sha(raw)
        for _,candidate in group:
            if (sha!=candidate.source_sha or raw[candidate.start_byte:candidate.end_byte]!=candidate.raw.encode("utf-8")
                    or text[candidate.start_char:candidate.end_char]!=candidate.raw):
                raise RuntimeError("managed selected original source changed")
        # UTF-8 byte lengths are additive across consecutive character
        # slices. Verify every recorded start (including duplicate starts)
        # without re-encoding the same source prefix for each occurrence.
        start_char=start_byte=0
        for _,candidate in sorted(group,key=lambda pair: pair[1].start_char):
            if candidate.start_char>start_char:
                start_byte+=len(text[start_char:candidate.start_char].encode("utf-8"))
                start_char=candidate.start_char
            if start_byte!=candidate.start_byte:
                raise RuntimeError("managed selected original source changed")
        for index,candidate in group:
            item=items[index]
            projected={**item,"source_sha256":candidate.source_sha,"raw_sha256":candidate.raw_sha,
                       "start_char":candidate.start_char,"end_char":candidate.end_char,
                       "start_byte":candidate.start_byte,"end_byte":candidate.end_byte,
                       "source_current_verified":True}
            if "rerank_window" in item:
                window,context_only=_raw_window(candidate,item["rerank_window"])
                projected.update({"rerank_window":window,"rerank_context_only":context_only})
            output[index]=projected
    with closing(store._connect()) as con:
        con.execute("BEGIN")
        if (store._workspace_index_generation(con,workspace)!=generation
                or store._workspace_publication(con,workspace,generation)!=publication
                or _search_limit_reached(deadline,cancel_event)):
            raise RuntimeError("managed publication changed during evidence verification")
    return {**result,"results":output,"whole_source_current_verified":False,
            "coverage":"recorded_managed_structural"}
