"""Pruebas sin red, sin KiCad y sin gastar llamadas a la API.

Ejecutar desde la carpeta del plugin:  python -m unittest discover tests
"""

from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.request
from unittest import mock
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kicad_ai import calculators, server  # noqa: E402
from kicad_ai.agent import ChatController  # noqa: E402
from kicad_ai.tools import build_tools  # noqa: E402
from providers import get_catalog, registry  # noqa: E402
from providers.anthropic_api import AnthropicSession  # noqa: E402
from providers.base import ProviderError, ToolSpec, run_tool, validate_input  # noqa: E402
from providers.openai_compat import OpenAICompatSession  # noqa: E402


class FakeBridge:
    def board_summary(self):
        return {"board": "demo.kicad_pcb", "footprints": 2}

    def list_footprints(self):
        return [{"reference": "R1", "value": "220"}]

    def list_nets(self):
        return ["GND", "VCC"]

    def net_track_length(self, net):
        return {"net": net, "length_mm": 12.5}


class FakeStream:
    def __init__(self, events, final):
        self._events, self._final = events, final

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(self._events)

    def get_final_message(self):
        return self._final


class FakeAnthropic:
    """Primera vuelta pide una herramienta; la segunda responde con texto."""

    def __init__(self):
        self.calls = []
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kwargs):
        self.calls.append(json.loads(json.dumps(kwargs, default=lambda o: o.__dict__)))
        if len(self.calls) == 1:
            block = NS(type="tool_use", id="tu_1", name="calc_led_resistor",
                       input={"supply_v": 5, "led_vf": 2, "led_ma": 10})
            return FakeStream([], NS(content=[block], stop_reason="tool_use"))
        text = NS(type="text", text="Usa 300 ohm.")
        events = [NS(type="content_block_delta", delta=NS(type="text_delta", text="Usa 300 ohm."))]
        return FakeStream(events, NS(content=[text], stop_reason="end_turn"))


class CalculatorTests(unittest.TestCase):
    def test_led_resistor(self):
        r = calculators.led_resistor(5, 2, 10)
        self.assertEqual(r["ideal_ohm"], 300)
        self.assertEqual(r["e24_ohm"], 300)

    def test_divider(self):
        self.assertAlmostEqual(calculators.voltage_divider(10, 1000, 1000)["vout_v"], 5)

    def test_trace_width_grows_with_current(self):
        a = calculators.ipc2221_trace_width(1)["width_mm"]
        b = calculators.ipc2221_trace_width(3)["width_mm"]
        self.assertLess(a, b)

    def test_microstrip_near_50_ohm(self):
        z = calculators.microstrip_impedance(0.3, 0.16)["z0_ohm"]
        self.assertTrue(40 < z < 60, z)


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.specs, self.execute = build_tools(FakeBridge())

    def test_validation(self):
        spec = next(s for s in self.specs if s.name == "calc_led_resistor")
        self.assertIsNone(validate_input(spec, {"supply_v": 5, "led_vf": 2, "led_ma": 10}))
        self.assertIn("obligatorio", validate_input(spec, {"supply_v": 5}))
        self.assertIn("tipo", validate_input(spec, {"supply_v": "5", "led_vf": 2, "led_ma": 10}))

    def test_anthropic_loop(self):
        client = FakeAnthropic()
        session = AnthropicSession("sistema", self.specs, self.execute, client=client)
        events = list(session.send("hola"))
        types = [e["type"] for e in events]
        self.assertEqual(types, ["tool_call", "tool_result", "round", "text", "done"])
        first = client.calls[0]
        self.assertEqual(first["model"], "claude-opus-5-5")
        self.assertEqual(first["thinking"], {"type": "adaptive"})
        self.assertEqual(first["output_config"], {"effort": "high"})
        self.assertEqual(first["fallbacks"], "default")
        self.assertTrue(all(t.get("eager_input_streaming") for t in first["tools"]
                            if "input_schema" in t))
        tool_msg = client.calls[1]["messages"][-1]
        self.assertEqual(tool_msg["role"], "user")
        self.assertEqual(tool_msg["content"][0]["tool_use_id"], "tu_1")

    def test_openai_compat_loop(self):
        replies = [
            {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function",
                 "function": {"name": "kicad_list_nets", "arguments": "{}"}}]}}]},
            {"choices": [{"message": {"role": "assistant", "content": "Hay 2 redes."}}]},
        ]
        sent = []

        def transport(url, key, payload):
            sent.append(json.loads(json.dumps(payload)))
            return replies[len(sent) - 1]

        session = OpenAICompatSession("sistema", self.specs, self.execute,
                                      base_url="https://example.invalid/v1", model="m",
                                      api_key="k", transport=transport)
        events = list(session.send("¿qué redes hay?"))
        self.assertEqual([e["type"] for e in events], ["tool_call", "tool_result", "round", "text", "done"])
        self.assertEqual(sent[1]["messages"][-1]["role"], "tool")

    def test_an_empty_answer_is_asked_again_and_never_ends_in_silence(self):
        empty = {"choices": [{"message": {"role": "assistant"}, "finish_reason": "malformed_function_call"}]}
        good = {"choices": [{"message": {"role": "assistant", "content": "Listo"}}]}
        for replies, ends in (([empty, good], "Listo"), ([empty] * 9, None)):
            left = iter(replies)
            session = OpenAICompatSession("sistema", self.specs, self.execute, base_url="https://example.invalid/v1",
                                          model="m", api_key="k", transport=lambda *_a: next(left))
            if ends:
                self.assertEqual([e.get("text") for e in session.send("hola")], [ends, None])
            else:
                with self.assertRaisesRegex(ProviderError, "vacío.*malformed"):
                    list(session.send("hola"))

    def test_catalog(self):
        ids = {p["id"] for p in get_catalog()}
        self.assertTrue({"anthropic", "chatgpt", "openai", "gemini", "opencode"} <= ids)
        # Anthropic y Google no dejan usar sus suscripciones desde otras apps.
        self.assertFalse({"claude-code", "antigravity"} & ids)

    def test_only_models_that_can_be_used_here_are_offered(self):
        """Los gratuitos de OpenCode solo se permiten dentro de OpenCode, y en NVIDIA hay muchos que no conversan."""
        seen = {"opencode": ["big-pickle", "hy4-flash-free", "glm-5.3"],
                "nvidia": ["nvidia/nemotron-3.5-embed-8b", "perplexity-ai/pplx-decider-v1.3", "z-ai/glm-5.3-flash"]}
        for provider, names in seen.items():
            with mock.patch("providers.openai_compat.list_models", return_value=names):
                self.assertEqual(registry.list_models(provider, "k"), names[-1:])


class ServerTests(unittest.TestCase):
    def test_health_token_and_chat(self):
        controller = ChatController(bridge=FakeBridge())
        controller._session = AnthropicSession("s", controller._tools, controller._execute,
                                               client=FakeAnthropic())
        httpd, url = server.create_server(controller=controller)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(httpd.shutdown)
        base, token = url.split("/?t=")

        with urllib.request.urlopen(base + "/health") as r:
            self.assertEqual(json.load(r), {"ok": True})

        bad = urllib.request.Request(base + "/api/providers")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad)
        self.assertEqual(ctx.exception.code, 403)

        req = urllib.request.Request(base + "/api/chat", data=json.dumps({"text": "hola"}).encode(),
                                     headers={"X-Session-Token": token,
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            body = r.read().decode()
        events = [json.loads(line[6:]) for line in body.split("\n\n") if line.startswith("data: ")]
        self.assertEqual(events[-1]["type"], "done")
        self.assertIn("Usa 300 ohm.", "".join(e.get("text", "") for e in events if e["type"] == "text"))


class AbsurdInput(unittest.TestCase):
    """Lo que manda un modelo despistado o una persona que prueba cosas raras."""

    SPEC = ToolSpec("x", "", {"type": "object", "required": ["n"], "properties": {
        "n": {"type": "number"}, "mode": {"type": "string", "enum": ["a", "b"]},
        "pins": {"type": "array", "items": {"type": "object", "required": ["num"],
                                            "properties": {"num": {"type": "string"}}}}}})

    def test_says_exactly_what_is_wrong(self):
        for data, text in (({"n": float("nan")}, "finito"), ({"n": 1, "mode": "z"}, "a, b"),
                           ({"n": 1, "pins": [None]}, "pins[0]"),
                           ({"n": 1, "pins": [{}]}, "pins[0].num"),
                           ({"n": 1, "pins": [{"num": 3}]}, "pins[0].num")):
            self.assertIn(text, validate_input(self.SPEC, data))
        self.assertIsNone(validate_input(self.SPEC, {"n": 1, "mode": "a", "pins": [{"num": "1"}]}))

    def test_raw_python_errors_never_reach_the_model(self):
        def boom(_name, _args):
            return 1 / 0
        ok, text, _ = run_tool(self.SPEC, {"n": 0}, boom)
        self.assertFalse(ok)
        self.assertNotIn("division", text)
        self.assertIn("unidades", text)

    def test_calculators_refuse_impossible_values(self):
        for call in (lambda: calculators.voltage_divider(5, -10, 100),
                     lambda: calculators.led_resistor(5, 2, 0),
                     lambda: calculators.ipc2221_trace_width(-1),
                     lambda: calculators.microstrip_impedance(10, 0.1),
                     lambda: calculators.i2c_pullup(0.2, 100)):
            self.assertRaises(ValueError, call)
        self.assertIn("warning", calculators.microstrip_impedance(1, 0.4))
        self.assertNotIn("warning", calculators.microstrip_impedance(0.3, 0.2))

if __name__ == "__main__":
    unittest.main()
