"""Entidades de la revisión automática de Pull Requests (IA).

Una *revisión* es lo que la fábrica genera **después** de que la Entrega abra
un Pull Request con éxito (ver `application/use_cases/delivery_commands.py`):
un resumen, los riesgos que detecta, las pruebas que recomienda y un veredicto
—`approve`, `comment` o `request_changes`—, escritos por un modelo de lenguaje
a partir del título, la descripción, la lista de archivos cambiados y el diff
del Pull Request.

Lo que esta fase **no** hace, y no puede hacer:

- publicar nada en GitHub: la revisión se guarda en la fábrica, no como
  comentario del Pull Request,
- aprobar ni fusionar: `PullRequestReviewVerdict.APPROVE` es una recomendación
  para quien revisa, nunca una aprobación real del Pull Request,
- modificar código: la revisión es de solo lectura sobre un diff ya generado.

Dos tipos, con responsabilidades distintas:

- `PullRequestReviewInput` es lo que **entra** al modelo: título, descripción,
  archivos cambiados y diff. No se persiste nunca — ni el diff ni la lista de
  archivos aparecen en el registro que guarda la revisión.
- `PullRequestReview` es lo que **se guarda**: el veredicto estructurado. Nunca
  contiene el diff ni el prompt, por el mismo motivo que `AgentRunRecord` no
  contiene el `argv` ni el prompt completo (ADR 0010): lo que se persiste es el
  resultado, no los datos de entrada.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.domain.exceptions import DomainValidationError

#: Topes de `PullRequestReviewInput`. Una entrada mucho mayor que esto no
#: cambia la decisión de revisar a mano; acotarla aquí evita construir un
#: prompt sin límite y con él, un coste sin límite.
MAX_TITLE_LENGTH = 300
MAX_DESCRIPTION_LENGTH = 4_000
MAX_DIFF_CHARS = 200_000
MAX_CHANGED_FILES = 500

#: Topes de `PullRequestReview`. Una revisión con listas más largas que esto
#: ya no es un resumen, y guardarla así solo desplazaría el problema al panel
#: que la muestre.
MAX_SUMMARY_LENGTH = 2_000
MAX_ITEMS = 20
MAX_ITEM_LENGTH = 500


class PullRequestReviewVerdict(StrEnum):
    """Veredicto de la revisión automática. Un conjunto cerrado, a propósito.

    Ninguno de los tres significa que el Pull Request vaya a fusionarse: la
    aprobación final es siempre de una persona (AGENTS.md). `APPROVE` es una
    recomendación, no una aprobación real de GitHub — esta fase no publica
    nada en la forja.
    """

    APPROVE = "approve"
    COMMENT = "comment"
    REQUEST_CHANGES = "request_changes"


@dataclass(frozen=True, slots=True)
class PullRequestReviewInput:
    """Lo que entra al modelo. **Nunca se persiste.**

    `changed_files` y `diff` salen de `git diff` en el propio workspace de la
    entrega, después de abrir el Pull Request; `title` y `description` son el
    título y el cuerpo deterministas que ya construyó la Entrega
    (`domain/services/delivery_rules.py`) — nunca la descripción de la tarea
    ni el prompt del agente.
    """

    title: str
    description: str
    changed_files: tuple[str, ...]
    diff: str

    def __post_init__(self) -> None:
        if not self.title.strip():
            raise DomainValidationError("La revisión necesita el título del Pull Request.")
        if len(self.title) > MAX_TITLE_LENGTH:
            raise DomainValidationError("El título del Pull Request es demasiado largo.")
        if len(self.description) > MAX_DESCRIPTION_LENGTH:
            raise DomainValidationError("La descripción del Pull Request es demasiado larga.")
        if len(self.changed_files) > MAX_CHANGED_FILES:
            raise DomainValidationError(
                f"La revisión no admite más de {MAX_CHANGED_FILES} archivos cambiados."
            )
        for ruta in self.changed_files:
            if not ruta.strip():
                raise DomainValidationError(
                    "La lista de archivos cambiados contiene una ruta vacía."
                )
            if ruta.startswith("/"):
                raise DomainValidationError(
                    "La lista de archivos cambiados contiene una ruta absoluta; solo relativas."
                )
            if ".." in ruta.split("/"):
                raise DomainValidationError(
                    "La lista de archivos cambiados contiene una ruta que sale del repositorio."
                )
        if len(self.diff) > MAX_DIFF_CHARS:
            raise DomainValidationError(
                "El diff del Pull Request es demasiado grande para revisarlo."
            )


@dataclass(frozen=True, slots=True)
class PullRequestReview:
    """Lo que la fábrica guarda de una revisión. Nunca contiene el diff.

    Asociada a la ejecución (`execution_id`) para poder mostrarla junto a la
    entrega en el panel, y al Pull Request (número y URL) que la generó — los
    mismos que devolvió la forja al abrirlo, no un dato inventado por el
    cliente.
    """

    execution_id: str
    pull_request_number: int
    pull_request_url: str
    model: str
    verdict: PullRequestReviewVerdict
    summary: str
    created_at: datetime
    risks: tuple[str, ...] = field(default_factory=tuple)
    recommended_tests: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.execution_id.strip():
            raise DomainValidationError("La revisión necesita su execution_id.")
        if self.pull_request_number <= 0:
            raise DomainValidationError("El número de Pull Request debe ser positivo.")
        if not self.pull_request_url.strip():
            raise DomainValidationError("La revisión necesita la URL del Pull Request.")
        if not self.model.strip():
            raise DomainValidationError("La revisión debe registrar el modelo usado.")
        if not self.summary.strip():
            raise DomainValidationError("La revisión necesita un resumen.")
        if len(self.summary) > MAX_SUMMARY_LENGTH:
            raise DomainValidationError("El resumen de la revisión es demasiado largo.")

        for etiqueta, elementos in (
            ("risks", self.risks),
            ("recommended_tests", self.recommended_tests),
        ):
            if len(elementos) > MAX_ITEMS:
                raise DomainValidationError(
                    f"La revisión no admite más de {MAX_ITEMS} elementos en '{etiqueta}'."
                )
            for elemento in elementos:
                if not elemento.strip():
                    raise DomainValidationError(f"'{etiqueta}' contiene un elemento vacío.")
                if len(elemento) > MAX_ITEM_LENGTH:
                    raise DomainValidationError(
                        f"'{etiqueta}' contiene un elemento demasiado largo."
                    )
