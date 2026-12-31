"""Connect a managed CPU benchmark adapter to the paired export qualifier."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
from pathlib import Path

from tools.model_training.qualify_nomic_export import OwnedEncoder


@contextmanager
def managed_owned_encoder(*, adapter, identity: dict, model_path: Path):
    """Keep one admitted session per consecutive role, with confirmed cleanup.

    The adapter is responsible for native ownership and admission. Its current
    managed implementation supports stock Q5 only. A trained export requires a
    different qualified owner. No session is started until the first encode.
    """
    identity = dict(identity)
    if not adapter.admitted(identity):
        raise PermissionError("managed Nomic admission denied")
    path = model_path.resolve(strict=True)
    if not path.is_file() or model_path.absolute() != path:
        raise ValueError("ordinary absolute Nomic model path required")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != identity["artifact_sha256"]:
        raise ValueError("managed Nomic model path digest mismatch")
    session = model = role = None
    closed = False

    def finish():
        nonlocal session, model, role
        if session is not None:
            current = session
            session = model = role = None
            if adapter.close(current) is not True:
                raise RuntimeError("managed Nomic cleanup unconfirmed")

    def admitted():
        return not closed and adapter.admitted(identity) is True

    def encode(request_path, texts, *, query):
        nonlocal session, model, role
        if (not admitted() or type(query) is not bool
                or Path(request_path).resolve(strict=True) != path):
            raise PermissionError("managed Nomic encoder identity or admission mismatch")
        wanted = "query" if query else "document"
        if role != wanted:
            finish()
            session = adapter.begin(identity, wanted)
            try:
                model = adapter.load(session, identity)
            except BaseException:
                finish()
                raise
            role = wanted
        result = adapter.encode(session, model, texts, query=query)
        if (type(result) is not dict or set(result) != {"identity", "vectors"}
                or result["identity"] != identity):
            raise ValueError("managed Nomic encoder result identity mismatch")
        return {"identity": {key: value for key, value in identity.items() if key != "hardware_sha256"},
                "vectors": result["vectors"]}

    encoder = OwnedEncoder(identity["artifact_sha256"], identity["runtime_sha256"],
                           identity["device"], identity["dimension"], encode, admitted, finish)
    encoder.identity()
    try:
        yield encoder
    finally:
        closed = True
        finish()
