from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from openai import AsyncOpenAI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_session

router = APIRouter()


async def check_db(session: AsyncSession) -> bool:
    try:
        await session.execute(text("SELECT 1"))
    except Exception:
        return False

    return True


async def check_ollama() -> bool:
    settings = get_settings()

    try:
        async with AsyncOpenAI(
            base_url=settings.ollama_base_url, api_key="ollama", timeout=2.0, max_retries=0
        ) as client:
            await client.models.list()
    except Exception:
        return False
    return True


@router.get("/health")
async def health(
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, str]:
    db_ok = await check_db(session)
    ollama_ok = await check_ollama()
    ok = db_ok and ollama_ok

    if not ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ok" if ok else "degraded",
        "db": "ok" if db_ok else "down",
        "ollama": "ok" if ollama_ok else "down",
    }
