"""DispatchHub's persistent document and exception workflows."""
import json
import logging
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from openai import APIError, OpenAI
from pydantic import BaseModel, Field
from pypdf.errors import PyPdfError
from psycopg.types.json import Jsonb

from auth_client import require_dispatcher
from database import connect
from documind import NO_ANSWER, generate_answer, read_pages, terms
from service_auth import require_internal_service

router = APIRouter(prefix="/api/copilot", dependencies=[Depends(require_dispatcher)])
internal_router = APIRouter(prefix="/internal")
CLIENTS = {"northstar": ("Northstar Retail", 60), "lakeview": ("Lakeview Foods", 30), "pinecrest": ("Pinecrest Supply", 120)}
ROOT = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)


@contextmanager
def database():
    with connect() as db:
        yield db


def initialize_demo_data():
    with database() as db:
        db.execute("""INSERT INTO driver_policy_chunks(document,page,passage) VALUES
                      ('Delivery Field Guide',1,'If a recipient is absent or an address is inaccessible, record the attempted delivery, keep the package secure, and contact dispatch before marking it delivered.'),
                      ('Delivery Field Guide',2,'If a package is damaged, keep the package secure, record the damage in the delivery notes, and notify dispatch. Follow dispatcher instructions before handing over a damaged package.'),
                      ('Delivery Field Guide',3,'If a vehicle breakdown or safety issue interrupts delivery, stop in a safe place when possible. For immediate danger, contact local emergency services. Contact dispatch when it is safe and share the route ID.'),
                      ('Delivery Field Guide',4,'If an address does not match the shipping label, pause the delivery and ask dispatch to verify the destination. Record the discrepancy in your delivery notes.')
                      ON CONFLICT DO NOTHING""")
        if db.execute("SELECT EXISTS(SELECT 1 FROM copilot_documents)").fetchone()["exists"]:
            return
        for offset, (customer, (name, threshold)) in enumerate(CLIENTS.items()):
            for title, version, active, excerpt, page in [
                ("Late arrival policy", 1, False, "Notify the customer if a delay exceeds 15 minutes.", 1),
                ("Late arrival policy", 2, True, f"{name}: Notify the customer if a delay exceeds {threshold} minutes. Include the load number and the confirmed ETA, if available.", 2),
                ("Driver update procedure", 1, True, "Record the driver's name, load ID, and pickup time in the dispatch log. If the pickup time is unknown, contact the driver.", 1),
            ]:
                document = db.execute("""INSERT INTO copilot_documents(customer,title,version,active)
                                         VALUES (%s,%s,%s,%s) ON CONFLICT(customer,title,version) DO NOTHING
                                         RETURNING id""", (customer,title,version,active)).fetchone()
                if document:
                    db.execute("INSERT INTO copilot_chunks(document_id,page,excerpt) VALUES (%s,%s,%s)",
                               (document["id"],page,excerpt))
            for position in range((7, 7, 6)[offset]):
                load_id = f"DH-{104 + offset * 100 + position}"
                db.execute("""INSERT INTO copilot_loads(id,customer,appointment) VALUES (%s,%s,%s)
                              ON CONFLICT(id) DO NOTHING""",
                           (load_id,customer,"2:00 p.m. America/Toronto"))


def now():
    return datetime.now(timezone.utc)


def validate_customer(customer):
    if customer not in CLIENTS:
        raise HTTPException(400, "Choose a known customer.")


def ai_enabled():
    return bool(os.getenv("OPENAI_API_KEY", "").strip())


def openai_client():
    return OpenAI(timeout=30, max_retries=0)


def embeddings(texts):
    model = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
    response = openai_client().embeddings.create(model=model, input=texts)
    vectors = [item.embedding for item in sorted(response.data, key=lambda item: item.index)]
    return model, vectors, response.usage.total_tokens


def retrieve(db, customer, question, mode="keyword"):
    rows = [dict(row) for row in db.execute("""
        SELECT c.id,c.page,c.excerpt,c.embedding IS NOT NULL AS embedded,c.embedding_model AS vector_model,
               d.title,d.version,d.id document_id
        FROM copilot_chunks c JOIN copilot_documents d ON c.document_id=d.id
        WHERE d.customer=%s AND d.active=true ORDER BY c.id
    """, (customer,))]
    query = terms(question)
    keyword = sorted(
        (row for row in rows if terms(row["excerpt"]) & query),
        key=lambda row: -len(terms(row["excerpt"]) & query),
    )
    semantic = []
    tokens = None
    if mode != "keyword" and not ai_enabled():
        return public_sources(keyword), None, "keyword"
    if mode != "keyword":
        if rows:
            try:
                model = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
                missing = [row for row in rows if row["vector_model"] != model or not row["embedded"]]
                model, query_vectors, tokens = embeddings([question])
                for start in range(0, len(missing), 64):
                    batch = missing[start:start + 64]
                    _, vectors, batch_tokens = embeddings([row["excerpt"] for row in batch])
                    tokens += batch_tokens
                    for row, vector in zip(batch, vectors, strict=True):
                        db.execute("UPDATE copilot_chunks SET embedding=%s,embedding_model=%s WHERE id=%s",
                                   (json.dumps(vector),model,row["id"]))
                ranked = db.execute("""
                    SELECT c.id FROM copilot_chunks c JOIN copilot_documents d ON d.id=c.document_id
                    WHERE d.active AND d.customer=%s AND c.embedding_model=%s AND c.embedding IS NOT NULL
                    ORDER BY c.embedding::vector <=> %s::vector,c.id LIMIT 20
                """, (customer, model, json.dumps(query_vectors[0]))).fetchall()
                by_id = {row["id"]: row for row in rows}
                semantic = [by_id[row["id"]] for row in ranked if row["id"] in by_id]
            except (APIError, ValueError) as error:
                logger.warning("Embedding search failed (%s); using keyword search", type(error).__name__)
                return public_sources(keyword), tokens, "keyword"
    ranking = keyword
    if mode == "semantic":
        ranking = semantic
    elif mode == "hybrid":
        scores = {}
        for listing in (keyword, semantic):
            for rank, row in enumerate(listing, 1):
                scores[row["id"]] = scores.get(row["id"], 0) + 1 / (60 + rank)
        ranking = sorted((row for row in rows if row["id"] in scores), key=lambda row: -scores[row["id"]])
    return public_sources(ranking), tokens, mode


def public_sources(ranking):
    return [{key: value for key, value in row.items() if key not in {"embedded", "vector_model"}}
            for row in ranking[:3]]


def retrieve_driver_policy(question, use_ai):
    with database() as db:
        keywords = db.execute("""
            SELECT id,document,page,passage,version,
                   ts_rank(search_tokens, plainto_tsquery('english',%s)) AS rank
            FROM driver_policy_chunks
            WHERE search_tokens @@ plainto_tsquery('english',%s)
            ORDER BY rank DESC,id LIMIT 4
        """, (question,question)).fetchall()
        if not keywords:
            query_terms = terms(question)
            rows = db.execute(
                "SELECT id,document,page,passage,version FROM driver_policy_chunks ORDER BY id"
            ).fetchall()
            keywords = sorted(
                (row for row in rows if query_terms & terms(row["passage"])),
                key=lambda row: -len(query_terms & terms(row["passage"])),
            )[:4]
        if not use_ai:
            return [dict(row) for row in keywords[:3]]

        model = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
        missing = db.execute("""
            SELECT id,passage FROM driver_policy_chunks
            WHERE embedding_model IS DISTINCT FROM %s ORDER BY id LIMIT 64
        """, (model,)).fetchall()
        response = openai_client().embeddings.create(
            model=model,
            dimensions=1536,
            input=[question] + [row["passage"] for row in missing],
        )
        vectors = [item.embedding for item in sorted(response.data, key=lambda value: value.index)]
        for row, vector in zip(missing, vectors[1:], strict=True):
            db.execute(
                "UPDATE driver_policy_chunks SET embedding=%s::vector,embedding_model=%s WHERE id=%s",
                ("[" + ",".join(str(float(value)) for value in vector) + "]",model,row["id"]),
            )
        semantic = db.execute("""
            SELECT id,document,page,passage,version FROM driver_policy_chunks
            WHERE embedding_model=%s AND embedding IS NOT NULL
            ORDER BY embedding <=> %s::vector LIMIT 4
        """, (model,"[" + ",".join(str(float(value)) for value in vectors[0]) + "]")).fetchall()
        scores, records = {}, {}
        for listing in (keywords, semantic):
            for rank, row in enumerate(listing, 1):
                records[row["id"]] = dict(row)
                scores[row["id"]] = scores.get(row["id"], 0) + 1 / (60 + rank)
        return [records[identifier] for identifier in
                sorted(scores, key=scores.get, reverse=True)[:3]]


class DriverPolicySearch(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    use_ai: bool = False


@internal_router.post("/driver-policies/search", dependencies=[Depends(require_internal_service)])
def search_driver_policy(payload: DriverPolicySearch):
    try:
        return retrieve_driver_policy(payload.question, payload.use_ai and ai_enabled())
    except (APIError, ValueError) as error:
        logger.warning("Driver policy semantic search failed (%s); using keyword search", type(error).__name__)
        return retrieve_driver_policy(payload.question, False)


@router.get("/customers")
def customers():
    return [{"id": key, "name": value[0]} for key, value in CLIENTS.items()]


@router.get("/documents")
def documents():
    with database() as db:
        return [dict(row) for row in db.execute("""
            SELECT d.*,COUNT(c.id) AS passages FROM copilot_documents d
            LEFT JOIN copilot_chunks c ON d.id=c.document_id
            GROUP BY d.id ORDER BY d.customer,d.title,d.version DESC
        """)]


@router.post("/documents", status_code=201)
def upload(customer: str = Form(...), title: str = Form(...), document: UploadFile = File(...)):
    validate_customer(customer)
    title = title.strip()
    extension = Path(document.filename or "").suffix.lower()
    if not title or len(title) > 120 or extension not in {".pdf", ".txt"}:
        raise HTTPException(400, "Enter a title up to 120 characters and select a PDF or TXT file.")
    data = document.file.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(413, "Documents are limited to 5 MB.")
    try:
        with TemporaryDirectory() as directory:
            path = Path(directory) / ("upload" + extension)
            path.write_bytes(data)
            pages = read_pages(path)
    except (OSError, ValueError, PyPdfError) as error:
        raise HTTPException(400, "Could not read this document.") from error
    passages = []
    for page, text in pages:
        words = text.split()
        for start in range(0, len(words), 110):
            passages.append((page, " ".join(words[start:start + 135])))
        if len(passages) > 250:
            raise HTTPException(413, "This prototype supports up to 250 passages per document.")
    if not passages:
        raise HTTPException(400, "No text found. Use a PDF with selectable text or a UTF-8 TXT file.")
    with database() as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (customer + ":" + title,))
        version = db.execute("""SELECT COALESCE(MAX(version),0)+1 AS version FROM copilot_documents
                                WHERE customer=%s AND title=%s""", (customer,title)).fetchone()["version"]
        db.execute("UPDATE copilot_documents SET active=false WHERE customer=%s AND title=%s",
                   (customer,title))
        document_row = db.execute("""INSERT INTO copilot_documents(customer,title,version,active)
                                     VALUES (%s,%s,%s,true) RETURNING id""",
                                  (customer,title,version)).fetchone()
        for page, excerpt in passages:
            db.execute("INSERT INTO copilot_chunks(document_id,page,excerpt) VALUES (%s,%s,%s)",
                       (document_row["id"],page,excerpt))
    return {"id": document_row["id"], "version": version, "passages": len(passages)}


class Query(BaseModel):
    customer: str
    question: str = Field(min_length=1, max_length=2000)
    mode: str = Field(default="keyword", pattern="^(keyword|semantic|hybrid)$")
    generate: bool = True


@router.post("/query")
def query(payload: Query):
    validate_customer(payload.customer)
    if not payload.question.strip():
        raise HTTPException(400, "Enter a question.")
    started = time.perf_counter()
    with database() as db:
        sources, tokens, retrieval_mode = retrieve(db, payload.customer, payload.question, payload.mode)
        answer = NO_ANSWER
        if sources and payload.generate and ai_enabled():
            try:
                answer, cited = generate_answer(payload.question, [(s["id"], s["excerpt"]) for s in sources])
                cited_ids = {identifier for identifier, _ in cited}
                sources = [source for source in sources if source["id"] in cited_ids]
            except (APIError, ValueError) as error:
                logger.warning("DocuMind answer generation failed (%s)", type(error).__name__)
                answer = "AI could not generate an answer. Matching passages are below."
        elif sources:
            answer = "Matching passages are below."
        if retrieval_mode != payload.mode:
            answer = "Semantic search was unavailable, so keyword search was used. " + answer
        elapsed = int((time.perf_counter() - started) * 1000)
        db.execute("""INSERT INTO copilot_metrics(operation,mode,elapsed_ms,retrieved_ids,tokens,recorded_at)
                      VALUES (%s,%s,%s,%s,%s,%s)""",
                   ("query",retrieval_mode,elapsed,Jsonb([source["id"] for source in sources]),tokens,now()))
    return {"answer": answer, "sources": sources, "metrics": {"elapsed_ms": elapsed, "embedding_tokens": tokens}}


class Intake(BaseModel):
    message: str = Field(min_length=1, max_length=3000)


class Extraction(BaseModel):
    load_id: str | None
    delay_minutes: int | None
    reported_eta: str | None
    delay_reason: str | None


def extract(message):
    if ai_enabled():
        try:
            result = openai_client().responses.parse(
                model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                instructions="Extract only explicit facts from the driver update. Use null for missing fields. Never infer an ETA. Normalize a delay to whole minutes.",
                input=message, text_format=Extraction, store=False,
            )
            if result.output_parsed:
                return result.output_parsed, "AI"
        except (APIError, ValueError):
            pass
    identifiers = set(re.findall(r"\bDH-\d+\b", message.upper()))
    delays = set(re.findall(r"\b(\d+)\s*(?:minutes?|mins?)\s*(?:late|delay(?:ed)?)\b", message, flags=re.I))
    return Extraction(load_id=next(iter(identifiers)) if len(identifiers) == 1 else None, delay_minutes=int(next(iter(delays))) if len(delays) == 1 else None, reported_eta=None, delay_reason=None), "Basic extraction"


def audit(db, case_id, event, actor):
    db.execute("INSERT INTO copilot_audit(case_id,event,actor,recorded_at) VALUES (%s,%s,%s,%s)",
               (case_id,event,actor,now()))


def case_data(row):
    return {"id": row["id"], "status": row["status"], **row["data"]}


@router.get("/cases")
def cases():
    with database() as db:
        return [case_data(row) for row in db.execute("SELECT * FROM copilot_cases ORDER BY id DESC")]


@router.post("/cases", status_code=201)
def create_case(payload: Intake):
    message = payload.message.strip()
    if not message:
        raise HTTPException(400, "Enter a driver update.")
    extracted, extraction_mode = extract(message)
    data = {"message": message, "extracted": extracted.model_dump(), "extraction_mode": extraction_mode, "missing": [], "sources": [], "draft": ""}
    with database() as db:
        identifier = (extracted.load_id or "").upper()
        load = db.execute("SELECT * FROM copilot_loads WHERE id=%s", (identifier,)).fetchone()
        data["load"] = dict(load) if load else None
        if not load:
            data["missing"].append("A matching load")
        if extracted.delay_minutes is None or not 0 <= extracted.delay_minutes <= 10080:
            data["missing"].append("A valid reported delay")
        threshold = None
        if load:
            # Restrict decision rules to the active named policy and an explicit threshold.
            policy = db.execute("""
                SELECT c.id, c.page, c.excerpt, d.title, d.version, d.id document_id
                FROM copilot_chunks c JOIN copilot_documents d ON c.document_id=d.id
                WHERE d.customer=%s AND d.title='Late arrival policy' AND d.active=true
            """, (load["customer"],)).fetchall()
            matches = []
            for row in policy:
                values = re.findall(r"notify the customer if a delay exceeds (\d+) minutes", row["excerpt"], flags=re.I)
                matches.extend((int(value), dict(row)) for value in values)
            unique = {value for value, _ in matches}
            if len(unique) == 1:
                threshold = next(iter(unique))
                data["sources"] = [matches[0][1]]
            else:
                data["missing"].append("An unambiguous active notification threshold")
        data["threshold_minutes"] = threshold
        status = "Needs information"
        if not data["missing"]:
            if extracted.delay_minutes > threshold:
                status = "Ready for review"
                name = CLIENTS[load["customer"]][0]
                draft = f"Hello {name}, load {identifier} is running approximately {extracted.delay_minutes} minutes late. We will share a confirmed ETA as soon as it is available."
                if ai_enabled():
                    try:
                        generated = openai_client().responses.create(
                            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                            instructions="Write a brief customer delay message using only the supplied load ID, customer, and delay. Say a confirmed ETA will follow. Return the message only.",
                            input=json.dumps({"customer": name, "load_id": identifier, "delay_minutes": extracted.delay_minutes}),
                            max_output_tokens=600, store=False,
                        )
                        draft = generated.output_text.strip() or draft
                    except (APIError, ValueError):
                        pass
                data["draft"] = draft
            else:
                status = "No notification needed"
        row = db.execute("INSERT INTO copilot_cases(status,data) VALUES (%s,%s) RETURNING id",
                         (status,Jsonb(data))).fetchone()
        audit(db, row["id"], "Case created", "Dispatcher")
        return {"id": row["id"], "status": status, **data}


@router.get("/cases/{case_id}")
def get_case(case_id: int):
    with database() as db:
        row = db.execute("SELECT * FROM copilot_cases WHERE id=%s", (case_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Case not found.")
        return {**case_data(row), "audit": [dict(event) for event in db.execute(
            "SELECT event,actor,recorded_at FROM copilot_audit WHERE case_id=%s ORDER BY id", (case_id,))]}


class Approval(BaseModel):
    draft: str = Field(min_length=1, max_length=4000)
    reviewer: str = Field(min_length=1, max_length=80)


@router.post("/cases/{case_id}/approve")
def approve(case_id: int, payload: Approval):
    if not payload.draft.strip() or not payload.reviewer.strip():
        raise HTTPException(400, "Enter the final message and reviewer name.")
    with database() as db:
        row = db.execute("SELECT * FROM copilot_cases WHERE id=%s FOR UPDATE", (case_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Case not found.")
        if row["status"] != "Ready for review":
            raise HTTPException(409, "Only a case ready for review can be approved.")
        data = row["data"]
        data["approved_draft"] = payload.draft.strip()
        db.execute("UPDATE copilot_cases SET status='Approved',data=%s WHERE id=%s",
                   (Jsonb(data),case_id))
        audit(db, case_id, "Draft approved and saved", payload.reviewer.strip())
    return get_case(case_id)

