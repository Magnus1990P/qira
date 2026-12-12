"""The QIRA server (Stage 2): a FastAPI app over [qira.core][].

[create_app][qira.server.app.create_app] builds the app; the REST endpoints
([qira.server.api][]) call the query functions in [qira.server.services][], which the Socket.IO
adapter for the legacy UI ([qira.server.legacy_socketio][]) shares. Response models are in
[qira.server.schemas][], live data in [qira.server.ws][]. [create_asgi_app][qira.server.app.create_asgi_app]
adds the adapter and the ``web/`` UI.
"""

from qira.server.app import create_app, create_asgi_app

__all__ = ["create_app", "create_asgi_app"]
