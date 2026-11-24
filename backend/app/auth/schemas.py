"""Esquemas de /auth. Entrada estricta (422 ante cualquier dato inválido o campo extra);
las salidas nunca incluyen password_hash, token_hash ni secret_hash."""

import re
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints, field_validator

# Validación simple, sin dependencia extra (EmailStr requiere email-validator):
# un "@", sin espacios ni caracteres de control.
_EMAIL_RE = re.compile(r"^[^@\s\x00-\x1f\x7f]+@[^@\s\x00-\x1f\x7f]+$")

EMAIL_MAX_LENGTH = 254  # igual que users.email
PASSWORD_MAX_LENGTH = 256  # evita que una contraseña enorme sature Argon2

Email = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, min_length=3, max_length=EMAIL_MAX_LENGTH),
]
Password = Annotated[str, StringConstraints(min_length=1, max_length=PASSWORD_MAX_LENGTH)]


class LoginRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    email: Email
    password: Password

    @field_validator("email")
    @classmethod
    def _email_format(cls, value: str) -> str:
        if not _EMAIL_RE.match(value):
            raise ValueError("formato de correo inválido")  # sin repetir el valor
        return value


class OrganizationOut(BaseModel):
    id: int
    name: str


class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: Literal["ADMIN", "AGENTE"]
    organization: OrganizationOut


class LoginResponse(BaseModel):
    token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: AwareDatetime
    user: UserOut
