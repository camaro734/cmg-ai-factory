"""Capa de base de datos (ADR 0012).

Motor, sesión y modelos ORM de SQLAlchemy 2. **Detalle de infraestructura**: el
dominio no sabe que existe. Los modelos de `models.py` mapean lo que hoy vive en
JSON bajo `state/`; los adaptadores de `infrastructure/state/postgres_*.py`
traducen entre esos modelos y las entidades del dominio, que NO cambian.

Nada de este paquete se importa si `AFA_DATABASE_URL` no está declarada: sin ella
la fábrica sigue usando los adaptadores JSON (ver `app/main.py`).
"""
