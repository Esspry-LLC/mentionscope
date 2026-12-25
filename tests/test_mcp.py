"""The MCP server: protocol (both eras), every tool with fakes, the spend guard, and a real-pipe subprocess check."""

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from mentionscope import mcp, scanner
from mentionscope import visibility as v

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}
EMPTY = '{"recommendations": ["Acme", "Rival"]}'


def fake_scan(target):
    f = [scanner.Finding("robots", 10, False, "blocks GPTBot"), scanner.Finding("llms", 5, True, "ok")]
    return scanner.Report(target, "https://" + target + "/", 200, f)


def fake_audit(target, limit=10):
    return {
        "site": "x.test",
        "homepage": "https://x.test/",
        "discovery": "sitemap",
        "limit": limit,
        "summary": {"pages": 0},
        "pages": [],
        "skipped": [],
        "fixes": [],
    }


class Chat:
    def __init__(self, cost=0.01):
        self.cost, self.calls = cost, 0

    def __call__(self, key, model, messages, web=False, max_tokens=300):
        self.calls += 1
        return EMPTY, [], self.cost


def call(srv, name, args, modern=False, mid=1):
    params = {"name": name, "arguments": args}
    if modern:
        params["_meta"] = META
    r = srv.handle({"jsonrpc": "2.0", "id": mid, "method": "tools/call", "params": params})
    return r["result"]


def text(res):
    return res["content"][0]["text"]


class Protocol(unittest.TestCase):
    def setUp(self):
        self.srv = mcp.Server(log=lambda m: None)

    def req(self, method, params=None, mid=1):
        msg = {"jsonrpc": "2.0", "id": mid, "method": method}
        if params is not None:
            msg["params"] = params
        return self.srv.handle(msg)

    def test_legacy_initialize(self):
        r = self.req(
            "initialize",
            {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "c", "version": "1"}},
        )
        res = r["result"]
        self.assertEqual(res["protocolVersion"], "2025-11-25")
        self.assertIn("tools", res["capabilities"])
        self.assertEqual(res["serverInfo"]["name"], "mentionscope")
        self.assertNotIn("resultType", res)
        self.assertIsNone(self.srv.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_initialize_with_unknown_version_answers_with_ours(self):
        r = self.req("initialize", {"protocolVersion": "1999-01-01"})
        self.assertEqual(r["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(self.req("initialize", {})["error"]["code"], -32602)

    def test_modern_discover_and_requests(self):
        r = self.req("server/discover", {"_meta": META})["result"]
        self.assertEqual(r["resultType"], "complete")
        self.assertIn("2026-07-28", r["supportedVersions"])
        self.assertEqual(r["_meta"]["io.modelcontextprotocol/serverInfo"]["name"], "mentionscope")
        self.assertIn("tools", r["capabilities"])
        # a probe without _meta still gets an answer
        self.assertIn("supportedVersions", self.req("server/discover")["result"])
        t = self.req("tools/list", {"_meta": META})["result"]
        self.assertEqual(t["resultType"], "complete")
        self.assertEqual(len(t["tools"]), 9)
        p = self.req("ping", {"_meta": META})["result"]
        self.assertEqual(p["resultType"], "complete")

    def test_modern_meta_errors(self):
        r = self.req("tools/list", {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}})
        self.assertEqual(r["error"]["code"], -32602)
        bad = dict(META, **{"io.modelcontextprotocol/protocolVersion": "2030-01-01"})
        r = self.req("tools/list", {"_meta": bad})
        self.assertEqual(r["error"]["code"], -32022)
        self.assertEqual(r["error"]["data"]["requested"], "2030-01-01")
        self.assertIn("2026-07-28", r["error"]["data"]["supported"])

    def test_ping_and_unknown_method(self):
        self.assertEqual(self.req("ping", mid="abc"), {"jsonrpc": "2.0", "id": "abc", "result": {}})
        self.assertEqual(self.req("nope/nothing")["error"]["code"], -32601)
        self.assertIsNone(self.srv.handle({"jsonrpc": "2.0", "method": "notifications/whatever"}))
        self.assertIsNone(self.srv.handle({"jsonrpc": "2.0", "id": 5, "result": {}}))  # a response, not a request

    def test_invalid_requests(self):
        self.assertEqual(self.srv.handle({"id": 1, "method": "ping"})["error"]["code"], -32600)
        self.assertEqual(self.srv.handle([1])["error"]["code"], -32600)
        self.assertEqual(self.req("tools/call", [1])["error"]["code"], -32602)

    def test_unknown_tool_is_a_protocol_error(self):
        r = self.req("tools/call", {"name": "nope", "arguments": {}})
        self.assertEqual(r["error"]["code"], -32602)
        self.assertIn("Unknown tool", r["error"]["message"])
        self.assertEqual(self.req("tools/call", {})["error"]["code"], -32602)

    def test_tools_list_is_valid(self):
        tools = self.req("tools/list")["result"]["tools"]
        self.assertEqual(
            [t["name"] for t in tools],
            [
                "scan",
                "pages",
                "questions",
                "fix",
                "estimate",
                "visibility_start",
                "visibility_status",
                "visibility_report",
                "compare",
            ],
        )
        names = set()
        for t in tools:
            self.assertRegex(t["name"], r"^[A-Za-z0-9_.-]{1,64}$")
            self.assertNotIn(t["name"], names)
            names.add(t["name"])
            sch = t["inputSchema"]
            self.assertEqual(sch["type"], "object")
            self.assertIs(sch["additionalProperties"], False)
            self.assertTrue(set(sch["required"]) <= set(sch["properties"]), t["name"])
            self.assertGreater(len(t["description"]), 40)
            self.assertTrue(t["title"])
            ann = t["annotations"]
            self.assertEqual(ann["title"], t["title"])
            self.assertIn(ann["readOnlyHint"], (True, False))
            self.assertIn(ann["openWorldHint"], (True, False))
            json.dumps(t)
        by = {t["name"]: t for t in tools}
        for n in ("scan", "pages", "questions", "estimate", "visibility_status", "visibility_report", "compare"):
            self.assertTrue(by[n]["annotations"]["readOnlyHint"], n)
        self.assertFalse(by["fix"]["annotations"]["readOnlyHint"])
        self.assertFalse(by["visibility_start"]["annotations"]["readOnlyHint"])
        self.assertTrue(by["visibility_start"]["annotations"]["openWorldHint"])
        self.assertIn("SPENDS", by["visibility_start"]["description"])
        self.assertIn("MUST", by["visibility_start"]["description"])
        self.assertEqual(
            set(by["visibility_start"]["inputSchema"]["required"]),
            {"questions", "brand", "models", "budget_usd", "confirm_spend"},
        )
        for t in tools:  # keys never travel as arguments
            self.assertFalse([k for k in t["inputSchema"]["properties"] if "key" in k.lower() or "token" in k.lower()])


class Annotations(unittest.TestCase):
    """The hints clients use to decide what needs a confirmation: each tool has exactly these four values."""

    #            readOnly destructive idempotent openWorld
    EXPECTED = {
        "scan": (True, False, True, True),  # GETs the named site
        "pages": (True, False, True, True),
        "questions": (True, False, True, False),  # pure computation
        "fix": (False, True, True, False),  # writes files; overwrite=true replaces existing ones
        "estimate": (True, False, True, True),  # downloads OpenRouter's public price list
        "visibility_start": (False, False, False, True),  # spends money; each call starts a new job
        "visibility_status": (True, False, True, False),
        "visibility_report": (True, False, True, False),
        "compare": (True, False, True, False),
    }

    def test_every_tool_has_the_expected_hints(self):
        self.assertEqual(set(self.EXPECTED), {t["name"] for t in mcp.TOOLS})
        for t in mcp.TOOLS:
            a = t["annotations"]
            got = (a["readOnlyHint"], a["destructiveHint"], a["idempotentHint"], a["openWorldHint"])
            self.assertEqual(got, self.EXPECTED[t["name"]], t["name"])
            self.assertEqual(set(a), {"title", "readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"})

    def test_read_only_tools_are_never_marked_destructive(self):
        for t in mcp.TOOLS:
            if t["annotations"]["readOnlyHint"]:
                self.assertFalse(t["annotations"]["destructiveHint"], t["name"])

    def test_every_argument_is_described(self):
        for t in mcp.TOOLS:
            for name, schema in t["inputSchema"]["properties"].items():
                self.assertTrue(schema.get("description"), f"{t['name']}.{name} has no description")

    def test_hints_reach_the_client_in_both_protocol_eras(self):
        legacy = mcp.Server().handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        modern = mcp.Server().handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": META}})
        for resp in (legacy, modern):
            tools = {t["name"]: t for t in resp["result"]["tools"]}
            self.assertFalse(tools["visibility_start"]["annotations"]["readOnlyHint"])
            self.assertTrue(tools["visibility_start"]["annotations"]["openWorldHint"])
            self.assertTrue(tools["fix"]["annotations"]["destructiveHint"])


class Tools(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.chat = Chat()
        self.srv = mcp.Server(
            root=self.dir,
            chat_fn=self.chat,
            catalog_fn=lambda: {"a/b": {"pricing": {"prompt": "0.000001", "completion": "0.000002"}}},
            scan_fn=fake_scan,
            audit_fn=fake_audit,
            log=lambda m: None,
        )

    def wait(self, job_id, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            st = call(self.srv, "visibility_status", {"job_id": job_id})["structuredContent"]
            if st["state"] != "running":
                return st
            time.sleep(0.02)
        self.fail("job did not finish")

    def test_scan(self):
        r = call(self.srv, "scan", {"target": "acme.test"})
        self.assertFalse(r["isError"])
        self.assertEqual(r["structuredContent"]["domain"], "acme.test")
        self.assertIn("readiness", text(r))
        self.assertTrue(call(self.srv, "scan", {})["isError"])

    def test_pages(self):
        r = call(self.srv, "pages", {"target": "x.test", "limit": 3}, modern=True)
        self.assertFalse(r["isError"])
        self.assertEqual(r["structuredContent"]["limit"], 3)
        bad = call(self.srv, "pages", {"target": "x.test", "limit": 500})
        self.assertTrue(bad["isError"])
        self.assertIn("at most 50", text(bad))

    def test_questions(self):
        r = call(self.srv, "questions", {"services": ["plumber"], "places": ["Boston"]})
        qs = r["structuredContent"]["questions"]
        self.assertTrue(qs and all("plumber" in q for q in qs))
        self.assertEqual(text(r).splitlines(), qs)
        self.assertTrue(call(self.srv, "questions", {"services": []})["isError"])
        self.assertTrue(call(self.srv, "questions", {"services": ["x"], "lang": "xx"})["isError"])

    def test_fix_writes_and_refuses_to_overwrite(self):
        facts = {"name": "Acme", "url": "https://acme.test"}
        out = os.path.join(self.dir, "fixes")
        r = call(self.srv, "fix", {"facts": facts, "out_dir": out})
        self.assertFalse(r["isError"], text(r))
        files = r["structuredContent"]["files"]
        self.assertEqual(sorted(os.path.basename(f) for f in files), ["llms.txt", "robots-ai.txt", "schema.html"])
        self.assertTrue(all(os.path.isfile(f) for f in files))
        with open(files[0], "w", encoding="utf-8") as fh:
            fh.write("mine")
        again = call(self.srv, "fix", {"facts": facts, "out_dir": out})
        self.assertTrue(again["isError"])
        self.assertIn("overwrite=true", text(again))
        with open(files[0], encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "mine")
        over = call(self.srv, "fix", {"facts": facts, "out_dir": out, "overwrite": True})
        self.assertFalse(over["isError"])

    def test_fix_bad_input(self):
        out = os.path.join(self.dir, "o")
        self.assertTrue(call(self.srv, "fix", {"out_dir": out})["isError"])
        self.assertTrue(call(self.srv, "fix", {"facts": {"name": "A"}, "out_dir": out})["isError"])  # no url
        self.assertFalse(os.path.exists(out))
        self.assertTrue(
            call(self.srv, "fix", {"facts_path": os.path.join(self.dir, "none.json"), "out_dir": out})["isError"]
        )
        p = os.path.join(self.dir, "f.json")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("{nope")
        r = call(self.srv, "fix", {"facts_path": p, "out_dir": out})
        self.assertTrue(r["isError"])
        self.assertNotIn("Traceback", text(r))

    def test_estimate_is_free_and_keyless(self):
        with mock.patch.object(v.P, "env_value", lambda n: None):
            r = call(self.srv, "estimate", {"questions": ["q1", "q2"], "models": "a/b,local:q", "runs": 2})
        self.assertFalse(r["isError"], text(r))
        s = r["structuredContent"]
        self.assertEqual(s["queries"], 8)
        self.assertGreater(s["total_usd"], 0)
        self.assertEqual({m["model"] for m in s["models"]}, {"a/b", "local:q"})
        self.assertEqual(self.chat.calls, 0)

    def test_estimate_bad_input(self):
        self.assertTrue(call(self.srv, "estimate", {"questions": []})["isError"])
        r = call(self.srv, "estimate", {"questions": ["q"], "models": "nope:x"})
        self.assertTrue(r["isError"])
        self.assertIn("unknown provider", text(r))
        self.assertTrue(call(self.srv, "estimate", {"questions": "/no/such/file.txt"})["isError"])
        self.assertTrue(
            call(self.srv, "estimate", {"questions": ["q"], "price": ["bad"], "models": "local:q"})["isError"]
        )

    def start_args(self, **kw):
        a = {
            "questions": ["best plumber?", "who fixes pipes?"],
            "brand": "Acme",
            "models": "local:m",
            "budget_usd": 1.0,
            "confirm_spend": True,
            "out": os.path.join(self.dir, "r.jsonl"),
        }
        a.update(kw)
        return a

    def test_start_refuses_without_confirm(self):
        for bad in ({"confirm_spend": False}, {"confirm_spend": "true"}, {"confirm_spend": 1}):
            r = call(self.srv, "visibility_start", self.start_args(**bad))
            self.assertTrue(r["isError"], bad)
        a = self.start_args()
        del a["confirm_spend"]
        r = call(self.srv, "visibility_start", a)
        self.assertTrue(r["isError"])
        self.assertIn("confirm_spend", text(r))
        self.assertEqual(self.chat.calls, 0)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "r.jsonl")))
        self.assertEqual(self.srv.jobs, {})

    def test_start_bad_input(self):
        self.assertTrue(call(self.srv, "visibility_start", self.start_args(budget_usd=0))["isError"])
        self.assertTrue(call(self.srv, "visibility_start", self.start_args(budget_usd="5"))["isError"])
        self.assertTrue(
            call(self.srv, "visibility_start", self.start_args(api_key="x"))["isError"]
        )  # keys are not arguments
        r = call(self.srv, "visibility_start", self.start_args(models="openai:gpt-x"))
        self.assertTrue(r["isError"])
        self.assertTrue("OPENAI_API_KEY" in text(r) or "price" in text(r))
        self.assertEqual(self.chat.calls, 0)

    def test_job_lifecycle_and_report(self):
        r = call(self.srv, "visibility_start", self.start_args(runs=2))
        self.assertFalse(r["isError"], text(r))
        info = r["structuredContent"]
        self.assertEqual(info["total"], 4)
        st = self.wait(info["job_id"])
        self.assertEqual(st["state"], "finished")
        self.assertEqual((st["done"], st["total"]), (4, 4))
        self.assertEqual(st["spent_usd"], 0.04)
        self.assertEqual(st["budget_usd"], 1.0)
        rep = call(self.srv, "visibility_report", {"job_id": info["job_id"]})
        self.assertFalse(rep["isError"])
        self.assertIn("AI visibility: Acme", text(rep))
        self.assertEqual(rep["structuredContent"]["answers"], 4)
        by_path = call(
            self.srv, "visibility_report", {"results": info["results_file"], "brand": "Acme", "domain": "acme.com"}
        )
        self.assertEqual(by_path["structuredContent"]["domain"], "acme.com")
        # start again on the same file: resume, nothing new is paid
        calls = self.chat.calls
        r2 = call(self.srv, "visibility_start", self.start_args(runs=2))
        self.assertEqual(self.wait(r2["structuredContent"]["job_id"])["state"], "finished")
        self.assertEqual(self.chat.calls, calls)

    def test_budget_is_enforced(self):
        self.chat.cost = 0.05
        qs = [f"question {i}" for i in range(40)]
        r = call(self.srv, "visibility_start", self.start_args(questions=qs, budget_usd=0.2))
        st = self.wait(r["structuredContent"]["job_id"])
        self.assertEqual(st["state"], "stopped")
        self.assertLessEqual(st["spent_usd"], 0.2 + 1e-9)
        self.assertLess(st["done"], 40)
        self.assertIn("budget", st["message"])

    def test_status_and_report_bad_input(self):
        self.assertTrue(call(self.srv, "visibility_status", {"job_id": "nope"})["isError"])
        self.assertTrue(call(self.srv, "visibility_status", {})["isError"])
        self.assertTrue(call(self.srv, "visibility_report", {})["isError"])
        self.assertTrue(
            call(self.srv, "visibility_report", {"results": os.path.join(self.dir, "none.jsonl"), "brand": "A"})[
                "isError"
            ]
        )
        self.assertTrue(call(self.srv, "visibility_report", {"results": "x.jsonl"})["isError"])  # brand missing

    def test_failed_job_reports_failure(self):
        def boom(key, model, messages, web=False, max_tokens=300):
            raise SystemExit("local says credit ran out")

        srv = mcp.Server(root=self.dir, chat_fn=boom, log=lambda m: None)
        r = call(srv, "visibility_start", self.start_args())
        end = time.time() + 5
        while time.time() < end and srv.jobs[r["structuredContent"]["job_id"]]["thread"].is_alive():
            time.sleep(0.01)
        st = call(srv, "visibility_status", {"job_id": r["structuredContent"]["job_id"]})["structuredContent"]
        self.assertEqual(st["state"], "failed")
        self.assertIn("credit", st["message"])

    def test_compare(self):
        a = os.path.join(self.dir, "a.jsonl")
        b = os.path.join(self.dir, "b.jsonl")
        for path, names in ((a, ["Rival"]), (b, ["Acme"])):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "model": "m",
                            "mode": "list",
                            "question": "best plumber?",
                            "brand": "Acme",
                            "run": 0,
                            "cost": 0,
                            "answer": "x",
                            "names": names,
                            "sources": [],
                        }
                    )
                    + "\n"
                )
        r = call(self.srv, "compare", {"before": a, "after": b, "brand": "Acme"})
        self.assertFalse(r["isError"], text(r))
        self.assertEqual(r["structuredContent"]["pairs"], 1)
        self.assertEqual(len(r["structuredContent"]["gained"]), 1)
        self.assertTrue(
            call(self.srv, "compare", {"before": a, "after": os.path.join(self.dir, "none"), "brand": "A"})["isError"]
        )
        self.assertTrue(call(self.srv, "compare", {"before": a, "after": b})["isError"])

    def test_no_traceback_in_unexpected_errors(self):
        srv = mcp.Server(scan_fn=lambda t: 1 / 0, log=lambda m: None)
        r = call(srv, "scan", {"target": "x.test"})
        self.assertTrue(r["isError"])
        self.assertNotIn("Traceback", text(r))
        self.assertNotIn("zero", text(r))


class PathsStayInsideTheFolder(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self.outside = os.path.realpath(tempfile.mkdtemp())
        self.chat = Chat()
        self.srv = mcp.Server(root=self.dir, chat_fn=self.chat, log=lambda m: None)
        self.facts = {"name": "Acme", "url": "https://acme.test"}

    def start(self, **kw):
        a = {"questions": ["q1?"], "brand": "Acme", "models": "local:m", "budget_usd": 1.0, "confirm_spend": True}
        a.update(kw)
        return call(self.srv, "visibility_start", a)

    def test_fix_out_dir_traversal_and_absolute_paths_are_refused(self):
        for bad in ("../escape", "a/../../escape", os.path.join(self.outside, "x"), self.outside, "..\\escape"):
            with self.subTest(bad):
                r = call(self.srv, "fix", {"facts": self.facts, "out_dir": bad})
                self.assertTrue(r["isError"])
                # On POSIX "..\\escape" is one odd file name, not a parent step: either refusal is right.
                self.assertTrue("outside the server's working folder" in text(r) or "'..' segment" in text(r), text(r))
                self.assertNotIn("Traceback", text(r))
        self.assertEqual(os.listdir(self.outside), [])
        self.assertEqual(os.listdir(self.dir), [])

    def test_path_messages_say_what_failed(self):
        absolute = call(self.srv, "fix", {"facts": self.facts, "out_dir": self.outside})
        self.assertIn("outside the server's working folder", text(absolute))
        self.assertNotIn("'..'", text(absolute))
        inside_dots = call(self.srv, "fix", {"facts": self.facts, "out_dir": "a/../b"})
        self.assertTrue(inside_dots["isError"])
        self.assertIn("'..' segment", text(inside_dots))
        self.assertNotIn("outside", text(inside_dots))

    def test_visibility_report_requires_a_jsonl_file(self):
        with open(os.path.join(self.dir, "notes.txt"), "w", encoding="utf-8") as f:
            f.write("{}\n")
        r = call(self.srv, "visibility_report", {"results": "notes.txt", "brand": "Acme"})
        self.assertTrue(r["isError"])
        self.assertIn("must end in .jsonl", text(r))

    def test_fix_inside_the_folder_works_relative_and_absolute(self):
        r = call(self.srv, "fix", {"facts": self.facts, "out_dir": "sub/fixes"})
        self.assertFalse(r["isError"], text(r))
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "sub", "fixes", "llms.txt")))
        r = call(self.srv, "fix", {"facts": self.facts, "out_dir": os.path.join(self.dir, "abs"), "overwrite": True})
        self.assertFalse(r["isError"], text(r))

    def test_facts_path_and_questions_file_must_be_inside_too(self):
        secret = os.path.join(self.outside, "secret.txt")
        with open(secret, "w", encoding="utf-8") as f:
            f.write("do not read me\n")
        self.assertTrue(call(self.srv, "fix", {"facts_path": secret, "out_dir": "o"})["isError"])
        r = call(self.srv, "estimate", {"questions": secret, "models": "local:q"})
        self.assertTrue(r["isError"])
        self.assertNotIn("do not read me", text(r))
        for tool, args in (
            ("visibility_report", {"results": secret, "brand": "A"}),
            ("compare", {"before": secret, "after": secret, "brand": "A"}),
        ):
            r = call(self.srv, tool, args)
            self.assertTrue(r["isError"], tool)

    def test_out_must_be_a_jsonl_inside_the_folder(self):
        for bad in ("../x.jsonl", os.path.join(self.outside, "x.jsonl"), "notes.txt", "x.json", "sub"):
            with self.subTest(bad):
                os.makedirs(os.path.join(self.dir, "sub"), exist_ok=True)
                r = self.start(out=bad)
                self.assertTrue(r["isError"], bad)
        self.assertEqual(self.srv.jobs, {})
        self.assertEqual(self.chat.calls, 0)
        self.assertEqual(os.listdir(self.outside), [])

    def test_out_will_not_append_to_a_file_that_is_not_a_results_file(self):
        for name, content in (
            ("notes.jsonl", "just my notes\n"),
            ("json.jsonl", '{"a": 1}\n'),
            ("list.jsonl", "[1]\n"),
        ):
            path = os.path.join(self.dir, name)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            r = self.start(out=name)
            self.assertTrue(r["isError"], name)
            self.assertIn("not a mentionscope results file", text(r))
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), content)
        self.assertEqual(self.chat.calls, 0)

    def test_out_appends_to_a_real_results_file_and_to_a_new_or_empty_one(self):
        rec = {
            "model": "local:m",
            "mode": "list",
            "question": "old?",
            "brand": "Acme",
            "run": 0,
            "cost": 0.0,
            "answer": "x",
            "names": [],
            "sources": [],
        }
        old = os.path.join(self.dir, "old.jsonl")
        with open(old, "w", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        empty = os.path.join(self.dir, "empty.jsonl")
        open(empty, "w").close()
        for name in ("old.jsonl", "empty.jsonl", "new.jsonl", "deep/er/new2.jsonl"):
            r = self.start(out=name)
            self.assertFalse(r["isError"], f"{name}: {text(r)}")
            job = self.srv.jobs[r["structuredContent"]["job_id"]]
            job["thread"].join(10)
        with open(old, encoding="utf-8") as f:
            self.assertEqual(len(f.read().splitlines()), 2)  # the old record kept, one new answer appended

    def test_symlink_out_of_the_folder_is_refused(self):
        link = os.path.join(self.dir, "link")
        try:
            os.symlink(self.outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available here")
        r = call(self.srv, "fix", {"facts": self.facts, "out_dir": "link/x"})
        self.assertTrue(r["isError"])
        self.assertEqual(os.listdir(self.outside), [])

    def test_a_symlinked_output_file_is_refused_even_with_overwrite(self):
        target = os.path.join(self.outside, "victim.txt")
        with open(target, "w", encoding="utf-8") as f:
            f.write("keep me")
        out = os.path.join(self.dir, "out")
        os.makedirs(out)
        try:
            os.symlink(target, os.path.join(out, "llms.txt"))
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available here")
        for overwrite in (False, True):
            r = call(self.srv, "fix", {"facts": self.facts, "out_dir": "out", "overwrite": overwrite})
            self.assertTrue(r["isError"], overwrite)
        with open(target, encoding="utf-8") as f:
            self.assertEqual(f.read(), "keep me")

    def test_a_link_in_the_output_folder_is_refused_without_needing_real_symlinks(self):
        # Creating a symlink needs a privilege on Windows, so this also checks the logic with islink faked.
        with mock.patch("mentionscope.fixgen.os.path.islink", lambda p: p.endswith("llms.txt")):
            r = call(self.srv, "fix", {"facts": self.facts, "out_dir": "linked", "overwrite": True})
        self.assertTrue(r["isError"])
        self.assertIn("symbolic link", text(r))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "linked", "llms.txt")))

    def test_missing_file_message_is_plain(self):
        r = call(self.srv, "compare", {"before": "nope1.jsonl", "after": "nope2.jsonl", "brand": "A"})
        self.assertTrue(r["isError"])
        self.assertNotIn("Errno", text(r))
        self.assertNotIn("\\\\", text(r))


class JsonRpcIds(unittest.TestCase):
    def test_bad_ids_are_invalid_requests(self):
        srv = mcp.Server(log=lambda m: None)
        for bad in (True, None, 1.5, [1], {}):
            r = srv.handle({"jsonrpc": "2.0", "id": bad, "method": "ping"})
            self.assertEqual(r["error"]["code"], -32600, bad)
            self.assertIsNone(r["id"])
        self.assertEqual(srv.handle({"jsonrpc": "2.0", "id": 0, "method": "ping"})["result"], {})


class Loop(unittest.TestCase):
    def run_serve(self, lines):
        out = io.StringIO()
        mcp.serve(io.StringIO("".join(lines)), out, mcp.Server(scan_fn=fake_scan, log=lambda m: None))
        return [json.loads(x) for x in out.getvalue().splitlines()]

    def test_lines_in_lines_out(self):
        msgs = self.run_serve(
            [
                '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}}\n',
                '{"jsonrpc":"2.0","method":"notifications/initialized"}\n',
                "\n",
                "not json\n",
                "[1,2]\n",
                '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"scan","arguments":{"target":"a.test"}}}\n',
                '{"jsonrpc":"2.0","id":3,"method":"ping"}\n',
            ]
        )
        by = {m.get("id"): m for m in msgs}
        self.assertIn("result", by[1])
        codes = sorted(m["error"]["code"] for m in msgs if "error" in m)
        self.assertEqual(codes, [-32700, -32600])
        self.assertFalse(by[2]["result"]["isError"])
        self.assertEqual(by[3]["result"], {})

    def test_cancelled_call_gets_no_answer(self):
        out = io.StringIO()

        def slow(t):
            time.sleep(0.3)
            return fake_scan(t)

        lines = [
            '{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"scan","arguments":{"target":"a.test"}}}\n',
            '{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":7}}\n',
        ]
        mcp.serve(io.StringIO("".join(lines)), out, mcp.Server(scan_fn=slow, log=lambda m: None))
        self.assertEqual(out.getvalue(), "")


class Subprocess(unittest.TestCase):
    def test_real_pipes(self):
        env = dict(os.environ, PYTHONPATH=ROOT, PYTHONIOENCODING="cp1254")
        for k in list(env):
            if k.endswith("_API_KEY"):
                del env[k]
        p = subprocess.Popen(
            [sys.executable, "-m", "mentionscope", "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "questions", "arguments": {"services": ["Café"], "places": ["İzmir"]}},
            },
            {"jsonrpc": "2.0", "id": 4, "method": "server/discover", "params": {"_meta": META}},
        ]
        payload = "".join(json.dumps(m) + "\n" for m in msgs).encode()
        out, err = p.communicate(payload, timeout=60)  # closing stdin is the EOF the server must exit on
        self.assertEqual(p.returncode, 0, err.decode("utf-8", "replace"))
        raw = out.decode("utf-8")
        self.assertNotIn("\r", raw)
        lines = raw.split("\n")
        self.assertEqual(lines[-1], "")
        got = {}
        for ln in lines[:-1]:
            obj = json.loads(ln)  # every stdout line is one JSON message, nothing else
            self.assertEqual(obj["jsonrpc"], "2.0")
            got[obj["id"]] = obj
        self.assertEqual(set(got), {1, 2, 3, 4})
        self.assertEqual(len(got[2]["result"]["tools"]), 9)
        self.assertFalse(got[3]["result"]["isError"])
        self.assertIn("Café", got[3]["result"]["content"][0]["text"])
        self.assertEqual(got[4]["result"]["resultType"], "complete")


if __name__ == "__main__":
    unittest.main()
