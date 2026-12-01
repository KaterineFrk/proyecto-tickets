"""Catálogo de empresas clientes de la organización autenticada.

alcance.md:34: "el panel debe poder consultar su catálogo autorizado"; HU-02:31: el
formulario de creación elige la empresa cliente de ese catálogo. Solo sesiones de usuario
(Administrador o Agente); una credencial de integración responde 401, como en /tickets.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.dependencies import CurrentUser
from app.db import get_db
from app.errors import error_responses
from app.models import ClientCompany
from app.tickets.schemas import CompanyOut

router = APIRouter(prefix="/empresas", tags=["empresas clientes"])


@router.get(
    "",
    response_model=list[CompanyOut],
    summary="Catálogo de empresas clientes",
    description=(
        "Empresas clientes de la organización del usuario autenticado, ordenadas por nombre. "
        "Nunca incluye empresas de otra organización."
    ),
    responses=error_responses(401, 503),
)
def list_companies(user: CurrentUser, db: Annotated[Session, Depends(get_db)]) -> list[CompanyOut]:
    rows = db.execute(
        select(ClientCompany.id, ClientCompany.name)
        .where(ClientCompany.org_id == user.org_id)
        .order_by(ClientCompany.name, ClientCompany.id)
    ).all()
    return [CompanyOut(id=r.id, name=r.name) for r in rows]
