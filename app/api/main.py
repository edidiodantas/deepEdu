import uuid
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.audit import init_audit
from app.api.admin import router as admin_router
from app.billing.payment_service import process_asaas_webhook
from app.billing.service import init_billing
from app.core.config import settings
from app.core.hardware import runtime_status
from app.core.langsmith_setup import configure_langsmith
from app.core.startup_checks import run_startup_checks
from app.rag.chunk_images import MEDIA_TYPES, image_file, stored_chunk_metadata
from app.services.consent_gate import accept_by_button, consent_gate, consent_status
from app.services.tutor_service import answer_question_detailed

app = FastAPI(title=settings.APP_NAME)
app.include_router(admin_router)


class LocalQuestion(BaseModel):
    question: str = Field(min_length=1)
    student_id: str = "aluno-local"


class ConsentAccept(BaseModel):
    student_id: str = "aluno-local"


@app.on_event("startup")
def startup_event():
    configure_langsmith()
    run_startup_checks()
    init_audit()
    init_billing()


_CHAT_PAGE = Path(__file__).with_name("chat.html")


@app.get("/")
@app.get("/chat")
def chat_page():
    return FileResponse(_CHAT_PAGE)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": settings.APP_NAME,
        "llm_provider": settings.LLM_PROVIDER,
        "llm_model": settings.LLM_MODEL,
        "llm_runtime": runtime_status(),
    }


@app.get("/consentimento")
def consentimento_status(student_id: str = "aluno-local"):
    """Tela de aceite: diz se o aluno já aceitou e devolve o aviso. Não registra nada."""
    return consent_status(student_id.strip() or "aluno-local")


@app.post("/consentimento")
def consentimento_aceitar(body: ConsentAccept):
    """Botão "Li e aceito": registra o consentimento (Lei 15.211/2025, art. 12, § 2º)."""
    student_id = body.student_id.strip() or "aluno-local"
    correlation_id = str(uuid.uuid4())
    return {"correlation_id": correlation_id, **accept_by_button(student_id, correlation_id=correlation_id)}


@app.post("/perguntar")
def perguntar(body: LocalQuestion):
    """Pergunta local. Grava a mesma trilha de auditoria do tutor."""
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Pergunta vazia")
    student_id = body.student_id.strip() or "aluno-local"
    correlation_id = str(uuid.uuid4())
    # Consentimento antes de qualquer processamento (Lei 15.211/2025, art. 12, § 2º).
    gate = consent_gate(student_id, question, correlation_id=correlation_id)
    if gate is not None:
        return {"correlation_id": correlation_id, **gate}
    result = answer_question_detailed(
        phone=student_id,
        question=question,
        correlation_id=correlation_id,
    )
    # sources = trechos do material didático usados (o painel mostra só ao administrador).
    return {"correlation_id": correlation_id, **result}


@app.get("/imagem")
def imagem_do_trecho(trecho: str, n: int = 0):
    """Imagem `n` ligada a um trecho do acervo (Padrão IPEIA, PAD-03).

    Só serve arquivos que o próprio índice liga ao trecho: o caminho nunca vem da URL.
    """
    path = image_file(stored_chunk_metadata(trecho), n)
    if path is None:
        raise HTTPException(status_code=404, detail="Imagem não encontrada")
    return FileResponse(path, media_type=MEDIA_TYPES.get(path.suffix.lower()))


@app.post("/webhook/asaas")
async def asaas_webhook(request: Request, asaas_access_token: str | None = Header(default=None)):
    token = settings.ASAAS_WEBHOOK_TOKEN.strip()
    if settings.ENV.lower() == "production":
        if not token or asaas_access_token != token:
            raise HTTPException(status_code=403, detail="Webhook token invalido")
    elif token and asaas_access_token != token:
        raise HTTPException(status_code=403, detail="Webhook token invalido")
    payload = await request.json()
    result = process_asaas_webhook(payload)
    return result
