"""Model providers for `visibility`: OpenRouter (default), direct vendor APIs and local servers.

A model id is `provider:model`. A bare id, or `openrouter:<id>`, goes to OpenRouter.
Keys come only from environment variables (plus the Windows user-environment fallback);
they are never printed, logged, put in a URL or written to a results file.
Standard library only.
"""

from __future__ import annotations

import io
import ipaddress
import json
import os
import re
import sys
import urllib.error
import urllib.request
from email.message import Message
from typing import NamedTuple
from urllib.parse import urljoin, urlsplit

from . import __version__
from .safety import clean, remember_key

UA = f"mentionscope/{__version__} (+https://github.com/Esspry-LLC/mentionscope)"
OPENROUTER = "https://openrouter.ai/api/v1"
LOCAL_DEFAULT = "http://localhost:11434/v1"
LOCAL_ENV = "MENTIONSCOPE_LOCAL_URL"


class Unreachable(Exception):
    """A local model server that cannot be reached. Not retried: a stopped server does not come back in 2 seconds."""


class Provider(NamedTuple):
    name: str
    url: str  # full chat endpoint ("" for local: built from MENTIONSCOPE_LOCAL_URL)
    envs: tuple  # env vars that can hold the key, first match wins
    kind: str  # "openai" (chat/completions shape), "anthropic", "openrouter"
    token_param: str  # name of the output-token limit in the request body
    or_prefix: str  # vendor prefix on OpenRouter, for price lookup ("" = none known)


# Doc URLs: where each endpoint, auth header and response shape was checked (2026-12-24).
PROVIDERS = {
    p.name: p
    for p in (
        # https://openrouter.ai/docs/api-reference/overview  (Bearer key, usage.cost)
        Provider(
            "openrouter", OPENROUTER + "/chat/completions", ("OPENROUTER_API_KEY",), "openrouter", "max_tokens", ""
        ),
        # https://platform.openai.com/docs/api-reference/chat/create  (Bearer; usage.prompt_tokens/completion_tokens;
        # max_tokens is deprecated in favour of max_completion_tokens)
        Provider(
            "openai",
            "https://api.openai.com/v1/chat/completions",
            ("OPENAI_API_KEY",),
            "openai",
            "max_completion_tokens",
            "openai",
        ),
        # https://docs.anthropic.com/en/api/messages  (headers x-api-key + anthropic-version: 2023-06-01;
        # usage.input_tokens/output_tokens; content is a list of blocks)
        Provider(
            "anthropic",
            "https://api.anthropic.com/v1/messages",
            ("ANTHROPIC_API_KEY",),
            "anthropic",
            "max_tokens",
            "anthropic",
        ),
        # https://ai.google.dev/gemini-api/docs/openai  (OpenAI-compatible, Bearer GEMINI_API_KEY).
        # UNVERIFIED: whether usage.completion_tokens includes thinking tokens; the budget ceiling (2x the
        # estimate) covers a small difference.
        Provider(
            "gemini",
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
            "openai",
            "max_tokens",
            "google",
        ),
        # https://docs.perplexity.ai/api-reference/chat-completions-post  (Bearer; top-level citations list and
        # search_results [{title,url}]; usage.prompt_tokens/completion_tokens)
        Provider(
            "perplexity",
            "https://api.perplexity.ai/chat/completions",
            ("PERPLEXITY_API_KEY",),
            "openai",
            "max_tokens",
            "perplexity",
        ),
        # UNVERIFIED: the docs page (https://docs.x.ai/docs/api-reference) is a script-rendered page and the
        # host could not be read from it. https://api.x.ai/v1/chat/completions is the documented OpenAI-compatible URL.
        Provider("xai", "https://api.x.ai/v1/chat/completions", ("XAI_API_KEY",), "openai", "max_tokens", "x-ai"),
        # https://api-docs.deepseek.com/  (https://api.deepseek.com/chat/completions, Bearer)
        Provider(
            "deepseek",
            "https://api.deepseek.com/chat/completions",
            ("DEEPSEEK_API_KEY",),
            "openai",
            "max_tokens",
            "deepseek",
        ),
        # https://console.groq.com/docs/openai  (https://api.groq.com/openai/v1, Bearer). Groq serves other
        # makers' open models under its own ids, so prices usually need --price.
        Provider(
            "groq", "https://api.groq.com/openai/v1/chat/completions", ("GROQ_API_KEY",), "openai", "max_tokens", ""
        ),
        # https://docs.mistral.ai/api/  (https://api.mistral.ai/v1/chat/completions, Bearer)
        Provider(
            "mistral",
            "https://api.mistral.ai/v1/chat/completions",
            ("MISTRAL_API_KEY",),
            "openai",
            "max_tokens",
            "mistralai",
        ),
        # Ollama http://localhost:11434/v1, LM Studio http://localhost:1234/v1 (OpenAI-compatible, no key):
        # https://docs.ollama.com/api/openai-compatibility  https://lmstudio.ai/docs/app/api/endpoints/openai
        Provider("local", "", (), "openai", "max_tokens", ""),
    )
}
DIRECT = tuple(n for n in PROVIDERS if n not in ("openrouter", "local"))


class Price(NamedTuple):
    inp: float  # USD per input token
    out: float  # USD per output token
    req: float = 0.0  # USD per request


class Ctx:
    """What a call needs besides the model: keys per provider and prices per model."""

    def __init__(self, keys=None, prices=None, extract=None):
        self.keys = dict(keys or {})
        for k in self.keys.values():
            remember_key(k)  # so redact() knows exactly the keys this run uses
        self.prices = dict(prices or {})
        self.extract = extract  # model that extracts names from live answers, only when the user chose one

    def __repr__(self):  # never show keys
        return f"Ctx(providers={sorted(self.keys)})"


# ---------- model ids ----------


def split_model(model: str):
    """'openai:gpt-x' -> ('openai', 'gpt-x'); a bare id or 'openrouter:x' -> ('openrouter', id).

    'local:llama3.2:3b' keeps the tag: only the first colon splits. OpenRouter ids contain a '/'
    before any colon ('meta-llama/x:free'), so they are never mistaken for a prefix."""
    head, sep, rest = model.partition(":")
    if sep and head in PROVIDERS and rest:
        return head, rest
    return "openrouter", model


def provider_of(model: str) -> str:
    return split_model(model)[0]


def canon(model: str) -> str:
    """The id stored in result files: provider-qualified, except OpenRouter which stays bare as before."""
    p, mid = split_model(model)
    return mid if p == "openrouter" else f"{p}:{mid}"


def check_model(model: str):
    """Raise ValueError for a prefix that looks like a provider but is not one."""
    head, sep, _ = model.partition(":")
    if sep and "/" not in head and head not in PROVIDERS and not head.startswith("~"):
        raise ValueError(
            f"unknown provider '{head}' in model '{model}'. Providers: "
            + ", ".join(PROVIDERS)
            + ". A bare id goes to OpenRouter."
        )
    if sep and head in PROVIDERS and not model.partition(":")[2]:
        raise ValueError(f"model '{model}' has no model name after the colon")


# ---------- keys ----------


def env_value(name):
    k = os.environ.get(name)
    if k or sys.platform != "win32":  # sys.platform so type checkers on Linux skip winreg
        return k or None
    try:  # Windows: a key set with setx lives in the user environment
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as h:
            return winreg.QueryValueEx(h, name)[0] or None
    except OSError:
        return None


def find_key(provider: str):
    for name in PROVIDERS[provider].envs:
        k = env_value(name)
        if k:
            remember_key(k)
            return k
    return None


def key_hint(provider: str) -> str:
    envs = " or ".join(PROVIDERS[provider].envs)
    extra = " (https://openrouter.ai/keys)" if provider == "openrouter" else ""
    return f"set {envs} first{extra}"


_NOTED_HOSTS: set[str] = set()


def is_loopback(host: str) -> bool:
    """True for localhost and for loopback addresses (127.0.0.0/8, ::1). Other names are not resolved here."""
    h = (host or "").lower().rstrip(".")
    if h == "localhost" or h.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(h.split("%")[0]).is_loopback
    except ValueError:
        return False


def _note_remote(base: str) -> None:
    """Say once per host that the questions go to another machine."""
    try:
        host = urlsplit(base).hostname or ""
    except ValueError:
        return
    if host and not is_loopback(host) and host not in _NOTED_HOSTS:
        _NOTED_HOSTS.add(host)
        print(
            f"note: {LOCAL_ENV} points at {clean(host, 100)}, which is not this machine. "
            f"Your questions will be sent to {clean(host, 100)}.",
            file=sys.stderr,
        )


def origin_of(base: str) -> str:
    """scheme://host[:port] of a URL: no user name, password, path or query, so a message cannot carry them."""
    try:
        p = urlsplit(base)
        host = p.hostname or "?"
        port = p.port
    except ValueError:
        return "an invalid address"
    if ":" in host:
        host = f"[{host}]"
    return f"{clean(p.scheme, 10)}://{clean(host, 100)}" + (f":{port}" if port else "")


def local_base() -> str:
    base = (os.environ.get(LOCAL_ENV) or LOCAL_DEFAULT).strip().rstrip("/")
    if not re.match(r"(?i)^https?://[^\s]+$", base):
        raise ValueError(f"{LOCAL_ENV} must start with http:// or https:// (got a value that does not)")
    _note_remote(base)
    return base


# ---------- prices ----------


def parse_price_args(items):
    """['openai:gpt-x=2.5,10'] -> {'openai:gpt-x': Price(2.5e-6, 1e-5)}. USD per 1M input, output tokens."""
    out = {}
    for it in items or []:
        model, eq, nums = it.rpartition("=")
        parts = [x.strip() for x in nums.split(",")]
        try:
            if not eq or not model.strip() or len(parts) != 2:
                raise ValueError
            a, b = float(parts[0]), float(parts[1])
            if not (a >= 0 and b >= 0) or a == float("inf") or b == float("inf"):
                raise ValueError
        except ValueError:
            raise ValueError(
                f"--price '{it}' is not MODEL=IN,OUT. Example: --price openai:gpt-x=2.50,10 "
                "(USD per 1 million input and output tokens)"
            ) from None
        out[canon(model.strip())] = Price(a / 1e6, b / 1e6)
    return out


def _or_price(entry):
    p = (entry or {}).get("pricing")
    if not p:
        return None
    return Price(float(p.get("prompt") or 0), float(p.get("completion") or 0), float(p.get("request") or 0))


def _id_variants(mid: str):
    mid = mid.removeprefix("models/")
    yield mid
    nodate = re.sub(r"-(\d{8}|\d{4}-\d{2}-\d{2})$", "", mid)  # claude-x-20251001, gpt-x-2025-08-07
    yield nodate
    yield re.sub(r"(?<=\d)-(?=\d)", ".", nodate)  # claude-haiku-4-5 -> claude-haiku-4.5


def price_of(model: str, catalog, overrides=None):
    """Price of a direct model: --price first, then OpenRouter's public list by mapping 'openai:x' to 'openai/x'."""
    c = canon(model)
    if overrides and c in overrides:
        return overrides[c]
    p, mid = split_model(model)
    if p in ("local",):
        return Price(0.0, 0.0)
    prefix = PROVIDERS[p].or_prefix
    if not prefix or not catalog:
        return None
    for v in _id_variants(mid):
        got = _or_price(catalog.get(f"{prefix}/{v}"))
        if got:
            return got
    return None


# ---------- HTTP ----------


class RedirectRefused(Exception):
    """A server answered with a redirect. Calls that may carry a key never follow one."""


class InsecureTransport(ValueError):
    """A key would have gone over plain http://."""


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """urllib copies a request's headers to the redirect target, even on another host. Following nothing means a
    key cannot reach a host the provider's own URL did not name."""

    http_error_308 = urllib.request.HTTPRedirectHandler.http_error_302  # Python 3.10 has no handler for 308

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            host = urlsplit(urljoin(req.full_url, newurl)).hostname or "an unknown host"
        except ValueError:
            host = "an unknown host"
        fp.close()
        raise RedirectRefused(f"refused an HTTP {code} redirect to {clean(host, 100)}; nothing was sent there")


_OPENER = urllib.request.build_opener(_RefuseRedirects)
# A local model server is reached directly: HTTP_PROXY and HTTPS_PROXY must not see the questions.
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RefuseRedirects)

# The only headers that may go out over plain http://. Anything else, such as a key header, needs https://.
PLAIN_HTTP_HEADERS = frozenset({"content-type", "user-agent", "accept"})


def _check_transport(url: str, extra: dict) -> None:
    """Raise InsecureTransport before any connection when a key or any caller-supplied header would go over
    plain http://. Only the headers in PLAIN_HTTP_HEADERS may."""
    if urlsplit(url).scheme.lower() == "https":
        return
    if any(name.lower() not in PLAIN_HTTP_HEADERS for name in extra):
        raise InsecureTransport("refusing to send an API key over plain http://; provider calls need https://")


def http_json(url, body=None, key=None, timeout=120, headers=None, local=False):
    """POST (with a body) or GET JSON. Redirects are never followed. A key and every caller-supplied header go
    in a form urllib does not copy to another host, and only over https. `local` bypasses any proxy."""
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json", "User-Agent": UA}
    https = urlsplit(url).scheme.lower() == "https"
    if https and url.startswith(OPENROUTER):
        h.update({"X-Title": "mentionscope", "HTTP-Referer": "https://github.com/Esspry-LLC/mentionscope"})
    extra = dict(headers or {})
    if key:
        extra["Authorization"] = "Bearer " + key
    _check_transport(url, extra)
    req = urllib.request.Request(url, data, h)
    for name, value in extra.items():
        req.add_unredirected_header(name, value)
    with (_LOCAL_OPENER if local else _OPENER).open(req, timeout=timeout) as f:
        return json.load(f)


_CREDIT = re.compile(
    r"insufficient[_ ](quota|credit|funds|balance)|credit balance is too low|out of credits?|"
    r"billing_hard_limit|exceeded your current quota|payment required",
    re.I,
)


def _post(url, body, key=None, headers=None, timeout=120, local=False):
    """POST JSON. A quota or credit problem becomes an HTTP 402 error, whatever code the vendor used."""
    try:
        return http_json(url, body, key, timeout, headers, local)
    except urllib.error.HTTPError as e:
        if e.code in (400, 403, 429):
            try:
                text = e.read(4096).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                text = ""
            # lets an adapter see why a 400 happened; never printed
            e.mentionscope_text = text  # type: ignore[attr-defined]  # HTTPError has no such field; set on purpose
            if _CREDIT.search(text):
                e.close()
                raise urllib.error.HTTPError(url, 402, "insufficient credit", Message(), io.BytesIO(b"")) from None
        raise


# ---------- adapters ----------


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(x.get("text", "") for x in content if isinstance(x, dict) and x.get("type", "text") == "text")
    return ""


def _usage_cost(price, tin, tout):
    if price is None or tin is None or tout is None:
        return None
    return tin * price.inp + tout * price.out + price.req


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0 else None


def _openai_compat(spec, url, key, mid, messages, web, max_tokens, local=False):
    body = {"model": mid, "messages": messages, spec.token_param: max_tokens}
    if not web:
        body["temperature"] = 0.7
    headers: dict[str, str] = {}
    try:
        j = _post(url, body, key, headers, local=local)
    except urllib.error.HTTPError as e:
        if e.code != 400 or "temperature" not in body:
            raise
        e.close()  # some models (reasoning models) refuse temperature: retry once without it, same token parameter
        body.pop("temperature")
        body[spec.token_param] = max(max_tokens, 1200)  # reasoning tokens count against the limit
        j = _post(url, body, key, headers, local=local)
    msg = (j.get("choices") or [{}])[0].get("message") or {}
    sources = []
    if web:
        sources = [u for u in (j.get("citations") or []) if isinstance(u, str)]
        sources += [r["url"] for r in j.get("search_results") or [] if isinstance(r, dict) and r.get("url")]
        sources = list(dict.fromkeys(sources))
    u = j.get("usage") or {}
    return _text(msg.get("content")), sources, _num(u.get("prompt_tokens")), _num(u.get("completion_tokens"))


def _anthropic(spec, url, key, mid, messages, web, max_tokens):
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    body = {"model": mid, "max_tokens": max_tokens, "messages": [m for m in messages if m["role"] != "system"]}
    if system:
        body["system"] = system
    if not web:
        body["temperature"] = 0.7
    hdrs = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    try:
        j = _post(url, body, None, hdrs)
    except urllib.error.HTTPError as e:
        if (
            e.code != 400
            or "temperature" not in body
            or "temperature" not in getattr(e, "mentionscope_text", "").lower()
        ):
            raise
        e.close()  # this model does not take a temperature: retry once without it
        body.pop("temperature")
        j = _post(url, body, None, hdrs)
    u = j.get("usage") or {}
    return _text(j.get("content")), [], _num(u.get("input_tokens")), _num(u.get("output_tokens"))


def chat(key, model, messages, web=False, max_tokens=300):
    """One call to whichever provider `model` names. Returns (text, source urls, cost in USD or None).

    `key` is a Ctx, or a plain string meaning an OpenRouter key (older callers)."""
    ctx = key if isinstance(key, Ctx) else Ctx({"openrouter": key})
    prov, mid = split_model(model)
    spec = PROVIDERS[prov]
    if prov == "openrouter":
        return _openrouter(ctx.keys.get("openrouter"), mid, messages, web, max_tokens)
    if prov == "local":
        base = local_base()
        try:
            text, sources, _, _ = _openai_compat(
                spec, base + "/chat/completions", None, mid, messages, False, max_tokens, local=True
            )
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError) as e:
            why = str(getattr(e, "reason", e)) or type(e).__name__
            raise Unreachable(
                f"could not reach the local model server at {origin_of(base)} ({why}). Is it running? "
                "Ollama: start it (ollama serve) and pull the model; LM Studio: start its local server. "
                f"If it listens elsewhere, set {LOCAL_ENV}."
            ) from None
        return text, [], 0.0
    k = ctx.keys.get(prov)
    if not k:
        raise ValueError(key_hint(prov))
    fn = _anthropic if spec.kind == "anthropic" else _openai_compat
    text, sources, tin, tout = fn(spec, spec.url, k, mid, messages, web, max_tokens)
    return text, sources, _usage_cost(ctx.prices.get(canon(model)), tin, tout)


def _openrouter(key, model, messages, web, max_tokens):
    url = OPENROUTER + "/chat/completions"
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "usage": {"include": True}}
    if not web:
        body["temperature"] = 0.7
        body["reasoning"] = {"enabled": False}
    elif not model.startswith("perplexity/"):  # perplexity always searches
        body["plugins"] = [{"id": "web"}]
    try:
        j = http_json(url, body, key)
    except urllib.error.HTTPError as e:
        if e.code == 400 and "reasoning" in body:  # some models refuse to switch reasoning off
            e.close()
            body.pop("reasoning")
            body["max_tokens"] = max(max_tokens, 1200)
            j = http_json(url, body, key)
        else:
            raise
    msg = (j.get("choices") or [{}])[0].get("message") or {}
    sources = [
        a["url_citation"]["url"]
        for a in msg.get("annotations") or []
        if a.get("type") == "url_citation" and (a.get("url_citation") or {}).get("url")
    ]
    c = (j.get("usage") or {}).get("cost")
    return msg.get("content") or "", sources, (float(c) if c is not None else None)
