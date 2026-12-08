"""Run one DevLibrary process on IPv4 loopback."""
import argparse
import asyncio
import logging

import uvicorn

from .app.ollama import ProviderError
from .app.policy import REMOTE_PROVIDERS
from .app.remote_hub import verify_provider
from .app.remote_policy import ROUTES

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", choices=("serve", "verify"), default="serve")
    parser.add_argument("provider", nargs="?", choices=REMOTE_PROVIDERS)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--confirm-free-account", action="store_true")
    parser.add_argument("--route", choices=tuple(ROUTES))
    args = parser.parse_args()
    if args.action == "verify":
        if not args.provider:
            parser.error("verify requiere gemini, groq u openrouter")
        try:
            model = asyncio.run(verify_provider(args.provider, confirmed=args.confirm_free_account, route_id=args.route))
        except ProviderError as error:
            parser.exit(1, f"Verificación bloqueada ({error.code}). {error.message}\n")
        except (OSError, ValueError, TimeoutError):
            parser.exit(1, "Verificación detenida por configuración local inválida o tiempo de espera.\n")
        parser.exit(0, f"Clave y acceso al modelo verificados. {model}. La aprobación de la cuenta gratuita confirmada vence en 24 h.\n")
    if args.provider or args.confirm_free_account or args.route:
        parser.error("Los parámetros de cuenta se usan solo con verify")
    if not 1 <= args.port <= 65535:
        parser.error("--port debe estar entre 1 y 65535")
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("devlibrary.ollama").setLevel(logging.INFO)
    uvicorn.run("backend.app.main:app", host="127.0.0.1", port=args.port,
                workers=1, proxy_headers=False, access_log=False,
                limit_concurrency=32)
