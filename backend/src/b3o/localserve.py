"""HTTP e HTTPS na MESMA porta (ADR-076).

O uvicorn fala **HTTP em loopback** (`127.0.0.1:8080`, dentro do container); este
processo escuta a porta publicada (`:8083`), olha o primeiro byte da conexão e:

- `0x16` (TLS ClientHello) → termina o TLS com o certificado configurado e
  encaminha o HTTP em claro para o mesmo backend;
- qualquer outro byte (método HTTP) → encaminha em claro.

Assim `http://localhost:8083` e `https://localhost:8083` respondem à mesma app,
com um único processo e um único socket. Não é proxy de borda: escuta só onde o
compose publica (`127.0.0.1` do host), não reescreve cabeçalhos e preserva o
`Host` original (o MCP valida a allowlist por ele).

No modo padrão, o próprio `localserve` sobe o uvicorn (mesmo loop, mesma
lifespan). O profile `dev` usa `--no-backend` e deixa o `uvicorn --reload` solto.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import ssl
from pathlib import Path

import uvicorn

log = logging.getLogger("b3o.localserve")

TLS_HANDSHAKE_BYTE = 0x16
_CHUNK = 65536


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Copia bytes até EOF; fecha o destino no fim (best-effort)."""
    try:
        while True:
            data = await reader.read(_CHUNK)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        with contextlib.suppress(Exception):
            writer.close()


async def _flush_bio(outgoing: ssl.MemoryBIO, writer: asyncio.StreamWriter) -> None:
    """Leva ao cliente o que o `SSLObject` escreveu no BIO de saída."""
    chunks: list[bytes] = []
    while True:
        data = outgoing.read()
        if not data:
            break
        chunks.append(data)
    if chunks:
        writer.write(b"".join(chunks))
        await writer.drain()


async def _serve_plain(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    first: bytes,
    backend: tuple[str, int],
) -> None:
    try:
        back_r, back_w = await asyncio.open_connection(*backend)
    except OSError as exc:
        log.warning("backend %s:%d indisponível: %s", *backend, exc)
        return
    back_w.write(first)
    await asyncio.gather(
        _pipe(reader, back_w), _pipe(back_r, writer), return_exceptions=True
    )


async def _handshake(
    sslobj: ssl.SSLObject,
    incoming: ssl.MemoryBIO,
    outgoing: ssl.MemoryBIO,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
) -> None:
    while True:
        try:
            sslobj.do_handshake()
            break
        except ssl.SSLWantReadError:
            await _flush_bio(outgoing, writer)
            data = await reader.read(_CHUNK)
            if not data:
                raise ConnectionError("EOF durante o handshake TLS") from None
            incoming.write(data)
        except ssl.SSLWantWriteError:
            await _flush_bio(outgoing, writer)
    await _flush_bio(outgoing, writer)


async def _serve_tls(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    first: bytes,
    backend: tuple[str, int],
    context: ssl.SSLContext,
) -> None:
    incoming = ssl.MemoryBIO()
    outgoing = ssl.MemoryBIO()
    sslobj = context.wrap_bio(incoming, outgoing, server_side=True)
    incoming.write(first)

    try:
        await _handshake(sslobj, incoming, outgoing, reader, writer)
        back_r, back_w = await asyncio.open_connection(*backend)
    except (OSError, ConnectionError, ssl.SSLError) as exc:
        log.debug("conexão TLS não concluída: %s", exc)
        return

    async def upstream() -> None:
        """Cliente → TLS → backend."""
        try:
            while True:
                data = await reader.read(_CHUNK)
                if data:
                    incoming.write(data)
                while True:
                    try:
                        chunk = sslobj.read(_CHUNK)
                    except ssl.SSLWantReadError:
                        break
                    except ssl.SSLZeroReturnError:
                        chunk = b""
                    if not chunk:
                        break
                    back_w.write(chunk)
                    await back_w.drain()
                await _flush_bio(outgoing, writer)
                if not data:
                    break
        except (ConnectionError, ssl.SSLError):
            pass
        finally:
            with contextlib.suppress(Exception):
                back_w.close()

    async def downstream() -> None:
        """Backend → TLS → cliente."""
        try:
            while True:
                data = await back_r.read(_CHUNK)
                if not data:
                    break
                sslobj.write(data)
                await _flush_bio(outgoing, writer)
        except (ConnectionError, ssl.SSLError):
            pass
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    await asyncio.gather(upstream(), downstream(), return_exceptions=True)


def _tls_context(args: argparse.Namespace) -> ssl.SSLContext | None:
    if not args.tls:
        return None
    cert, key = Path(args.cert), Path(args.key)
    if not cert.is_file() or not key.is_file():
        raise SystemExit(
            f"TLS ligado, mas o certificado não existe: {cert} / {key}. "
            "Rode `pwsh scripts/local-cert.ps1` ou use B3_TLS=0."
        )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(certfile=cert, keyfile=key)
    return context


async def _run(args: argparse.Namespace) -> None:
    context = _tls_context(args)
    backend = (args.backend_host, args.backend_port)

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            first = await reader.read(1)
            if not first:
                return
            if context is not None and first[0] == TLS_HANDSHAKE_BYTE:
                await _serve_tls(reader, writer, first, backend, context)
            else:
                await _serve_plain(reader, writer, first, backend)
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    front = await asyncio.start_server(
        handle, args.listen_host, args.listen_port, limit=_CHUNK
    )
    log.info(
        "multiplexador em %s:%d aceitando HTTP%s -> http://%s:%d",
        args.listen_host,
        args.listen_port,
        " e HTTPS" if context is not None else "",
        *backend,
    )

    try:
        if args.manage_backend:
            config = uvicorn.Config(
                "b3o.api:app",
                host=args.backend_host,
                port=args.backend_port,
                log_level=args.log_level,
                lifespan="on",
            )
            await uvicorn.Server(config).serve()
        else:
            await asyncio.Event().wait()
    finally:
        front.close()
        await front.wait_closed()


def _default_cert_name() -> str:
    return os.environ.get("B3_TLS_CERT") or os.environ.get("B3_TLS_DOMAIN") or ""


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m b3o.localserve",
        description="Serve a app em HTTP e HTTPS na mesma porta (ADR-076).",
    )
    parser.add_argument(
        "--listen-host", default=os.environ.get("B3_LOCAL_HOST", "0.0.0.0")
    )
    parser.add_argument(
        "--listen-port",
        type=int,
        default=int(os.environ.get("B3_LOCAL_PORT", "8083")),
    )
    parser.add_argument("--backend-host", default="127.0.0.1")
    parser.add_argument(
        "--backend-port",
        type=int,
        default=int(os.environ.get("B3_BACKEND_PORT", "8080")),
    )
    parser.add_argument(
        "--no-backend",
        dest="manage_backend",
        action="store_false",
        help="não sobe o uvicorn (o backend é outro processo, ex.: --reload)",
    )
    parser.add_argument(
        "--tls",
        action=argparse.BooleanOptionalAction,
        default=os.environ.get("B3_TLS") == "1",
    )
    parser.add_argument(
        "--cert",
        default=f"/certs/{_default_cert_name()}.crt",
    )
    parser.add_argument(
        "--key",
        default=f"/certs/{_default_cert_name()}.key",
    )
    parser.add_argument(
        "--log-level", default=os.environ.get("LOG_LEVEL", "INFO").lower()
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(levelname)s:     %(name)s - %(message)s",
    )
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
