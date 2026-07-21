"""Agentes de rol sobre LLM: CTO, seguridad y revisor.

Cada uno cumple el puerto `domain/ports/role_agent.RoleAgent`: recibe un
contexto tipado y devuelve un resultado tipado, hablando con un `LLMProvider`
resuelto por el `ProviderResolver`. Ninguno toca el disco ni ejecuta comandos.
"""
