"""Resumen seguro de un proyecto, para alimentar el refinamiento del CTO.

El CTO analiza una petición mejor si conoce el proyecto: su stack, qué comandos
tiene y qué sabe hacer. Este módulo compone ese resumen a partir de la entidad
del catálogo, **sin** filtrar nada de la máquina: nunca incluye rutas locales,
la de workspace ni la URL del repositorio —los mismos datos que los schemas de
la API tampoco exponen—. Es puro: no lee ficheros ni sale a la red.
"""

from __future__ import annotations

from app.domain.entities.project_metadata import ProjectMetadata


def build_project_briefing(project: ProjectMetadata) -> str:
    """Resumen en texto del proyecto: nombre, stack, toolchain, capacidades y comandos.

    Pensado para incrustarse en el prompt del refinamiento. Cada dato es de
    catálogo y seguro de mostrar; se omite lo que esté vacío en lugar de escribir
    "ninguno", porque un campo ausente ya es información.
    """
    lineas = [f"Proyecto: {project.name} ({project.key.value})"]

    if project.languages:
        lineas.append(f"Lenguajes: {', '.join(project.languages)}")
    if project.frameworks:
        lineas.append(f"Frameworks: {', '.join(project.frameworks)}")
    lineas.append(f"Usa Docker: {'sí' if project.uses_docker else 'no'}")

    toolchain = _toolchain_line(project)
    if toolchain:
        lineas.append(f"Toolchain: {toolchain}")

    if project.capabilities.declared:
        capacidades = ", ".join(sorted(c.value for c in project.capabilities.declared))
        lineas.append(f"Capacidades: {capacidades}")

    if project.commands.names:
        comandos = ", ".join(sorted(name.value for name in project.commands.names))
        lineas.append(f"Comandos disponibles: {comandos}")

    return "\n".join(lineas)


def _toolchain_line(project: ProjectMetadata) -> str:
    """Los datos del toolchain que están declarados, en una sola línea."""
    toolchain = project.toolchain
    partes: list[str] = []
    if toolchain.package_managers:
        partes.append(f"gestores {', '.join(toolchain.package_managers)}")
    if toolchain.test_framework:
        partes.append(f"pruebas {toolchain.test_framework}")
    if toolchain.linter:
        partes.append(f"linter {toolchain.linter}")
    if toolchain.type_checker:
        partes.append(f"tipos {toolchain.type_checker}")
    if toolchain.python_version:
        partes.append(f"python {toolchain.python_version}")
    if toolchain.node_version:
        partes.append(f"node {toolchain.node_version}")
    return "; ".join(partes)
