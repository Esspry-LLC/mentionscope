"""schemas/*.json describe the real outputs. A small stdlib validator checks real records and summaries
against them (required fields, types, enums, ranges), so the schemas cannot drift from the code."""

import json
import os
import tempfile
import unittest
import urllib.error

from mentionscope import visibility as v

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRAND = v.Brand("Acme Plumbing", ["Acme"], domain="acme.com")


def schema(name):
    with open(os.path.join(ROOT, "schemas", f"{name}.schema.json"), encoding="utf-8") as f:
        return json.load(f)


def type_ok(value, t):
    return {
        "string": lambda x: isinstance(x, str),
        "integer": lambda x: isinstance(x, int) and not isinstance(x, bool),
        "number": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool),
        "boolean": lambda x: isinstance(x, bool),
        "null": lambda x: x is None,
        "array": lambda x: isinstance(x, list),
        "object": lambda x: isinstance(x, dict),
    }[t](value)


def validate(value, sch, root, path="$"):
    """The subset of JSON Schema the files use. Returns a list of problems (empty when valid)."""
    if "$ref" in sch:
        node = root
        for part in sch["$ref"].lstrip("#/").split("/"):
            node = node[part]
        return validate(value, node, root, path)
    out = []
    t = sch.get("type")
    if t is not None:
        types = [t] if isinstance(t, str) else t
        if not any(type_ok(value, x) for x in types):
            return [f"{path}: expected {types}, got {type(value).__name__} ({value!r:.40})"]
    if "enum" in sch and value not in sch["enum"]:
        out.append(f"{path}: {value!r} not in {sch['enum']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in sch and value < sch["minimum"]:
            out.append(f"{path}: {value} below {sch['minimum']}")
        if "maximum" in sch and value > sch["maximum"]:
            out.append(f"{path}: {value} above {sch['maximum']}")
    if isinstance(value, dict):
        for k in sch.get("required", []):
            if k not in value:
                out.append(f"{path}: missing '{k}'")
        props = sch.get("properties", {})
        extra = sch.get("additionalProperties", True)
        for k, x in value.items():
            if k in props:
                out += validate(x, props[k], root, f"{path}.{k}")
            elif isinstance(extra, dict):
                out += validate(x, extra, root, f"{path}.{k}")
            elif extra is False:
                out.append(f"{path}: unexpected field '{k}'")
    if isinstance(value, list):
        if "minItems" in sch and len(value) < sch["minItems"]:
            out.append(f"{path}: fewer than {sch['minItems']} items")
        if "maxItems" in sch and len(value) > sch["maxItems"]:
            out.append(f"{path}: more than {sch['maxItems']} items")
        for i, x in enumerate(value):
            if "prefixItems" in sch and i < len(sch["prefixItems"]):
                out += validate(x, sch["prefixItems"][i], root, f"{path}[{i}]")
            elif "items" in sch:
                out += validate(x, sch["items"], root, f"{path}[{i}]")
    return out


def fake_chat(key, model, messages, web=False, max_tokens=300):
    q = messages[-1]["content"]
    if "boom" in q:
        raise urllib.error.HTTPError("https://x", 404, "not found", {}, None)
    if "garbage" in q and not web:
        return "I do not know", [], 0.001
    names = ["Acme Plumbing", "Rival Pipes"] if "best" in q or "Acme" in q else ["Rival Pipes", "Other Co"]
    if web:
        if messages[0]["role"] == "system":  # the name-extraction step
            return json.dumps({"recommendations": names}), [], 0.0005
        return "Try " + ", ".join(names), ["https://acme.com/a", "https://review.example/x"], 0.01
    return json.dumps({"recommendations": names}), [], 0.001


def run_file(path, mode="list", questions=None, models=("m/a", "m/b"), runs=2):
    qs = questions or [
        "best plumber in Boston",
        "cheap plumber near me",
        "is Acme Plumbing reliable?",
        "garbage",
        "boom",
    ]
    v.run(qs, list(models), BRAND, path, mode, budget=5, workers=2, chat_fn=fake_chat, log=lambda *_: None, runs=runs)
    return v.load_results(path)


class Files(unittest.TestCase):
    def test_schema_files_are_well_formed(self):
        for name in ("visibility-record", "visibility-summary", "visibility-compare"):
            s = schema(name)
            self.assertEqual(s["$schema"], "https://json-schema.org/draft/2020-12/schema")
            self.assertTrue(s["$id"].endswith(f"schemas/{name}.schema.json"))
            self.assertTrue(set(s["required"]) <= set(s["properties"]), name)
            self.assertTrue(s["description"])


class Record(unittest.TestCase):
    def check(self, recs):
        sch = schema("visibility-record")
        for r in recs:
            self.assertEqual(validate(r, sch, sch), [], r)

    def test_list_mode_records_match_including_errors_and_unparsed(self):
        with tempfile.TemporaryDirectory() as d:
            recs = run_file(os.path.join(d, "r.jsonl"))
        self.check(recs)
        self.assertTrue(any("error" in r for r in recs))
        self.assertTrue(any(r.get("unparsed") for r in recs))
        self.assertTrue(any(r.get("rank") for r in recs))

    def test_live_mode_records_match_and_carry_sources(self):
        with tempfile.TemporaryDirectory() as d:
            recs = run_file(os.path.join(d, "r.jsonl"), "live", ["best plumber in Boston"], ("m/a",), 1)
        self.check(recs)
        self.assertTrue(any(r["sources"] for r in recs))
        self.assertTrue(any(r["domain_cited"] for r in recs))

    def test_every_field_the_code_writes_is_documented(self):
        with tempfile.TemporaryDirectory() as d:
            recs = run_file(os.path.join(d, "r.jsonl"))
            recs += run_file(os.path.join(d, "l.jsonl"), "live", ["best plumber in Boston"], ("m/a",), 1)
        written = {k for r in recs for k in r}
        self.assertEqual(written - set(schema("visibility-record")["properties"]), set())

    def test_old_files_without_provider_and_run_still_validate(self):
        old = {
            "model": "m/a",
            "mode": "list",
            "question": "q",
            "brand": "Acme",
            "t": 1,
            "cost": 0.0,
            "answer": "x",
            "names": ["Acme"],
            "sources": [],
            "rank": 1,
        }
        old["run"] = 0
        self.check([old])

    def test_a_bad_record_is_caught(self):
        sch = schema("visibility-record")
        self.assertTrue(validate({"model": "m"}, sch, sch))
        self.assertTrue(
            validate(
                {"model": "m", "mode": "other", "question": "q", "brand": "b", "run": 0, "t": 1, "cost": 0}, sch, sch
            )
        )
        self.assertTrue(
            validate(
                {"model": "m", "mode": "list", "question": "q", "brand": "b", "run": "0", "t": 1, "cost": 0}, sch, sch
            )
        )


class Summary(unittest.TestCase):
    def test_summary_matches_and_survives_a_json_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            recs = run_file(os.path.join(d, "r.jsonl"), runs=3)
        s = json.loads(json.dumps(v.summarize(recs, BRAND)))
        sch = schema("visibility-summary")
        self.assertEqual(validate(s, sch, sch), [])
        self.assertGreater(s["answers"], 0)
        self.assertTrue(s["top_competitors"] and s["competitors"] and s["unstable"] is not None)
        self.assertEqual(set(s), set(sch["properties"]), "every field in the summary is documented, and the reverse")

    def test_live_summary_has_citation_and_sources(self):
        with tempfile.TemporaryDirectory() as d:
            recs = run_file(
                os.path.join(d, "r.jsonl"), "live", ["best plumber in Boston", "cheap plumber"], ("m/a",), 2
            )
        s = json.loads(json.dumps(v.summarize(recs, BRAND)))
        sch = schema("visibility-summary")
        self.assertEqual(validate(s, sch, sch), [])
        self.assertIsNotNone(s["citation"])
        self.assertTrue(s["sources"])

    def test_empty_summary_matches(self):
        s = json.loads(json.dumps(v.summarize([], BRAND)))
        sch = schema("visibility-summary")
        self.assertEqual(validate(s, sch, sch), [])
        self.assertIsNone(s["headline"]["rate"])
        self.assertIsNone(s["share_of_voice"]["share"])

    def test_a_bad_summary_is_caught(self):
        sch = schema("visibility-summary")
        self.assertTrue(validate({"brand": "x"}, sch, sch))


class Compare(unittest.TestCase):
    def test_comparison_matches(self):
        sch = schema("visibility-compare")
        with tempfile.TemporaryDirectory() as d:
            before = run_file(os.path.join(d, "b.jsonl"), questions=["cheap plumber", "plumber in Boston"], runs=2)
            after = run_file(os.path.join(d, "a.jsonl"), questions=["cheap plumber", "plumber in Boston"], runs=2)
        c = json.loads(json.dumps(v.compare_data(before, after, BRAND)))
        self.assertEqual(validate(c, sch, sch), [])
        self.assertGreater(c["pairs"], 0)
        self.assertIn(c["headline"]["verdict"], ("real change (p<0.05)", "within noise"))

    def test_gained_and_lost_are_documented_shapes(self):
        sch = schema("visibility-compare")
        b = [
            {"model": "m", "mode": "list", "question": "q1", "names": ["Rival"], "cost": 0, "run": 0},
            {"model": "m", "mode": "list", "question": "q2", "names": ["Acme Plumbing"], "cost": 0, "run": 0},
        ]
        a = [
            {"model": "m", "mode": "list", "question": "q1", "names": ["Acme Plumbing"], "cost": 0, "run": 0},
            {"model": "m", "mode": "list", "question": "q2", "names": ["Rival"], "cost": 0, "run": 0},
        ]
        c = json.loads(json.dumps(v.compare_data(b, a, BRAND)))
        self.assertEqual(validate(c, sch, sch), [])
        self.assertEqual(len(c["gained"]), 1)
        self.assertEqual(len(c["lost"]), 1)

    def test_runs_with_no_shared_pair_have_the_short_shape(self):
        sch = schema("visibility-compare")
        c = v.compare_data(
            [{"model": "m", "mode": "list", "question": "q1", "names": [], "cost": 0}],
            [{"model": "m", "mode": "list", "question": "q2", "names": [], "cost": 0}],
            BRAND,
        )
        self.assertEqual(validate(c, sch, sch), [])
        self.assertEqual(set(c), {"brand", "pairs", "unbranded_pairs"})

    def test_no_data_verdict_is_allowed(self):
        sch = schema("visibility-compare")
        self.assertIn("no data", sch["$defs"]["delta"]["properties"]["verdict"]["enum"])


if __name__ == "__main__":
    unittest.main()
