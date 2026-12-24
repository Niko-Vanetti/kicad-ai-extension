"""Inicio de sesión oficial de ChatGPT para programas de código abierto.

Sigue https://developers.openai.com/siwc/token-sharing-open-source : la persona entra en la web
de OpenAI, da permiso para usar su plan y OpenAI entrega un permiso propio de KiCad AI, que se
puede retirar en los ajustes de ChatGPT. No se ve la contraseña ni las conversaciones.

El permiso se guarda en ~/.kicad-ai/chatgpt.json, cifrado con la cuenta de Windows (en los demás
sistemas, legible solo por su dueño).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .base import LoginRequired, ProviderError

ISSUER = "https://auth.openai.com"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
REVOKE = ISSUER + "/api/accounts/oauth/revoke"
JWKS = ISSUER + "/.well-known/jwks.json"
RESOURCE = "https://api.openai.com/v1"
USAGE_URL = "https://chatgpt.com/settings/usage"
APP_NAME = "KiCad AI"
NEW_CLIENT = "dynamic_agent_client"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"
CALLBACK = "/auth/callback"
LOGIN_TIMEOUT_S = 600
# Errores que dejan el permiso inservible; con los demás (red, 5xx) se conserva.
DEAD = {"invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
        "refresh_token_invalidated", "refresh_token_reused"}
AGAIN = "La sesión de ChatGPT terminó. Vuelve a elegir ChatGPT en el botón del modelo para entrar."

_refresh_lock = threading.Lock()
_current: object | None = None      # el intento en marcha: uno nuevo cancela el anterior


# ---- archivo ------------------------------------------------------------------

def _path() -> Path:
    return Path(os.environ.get("KICAD_AI_HOME") or Path.home() / ".kicad-ai") / "chatgpt.json"


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    source = Blob(len(data), ctypes.create_string_buffer(data, len(data)))
    result = Blob()
    call = getattr(ctypes.windll.crypt32, "CryptProtectData" if protect else "CryptUnprotectData")
    if not call(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("Windows no pudo cifrar o descifrar la sesión")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(ctypes.cast(result.data, ctypes.c_void_p))


def _load() -> dict:
    try:
        raw = _path().read_bytes()
        if sys.platform == "win32":
            raw = _dpapi(raw, False)
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    raw = json.dumps(data).encode()
    if sys.platform == "win32":
        raw = _dpapi(raw, True)
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(raw)
    os.replace(temp, path)


@contextmanager
def _exclusive():
    """Un solo cambio a la vez, también entre los dos editores: el permiso de renovar solo vale
    una vez y dos renovaciones juntas cerrarían la sesión."""
    lock = _path().with_suffix(".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with _refresh_lock:
        deadline = time.monotonic() + 60
        while True:
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
                break
            except (FileExistsError, PermissionError):
                try:
                    stale = time.time() - lock.stat().st_mtime > 150
                except OSError:
                    stale = False
                if stale:
                    lock.unlink(missing_ok=True)
                elif time.monotonic() > deadline:
                    raise ProviderError("Otra ventana de KiCad AI está renovando la sesión de "
                                        "ChatGPT. Prueba otra vez.") from None
                else:
                    time.sleep(0.1)
        try:
            yield
        finally:
            lock.unlink(missing_ok=True)


def _account(data: dict) -> dict:
    return (data.get("accounts") or {}).get(data.get("active")) or {}


def signed_in() -> bool:
    return bool(_account(_load()).get("refresh_token"))


# ---- red ----------------------------------------------------------------------

class _TokenError(ProviderError):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(f"OpenAI no aceptó el inicio de sesión ({code or status}).")
        self.code = code


def _post(url: str, form: dict) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), headers={
        "Content-Type": "application/x-www-form-urlencoded", "User-Agent": "kicad-ai"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            error = json.loads(exc.read()).get("error")
        except (ValueError, AttributeError):
            error = None
        code = error.get("code") if isinstance(error, dict) else error
        raise _TokenError(str(code or ""), exc.code) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ProviderError(f"No pude conectar con OpenAI: {getattr(exc, 'reason', exc)}") from exc


def _keys() -> list[dict]:
    try:
        with urllib.request.urlopen(JWKS, timeout=30) as resp:
            return json.loads(resp.read()).get("keys") or []
    except (OSError, ValueError) as exc:
        raise ProviderError(f"No pude comprobar la respuesta de OpenAI: {exc}") from exc


# ---- comprobar la identidad ------------------------------------------------------

def _b64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def check_id_token(token: str, client_id: str, nonce: str, keys: list[dict]) -> dict:
    """Firma RS256, emisor, destinatario, caducidad y nonce. Devuelve los datos de la cuenta."""
    bad = ProviderError("La respuesta de OpenAI no se pudo verificar. No inicié la sesión.")
    try:
        head, body, signature = token.split(".")
        header, claims = json.loads(_b64(head)), json.loads(_b64(body))
        key = next(k for k in keys if k.get("kid") == header.get("kid") and k.get("kty") == "RSA")
        n, e = (int.from_bytes(_b64(key[part]), "big") for part in ("n", "e"))
        size = (n.bit_length() + 7) // 8
        # EMSA-PKCS1-v1_5: se compara el bloque entero, no solo el resumen.
        digest = bytes.fromhex("3031300d060960864801650304020105000420") + \
            hashlib.sha256(f"{head}.{body}".encode()).digest()
        expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
        raw = _b64(signature)
        got = pow(int.from_bytes(raw, "big"), e, n).to_bytes(size, "big")
        audience = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
        good = (header.get("alg") == "RS256" and len(raw) == size
                and hmac.compare_digest(got, expected)
                and claims["iss"] == ISSUER and audience == [client_id]
                and float(claims["exp"]) > time.time() - 60 and claims["nonce"] == nonce
                and claims["sub"])
    except (ValueError, KeyError, StopIteration, TypeError, OverflowError) as exc:
        raise bad from exc
    if not good:
        raise bad
    return claims


# ---- entrar -------------------------------------------------------------------

PAGE = ("<!doctype html><html lang=es><meta charset=utf-8><title>KiCad AI</title>"
        "<body style='font:18px system-ui;max-width:32em;margin:20vh auto;padding:0 1em'>"
        "<h1 style='font-size:1.4em'>{title}</h1><p>{text}</p>")


def _wait_code(server: HTTPServer, answer: dict, attempt: object, timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    server.timeout = 0.5
    while not answer:
        if _current is not attempt:
            raise ProviderError("Se empezó otro inicio de sesión de ChatGPT.")
        if time.monotonic() > deadline:
            raise ProviderError("No llegó la respuesta de ChatGPT. Vuelve a intentarlo.")
        server.handle_request()
    return answer


def _server(state: str, answer: dict) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
            mine = url.path == CALLBACK and hmac.compare_digest(
                query.get("state", "").encode(), state.encode())
            if mine:
                answer.update(query)
            ok = mine and "code" in query
            page = PAGE.format(
                title="Ya puedes volver a KiCad AI" if ok else "No se inició la sesión",
                text="Cierra esta pestaña." if ok else "Vuelve a KiCad AI para intentarlo otra vez.")
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(page.encode())

        def log_message(self, *args):       # la dirección lleva el código: no se registra
            pass

    return HTTPServer(("127.0.0.1", 0), Handler)


def login(new_account: bool = False, open_url=webbrowser.open, post=_post, keys=_keys,
          timeout: float = LOGIN_TIMEOUT_S) -> dict:
    """Abre el navegador, espera a la persona y guarda el permiso. Devuelve {"email": ...}."""
    global _current
    attempt = _current = object()
    with _exclusive():
        data = _load()
        if not data.get("host"):
            data["host"] = f"urn:uuid:{uuid.uuid4()}"
            _save(data)
    saved = {} if new_account else _account(data)
    known = saved.get("client_id")
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    answer: dict = {}
    server = _server(state, answer)
    try:
        redirect = f"http://127.0.0.1:{server.server_port}{CALLBACK}"
        query = {"client_id": known or NEW_CLIENT, "ext_agent_host_id": data["host"],
                 "response_type": "code", "redirect_uri": redirect, "scope": SCOPES,
                 "resource": RESOURCE, "state": state, "nonce": nonce,
                 "code_challenge_method": "S256", "code_challenge": challenge.decode().rstrip("=")}
        if not known:
            query["agent_name_hint"] = APP_NAME
        elif saved.get("email"):
            query["login_hint"] = saved["email"]
        if open_url(f"{AUTHORIZE}?{urllib.parse.urlencode(query)}") is False:
            raise ProviderError("No pude abrir el navegador para entrar en ChatGPT.")
        _wait_code(server, answer, attempt, timeout)
    finally:
        server.server_close()

    if answer.get("error") == "access_denied":
        raise ProviderError("No diste permiso en ChatGPT. También puedes usar una clave de API.")
    if "code" not in answer:
        raise ProviderError(f"ChatGPT no inició la sesión: {answer.get('error', 'sin código')}")
    if answer.get("iss", ISSUER) != ISSUER:
        raise ProviderError("La respuesta no viene de OpenAI. No inicié la sesión.")
    client_id = answer.get("client_id") or known
    if not client_id or client_id == NEW_CLIENT or (known and client_id != known):
        raise ProviderError("ChatGPT no terminó de registrar KiCad AI. Vuelve a intentarlo.")

    token = post(TOKEN, {"grant_type": "authorization_code", "client_id": client_id,
                         "code": answer["code"], "code_verifier": verifier,
                         "redirect_uri": redirect, "resource": RESOURCE})
    claims = check_id_token(str(token.get("id_token") or ""), client_id, nonce, keys())
    if known and saved.get("sub") != claims["sub"]:
        raise ProviderError("Entraste con otra cuenta de ChatGPT. Para cambiar de cuenta usa "
                            "«Usar otra cuenta de ChatGPT».")
    if PLAN_SCOPE not in str(token.get("scope") or "").split():
        raise ProviderError("ChatGPT inició la sesión pero no dio permiso para usar tu plan. "
                            "Actívalo al entrar o usa una clave de API.")
    if not token.get("access_token") or not token.get("refresh_token"):
        raise ProviderError("OpenAI no entregó el permiso completo. Vuelve a intentarlo.")
    with _exclusive():
        data = _load()
        data.setdefault("accounts", {})[client_id] = {
            "client_id": client_id, "sub": claims["sub"], "email": claims.get("email", ""),
            **_tokens(token)}
        data["active"] = client_id
        _save(data)
    return {"email": claims.get("email", "")}


def _tokens(token: dict) -> dict:
    return {"access_token": token["access_token"], "refresh_token": token["refresh_token"],
            "expires_at": time.time() + float(token.get("expires_in") or 3600)}


# ---- usar y salir ----------------------------------------------------------------

def access_token(rejected: str | None = None, post=_post) -> str:
    """Un permiso vigente; lo renueva si caduca pronto o si la API rechazó «rejected»."""
    def usable(account: dict) -> bool:
        return bool(account.get("access_token")) and account["access_token"] != rejected \
            and account.get("expires_at", 0) > time.time() + 120

    account = _account(_load())
    if usable(account):
        return account["access_token"]
    if not account.get("refresh_token"):
        raise LoginRequired(AGAIN if account else "Entra con tu cuenta de ChatGPT primero.")
    with _exclusive():
        data = _load()                      # quizá ya lo renovó el otro editor
        account = _account(data)
        if usable(account):
            return account["access_token"]
        if not account.get("refresh_token"):
            raise LoginRequired(AGAIN)
        try:
            token = post(TOKEN, {"grant_type": "refresh_token", "client_id": account["client_id"],
                                 "refresh_token": account["refresh_token"], "resource": RESOURCE})
        except _TokenError as exc:
            if exc.code in DEAD:
                _forget(data)
                raise LoginRequired(AGAIN) from exc
            raise
        account.update(_tokens({"refresh_token": account["refresh_token"], **token}))
        _save(data)
        return account["access_token"]


def _forget(data: dict) -> None:
    for name in ("access_token", "refresh_token", "expires_at"):
        _account(data).pop(name, None)
    _save(data)


def logout(post=_post) -> bool:
    """Cierra la sesión. Devuelve si OpenAI confirmó que el permiso quedó anulado."""
    with _exclusive():
        data = _load()
        account = _account(data)
        token = account.get("refresh_token")
        confirmed = not token
        for wait in (0, 1, 3):
            if confirmed:
                break
            time.sleep(wait)
            try:
                post(REVOKE, {"token": token, "token_type_hint": "refresh_token",
                              "client_id": account["client_id"]})
                confirmed = True
            except ProviderError:
                pass
        _forget(data)
    return confirmed
