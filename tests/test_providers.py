"""0.4.0: direct providers and local models. Everything runs against a fake urlopen; no network, no keys."""

import contextlib
import io
import json
import os
import tempfile
import unittest
import urllib.error
from unittest import mock

from mentionscope import cli
from mentionscope import providers as P
from mentionscope import visibility as v

BRAND = v.Brand("Acme", domain="acme.com")
SECRET = "sk-test-SECRET-123"
ANSWER = '{"recommendations": ["Acme", "Rival"]}'
MSGS = [{"role": "system", "content": "sys"}, {"role": "user", "content": "q?"}]


class FakeResp:
    def __init__(self, obj):
        self.b = json.dumps(obj).encode()

    def read(self, *a):
        return self.b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(url, code, body=b""):
    return urllib.error.HTTPError(url, code, "err", {}, io.BytesIO(body))


class FakeNet:
    """Stands in for urlopen. handler(url, headers, body) returns a dict, or raises HTTPError."""

    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def __call__(self, req, timeout=None):
        headers = {k.lower(): val for k, val in req.header_items()}
        body = json.loads(req.data) if req.data else None
        self.calls.append((req.full_url, headers, body))
        return FakeResp(self.handler(req.full_url, headers, body))


def oa_reply(text=ANSWER, pt=100, ct=50, **extra):
    return {
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": pt, "completion_tokens": ct},
        **extra,
    }


def an_reply(text=ANSWER, i=100, o=50):
    return {"content": [{"type": "text", "text": text}], "usage": {"input_tokens": i, "output_tokens": o}}


def ctx_for(model, price=P.Price(2e-6, 10e-6)):
    prov = P.provider_of(model)
    return P.Ctx({prov: SECRET}, {P.canon(model): price})


def run_chat(model, handler, **kw):
    net = FakeNet(handler)
    with mock.patch.object(P.urllib.request, "urlopen", net):
        out = P.chat(ctx_for(model), model, kw.pop("messages", MSGS), **kw)
    return out, net


class ModelIds(unittest.TestCase):
    def test_split(self):
        self.assertEqual(P.split_model("gpt-x"), ("openrouter", "gpt-x"))
        self.assertEqual(P.split_model("openai/gpt-x"), ("openrouter", "openai/gpt-x"))
        self.assertEqual(P.split_model("openrouter:openai/gpt-x"), ("openrouter", "openai/gpt-x"))
        self.assertEqual(P.split_model("meta-llama/x:free"), ("openrouter", "meta-llama/x:free"))
        self.assertEqual(P.split_model("local:llama3.2:3b"), ("local", "llama3.2:3b"))
        self.assertEqual(P.split_model("gemini:gemini-x"), ("gemini", "gemini-x"))

    def test_canon_keeps_openrouter_ids_bare(self):
        self.assertEqual(P.canon("openrouter:a/b"), "a/b")
        self.assertEqual(P.canon("openai:gpt-x"), "openai:gpt-x")
        self.assertEqual(v.resolve_models("openrouter:a/b, openai:gpt-x,a/b"), ["a/b", "openai:gpt-x"])

    def test_unknown_prefix_is_an_error_but_openrouter_ids_pass(self):
        with self.assertRaises(ValueError) as cm:
            v.resolve_models("opnai:gpt-x")
        self.assertIn("unknown provider", str(cm.exception))
        P.check_model("meta-llama/x:free")
        with self.assertRaises(ValueError):
            P.check_model("openai:")


class Adapters(unittest.TestCase):
    def test_openai(self):
        (text, src, cost), net = run_chat("openai:gpt-x", lambda u, h, b: oa_reply())
        url, h, b = net.calls[0]
        self.assertEqual(url, "https://api.openai.com/v1/chat/completions")
        self.assertEqual(h["authorization"], "Bearer " + SECRET)
        self.assertEqual(b["model"], "gpt-x")
        self.assertEqual(b["max_completion_tokens"], 300)
        self.assertNotIn("max_tokens", b)
        self.assertEqual(b["messages"], MSGS)
        self.assertEqual(text, ANSWER)
        self.assertAlmostEqual(cost, 100 * 2e-6 + 50 * 10e-6)

    def test_anthropic_native(self):
        (text, src, cost), net = run_chat("anthropic:claude-x", lambda u, h, b: an_reply())
        url, h, b = net.calls[0]
        self.assertEqual(url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(h["x-api-key"], SECRET)
        self.assertEqual(h["anthropic-version"], "2023-06-01")
        self.assertNotIn("authorization", h)
        self.assertEqual(b["system"], "sys")
        self.assertEqual(b["messages"], [{"role": "user", "content": "q?"}])
        self.assertEqual(b["max_tokens"], 300)
        self.assertEqual(text, ANSWER)
        self.assertAlmostEqual(cost, 100 * 2e-6 + 50 * 10e-6)

    def test_openai_compatible_vendors(self):
        urls = {
            "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            "xai": "https://api.x.ai/v1/chat/completions",
            "deepseek": "https://api.deepseek.com/chat/completions",
            "groq": "https://api.groq.com/openai/v1/chat/completions",
            "mistral": "https://api.mistral.ai/v1/chat/completions",
            "perplexity": "https://api.perplexity.ai/chat/completions",
        }
        for prov, url in urls.items():
            with self.subTest(prov):
                (text, src, cost), net = run_chat(f"{prov}:m1", lambda u, h, b: oa_reply(pt=10, ct=5))
                u, h, b = net.calls[0]
                self.assertEqual(u, url)
                self.assertEqual(h["authorization"], "Bearer " + SECRET)
                self.assertEqual(b["max_tokens"], 300)
                self.assertEqual(b["temperature"], 0.7)
                self.assertAlmostEqual(cost, 10 * 2e-6 + 5 * 10e-6)

    def test_gemini_accepts_either_env_var(self):
        with mock.patch.object(P, "env_value", lambda n: "k2" if n == "GOOGLE_API_KEY" else None):
            self.assertEqual(P.find_key("gemini"), "k2")

    def test_perplexity_live_sources(self):
        reply = oa_reply(
            "Acme is good.",
            citations=["https://acme.com/a", "https://yelp.com/b"],
            search_results=[{"title": "t", "url": "https://yelp.com/b"}, {"url": "https://x.org/c"}],
        )
        (text, src, cost), net = run_chat("perplexity:sonar", lambda u, h, b: reply, web=True)
        self.assertEqual(src, ["https://acme.com/a", "https://yelp.com/b", "https://x.org/c"])
        self.assertNotIn("temperature", net.calls[0][2])

    def test_list_mode_records_no_sources(self):
        reply = oa_reply(citations=["https://acme.com/a"])
        (_, src, _), _ = run_chat("perplexity:sonar", lambda u, h, b: reply)
        self.assertEqual(src, [])

    def test_local_default_url_free_and_keyless(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(P.LOCAL_ENV, None)
            net = FakeNet(lambda u, h, b: oa_reply())
            with mock.patch.object(P.urllib.request, "urlopen", net):
                text, src, cost = P.chat(P.Ctx(), "local:llama3.2:3b", MSGS)
        url, h, b = net.calls[0]
        self.assertEqual(url, "http://localhost:11434/v1/chat/completions")
        self.assertNotIn("authorization", h)
        self.assertEqual(b["model"], "llama3.2:3b")
        self.assertEqual(cost, 0.0)

    def test_local_custom_url(self):
        net = FakeNet(lambda u, h, b: oa_reply())
        with (
            mock.patch.dict(os.environ, {P.LOCAL_ENV: "http://localhost:1234/v1/"}),
            mock.patch.object(P.urllib.request, "urlopen", net),
        ):
            P.chat(P.Ctx(), "local:qwen", MSGS)
        self.assertEqual(net.calls[0][0], "http://localhost:1234/v1/chat/completions")
        with mock.patch.dict(os.environ, {P.LOCAL_ENV: "ftp://x"}), self.assertRaises(ValueError):
            P.local_base()

    def test_openrouter_unchanged(self):
        reply = {
            "choices": [
                {
                    "message": {
                        "content": "hi",
                        "annotations": [{"type": "url_citation", "url_citation": {"url": "https://a.com"}}],
                    }
                }
            ],
            "usage": {"cost": 0.003},
        }
        net = FakeNet(lambda u, h, b: reply)
        with mock.patch.object(P.urllib.request, "urlopen", net):
            out = P.chat(P.Ctx({"openrouter": SECRET}), "openai/gpt-x", MSGS, web=True)
            P.chat(SECRET, "openai/gpt-x", MSGS)  # a plain string is an OpenRouter key
        self.assertEqual(out, ("hi", ["https://a.com"], 0.003))
        self.assertEqual(net.calls[0][0], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(net.calls[0][2]["plugins"], [{"id": "web"}])
        self.assertEqual(net.calls[1][1]["authorization"], "Bearer " + SECRET)

    def test_missing_usage_gives_unknown_cost(self):
        (_, _, cost), _ = run_chat("openai:gpt-x", lambda u, h, b: {"choices": [{"message": {"content": "x"}}]})
        self.assertIsNone(cost)

    def test_400_retries_once_without_temperature(self):
        n = {"i": 0}

        def handler(u, h, b):
            n["i"] += 1
            if n["i"] == 1:
                raise http_error(u, 400, b'{"error":"temperature unsupported"}')
            return oa_reply()

        (text, _, _), net = run_chat("openai:gpt-x", handler)
        self.assertNotIn("temperature", net.calls[1][2])
        # OpenAI reasoning models reject max_tokens: the retry keeps max_completion_tokens
        self.assertEqual(net.calls[1][2]["max_completion_tokens"], 1200)
        self.assertNotIn("max_tokens", net.calls[1][2])
        self.assertEqual(len(net.calls), 2)

    def test_400_retry_keeps_each_vendors_own_token_parameter(self):
        for prov, param in (("mistral", "max_tokens"), ("openai", "max_completion_tokens")):
            n = {"i": 0}

            def handler(u, h, b):
                n["i"] += 1
                if n["i"] == 1:
                    raise http_error(u, 400, b"temperature is not supported")
                return oa_reply()

            _, net = run_chat(f"{prov}:m", handler)
            self.assertEqual(set(k for k in net.calls[1][2] if "tokens" in k), {param}, prov)

    def test_a_second_400_is_final(self):
        def handler(u, h, b):
            raise http_error(u, 400, b"bad request")

        with mock.patch.object(P.urllib.request, "urlopen", FakeNet(handler)):
            r = v.ask(ctx_for("openai:gpt-x"), "openai:gpt-x", "q?", BRAND)
        self.assertEqual(r["error"], "HTTP 400")

    def test_anthropic_retries_once_without_temperature(self):
        n = {"i": 0}

        def handler(u, h, b):
            n["i"] += 1
            if n["i"] == 1:
                raise http_error(u, 400, b'{"error":{"message":"`temperature` is deprecated for this model"}}')
            return an_reply()

        (text, _, cost), net = run_chat("anthropic:claude-x", handler)
        self.assertEqual(len(net.calls), 2)
        self.assertIn("temperature", net.calls[0][2])
        self.assertNotIn("temperature", net.calls[1][2])
        self.assertEqual(text, ANSWER)

    def test_anthropic_400_for_another_reason_is_final(self):
        def handler(u, h, b):
            raise http_error(u, 400, b'{"error":{"message":"max_tokens too large"}}')

        net = FakeNet(handler)
        with mock.patch.object(P.urllib.request, "urlopen", net):
            r = v.ask(ctx_for("anthropic:c"), "anthropic:c", "q?", BRAND)
        self.assertEqual(r["error"], "HTTP 400")
        self.assertEqual(len(net.calls), 1)

    def test_key_never_in_url_or_error_text(self):
        def boom(u, h, b):
            raise http_error(u, 401, b"bad key")

        net = FakeNet(boom)
        with mock.patch.object(P.urllib.request, "urlopen", net):
            r = v.ask(ctx_for("openai:gpt-x"), "openai:gpt-x", "q?", BRAND)
        self.assertEqual(r["error"], "HTTP 401")
        self.assertNotIn(SECRET, json.dumps(r))
        self.assertTrue(all(SECRET not in c[0] for c in net.calls))
        self.assertNotIn(SECRET, repr(ctx_for("openai:gpt-x")))

    def test_credit_problems_become_402(self):
        for code, body in (
            (429, b'{"error":{"code":"insufficient_quota"}}'),
            (400, b'{"error":{"message":"Your credit balance is too low"}}'),
        ):
            with self.subTest(code):

                def handler(u, h, b):
                    raise http_error(u, code, body)

                with mock.patch.object(P.urllib.request, "urlopen", FakeNet(handler)):
                    r = v.ask(ctx_for("anthropic:c"), "anthropic:c", "q?", BRAND)
                self.assertEqual(r["error"], "HTTP 402")

    def test_plain_429_stays_429(self):
        def handler(u, h, b):
            raise http_error(u, 429, b"slow down")

        with (
            mock.patch.object(P.urllib.request, "urlopen", FakeNet(handler)),
            mock.patch.object(v.time, "sleep", lambda s: None),
        ):
            r = v.ask(ctx_for("openai:gpt-x"), "openai:gpt-x", "q?", BRAND)
        self.assertEqual(r["error"], "HTTP 429")


class Prices(unittest.TestCase):
    def test_parse(self):
        got = P.parse_price_args(["openai:gpt-x=2.5,10", "groq:llama-x = 0.05 , 0.08"])
        self.assertAlmostEqual(got["openai:gpt-x"].inp, 2.5e-6)
        self.assertAlmostEqual(got["openai:gpt-x"].out, 10e-6)
        self.assertIn("groq:llama-x", got)

    def test_parse_rejects_bad_input(self):
        for bad in ("openai:gpt-x", "openai:gpt-x=2", "openai:gpt-x=a,b", "=1,2", "m=-1,2", "m=1,2,3", "m=inf,1"):
            with self.subTest(bad), self.assertRaises(ValueError):
                P.parse_price_args([bad])

    def test_lookup_maps_vendor_ids_onto_openrouter_ids(self):
        cat = {
            "openai/gpt-x": {"pricing": {"prompt": "0.000002", "completion": "0.00001"}},
            "anthropic/claude-haiku-4.5": {"pricing": {"prompt": "0.000001", "completion": "0.000005", "request": "0"}},
            "google/gemini-x": {"pricing": {"prompt": "0.0000001", "completion": "0.0000004"}},
        }
        self.assertEqual(P.price_of("openai:gpt-x", cat).inp, 2e-6)
        self.assertEqual(P.price_of("anthropic:claude-haiku-4-5-20251001", cat).out, 5e-6)
        self.assertEqual(P.price_of("gemini:gemini-x", cat).out, 4e-7)
        self.assertIsNone(P.price_of("openai:unknown", cat))
        self.assertIsNone(P.price_of("groq:llama-x", cat))  # no OpenRouter mapping: needs --price
        self.assertEqual(P.price_of("local:q", {}), P.Price(0.0, 0.0))

    def test_override_wins(self):
        cat = {"openai/gpt-x": {"pricing": {"prompt": "0.000002", "completion": "0.00001"}}}
        ov = P.parse_price_args(["openai:gpt-x=1,2"])
        self.assertAlmostEqual(P.price_of("openai:gpt-x", cat, ov).out, 2e-6)

    def test_per_call_estimate_for_direct_and_local(self):
        pr = {"openai:gpt-x": P.Price(2e-6, 10e-6)}
        est = v.per_call_estimate("openai:gpt-x", "list", {}, pr)
        self.assertAlmostEqual(est, 170 * 2e-6 + 120 * 10e-6)
        self.assertEqual(v.per_call_estimate("local:q", "list", {}), 0.0)
        self.assertIsNone(v.per_call_estimate("openai:gpt-x", "list", {}))


class Cli(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.q = os.path.join(self.dir, "q.txt")
        with open(self.q, "w", encoding="utf-8") as f:
            f.write("best plumber?\nwho fixes pipes?\n")
        self.out = os.path.join(self.dir, "r.jsonl")
        self.catalog = {"openai/gpt-x": {"pricing": {"prompt": "0.000002", "completion": "0.00001"}}}

    def run_cli(self, *args, env=None, handler=None, catalog=None):
        argv = [
            "visibility",
            "--brand",
            "Acme",
            "--domain",
            "acme.com",
            "--questions",
            self.q,
            "--out",
            self.out,
            "--workers",
            "2",
            *args,
        ]
        net = FakeNet(handler or (lambda u, h, b: oa_reply()))
        keyed = dict(env or {})
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(P.urllib.request, "urlopen", net),
            mock.patch.object(v, "models_catalog", lambda: self.catalog if catalog is None else catalog),
            mock.patch.object(P, "env_value", lambda n: keyed.get(n)),
            mock.patch.dict(os.environ, {}, clear=False),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            os.environ.pop(P.LOCAL_ENV, None)
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue(), net

    def test_missing_key_names_the_env_var(self):
        code, out, err, net = self.run_cli("--models", "openai:gpt-x,anthropic:c", "--price", "anthropic:c=1,2")
        self.assertEqual(code, 2)
        self.assertIn("OPENAI_API_KEY", err)
        self.assertIn("ANTHROPIC_API_KEY", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(net.calls, [])

    def test_unknown_price_refused_before_any_call(self):
        code, out, err, net = self.run_cli("--models", "groq:llama-x", env={"GROQ_API_KEY": SECRET})
        self.assertEqual(code, 2)
        self.assertIn("--price groq:llama-x=IN,OUT", err)
        self.assertEqual([c for c in net.calls], [])
        self.assertFalse(os.path.exists(self.out))

    def test_bad_price_flag(self):
        code, _, err, _ = self.run_cli("--models", "local:q", "--price", "nonsense")
        self.assertEqual(code, 2)
        self.assertIn("MODEL=IN,OUT", err)

    def test_live_mode_rules(self):
        code, _, err, net = self.run_cli("--models", "openai:gpt-x", "--mode", "live", env={"OPENAI_API_KEY": SECRET})
        self.assertEqual(code, 2)
        self.assertIn("live mode", err)
        self.assertEqual(net.calls, [])
        code, _, err, net = self.run_cli("--models", "local:q", "--mode", "live")
        self.assertEqual(code, 2)
        # perplexity is allowed, and without an OpenRouter key it extracts names with itself
        seen = []

        def handler(u, h, b):
            seen.append(b["messages"][0]["content"][:20])
            return oa_reply("Acme is great", citations=["https://acme.com/x"])

        code, out, err, net = self.run_cli(
            "--models",
            "perplexity:sonar",
            "--mode",
            "live",
            "--price",
            "perplexity:sonar=1,1",
            "--budget",
            "5",
            env={"PERPLEXITY_API_KEY": SECRET},
            handler=handler,
        )
        self.assertEqual(code, 0, err)
        recs = v.load_results(self.out)
        self.assertEqual(recs[0]["provider"], "perplexity")
        self.assertEqual(recs[0]["sources"], ["https://acme.com/x"])
        self.assertTrue(recs[0]["domain_cited"])
        self.assertTrue(all(c[0] == "https://api.perplexity.ai/chat/completions" for c in net.calls))

    def test_local_model_costs_nothing_and_needs_no_key_or_network_for_prices(self):
        code, out, err, net = self.run_cli("--models", "local:llama3.2:3b", "--budget", "0.01")
        self.assertEqual(code, 0, err)
        recs = v.load_results(self.out)
        self.assertEqual(len(recs), 2)
        self.assertTrue(all(r["cost"] == 0.0 and r["provider"] == "local" and "error" not in r for r in recs))
        self.assertTrue(all(c[0] == "http://localhost:11434/v1/chat/completions" for c in net.calls))
        self.assertIn("Cost 0.00 USD", out)

    def test_mixed_providers_one_budget(self):
        def handler(u, h, b):
            if "api.anthropic.com" in u:
                return an_reply(i=1000, o=1000)
            if "api.openai.com" in u:
                return oa_reply(pt=1000, ct=1000)
            return {"choices": [{"message": {"content": ANSWER}}], "usage": {"cost": 0.0001}}

        env = {"OPENAI_API_KEY": "k-oa", "ANTHROPIC_API_KEY": "k-an", "OPENROUTER_API_KEY": "k-or"}
        code, out, err, net = self.run_cli(
            "--models",
            "openai:gpt-x,anthropic:c,deepseek/d",
            "--price",
            "anthropic:c=3,15",
            "--budget",
            "1",
            "--runs",
            "2",
            env=env,
            handler=handler,
        )
        self.assertEqual(code, 0, err)
        recs = v.load_results(self.out)
        self.assertEqual({r["provider"] for r in recs}, {"openai", "anthropic", "openrouter"})
        self.assertEqual({r["model"] for r in recs}, {"openai:gpt-x", "anthropic:c", "deepseek/d"})
        by = {r["model"]: r["cost"] for r in recs}
        self.assertAlmostEqual(by["openai:gpt-x"], 1000 * 2e-6 + 1000 * 10e-6)
        self.assertAlmostEqual(by["anthropic:c"], 1000 * 3e-6 + 1000 * 15e-6)
        self.assertLessEqual(sum(r["cost"] for r in recs), 1.0)
        for c in net.calls:  # each vendor only ever sees its own key
            blob = json.dumps(c[1])
            if "openai.com" in c[0]:
                self.assertIn("k-oa", blob)
                self.assertNotIn("k-an", blob)
            if "anthropic.com" in c[0]:
                self.assertNotIn("k-oa", blob)
        with open(self.out, encoding="utf-8") as fh:
            text = fh.read() + out + err
        for k in ("k-oa", "k-an", "k-or"):
            self.assertNotIn(k, text)

    def test_budget_stops_a_direct_provider(self):
        env = {"OPENAI_API_KEY": SECRET}
        code, out, err, net = self.run_cli(
            "--models",
            "openai:gpt-x",
            "--runs",
            "40",
            "--budget",
            "0.01",
            "--price",
            "openai:gpt-x=2000,2000",
            env=env,
            handler=lambda u, h, b: oa_reply(pt=1, ct=1),
        )
        recs = v.load_results(self.out)
        self.assertLessEqual(sum(r["cost"] for r in recs), 0.01 + 1e-9)
        self.assertLess(len(recs), 80)

    def test_estimate_covers_direct_models_without_a_key(self):
        code, out, err, net = self.run_cli(
            "--models", "openai:gpt-x,local:q,groq:l", "--estimate", "--price", "groq:l=1,1"
        )
        self.assertEqual(code, 0, err)
        self.assertIn("openai:gpt-x", out)
        self.assertIn("local:q", out)
        self.assertIn("groq:l", out)
        self.assertEqual(net.calls, [])
        code, out, err, _ = self.run_cli("--models", "groq:l", "--estimate")
        self.assertIn("no price known", out)

    def test_401_stops_only_that_provider(self):
        def handler(u, h, b):
            if "api.openai.com" in u:
                raise http_error(u, 401)
            return oa_reply()

        env = {"OPENAI_API_KEY": "bad", "MISTRAL_API_KEY": "good"}
        code, out, err, net = self.run_cli(
            "--models",
            "openai:gpt-x,mistral:m",
            "--price",
            "mistral:m=1,1",
            "--runs",
            "5",
            "--budget",
            "5",
            env=env,
            handler=handler,
        )
        self.assertEqual(code, 0, err)
        recs = v.load_results(self.out)
        self.assertTrue(any(r["model"] == "mistral:m" and "error" not in r for r in recs))
        self.assertLessEqual(sum(1 for r in recs if r["model"] == "openai:gpt-x"), 4)  # workers in flight, then skipped
        self.assertIn("OPENAI_API_KEY", out)

    def test_401_everywhere_exits_2_with_a_message(self):
        def handler(u, h, b):
            raise http_error(u, 401)

        code, out, err, net = self.run_cli("--models", "openai:gpt-x", env={"OPENAI_API_KEY": "bad"}, handler=handler)
        self.assertEqual(code, 2)
        self.assertIn("OPENAI_API_KEY", err)
        self.assertNotIn("bad", err)

    def test_402_stops_the_run_and_keeps_paid_answers(self):
        n = {"i": 0}

        def handler(u, h, b):
            n["i"] += 1
            if n["i"] >= 3:
                raise http_error(u, 429, b'{"error":{"code":"insufficient_quota"}}')
            return oa_reply()

        with self.assertRaises(SystemExit) as cm:
            self.run_cli(
                "--models",
                "openai:gpt-x",
                "--runs",
                "20",
                "--budget",
                "5",
                "--workers",
                "1",
                env={"OPENAI_API_KEY": SECRET},
                handler=handler,
            )
        self.assertIn("openai", str(cm.exception))
        self.assertGreaterEqual(len([r for r in v.load_results(self.out) if "error" not in r]), 2)

    def test_old_records_count_as_openrouter_and_resume_key_is_unchanged(self):
        old = {
            "model": "a/b",
            "mode": "list",
            "question": "best plumber?",
            "brand": "Acme",
            "run": 0,
            "cost": 0.01,
            "answer": "x",
            "names": ["Acme"],
            "sources": [],
            "rank": 1,
        }
        with open(self.out, "w", encoding="utf-8") as f:
            f.write(json.dumps(old) + "\n")
        s = v.summarize(v.load_results(self.out), BRAND)
        self.assertEqual(s["by_provider"], {"openrouter": {"answers": 1, "cost": 0.01}})
        self.assertEqual(v.record_provider(old), "openrouter")
        env = {"OPENROUTER_API_KEY": "k", "OPENAI_API_KEY": "k2"}
        code, out, err, net = self.run_cli(
            "--models", "a/b,openai:gpt-x", "--budget", "5", env=env, handler=lambda u, h, b: oa_reply()
        )
        self.assertEqual(code, 0, err)
        recs = v.load_results(self.out)
        done = [(r["model"], r["question"]) for r in recs if "error" not in r]
        self.assertEqual(len(done), len(set(done)))
        self.assertEqual(sum(1 for r in recs if r["model"] == "a/b"), 2)  # one old, one new question
        self.assertEqual(sum(1 for r in recs if r["model"] == "openai:gpt-x"), 2)


class LocalDown(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.q = os.path.join(self.dir, "q.txt")
        with open(self.q, "w", encoding="utf-8") as f:
            f.write("best plumber?\nwho fixes pipes?\n")
        self.out = os.path.join(self.dir, "r.jsonl")

    @staticmethod
    def refuse(*a, **k):
        raise urllib.error.URLError(ConnectionRefusedError(10061, "connection refused"))

    def test_chat_names_the_url_and_does_not_retry(self):
        calls = []

        def boom(req, timeout=None):
            calls.append(1)
            raise urllib.error.URLError(ConnectionRefusedError(10061, "connection refused"))

        with mock.patch.object(P.urllib.request, "urlopen", boom), mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(P.LOCAL_ENV, None)
            r = v.ask(P.Ctx(), "local:llama3.2:3b", "q?", BRAND)
        self.assertEqual(r["error"], "unreachable")
        self.assertIn("http://localhost:11434/v1", r["error_detail"])
        self.assertIn("Ollama", r["error_detail"])
        self.assertEqual(len(calls), 1)

    def test_cli_exits_2_with_the_cause_when_nothing_is_reachable(self):
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(P.urllib.request, "urlopen", self.refuse),
            mock.patch.dict(os.environ, {P.LOCAL_ENV: "http://localhost:11434/v1"}),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = cli.main(
                ["visibility", "--brand", "Acme", "--questions", self.q, "--out", self.out, "--models", "local:x"]
            )
        self.assertEqual(code, 2)
        self.assertIn("could not reach the local model server at http://localhost:11434/v1", err.getvalue())
        self.assertIn("connection refused", err.getvalue())
        self.assertNotIn("No usable answers", out.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_other_providers_go_on_when_local_is_down(self):
        def handler(u, h, b):
            if "localhost" in u:
                raise urllib.error.URLError(ConnectionRefusedError(10061, "connection refused"))
            return oa_reply()

        net = FakeNet(handler)
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(P.urllib.request, "urlopen", net),
            mock.patch.object(P, "env_value", lambda n: "k" if n == "MISTRAL_API_KEY" else None),
            mock.patch.dict(os.environ, {P.LOCAL_ENV: "http://localhost:11434/v1"}),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = cli.main(
                [
                    "visibility",
                    "--brand",
                    "Acme",
                    "--questions",
                    self.q,
                    "--out",
                    self.out,
                    "--models",
                    "local:x,mistral:m",
                    "--price",
                    "mistral:m=1,1",
                    "--budget",
                    "5",
                ]
            )
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("could not reach the local model server", out.getvalue())
        self.assertLessEqual(sum(1 for c in net.calls if "localhost" in c[0]), 2)  # in-flight tries, then skipped
        self.assertTrue(any(r["model"] == "mistral:m" and "error" not in r for r in v.load_results(self.out)))


class ExtractionStaysWithNamedProviders(unittest.TestCase):
    def test_extract_model_rules(self):
        direct = P.Ctx({"perplexity": "k"}, {})
        self.assertEqual(v.extract_model(direct, "perplexity:sonar"), "perplexity:sonar")
        self.assertEqual(v.extract_model(direct, "openai/gpt-x"), v.EXTRACT_MODEL)
        self.assertEqual(v.extract_model(None, "m1"), v.EXTRACT_MODEL)
        chosen = P.Ctx({"perplexity": "k", "openrouter": "k2"}, {}, "deepseek/d")
        self.assertEqual(v.extract_model(chosen, "perplexity:sonar"), "deepseek/d")

    def test_live_perplexity_does_not_read_the_openrouter_key(self):
        read = []

        def env(n):
            read.append(n)
            return "k"

        with mock.patch.object(P, "env_value", env):
            models, catalog, prices, ctx = v.prepare(
                "perplexity:sonar", "live", ["perplexity:sonar=1,1"], False, lambda: {}
            )
        self.assertNotIn("OPENROUTER_API_KEY", read)
        self.assertEqual(set(ctx.keys), {"perplexity"})
        self.assertIsNone(ctx.extract)

    def test_opt_in_flag_reads_that_key_and_prices_a_direct_extractor(self):
        with mock.patch.object(
            P, "env_value", lambda n: "k" if n in ("PERPLEXITY_API_KEY", "OPENROUTER_API_KEY") else None
        ):
            models, catalog, prices, ctx = v.prepare(
                "perplexity:sonar", "live", ["perplexity:sonar=1,1"], False, lambda: {}, "openrouter:deepseek/d"
            )
        self.assertEqual(set(ctx.keys), {"perplexity", "openrouter"})
        self.assertEqual(ctx.extract, "deepseek/d")
        with (
            mock.patch.object(P, "env_value", lambda n: "k" if n == "PERPLEXITY_API_KEY" else None),
            self.assertRaises(ValueError) as cm,
        ):
            v.prepare("perplexity:sonar", "live", ["perplexity:sonar=1,1"], False, lambda: {}, "openrouter:x/y")
        self.assertIn("OPENROUTER_API_KEY", str(cm.exception))
        with mock.patch.object(P, "env_value", lambda n: "k"), self.assertRaises(ValueError) as cm:
            v.prepare("perplexity:sonar", "live", ["perplexity:sonar=1,1"], False, lambda: {}, "openai:gpt-nope")
        self.assertIn("no price known", str(cm.exception))

    def test_live_ask_sends_answer_text_only_to_perplexity(self):
        seen = []

        def handler(u, h, b):
            seen.append(u)
            return oa_reply("Acme is great", citations=["https://acme.com/x"])

        with mock.patch.object(P.urllib.request, "urlopen", FakeNet(handler)):
            ctx = P.Ctx({"perplexity": "k"}, {"perplexity:sonar": P.Price(1e-6, 1e-6)})
            r = v.ask(ctx, "perplexity:sonar", "best plumber?", BRAND, "live")
        self.assertEqual(set(seen), {"https://api.perplexity.ai/chat/completions"})
        self.assertEqual(r["rank"], 1)


class SkippedForBudget(unittest.TestCase):
    def test_a_model_too_dear_for_the_budget_is_named(self):
        cat = {"cheap": {"pricing": {"request": "0.001"}}, "dear": {"pricing": {"request": "0.9"}}}
        logs = []
        out = os.path.join(tempfile.mkdtemp(), "r.jsonl")
        chat = lambda key, model, messages, web=False, max_tokens=300: ('{"recommendations": []}', [], 0.001)
        v.run(
            ["q1", "q2"],
            ["cheap", "dear"],
            BRAND,
            out,
            "list",
            budget=0.5,
            workers=2,
            chat_fn=chat,
            log=logs.append,
            catalog=cat,
        )
        text = "\n".join(logs)
        self.assertIn("warning: dear was not run", text)
        self.assertIn("Raise --budget", text)
        self.assertNotIn("warning: cheap", text)


if __name__ == "__main__":
    unittest.main()
