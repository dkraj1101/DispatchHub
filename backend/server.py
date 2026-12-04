"""HTTP adapter for the existing DocuMind Python starter."""

import os
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from openai import APIError, RateLimitError
from pypdf.errors import PyPdfError

from auth_client import require_dispatcher
from database import initialize
from documind import NO_ANSWER, generate_answer, read_pages, search
from migrate_documind import migrate
from copilot import initialize_demo_data, internal_router as copilot_internal_router, router as copilot_router

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT.parent / ".env")


@asynccontextmanager
async def lifespan(_app):
    initialize("documind_schema.sql")
    legacy_database = os.getenv("LEGACY_DOCUMIND_DB", "")
    if legacy_database:
        migrate(legacy_database)
    initialize_demo_data()
    yield


app = FastAPI(title="DispatchHub DocuMind", lifespan=lifespan)
MAX_BYTES = 5 * 1024 * 1024


@app.post("/api/chat")
def chat(
    question: str = Form(...),
    document: UploadFile | None = File(None),
    _user=Depends(require_dispatcher),
):
    question = question.strip()
    if not 1 <= len(question) <= 2000:
        raise HTTPException(400, "Enter a question between 1 and 2,000 characters.")

    is_pdf = False
    if document is None:
        pages = read_pages(ROOT / "sample_dispatch.txt")
    else:
        extension = Path(document.filename or "").suffix.lower()
        if extension not in {".pdf", ".txt"}:
            raise HTTPException(400, "Choose a PDF or TXT file.")
        is_pdf = extension == ".pdf"
        data = document.file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "Choose a document up to 5 MB.")
        try:
            with TemporaryDirectory() as directory:
                path = Path(directory) / ("document" + extension)
                path.write_bytes(data)
                pages = read_pages(path)
        except (OSError, UnicodeError, PyPdfError, ValueError) as error:
            raise HTTPException(400, "Could not read the document. Try a text-based PDF or UTF-8 TXT file.") from error
    if not any(text.strip() for _, text in pages):
        raise HTTPException(400, "No text was found. Try a PDF with selectable text.")

    passages = search(pages, question)
    use_openai = bool(os.getenv("OPENAI_API_KEY", "").strip())
    mode = "ai" if use_openai else "search"
    if not passages:
        return {"answer": NO_ANSWER, "sources": [], "mode": mode}
    if use_openai:
        try:
            answer, passages = generate_answer(question, passages)
        except RateLimitError as error:
            raise HTTPException(429, "OpenAI returned a quota or rate limit error. Check your API balance and limits.") from error
        except (APIError, ValueError) as error:
            raise HTTPException(502, "The model could not return a cited answer. Try again.") from error
    else:
        answer = "I found these passages. Expand an excerpt to read the source. Set OPENAI_API_KEY on the Python server to enable generated answers."
    return {
        "answer": answer,
        "mode": mode,
        "sources": [{"page": page if is_pdf else None, "excerpt": excerpt} for page, excerpt in passages],
    }

app.include_router(copilot_router)
app.include_router(copilot_internal_router)

from dispatcher_ai import router as dispatcher_ai_router

app.include_router(dispatcher_ai_router)
