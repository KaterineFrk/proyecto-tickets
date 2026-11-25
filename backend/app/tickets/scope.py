"""Ámbito de acceso a solicitudes.

Toda consulta del repositorio recibe un TicketScope, así que ninguna puede hacerse sin
filtro: siempre org_id y, para integraciones, también la credencial y su empresa.
"""

from dataclasses import dataclass

from app.auth.service import AuthenticatedUser, IntegrationPrincipal


@dataclass(frozen=True)
class TicketScope:
    org_id: int
    credential_id: int | None = None  # solo integraciones: tickets creados con ella
    client_company_id: int | None = None  # solo integraciones: la empresa de la credencial

    @property
    def is_integration(self) -> bool:
        return self.credential_id is not None


def user_scope(user: AuthenticatedUser) -> TicketScope:
    return TicketScope(org_id=user.org_id)


def integration_scope(principal: IntegrationPrincipal) -> TicketScope:
    return TicketScope(
        org_id=principal.org_id,
        credential_id=principal.credential_id,
        client_company_id=principal.client_company_id,
    )
