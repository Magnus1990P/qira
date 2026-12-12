"""The QIRA server (Stage 2): a FastAPI app over [qira.core][].

[create_app][qira.server.app.create_app] builds the app; the REST endpoints
([qira.server.api][]) call the query functions in [qira.server.services][], which the Socket.IO
adapter for the legacy UI shares. Response models are in [qira.server.schemas][].
"""

from qira.server.app import create_app

__all__ = ["create_app"]
