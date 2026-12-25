"""AI visibility measurement.

Ask AI models the questions your buyers ask, then record whether they
recommend you, where you rank, which competitors they name instead, and which
websites they read to decide.

Runs through OpenRouter by default (one key, hundreds of models), or straight to a vendor
(openai:, anthropic:, gemini:, perplexity:, xai:, deepseek:, groq:, mistral:) or a local
model server (local:). Bring your own keys in environment variables; mentionscope never
stores or prints them. Standard library only.

Two modes:
  list  The model answers from what it already knows and returns a ranked JSON
        list of recommended names. Cheap and repeatable, good for trend lines.
  live  The question is sent as-is, with web search on, the way a real user
        asks it. A small model then pulls the recommended names out of the
        free-text answer. Closer to reality, costs more (search fees).
"""

from __future__ import annotations

import collections
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from . import providers as P
from .providers import Ctx, chat, http_json, provider_of  # noqa: F401 - chat and http_json stay importable from here
from .safety import clean, clean_tree, redact, redact_record, redact_tree, remember_key

API = P.OPENROUTER
UA = P.UA
KEY_ENV = "OPENROUTER_API_KEY"

PRESETS = {
    "default": [
        "openai/gpt-6-luna",
        "anthropic/claude-haiku-5.5",
        "google/gemini-3.1-flash-lite",
        "x-ai/grok-4.3",
        "deepseek/deepseek-v4.1-flash-1214",
        "meta-llama/llama-4-maverick",
        "mistralai/mistral-5-flash",
    ],
    "live": ["openai/gpt-6-luna", "google/gemini-3.8-flash", "anthropic/claude-haiku-5.5", "perplexity/sonar"],
}
EXTRACT_MODEL = "deepseek/deepseek-v4.1-flash-1214"

LIST_PROMPT = (
    "Answer the user's question by recommending specific, real companies or brands by name. "
    'Return ONLY this JSON and nothing else: {"recommendations": ["name1", "name2"]}. '
    "Order from best fit to worst, at most 10 names. "
    "If you do not know a suitable company, return an empty list."
)
EXTRACT_PROMPT = (
    "List the companies, agencies or brands that the answer below recommends to the user, "
    "in the order they first appear. Leave out tools, directories and websites used as sources "
    "(Google, Yelp, Clutch, Reddit, Wikipedia and the like). "
    'Return ONLY this JSON: {"recommendations": ["name1", "name2"]}. '
    "If nothing is recommended, return an empty list."
)

# assumed tokens per call, used only for the cost estimate
EST = {"list": {"in": 170, "out": 120}, "live": {"in": 8000, "out": 800, "searches": 1}}


# ---------- brand matching ----------

# letters NFKD does not decompose
_FOLD = str.maketrans(
    {
        "ı": "i",
        "ł": "l",
        "Ł": "l",
        "ø": "o",
        "Ø": "o",
        "đ": "d",
        "Đ": "d",
        "ß": "ss",
        "æ": "ae",
        "Æ": "ae",
        "œ": "oe",
        "Œ": "oe",
        "þ": "th",
        "ð": "d",
    }
)
# scripts written without spaces between words: no word-boundary check for these
_NO_SPACE = re.compile(r"[\u0e00-\u0e7f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def fold(s: str) -> str:
    """Comparable form of a name, for any script.

    'Café Média, Inc.' -> 'cafe media inc', 'Straße' -> 'strasse', 'Łódź' -> 'lodz';
    Arabic, Cyrillic, CJK and other letters are kept (Arabic vowel marks dropped).
    """
    s = unicodedata.normalize("NFKD", (s or "").translate(_FOLD))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.translate(_FOLD).casefold()
    return re.sub(r"[\W_]+", " ", s).strip()


def norm_domain(d: str) -> str:
    d = (d or "").strip().lower()
    if not d:
        return ""
    if "://" not in d:
        d = "https://" + d
    try:
        h = urllib.parse.urlsplit(d).hostname or ""
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


class Brand:
    def __init__(self, name: str, aliases=(), domain: str = ""):
        self.name = name
        self.domain = norm_domain(domain)
        self.terms = sorted({fold(x) for x in (name, *aliases) if fold(x)}, key=len, reverse=True)
        if not self.terms and not self.domain:
            raise ValueError(f"brand name {name!r} has no letters or digits to match on")
        parts = []
        for t in self.terms:
            if _NO_SPACE.search(t):
                parts.append(re.escape(t))
            else:
                parts.append(r"(?<!\w)" + re.escape(t) + r"(?!\w)")
        self._re = re.compile("|".join(parts)) if parts else None
        self._dom = (
            re.compile(r"(?<![\w.-])(?:www\.)?" + re.escape(self.domain) + r"(?![\w-])", re.I) if self.domain else None
        )

    def short_warning(self):
        """A note when the brand is short enough to match unrelated text."""
        if self.terms and max(len(t) for t in self.terms) <= 3:
            return (
                f"'{self.name}' is very short and may match unrelated text. "
                "Add --alias with the full name, or --domain."
            )
        return None

    def matches(self, text: str) -> bool:
        if not text:
            return False
        if self._re and self._re.search(fold(text)):
            return True
        return bool(self._dom and self._dom.search(text))

    def rank_in(self, names) -> int | None:
        return next((i + 1 for i, n in enumerate(names) if self.matches(n)), None)

    def owns_url(self, url: str) -> bool:
        h = host(url)
        return bool(self.domain) and (h == self.domain or h.endswith("." + self.domain))


def rank_of(r: dict, brand: Brand):
    """Rank of the brand in a stored answer, always recomputed for the brand being reported on.

    Answers do not depend on the brand (the brand is never in the prompt), so one
    results file can be reported for any brand, including competitors.
    """
    names = r.get("names") or []
    rk = brand.rank_in(names)
    if rk is None and brand.matches(r.get("answer", "")):  # named in the text but not in the list
        rk = len(names) + 1 if names else 1
    return rk


def parse_names(text: str):
    """First JSON object in the text that carries a 'recommendations' list."""
    text = text or ""
    dec = json.JSONDecoder()
    i = text.find("{")
    while i != -1:
        try:
            obj, _ = dec.raw_decode(text, i)
        except ValueError:
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get("recommendations"), list):
            out = [x.strip() for x in obj["recommendations"] if isinstance(x, str) and x.strip()]
            return out[:10]
        i = text.find("{", i + 1)
    return None


def host(url: str) -> str:
    try:
        h = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


# ---------- OpenRouter ----------


def api_key():
    """The OpenRouter key (environment, or the Windows user environment)."""
    k = P.env_value(KEY_ENV)
    remember_key(k)
    return k


def models_catalog():
    return {m["id"]: m for m in http_json(API + "/models", timeout=20)["data"]}


def free_models(catalog):
    out = []
    for mid, m in catalog.items():
        p = m.get("pricing") or {}
        mods = (m.get("architecture") or {}).get("output_modalities") or ["text"]
        if (
            mid.endswith(":free")
            and not mid.startswith("~")
            and "text" in mods
            and float(p.get("prompt") or 0) == 0
            and float(p.get("completion") or 0) == 0
        ):
            out.append(mid)
    return sorted(out)


def resolve_models(spec: str, catalog=None):
    if spec in PRESETS:
        return list(PRESETS[spec])
    if spec == "free":
        return free_models(catalog or models_catalog())
    out = []
    for m in spec.split(","):
        m = m.strip()
        if m:
            P.check_model(m)
            m = P.canon(m)
            if m not in out:
                out.append(m)
    return out


# ---------- one question ----------


def _retry(fn, attempts=3):
    """Call fn(); retry 429/5xx/network errors. Client errors (400-404) are final."""
    for n in range(attempts):
        try:
            return fn()
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 402, 403, 404) or n == attempts - 1:
                raise
            e.close()
            time.sleep(4 * (n + 1))
        except (P.Unreachable, P.RedirectRefused, P.InsecureTransport):
            raise  # final: a stopped server, a refused redirect or an http:// key does not fix itself
        except Exception:  # noqa: BLE001
            if n == attempts - 1:
                raise
            time.sleep(2)


def extract_model(key, model):
    """Which model pulls the names out of a live answer. The one the user chose (--extract-model); else a
    direct provider's own model, so answer text never goes to a provider the user did not name; else, for
    OpenRouter models, the small OpenRouter model."""
    chosen = getattr(key, "extract", None)
    if chosen:
        return chosen
    if isinstance(key, Ctx) and provider_of(model) != "openrouter":
        return model
    return EXTRACT_MODEL


def ask(key, model, question, brand: Brand, mode="list", chat_fn=chat, run=0):
    """Return one result record. Never raises; failures land in r['error'].

    `run` is the 0-based repeat number when the same question is asked several times.

    In live mode the paid web-search call is made once. If only the cheap
    name-extraction step fails, the answer is kept and the brand is still
    found by text matching.
    """
    r = {
        "model": model,
        "provider": provider_of(model),
        "mode": mode,
        "question": question,
        "brand": brand.name,
        "run": run,
        "t": int(time.time()),
        "cost": 0.0,
    }

    def add(cost):
        if cost is None:
            r["cost_unknown"] = True
        else:
            r["cost"] += cost

    try:
        if mode == "list":
            text, sources, cost = _retry(
                lambda: chat_fn(
                    key, model, [{"role": "system", "content": LIST_PROMPT}, {"role": "user", "content": question}]
                )
            )
            add(cost)
            names = parse_names(text)
        else:
            text, sources, cost = _retry(
                lambda: chat_fn(key, model, [{"role": "user", "content": question}], web=True, max_tokens=900)
            )
            add(cost)
            names = None
            if text.strip():
                try:
                    xmodel = extract_model(key, model)
                    etext, _, ecost = _retry(
                        lambda: chat_fn(
                            key,
                            xmodel,
                            [{"role": "system", "content": EXTRACT_PROMPT}, {"role": "user", "content": text}],
                        )
                    )
                    add(ecost)
                    names = parse_names(etext)
                except Exception as e:  # noqa: BLE001 - keep the paid answer
                    code = getattr(e, "code", None)
                    r["extract_error"] = f"HTTP {code}" if code else type(e).__name__
                    getattr(e, "close", lambda: None)()
    except urllib.error.HTTPError as e:
        r["error"] = f"HTTP {e.code}"
        e.close()
        return r
    except P.Unreachable as e:
        r["error"] = "unreachable"
        r["error_detail"] = redact(str(e))
        return r
    except P.RedirectRefused as e:
        r["error"] = "redirect refused"
        r["error_detail"] = redact(f"{provider_of(model)}: {e}.")
        return r
    except P.InsecureTransport as e:
        r["error"] = "insecure transport"
        r["error_detail"] = redact(f"{provider_of(model)}: {e}.")
        return r
    except Exception as e:  # noqa: BLE001 - one bad call must not kill a long run
        r["error"] = type(e).__name__
        return r
    if not text.strip():
        r["error"] = "empty answer"
        return r
    r.update(answer=text, names=names or [], sources=sources, unparsed=names is None and mode == "list")
    r["rank"] = rank_of(r, brand)
    r["domain_cited"] = any(brand.owns_url(u) for u in sources)
    return r


# ---------- a whole run ----------


def load_results(path, must_exist=False):
    if not path or not os.path.exists(path):
        if must_exist:
            raise FileNotFoundError(f"results file not found: {path}")
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def interleave(jobs):
    """Round-robin by model so a run stopped early still has data for every model."""
    by: collections.OrderedDict[str, list] = collections.OrderedDict()
    for m, q in jobs:
        by.setdefault(m, []).append(q)
    out = []
    while by:
        for m in list(by):
            out.append((m, by[m].pop(0)))
            if not by[m]:
                del by[m]
    return out


GUARANTEE = (
    "Each call is reserved at its model's price ceiling (twice the price-list estimate, raised to the "
    "highest cost seen for that model), and the run stops before the next call could cross the budget; "
    "the only possible overshoot is a call that costs more than its model's ceiling, which includes the "
    "first call of a model when no price list is available."
)


def per_call_estimate(model, mode, catalog, prices=None):
    """Estimated USD for one call of `model`, or None when no price is known.

    OpenRouter models: OpenRouter's price list. Direct models: --price, else the same list under the
    vendor's id (openai:x -> openai/x). Local models are free."""
    prov = provider_of(model)
    e = EST[mode]
    if prov == "openrouter":
        p = ((catalog or {}).get(model) or {}).get("pricing")
        if not p:
            return None
        per = (
            e["in"] * float(p.get("prompt") or 0)
            + e["out"] * float(p.get("completion") or 0)
            + float(p.get("request") or 0)
        )
        if mode == "live":
            if not model.startswith("perplexity/"):
                per += e["searches"] * float(p.get("web_search") or 0)
            per += 900 * 1e-7  # extraction call, roughly
        return per
    if prov == "local":
        return 0.0
    pr = (prices or {}).get(P.canon(model)) or P.price_of(model, catalog)
    if pr is None:
        return None
    per = e["in"] * pr.inp + e["out"] * pr.out + pr.req
    if mode == "live":
        per += 900 * 1e-7
    return per


def run(
    questions,
    models,
    brand: Brand,
    out_path,
    mode="list",
    budget=5.0,
    workers=6,
    key=None,
    chat_fn=chat,
    log=print,
    runs=1,
    catalog=None,
):
    """Ask every model every question, append to out_path, stop at the budget.

    Each (model, mode, question) is asked `runs` times. Finished (model, mode, question, run)
    answers are never paid for again; answers do not depend on the brand, so a file can be shared
    between brands.

    Budget cap: every model has a price ceiling: twice its price-list estimate (from `catalog`, the
    OpenRouter model list), raised to the highest cost seen for it (earlier runs of the file count).
    A call only starts when spent + the ceilings of the calls in flight + its own ceiling fits the
    budget. A model with no ceiling yet (no price list) gets its first call alone. So the run stops
    before the next call could cross the budget, and the only possible overshoot is a call that costs
    more than its model's ceiling, which includes that first call. A call that reports no cost is
    assumed to cost its ceiling; a model that never reports a cost is stopped after its first call,
    because the budget cannot cap it.
    """
    from concurrent.futures import FIRST_COMPLETED, wait

    def say(m):  # every line goes through redact(), whatever built it
        log(redact(str(m)))

    old = load_results(out_path)
    done = {(r["model"], r.get("mode", "list"), r["question"], r.get("run", 0)) for r in old if "error" not in r}
    spent = sum(r.get("cost", 0) for r in old)
    jobs = interleave(
        [(m, (q, i)) for i in range(runs) for m in models for q in questions if (m, mode, q, i) not in done]
    )
    say(f"{len(jobs)} queries to run, {spent:.2f} USD already spent, budget {budget:.2f} USD")
    if not jobs:
        return spent
    if spent >= budget:
        say("budget already used up by earlier runs of this file. Raise --budget to continue.")
        return spent
    if os.path.dirname(out_path):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
    ceilings, priced = {}, set()  # per-call USD ceiling per model; models that have reported a cost
    for m in {j[0] for j in jobs}:
        est = per_call_estimate(m, mode, catalog, getattr(key, "prices", None))
        if est is not None:
            ceilings[m] = 2 * est
    for r in old:
        if "error" not in r and not r.get("cost_unknown") and r["model"] in {j[0] for j in jobs}:
            ceilings[r["model"]] = max(ceilings.get(r["model"], 0.0), r.get("cost", 0))
            priced.add(r["model"])
    fails: collections.Counter[str] = collections.Counter()
    disabled: set[str] = set()
    ok = unknown = 0
    assumed = 0.0  # what calls without a reported cost are assumed to have cost
    fatal = None
    refused = {}  # provider -> HTTP code, for providers that refused the key (their models are skipped)
    unreachable = {}  # provider -> why, for local servers that could not be reached (their models are skipped)
    ran = set()  # models that got at least one answer written in this run
    budget_stop = False
    pending = list(jobs)
    with open(out_path, "a", encoding="utf-8", newline="\n") as f, ThreadPoolExecutor(max(1, workers)) as ex:
        running: dict = {}  # future -> model

        def live_jobs():
            pending[:] = [
                j
                for j in pending
                if j[0] not in disabled and provider_of(j[0]) not in refused and provider_of(j[0]) not in unreachable
            ]
            return pending

        def fill():
            """Start calls while spent + ceilings in flight + this model's ceiling fits the budget.

            A model whose ceiling is known but does not fit is skipped so cheaper models keep going;
            a model with no price yet blocks the queue until it can go alone."""
            nonlocal budget_stop
            budget_stop = False
            while not fatal and len(running) < max(1, workers) and live_jobs():
                chosen, tried = None, set()
                for idx, (m, _) in enumerate(pending):
                    if m in tried:
                        continue
                    tried.add(m)
                    if m not in ceilings or any(x not in ceilings for x in running.values()):
                        # no price yet: goes alone, and only if the dearest known call still fits
                        fits = not running and spent + assumed + max(ceilings.values(), default=0.0) < budget + 1e-9
                        if not fits:
                            budget_stop = True
                            return
                    else:
                        fits = (
                            spent + assumed + sum(ceilings[x] for x in running.values()) + ceilings[m] <= budget + 1e-9
                        )
                    if fits:
                        chosen = idx
                        break
                    budget_stop = True
                if chosen is None:
                    return
                m, (q, i) = pending.pop(chosen)
                running[ex.submit(ask, key, m, q, brand, mode, chat_fn, i)] = m
            if not live_jobs():
                budget_stop = False

        fill()
        n = 0
        while running:
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for fut in finished:
                running.pop(fut, None)
                r = fut.result()
                m = r["model"]
                r = redact_record(r)
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                f.flush()
                n += 1
                spent += r.get("cost", 0)
                if "error" not in r:
                    if r.get("cost_unknown"):
                        unknown += 1
                        assumed += max(0.0, ceilings.get(m, 0.0) - r.get("cost", 0))
                        if m not in priced and m not in disabled:
                            disabled.add(m)
                            say(
                                f"  {m} reports no cost, so --budget cannot cap it: stopped after its first call. "
                                "Pick another model, or check this one's spend with its provider."
                            )
                    else:
                        ceilings[m] = max(ceilings.get(m, 0.0), r.get("cost", 0))
                        priced.add(m)
                if "error" in r:
                    pv = provider_of(m)
                    if (
                        r["error"] in ("unreachable", "redirect refused", "insecure transport")
                        and pv not in unreachable
                    ):
                        unreachable[pv] = r.get("error_detail", "could not be reached")
                        say(f"  {unreachable[pv]} Skipping its models; the others go on.")
                    elif r["error"] == "HTTP 402" and not fatal:
                        fatal = (pv, r["error"])
                    elif r["error"] in ("HTTP 401", "HTTP 403") and pv not in refused:
                        refused[pv] = r["error"]
                        say(
                            f"  {pv} refused the key ({r['error']}): {P.key_hint(pv).replace('set', 'check', 1)}. "
                            f"Skipping its models; the others go on."
                        )
                    fails[m] += 1
                    if fails[m] >= 10 and m not in disabled:
                        disabled.add(m)
                        say(f"  skipping {m} from now on: {r['error']}")
                else:
                    ok += 1
                    fails[m] = 0
                    ran.add(m)
                if n % 25 == 0:
                    say(f"  {n}/{len(jobs)}  ok {ok}  spent {spent:.3f} USD")
            fill()
    say(f"  {n}/{len(jobs)}  ok {ok}  spent {spent:.3f} USD")
    if unknown:
        say(f"  note: {unknown} calls reported no cost, so the budget may be undercounted")
    if fatal:
        raise SystemExit(
            f"{fatal[0]} says credit ran out or payment is needed ({fatal[1]}). "
            "Answers paid so far are saved; rerun to continue."
        )
    if unreachable and not ok:
        raise ValueError(next(iter(unreachable.values())))
    if refused and not ok:
        pv = next(iter(refused))
        raise ValueError(
            f"{pv} refused the key ({refused[pv]}), so nothing was measured. "
            f"{P.key_hint(pv).replace('set', 'Check', 1)}."
        )
    for m in dict.fromkeys(j[0] for j in pending):  # a model that never got to run says why
        if (
            m not in ran
            and m not in disabled
            and provider_of(m) not in refused
            and provider_of(m) not in unreachable
            and ceilings.get(m, 0.0) > 0
        ):
            say(
                f"  warning: {m} was not run: one call can cost up to {ceilings[m]:.3f} USD, "
                f"more than the budget left ({max(0.0, budget - spent):.3f} USD). Raise --budget, or drop it."
            )
    if budget_stop and any(j[0] not in disabled for j in pending):
        say(
            f"stopped before the next call could pass the budget ({spent:.2f} of {budget:.2f} USD spent). "
            "Run again with a higher --budget to continue."
        )
    return spent


def estimate(questions, models, mode="list", catalog=None, runs=1, prices=None):
    needs = any(
        provider_of(m) == "openrouter" or not (prices or {}).get(P.canon(m)) and provider_of(m) != "local"
        for m in models
    )
    catalog = catalog if catalog is not None else (models_catalog() if needs else {})
    rows, missing = [], []
    for m in models:
        per = per_call_estimate(m, mode, catalog, prices)
        if per is None:
            missing.append(m)
            continue
        rows.append((m, per * len(questions) * runs))
    return rows, missing


# ---------- statistics ----------


def wilson(k, n, z=1.96):
    """Wilson score interval for k hits in n tries (95% by default), as (low, high) fractions.

    Better than the plain k/n +- error for small samples and for rates near 0% or 100%,
    which is exactly where GEO numbers live. With n == 0 nothing is known: (0.0, 1.0).
    """
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    z2 = z * z
    d = 1 + z2 / n
    c = (p + z2 / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def two_prop_p(k1, n1, k2, n2):
    """Two-sided p-value of a pooled two-proportion z-test (k1/n1 vs k2/n2). 1.0 when undecidable."""
    if n1 <= 0 or n2 <= 0:
        return 1.0
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if se == 0:
        return 1.0 if k1 / n1 == k2 / n2 else 0.0
    z = (k2 / n2 - k1 / n1) / se
    return math.erfc(abs(z) / math.sqrt(2))


SMALL_N = 30


def rate_stats(ranks):
    """ranks: one entry per sample, the brand's rank or None. Mention rate, Wilson CI, mean position."""
    n = len(ranks)
    present = [r for r in ranks if r]
    k = len(present)
    if not n:
        return {"k": 0, "n": 0, "rate": None, "ci_low": None, "ci_high": None, "mean_position": None}
    lo, hi = wilson(k, n)
    return {
        "k": k,
        "n": n,
        "rate": k / n,
        "ci_low": lo,
        "ci_high": hi,
        "mean_position": round(sum(present) / k, 2) if k else None,
    }


def fmt_rate(st, mark=False):
    """'34% (95% CI 22-48%, n=50)', or '-' when there are no samples.

    With mark=True a rate on fewer than SMALL_N samples gets a trailing '*' (explained once under the table).
    """
    if not st or not st["n"]:
        return "-"
    return f"{100 * st['rate']:.0f}% (95% CI {100 * st['ci_low']:.0f}-{100 * st['ci_high']:.0f}%, n={st['n']})" + (
        " *" if mark and st["n"] < SMALL_N else ""
    )


SMALL_MARK_NOTE = f"\\* Fewer than {SMALL_N} samples: the interval is wide, so treat this rate as a rough sign only."


# ---------- report ----------


def record_provider(r):
    """Provider of a stored answer. Files from before 0.4.0 have no field: those came from OpenRouter."""
    return r.get("provider") or "openrouter"


def _usable(results):
    return [r for r in results if "error" not in r and not r.get("unparsed")]


def summarize(results, brand: Brand):
    """Everything the report, --json and compare need.

    A sample is one usable answer (model x mode x question x run). The headline rate is over
    samples whose question does not name the brand; "branded" questions are kept apart.
    """
    rows = _usable(results)
    by_model: collections.defaultdict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    best: dict[str, str] = {}
    branded_q = set()
    order = {"absent": 0, "mentioned": 1, "top3": 2}
    comp: collections.Counter[str] = collections.Counter()
    src: collections.Counter[str] = collections.Counter()
    ranks = []
    for r in rows:
        k = rank_of(r, brand)
        ranks.append(k)
        tier = "top3" if k and k <= 3 else "mentioned" if k else "absent"
        by_model[r["model"]]  # every model gets a row, even one that only has branded answers
        if brand.matches(r["question"]):
            branded_q.add(r["question"])
        else:
            by_model[r["model"]][tier] += 1  # per-model tiers count unbranded answers only
        prev = best.get(r["question"])
        if prev is None or order[tier] > order[prev]:
            best[r["question"]] = tier
        seen = set()
        for n in r.get("names", []):
            if not brand.matches(n):
                f = fold(n)
                if f and f not in seen:
                    seen.add(f)
                    comp[n.strip()] += 1
        for h in {host(u) for u in r.get("sources") or []}:
            if h:
                src[h] += 1
    # merge competitor spellings that fold to the same key
    merged: collections.Counter[str] = collections.Counter()
    label: dict[str, str] = {}
    for n, c in comp.items():
        f = fold(n)
        label.setdefault(f, n)
        merged[f] += c

    # rigor: rates with intervals, share of voice, competitor positions, run-to-run stability
    pairs = list(zip(rows, ranks, strict=True))
    unb = [(r, k) for r, k in pairs if not brand.matches(r["question"])]
    brd = [(r, k) for r, k in pairs if brand.matches(r["question"])]
    models = sorted({r["model"] for r in rows})
    cn: collections.Counter[str] = collections.Counter()
    cpos: collections.defaultdict[str, list[int]] = collections.defaultdict(list)
    clabel: dict[str, str] = {}
    total_names = in_names = 0
    for r, _ in unb:
        names = r.get("names") or []
        total_names += len(names)
        if brand.rank_in(names) is not None:
            in_names += 1
        seen = set()
        for i, n in enumerate(names):
            f = fold(n)
            if brand.matches(n) or not f or f in seen:
                continue
            seen.add(f)
            cn[f] += 1
            cpos[f].append(i + 1)
            clabel.setdefault(f, n.strip())
    top_comp = (
        [
            {
                "name": clabel[f],
                "samples": c,
                "share": c / len(unb),
                "mean_position": round(sum(cpos[f]) / len(cpos[f]), 2),
            }
            for f, c in cn.most_common(10)
        ]
        if unb
        else []
    )
    groups = collections.defaultdict(list)
    for r, k in pairs:
        groups[(r["model"], r.get("mode", "list"), r["question"])].append(k)
    runs = max((len(g) for g in groups.values()), default=1)
    unstable = [
        {"question": q, "model": m, "mode": md, "k": sum(1 for x in g if x), "n": len(g)}
        for (m, md, q), g in sorted(groups.items())
        if len(g) > 1 and 0 < sum(1 for x in g if x) < len(g)
    ]
    live = [r for r in rows if r.get("mode") == "live"]
    citation = None
    if brand.domain and live:
        citation = rate_stats([1 if any(brand.owns_url(u) for u in r.get("sources") or []) else None for r in live])
    by_provider: dict[str, dict] = {}
    for r in results:
        d = by_provider.setdefault(record_provider(r), {"answers": 0, "cost": 0.0})
        d["answers"] += 0 if "error" in r or r.get("unparsed") else 1
        d["cost"] = round(d["cost"] + r.get("cost", 0), 6)
    return {
        "brand": brand.name,
        "domain": brand.domain,
        "answers": len(rows),
        "failed": len(results) - len(rows),
        "cost": round(sum(r.get("cost", 0) for r in results), 4),
        "runs": runs,
        "by_provider": by_provider,
        "by_model": {m: dict(c) for m, c in sorted(by_model.items())},
        "questions": dict(collections.Counter(best.values())),
        "question_count": len(best),
        # Questions that name the brand are far easier to "win"; keep them out of the headline.
        "unbranded": dict(collections.Counter(t for q, t in best.items() if q not in branded_q)),
        "unbranded_count": len(set(best) - branded_q),
        "branded": dict(collections.Counter(t for q, t in best.items() if q in branded_q)),
        "branded_count": len(branded_q),
        "headline": rate_stats([k for _, k in unb]),
        "branded_rate": rate_stats([k for _, k in brd]),
        "model_rates": {m: rate_stats([k for r, k in unb if r["model"] == m]) for m in models},
        "share_of_voice": {
            "brand_samples": in_names,
            "names_listed": total_names,
            "share": (in_names / total_names) if total_names else None,
        },
        "top_competitors": top_comp,
        "unstable": unstable,
        "citation": citation,
        "competitors": [(label[f], c) for f, c in merged.most_common(20)],
        "sources": src.most_common(20),
    }


def pct(n, d):
    return f"{100 * n / d:.0f}%" if d else "-"


def small_note(st):
    if st and 0 < st["n"] < SMALL_N:
        return (
            f"Only {st['n']} samples: this sample is small, so the interval is wide "
            "and the rate could easily be several points higher or lower."
        )
    return ""


def report_md(s, brand: Brand):
    s = clean_tree(s, cap=False)  # names come from model answers: no escapes or control characters in the report
    L = [f"# AI visibility: {clean(brand.name, None)}", ""]
    if not s["answers"]:
        return "\n".join(L + ["No usable answers yet."])
    qn = s["question_count"]
    runs = s.get("runs", 1)
    L += [
        f"{s['answers']} answers from {len(s['by_model'])} model{'' if len(s['by_model']) == 1 else 's'} on {qn} question{'' if qn == 1 else 's'}"
        + (f", each asked up to {runs} times" if runs > 1 else "")
        + f". Cost {s['cost']:.2f} USD. {s['failed']} calls failed or could not be read.",
        "",
    ]

    def block(title, q, n, st, note=""):
        if not n:
            return []
        out = [f"## {title}", ""] + ([note, ""] if note else [])
        if st and st["n"]:
            out += [f"- Brand mention rate: **{fmt_rate(st)}**"]
            if st["mean_position"] is not None:
                out += [f"- Mean position when named: {st['mean_position']:.1f}"]
            if st is s.get("headline") and small_note(st):
                out += [f"- {small_note(st)}"]
        return out + [
            f"- In the top 3 of at least one model: **{q.get('top3', 0)}** of {n} ({pct(q.get('top3', 0), n)})",
            f"- Mentioned, below top 3: {q.get('mentioned', 0)} ({pct(q.get('mentioned', 0), n)})",
            f"- Not named by any model: **{q.get('absent', 0)}** ({pct(q.get('absent', 0), n)})",
            "",
        ]

    L += block(
        "Questions that don't name you (the real test)",
        s["unbranded"],
        s["unbranded_count"],
        s.get("headline"),
        "Rate = answers that name you / all answers. Top-3 counts use the best result per question across all models.",
    )
    L += block(
        "Questions that name you",
        s["branded"],
        s["branded_count"],
        s.get("branded_rate"),
        "Easier to win, since the question already says who you are. Kept apart so it doesn't inflate the number above.",
    )
    L += [
        "## Per model",
        "",
        "Questions that don't name you only.",
        "",
        "| Model | Answers | Top 3 | Mentioned | Absent | Mention rate |",
        "|---|---|---|---|---|---|",
    ]
    any_small = False
    for m, c in s["by_model"].items():
        n = sum(c.values())
        st = (s.get("model_rates") or {}).get(m)
        any_small = any_small or bool(st and 0 < st["n"] < SMALL_N)
        L.append(
            f"| {m} | {n} | {pct(c.get('top3', 0), n)} | {pct(c.get('mentioned', 0), n)} | "
            f"{pct(c.get('absent', 0), n)} | {fmt_rate(st, True)} |"
        )
    if any_small:
        L += ["", SMALL_MARK_NOTE]
    sov = s.get("share_of_voice") or {}
    if sov.get("share") is not None:
        L += [
            "",
            "## Share of voice",
            "",
            f"You are {sov['brand_samples']} of {sov['names_listed']} names listed in unbranded answers "
            f"(**{100 * sov['share']:.1f}%**).",
        ]
    if s.get("top_competitors"):
        L += ["", "## Named instead of you", "", "| Name | Share of answers | Mean position |", "|---|---|---|"]
        L += [
            f"| {c['name']} | {100 * c['share']:.0f}% ({c['samples']}) | {c['mean_position']:.1f} |"
            for c in s["top_competitors"]
        ]
    elif s["competitors"]:
        L += ["", "## Named instead of you", "", "| Name | Answers |", "|---|---|"]
        L += [f"| {n} | {c} |" for n, c in s["competitors"]]
    if s.get("unstable"):
        L += [
            "",
            f"## Unstable questions ({len(s['unstable'])})",
            "",
            "You appear in some repeats of these but not all, so one answer would have misled you.",
            "",
        ]
        L += [f"- {u['question']} ({u['model']}: {u['k']} of {u['n']} runs)" for u in s["unstable"][:20]]
    if s["sources"]:
        L += ["", "## Sites the web-search models read", "", "| Site | Answers |", "|---|---|"]
        L += [f"| {h} | {c} |" for h, c in s["sources"]]
    if s.get("citation"):
        L += ["", f"Your own site ({s['domain']}) was cited in {fmt_rate(s['citation'])} of live answers."]
    L += [
        "",
        "AI answers change between runs and between days. Treat these numbers as a sample, "
        "and compare runs made with the same questions and models.",
    ]
    return "\n".join(L)


def _best_rank(recs, brand):
    ks = [rank_of(r, brand) for r in recs]
    ks = [k for k in ks if k]
    return min(ks) if ks else None


def compare_data(before, after, brand: Brand):
    """Before/after on the (model, mode, question) pairs both runs share, so it is like for like.

    Tier counts use each pair's best result across its runs. Mention rates pool every run of the
    shared pairs on each side, so a side with more repeats is simply better measured.
    """

    def index(results):
        idx = collections.defaultdict(list)
        for r in _usable(results):
            idx[(r["model"], r.get("mode", "list"), r["question"])].append(r)
        return idx

    b, a = index(before), index(after)
    common = sorted(set(b) & set(a))
    unb = [k for k in common if not brand.matches(k[2])]
    out = {"brand": brand.name, "pairs": len(common), "unbranded_pairs": len(unb)}
    if not common:
        return out
    tb: collections.Counter[str] = collections.Counter()
    ta: collections.Counter[str] = collections.Counter()
    for c, idx in ((tb, b), (ta, a)):
        for k in unb:
            rk = _best_rank(idx[k], brand)
            c["top3" if rk and rk <= 3 else "mentioned" if rk else "absent"] += 1
    out["tiers"] = {"before": dict(tb), "after": dict(ta)}
    out["gained"] = [
        {"model": m, "mode": md, "question": q, "rank": _best_rank(a[(m, md, q)], brand)}
        for m, md, q in unb
        if not _best_rank(b[(m, md, q)], brand) and _best_rank(a[(m, md, q)], brand)
    ]
    out["lost"] = [
        {"model": m, "mode": md, "question": q}
        for m, md, q in unb
        if _best_rank(b[(m, md, q)], brand) and not _best_rank(a[(m, md, q)], brand)
    ]

    def pooled(idx, keys):
        return rate_stats([rank_of(r, brand) for k in keys for r in idx[k]])

    def delta(keys):
        sb, sa = pooled(b, keys), pooled(a, keys)
        if not sb["n"] or not sa["n"]:
            return {"before": sb, "after": sa, "change_points": None, "p_value": None, "verdict": "no data"}
        p = two_prop_p(sb["k"], sb["n"], sa["k"], sa["n"])
        return {
            "before": sb,
            "after": sa,
            "change_points": round(100 * (sa["rate"] - sb["rate"]), 1),
            "p_value": p,
            "verdict": "real change (p<0.05)" if p < 0.05 else "within noise",
        }

    out["headline"] = delta(unb)
    out["models"] = {m: delta([k for k in unb if k[0] == m]) for m in sorted({k[0] for k in unb})}
    out["runs"] = {"before": max(len(v) for v in b.values()), "after": max(len(v) for v in a.values())}
    return out


def compare_md(before, after, brand: Brand, cap=False):
    d = clean_tree(compare_data(before, after, brand), cap=cap)
    L = [f"# AI visibility, before and after: {clean(brand.name, None)}", ""]
    if not d["pairs"]:
        return "\n".join(L + ["The two runs share no model + mode + question pairs, so they cannot be compared."])
    n = d["unbranded_pairs"]
    tb, ta = d["tiers"]["before"], d["tiers"]["after"]
    L += [
        f"{d['pairs']} identical model + mode + question pairs in both runs; the {n} whose question "
        "doesn't name you are counted below.",
        "",
        "| | Before | After | Change |",
        "|---|---|---|---|",
    ]
    for k, label in (("top3", "Top 3"), ("mentioned", "Mentioned below top 3"), ("absent", "Not named")):
        x, y = tb.get(k, 0), ta.get(k, 0)
        L.append(f"| {label} | {x} ({pct(x, n)}) | {y} ({pct(y, n)}) | {'+' if y - x > 0 else ''}{y - x} |")

    def row(name, dd, mark=False):
        if dd["change_points"] is None:
            return f"| {name} | {fmt_rate(dd['before'], mark)} | {fmt_rate(dd['after'], mark)} | - | - | no data |"
        c = dd["change_points"]
        return (
            f"| {name} | {fmt_rate(dd['before'], mark)} | {fmt_rate(dd['after'], mark)} | "
            f"{'+' if c > 0 else ''}{c:.1f} | {dd['p_value']:.3f} | {dd['verdict']} |"
        )

    if d["headline"]["before"]["n"] or d["headline"]["after"]["n"] or d["models"]:
        L += [
            "",
            "## Mention rate on questions that don't name you",
            "",
            "| | Before | After | Change (points) | p | Verdict |",
            "|---|---|---|---|---|---|",
            row("All models", d["headline"]),
        ] + [row(m, dd, True) for m, dd in d["models"].items()]
        small = [x for x in (d["headline"]["before"], d["headline"]["after"]) if 0 < x["n"] < SMALL_N]
        if small:
            L += ["", "The sample is small, so only large changes can show up as real."]
        if any(0 < x["n"] < SMALL_N for dd in d["models"].values() for x in (dd["before"], dd["after"])):
            L += ["", SMALL_MARK_NOTE]
    gained, lost = d["gained"], d["lost"]
    if gained:
        L += ["", f"## Newly named ({len(gained)})", ""] + [
            f"- {g['question']} ({g['model']}, rank {g['rank']})" for g in gained[:30]
        ]
    if lost:
        L += ["", f"## No longer named ({len(lost)})", ""] + [f"- {g['question']} ({g['model']})" for g in lost[:30]]
    L += [
        "",
        "The p-value is a two-proportion z-test that treats every answer as independent. Repeats of one "
        "question are not fully independent, so read p close to 0.05 with care. "
        "Single runs are noisy. A real trend needs the same set measured several times.",
    ]
    return "\n".join(L)


def read_questions(path):
    from .textio import read_text

    seen, out = set(), []
    for line in read_text(path).splitlines():
        q = " ".join(line.split())
        if q and not q.startswith("#") and q.casefold() not in seen:
            seen.add(q.casefold())
            out.append(q)
    return out


def write_json(path, data):
    """Write `data` as UTF-8 JSON with LF endings (same bytes on every OS). No-op without a path."""
    if not path:
        return
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(redact_tree(data), f, indent=2, ensure_ascii=False)
        f.write("\n")


def prepare(spec, mode, price_args=(), estimate_only=False, catalog_fn=None, extract=None):
    """Resolve --models, check the live-mode rules, find prices and keys. Raises ValueError with a plain message.

    Returns (models, catalog, prices, ctx); ctx is None for an estimate (no key needed).
    `extract` is the model that extracts names from live answers; without it a direct provider extracts
    with its own model, so keys and answer text stay with the providers named in `models`."""
    catalog_fn = catalog_fn or models_catalog
    if extract:
        P.check_model(extract)
        extract = P.canon(extract)
    overrides = P.parse_price_args(price_args)
    catalog = catalog_fn() if spec == "free" else None
    models = resolve_models(spec, catalog)
    if not models:
        raise ValueError("no models selected")
    if mode == "live":
        bad = [m for m in models if provider_of(m) not in ("openrouter", "perplexity")]
        if bad:
            raise ValueError(
                f"live mode searches the web, and that is only built in for OpenRouter models and perplexity: "
                f"(not {', '.join(bad)}). Use the OpenRouter id for live mode (for example openai/gpt-6-luna), "
                "or use --mode list for direct models."
            )
    used = list(models) + ([extract] if extract and mode == "live" else [])
    direct = [m for m in used if provider_of(m) not in ("openrouter", "local")]
    keys = {}
    if not estimate_only:
        need = sorted({provider_of(m) for m in used} - {"local"}, key=lambda x: (x != "openrouter", x))
        keys = {pv: P.find_key(pv) for pv in need}
        lacking = [pv for pv in need if not keys[pv]]
        if lacking:
            raise ValueError(
                "; ".join(P.key_hint(pv) for pv in lacking) + ". Use --estimate to see the cost without a key."
            )
        if "local" in {provider_of(m) for m in used}:
            P.local_base()  # fail early on a bad MENTIONSCOPE_LOCAL_URL
    if catalog is None and (
        any(provider_of(m) == "openrouter" for m in used) or any(m not in overrides for m in direct)
    ):
        try:  # the public price list sets each model's price ceiling for --budget; no key needed
            catalog = catalog_fn()
        except Exception:  # noqa: BLE001
            if estimate_only:
                raise
            catalog = None
            print(
                "note: could not fetch OpenRouter's price list; each model's first call runs alone "
                "and may pass --budget.",
                file=sys.stderr,
            )
    prices, unpriced = {}, []
    for m in direct:
        pr = P.price_of(m, catalog, overrides)
        if pr is None:
            unpriced.append(m)
        else:
            prices[m] = pr
    if unpriced and not estimate_only:
        raise ValueError(
            "no price known for " + ", ".join(unpriced) + ", so --budget could not cap it. "
            f"Pass --price {unpriced[0]}=IN,OUT (USD per 1 million input and output tokens), "
            "for example --price " + f"{unpriced[0]}=1.00,4.00"
        )
    return (
        models,
        catalog,
        prices,
        (
            None
            if estimate_only
            else Ctx({k: x for k, x in keys.items() if x}, prices, extract if mode == "live" else None)
        ),
    )


def build_parser():
    import argparse

    from .textio import positive_int

    ap = argparse.ArgumentParser(
        prog="mentionscope visibility",
        description="Measure whether AI models recommend a brand for the questions its buyers ask.",
    )
    ap.add_argument("--brand", required=True, help='brand name, e.g. "Acme Plumbing"')
    ap.add_argument("--alias", action="append", default=[], help="other spellings (repeatable)")
    ap.add_argument("--domain", default="", help="brand's website, e.g. acme.com")
    ap.add_argument("--questions", help="text file, one buyer question per line")
    ap.add_argument("--compare", metavar="BEFORE.jsonl", help="print a before/after table against --out and exit")
    ap.add_argument(
        "--models",
        default="default",
        help="'default', 'live', 'free', or a comma list of model ids. A bare id (or openrouter:id) "
        "goes to OpenRouter; openai:, anthropic:, gemini:, perplexity:, xai:, deepseek:, groq:, "
        "mistral: go straight to that vendor; local: to a local server",
    )
    ap.add_argument(
        "--mode", choices=["list", "live"], default=None, help="default: live for the live preset, else list"
    )
    ap.add_argument("--budget", type=float, default=2.0, help="stop when this many USD are spent (default 2)")
    ap.add_argument("--out", default="visibility.jsonl", help="results file; rerun to resume")
    ap.add_argument(
        "--price",
        action="append",
        default=[],
        metavar="MODEL=IN,OUT",
        help="USD per 1M input,output tokens for a direct model, e.g. openai:gpt-x=2.5,10 "
        "(repeatable). Overrides or fills in the price list; needed when a direct model has no price there",
    )
    ap.add_argument(
        "--extract-model",
        metavar="MODEL",
        default=None,
        help="live mode: the model that extracts names from each answer, e.g. openrouter:deepseek/deepseek-v4.1-flash-1214. "
        "Default: the answering model itself for a direct provider, so answer text goes only to providers you named",
    )
    ap.add_argument(
        "--workers",
        type=positive_int,
        default=6,
        help="calls in flight at once; the budget check counts every call in flight",
    )
    ap.add_argument(
        "--runs",
        type=positive_int,
        default=1,
        help="ask every model every question this many times (default 1); repeats show how stable the answers are",
    )
    ap.add_argument("--json", metavar="PATH", help="also write the summary (or the comparison) as JSON")
    ap.add_argument("--estimate", action="store_true", help="print the expected cost and exit (no key needed)")
    ap.add_argument("--report", action="store_true", help="only print the report from --out")
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)

    brand = Brand(a.brand, a.alias, a.domain)
    warn = brand.short_warning()
    if warn:
        print("note: " + warn, file=sys.stderr)
    mode = a.mode or ("live" if a.models == "live" else "list")
    if a.compare:
        bef, aft = load_results(a.compare, True), load_results(a.out, True)
        print(compare_md(bef, aft, brand))
        write_json(a.json, compare_data(bef, aft, brand))
        return 0
    if a.report:
        s = summarize(load_results(a.out, True), brand)
        print(report_md(s, brand))
        write_json(a.json, s)
        return 0
    if not a.questions:
        ap.error("--questions is required (make one with 'mentionscope questions')")
    questions = read_questions(a.questions)
    if not questions:
        ap.error(f"no questions found in {a.questions}")
    models, catalog, prices, ctx = prepare(a.models, mode, a.price, a.estimate, extract=a.extract_model)
    if a.estimate:
        rows, missing = estimate(questions, models, mode, catalog or {}, a.runs, prices)
        total = sum(c for _, c in rows)
        for m, c in sorted(rows, key=lambda x: -x[1]):
            print(f"{c:9.4f} USD  {m}")
        print(
            f"\n{len(questions)} questions x {len(rows)} models x {a.runs} runs = "
            f"{len(questions) * len(rows) * a.runs} queries, "
            f"about {total:.2f} USD in {mode} mode (rough; reasoning models can cost several times more)"
        )
        if missing:
            print("no price known right now (add --price MODEL=IN,OUT for direct models):", ", ".join(missing))
        return 0
    run(questions, models, brand, a.out, mode, a.budget, a.workers, ctx, runs=a.runs, catalog=catalog)
    print()
    s = summarize(load_results(a.out), brand)
    print(report_md(s, brand))
    write_json(a.json, s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
