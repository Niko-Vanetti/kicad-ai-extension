"""ChatGPT: entrar con el plan, renovar el permiso y hablar por la API Responses. Sin red."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_ai.panel_bridge import PanelBridge  # noqa: E402
from providers import chatgpt_login as L  # noqa: E402
from providers import openai_responses as R  # noqa: E402
from providers import registry  # noqa: E402
from providers.base import HttpError, LoginRequired, ProviderError, ToolSpec, explain  # noqa: E402

SPEC = ToolSpec("medir", "mide", {"type": "object", "properties": {"n": {"type": "integer"}},
                                  "required": ["n"]})


def prime(bits: int) -> int:
    while True:
        n = secrets.randbits(bits) | (3 << (bits - 2)) | 1
        if n % 65537 != 1 and all(n % p for p in (3, 5, 7, 11, 13, 17, 19, 23)) \
                and all(pow(a, n - 1, n) == 1 for a in (2, 3, 5, 7)):
            return n


P, Q = prime(512), prime(512)
N, D = P * Q, pow(65537, -1, (P - 1) * (Q - 1))


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


KEY = {"kid": "k1", "kty": "RSA", "n": b64(N.to_bytes(128, "big")), "e": "AQAB"}


def id_token(**claims) -> str:
    claims = {"iss": L.ISSUER, "aud": "oaiapp_1", "exp": time.time() + 600, "sub": "yo",
              "email": "yo@example.com", **claims}
    text = b64(b'{"alg":"RS256","kid":"k1"}') + "." + b64(json.dumps(claims).encode())
    digest = bytes.fromhex("3031300d060960864801650304020105000420") + \
        hashlib.sha256(text.encode()).digest()
    block = b"\x00\x01" + b"\xff" * (125 - len(digest)) + b"\x00" + digest
    return text + "." + b64(pow(int.from_bytes(block, "big"), D, N).to_bytes(128, "big"))


class Home(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.dict(os.environ, {"KICAD_AI_HOME": folder.name})
        patch.start()
        self.addCleanup(patch.stop)
        self.posts: list[dict] = []
        self.url = ""

    def enter(self, new=False, client="oaiapp_1", sub="yo", scope=L.SCOPES, callback=None, **claims):
        """Hace de navegador y de OpenAI."""
        def browser(url):
            self.url = url
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
            back = {"code": "c", "state": query["state"], "client_id": client, **(callback or {})}
            self.nonce = query["nonce"]

            def visit():
                try:
                    urllib.request.urlopen(query["redirect_uri"] + "?" + urllib.parse.urlencode(back))
                except urllib.error.HTTPError as exc:
                    exc.close()
            threading.Thread(target=visit, daemon=True).start()
            return True

        def post(url, form):
            self.posts.append(form)
            return {"access_token": "a1", "refresh_token": "r1", "expires_in": 3600, "scope": scope,
                    "id_token": id_token(**{"nonce": self.nonce, "aud": client, "sub": sub, **claims})}

        return L.login(new, open_url=browser, post=post, keys=lambda: [KEY], timeout=5)

    def expire(self):
        data = L._load()
        L._account(data)["expires_at"] = 0
        L._save(data)


class Login(Home):
    def test_first_time_then_again(self):
        self.assertFalse(L.signed_in())
        self.assertEqual(self.enter(), {"email": "yo@example.com"})
        first = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.url).query))
        self.assertEqual((first["client_id"], first["agent_name_hint"]), (L.NEW_CLIENT, "KiCad AI"))
        verifier = self.posts[0]["code_verifier"]
        self.assertEqual(first["code_challenge"], b64(hashlib.sha256(verifier.encode()).digest()))
        self.assertEqual(self.posts[0]["redirect_uri"], first["redirect_uri"])
        self.assertTrue(L.signed_in())
        self.assertEqual(L.access_token(), "a1")

        self.enter()
        again = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.url).query))
        self.assertEqual(again["client_id"], "oaiapp_1")
        self.assertEqual(again["ext_agent_host_id"], first["ext_agent_host_id"])
        self.assertNotIn("agent_name_hint", again)

    @unittest.skipUnless(sys.platform == "win32", "solo Windows cifra el archivo")
    def test_file_is_encrypted(self):
        self.enter()
        self.assertNotIn(b"refresh_token", L._path().read_bytes())

    @unittest.skipIf(sys.platform == "win32", "permisos de Unix")
    def test_file_is_private(self):
        self.enter()
        self.assertEqual(L._path().stat().st_mode & 0o777, 0o600)

    def test_rejected(self):
        cases = {
            "otro nonce": {"nonce": "x"}, "caducado": {"exp": 1}, "otro emisor": {"iss": "https://malo"},
            "sin plan": {"scope": "openid"}, "sin registro": {"client": L.NEW_CLIENT},
            "no quiso": {"callback": {"error": "access_denied"}},
        }
        for name, case in cases.items():
            with self.subTest(name), self.assertRaises(ProviderError):
                self.enter(**case)
            self.assertFalse(L.signed_in(), name)

    def test_wrong_state_is_ignored(self):
        with mock.patch.object(L, "LOGIN_TIMEOUT_S", 1), self.assertRaises(ProviderError):
            L_login = L.login
            with mock.patch.object(L, "login", lambda *a, **k: L_login(*a, **{**k, "timeout": 1})):
                self.enter(callback={"state": "otro"})
        self.assertEqual(self.posts, [])

    def test_bad_signature(self):
        token = id_token(nonce="n")
        L.check_id_token(token, "oaiapp_1", "n", [KEY])
        head, body, sign = token.split(".")
        other = b64(json.dumps({"iss": L.ISSUER, "aud": "oaiapp_1", "exp": time.time() + 600,
                                "sub": "otra", "nonce": "n"}).encode())
        for bad in (f"{head}.{other}.{sign}", f"{head}.{body}.{sign[:-4]}AAAA", "x", f"{head}.{body}."):
            with self.assertRaises(ProviderError):
                L.check_id_token(bad, "oaiapp_1", "n", [KEY])

    def test_other_account(self):
        self.enter()
        with self.assertRaises(ProviderError):
            self.enter(sub="otra")
        self.enter(new=True, client="oaiapp_2", sub="otra", email="otra@example.com")
        self.assertEqual(L._account(L._load())["sub"], "otra")
        self.assertIn("oaiapp_1", L._load()["accounts"])


class Token(Home):
    def test_two_editors_refresh_once(self):
        self.enter()
        self.expire()
        calls = []

        def post(url, form):
            calls.append(form["refresh_token"])
            time.sleep(0.2)
            return {"access_token": "a2", "refresh_token": "r2", "expires_in": 3600}

        got = []
        threads = [threading.Thread(target=lambda: got.append(L.access_token(post=post)))
                   for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual((got, calls), (["a2"] * 4, ["r1"]))
        self.assertEqual(L._account(L._load())["refresh_token"], "r2")

    def test_network_failure_keeps_session_but_revoked_does_not(self):
        self.enter()
        self.expire()
        with self.assertRaises(ProviderError) as ctx:
            L.access_token(post=mock.Mock(side_effect=ProviderError("sin red")))
        self.assertNotIsInstance(ctx.exception, LoginRequired)
        self.assertTrue(L.signed_in())
        with self.assertRaises(LoginRequired):
            L.access_token(post=mock.Mock(side_effect=L._TokenError("invalid_grant", 400)))
        self.assertFalse(L.signed_in())

    def test_logout_keeps_registration(self):
        self.enter()
        post = mock.Mock(return_value={})
        self.assertTrue(L.logout(post=post))
        self.assertEqual(post.call_args.args[1]["token"], "r1")
        self.assertFalse(L.signed_in())
        self.assertEqual(L._account(L._load())["client_id"], "oaiapp_1")


def done(*items):
    return [*({"type": "response.output_item.done", "item": i} for i in items),
            {"type": "response.completed", "response": {}}]


class Responses(unittest.TestCase):
    def session(self, replies, plan=True, credential=lambda rejected=None: "k", result=None):
        self.sent = []

        def transport(url, key, payload):
            self.sent.append((key, json.loads(json.dumps(payload))))
            reply = replies[len(self.sent) - 1]
            if isinstance(reply, Exception):
                raise reply
            yield from reply

        return R.OpenAIResponsesSession("sys", [SPEC], lambda n, a: result or {"doble": 2 * a["n"]},
                                        "m", credential, plan=plan, transport=transport)

    CALL = {"type": "function_call", "name": "medir", "namespace": "kicad", "call_id": "c1",
            "arguments": '{"n": 2}'}

    def test_tool_loop(self):
        think = {"type": "reasoning", "encrypted_content": "xyz"}
        s = self.session([done(think, self.CALL),
                          [{"type": "response.output_text.delta", "delta": "Son 4"}, *done()]])
        events = list(s.send("mide"))
        self.assertEqual([e["type"] for e in events], ["tool_call", "tool_result", "round", "text", "done"])
        first, second = self.sent[0][1], self.sent[1][1]
        self.assertEqual((first["store"], first["stream"]), (False, True))
        self.assertEqual(first["tools"][0]["type"], "namespace")
        self.assertEqual(second["input"][1:], [think, self.CALL, {
            "type": "function_call_output", "call_id": "c1", "output": '{"doble": 4}'}])
        for field in ("max_output_tokens", "previous_response_id", "temperature", "metadata"):
            self.assertNotIn(field, first)

    def test_key_sends_plain_functions_and_images(self):
        s = self.session([done(self.CALL), done()], plan=False,
                         result={"_images": [{"media_type": "image/png", "data": "QUJD"}]})
        list(s.send("mira"))
        self.assertEqual(self.sent[0][1]["tools"][0]["type"], "function")
        self.assertEqual(self.sent[1][1]["input"][-1]["output"][1],
                         {"type": "input_image", "image_url": "data:image/png;base64,QUJD"})

    def test_renews_once_and_then_asks_to_sign_in(self):
        denied = HttpError(401, "", "no")
        fresh = lambda rejected=None: "nuevo" if rejected else "viejo"  # noqa: E731
        list(self.session([denied, done()], credential=fresh).send("hola"))
        self.assertEqual([k for k, _ in self.sent], ["viejo", "nuevo"])
        with self.assertRaises(LoginRequired):
            list(self.session([denied, denied], credential=fresh).send("hola"))
        with self.assertRaises(HttpError):      # con clave de API no hay nada que renovar
            list(self.session([denied], plan=False).send("hola"))

    def test_without_web_search(self):
        s = self.session([HttpError(400, "subscription_sharing_unsupported_capability", "x"), done()])
        list(s.send("hola"))
        self.assertEqual([t["type"] for t in self.sent[1][1]["tools"]], ["namespace"])

    def test_limit_and_cut(self):
        limit = {"type": "response.failed", "response": {"error": {
            "code": "subscription_sharing_usage_limit_exceeded"}}}
        with self.assertRaisesRegex(ProviderError, "límite de uso"):
            list(self.session([[limit]]).send("hola"))
        with self.assertRaisesRegex(ProviderError, "se cortó"):
            list(self.session([[]]).send("hola"))

    def test_sse(self):
        class Body(list):
            __enter__ = lambda s: s                 # noqa: E731
            __exit__ = lambda s, *a: None           # noqa: E731
        lines = Body([b"event: x\n", b'data: {"type":\n', b'data: "a"}\n', b"\n", b": nada\n", b"\n",
                      b"data: [DONE]\n", b"\n"])
        with mock.patch.object(R, "_open", return_value=lines):
            self.assertEqual(list(R.stream("u", "k", {})), [{"type": "a"}])


class Catalog(Home):
    def test_needs_login_before_writing(self):
        with self.assertRaises(LoginRequired):
            registry.create_session("chatgpt", "s", [], lambda n, a: "", model="m")
        out = []
        PanelBridge(out.append).handle({"id": 1, "cmd": "configure", "provider": "chatgpt"})
        self.assertEqual((out[0]["type"], out[0]["login"]), ("error", True))

    def test_model_lists_only_show_chat_models(self):
        names = {"openai": ["gpt-6.3-astra", "gpt-6-luna", "gpt-image-2.5-flare", "gpt-realtime-2.1",
                            "gpt-6.2-sol", "gpt-audio-1.5", "text-embedding-3-large"],
                 "gemini": ["gemini-4-neon", "gemini-4-live", "gemini-embedding-2", "gemini-helium",
                            "gemini-3.8-flash-tts", "gemini-3-pro-image"]}
        for provider, wanted in {"openai": ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6-luna"],
                                 "gemini": ["gemini-helium", "gemini-4-neon"]}.items():
            with mock.patch("providers.openai_compat.list_models", return_value=names[provider]):
                self.assertEqual(registry.list_models(provider, "k"), wanted)

    def test_every_key_provider_asks_for_it(self):
        with mock.patch.dict(os.environ, clear=True):
            for entry in registry._load():
                if entry["auth"] == "api_key" and entry["kind"] != "anthropic":
                    with self.subTest(entry["id"]), self.assertRaisesRegex(ProviderError, "Falta la clave"):
                        registry.create_session(entry["id"], "s", [], lambda n, a: "", model="m")

    def test_errors_say_what_to_do(self):
        self.assertIn("no aceptó la clave", explain("Gemini", 400, "API key not valid"))
        self.assertIn("no tiene saldo", explain("OpenAI", 429, '{"code": "insufficient_quota"}'))
        self.assertIn("límite de uso", explain("OpenAI", 429, "slow down"))
        for body in ('[{"error": {"code": 404, "message": "not found", "status": "X"}}]',
                     '{"error": {"message": "not found"}}', '{"error": "not found"}',
                     "<html><b>not</b>\n found</html>"):
            self.assertTrue(explain("G", 404, body).endswith("(404): not found"), body)
        self.assertIn("(500): []", explain("G", 500, "[]"))
        gone = explain("Gemini", 404, "models/x-2.5 is no longer available. Please use gemini-3.5-flash-lite.")
        self.assertIn("Su sustituto es gemini-3.5-flash-lite:", gone)
        self.assertIn("Elige otro modelo", explain("G", 404, "please use up-to-date models"))

    def test_a_stumble_does_not_kill_a_long_job(self):
        from providers import openai_compat as C
        from providers.base import unreachable
        call = {"choices": [{"message": {"tool_calls": [{"id": "1", "function": {"name": "t", "arguments": "{}"}}]}}]}
        end = {"choices": [{"message": {"content": "listo"}}]}
        lost = unreachable("G", ConnectionResetError(10054, "x"))
        self.assertNotIn("10054", str(lost))
        self.assertIn("tardó demasiado", str(unreachable("G", TimeoutError())))
        self.assertIn("Está abierto", str(unreachable("ollama", OSError(), True)))

        def talk(*answers):
            left = list(answers)

            def transport(url, key, payload):
                answer = left.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return answer
            session = C.OpenAICompatSession("s", [ToolSpec("t", "")], lambda n, a: "ok", "http://x", "m",
                                            transport=transport)
            return [e.get("text") for e in session.send("hola") if e["type"] in ("text", "notice")]

        busy = HttpError(503, "", "G tiene un problema ahora mismo. Prueba en unos minutos.")
        with mock.patch("time.sleep") as nap:
            self.assertEqual(talk(busy, call, lost, lost, end)[-1], "listo")
            self.assertEqual([c.args[0] for c in nap.call_args_list], [3, 3, 10])
            nap.reset_mock()
            for bad in (lost, HttpError(400, "", "no"), HttpError(429, "", "no tiene saldo")):
                with self.assertRaises(ProviderError):      # esto no se arregla esperando
                    talk(bad, end)
            nap.assert_not_called()
            with self.assertRaises(HttpError):
                talk(busy, busy, busy, busy, end)

    def test_a_model_the_api_denied_is_not_offered_again(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, KICAD_AI_HOME=home), \
                mock.patch("providers.openai_compat.list_models", return_value=["gemini-2", "gemini-3"]):
            registry.retire("gemini", "gemini-2")
            self.assertEqual(registry.list_models("gemini", "k"), ["gemini-3"])
            with mock.patch("time.time", return_value=time.time() + 8 * 86400):
                self.assertEqual(len(registry.list_models("gemini", "k")), 2)
            (Path(home) / "modelos_retirados.json").write_text("[1", encoding="utf-8")
            self.assertEqual(len(registry.list_models("gemini", "k")), 2)


if __name__ == "__main__":
    unittest.main()
