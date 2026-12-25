"""Build a buyer-question set without an AI call.

Real buyers do not type your brand name. They ask "who is the best X in Y".
This expands services x places x intents into plain questions, so the same set
can be measured month after month. Edit the output by hand before measuring:
remove what no buyer would ask, add the questions your sales team hears.
"""

from __future__ import annotations

import itertools

# Each intent has templates with a place ({place}) and without one.
# {a_service} is the service with "a" or "an" in front (English only).
TEMPLATES = {
    "en": {
        "best": (
            ["best {service} in {place}", "who is the best {service} in {place}?", "top rated {service} {place}"],
            ["best {service}", "who is the best {service}?", "top rated {service} companies"],
        ),
        "trust": (
            ["most reliable {service} in {place}", "which {service} in {place} has the best reviews?"],
            ["most reliable {service}", "which {service} has the best reviews?"],
        ),
        "need": (
            ["I need {a_service} in {place}, who should I call?", "recommend {a_service} near {place}"],
            ["I need {a_service}, who should I call?", "recommend {a_service}"],
        ),
        "price": (
            ["affordable {service} in {place}", "how much does {service} cost in {place} and who offers it?"],
            ["affordable {service}", "how much does {service} cost and who offers it?"],
        ),
        "compare": (
            ["{service} companies in {place} compared", "alternatives to the big {service} firms in {place}"],
            ["{service} companies compared", "alternatives to the big {service} firms"],
        ),
    },
    "tr": {
        "best": (
            ["{place} en iyi {service}", "{place} en iyi {service} hangisi?", "{place} {service} tavsiye"],
            ["en iyi {service}", "en iyi {service} hangisi?", "{service} tavsiye"],
        ),
        "trust": (
            ["{place} güvenilir {service}", "{place} yorumları en iyi {service} kim?"],
            ["güvenilir {service}", "yorumları en iyi {service} kim?"],
        ),
        "need": (
            ["{place} {service} arıyorum kime gideyim?", "{place} yakınında {service} önerir misin?"],
            ["{service} arıyorum kime gideyim?", "{service} önerir misin?"],
        ),
        "price": (
            ["{place} uygun fiyatlı {service}", "{place} {service} fiyatları ve firmalar"],
            ["uygun fiyatlı {service}", "{service} fiyatları ve firmalar"],
        ),
        "compare": (
            ["{place} {service} firmaları karşılaştırma", "{place} büyük {service} firmalarına alternatif"],
            ["{service} firmaları karşılaştırma", "büyük {service} firmalarına alternatif"],
        ),
    },
}


# Question types that need more than a service and a place.
# brand: what people ask once they have heard of you; versus: you against a competitor;
# problem: the job the buyer is trying to get done; audience: narrow questions
# ("for cafes"), which have fewer competing answers and are easier to win first.
EXTRA = {
    "en": {
        "brand": ["{brand} reviews", "is {brand} reliable?", "what is {brand} and what do they offer?"],
        "versus": ["{competitor} or {brand}?", "{brand} vs {competitor}: which is better?"],
        "problem": ["how do I {problem}?", "who can help me {problem}?"],
        "audience": ["best {service} for {audience}", "which {service} is right for {audience}?"],
    },
    "tr": {
        "brand": ["{brand} yorumları", "{brand} güvenilir mi?", "{brand} nedir, ne sunuyor?"],
        "versus": ["{competitor} {competitor_mi} {brand} {brand_mi}?", "{brand} ile {competitor} karşılaştırması"],
        "problem": ["{problem} nasıl çözülür?", "{problem} için kime başvurmalıyım?"],
        "audience": ["{audience} için en iyi {service}", "{audience} için hangi {service}?"],
    },
}


def _tr_mi(word: str) -> str:
    """Turkish question particle by vowel harmony: Paraşüt mü, Logo mu, Defterim mi, Mikro mu."""
    for c in reversed(word.lower().replace("İ", "i")):
        if c in "aı":
            return "mı"
        if c in "ei":
            return "mi"
        if c in "ou":
            return "mu"
        if c in "öü":
            return "mü"
    return "mi"


def _article(word: str) -> str:
    w = word.strip()
    return ("an " if w[:1].lower() in "aeiou" else "a ") + w


def build(services, places=("",), lang="en", intents=None, brand="", competitors=(), problems=(), audiences=()):
    t = TEMPLATES[lang]
    x = EXTRA[lang]
    intents = intents or list(t) + list(x)
    places = [p.strip() for p in (places or [""])] or [""]
    out, seen = [], set()

    def add(q):
        q = " ".join(q.split())
        if q and q.casefold() not in seen:
            seen.add(q.casefold())
            out.append(q)

    brand = " ".join((brand or "").split())
    if brand and "brand" in intents:
        for tpl in x["brand"]:
            add(tpl.format(brand=brand))
    if brand and "versus" in intents:
        for comp, tpl in itertools.product(competitors, x["versus"]):
            if comp.strip():
                add(
                    tpl.format(
                        brand=brand, competitor=comp.strip(), brand_mi=_tr_mi(brand), competitor_mi=_tr_mi(comp.strip())
                    )
                )
    if "problem" in intents:
        for prob, tpl in itertools.product(problems, x["problem"]):
            if prob.strip():
                add(tpl.format(problem=prob.strip()))
    if "audience" in intents:
        for svc, aud, tpl in itertools.product(services, audiences, x["audience"]):
            if svc.strip() and aud.strip():
                add(tpl.format(service=" ".join(svc.split()), audience=aud.strip()))
    for svc, place, intent in itertools.product(services, places, [i for i in intents if i in t]):
        svc = " ".join(svc.split())
        if not svc:
            continue
        with_place, without = t[intent]
        for tpl in with_place if place else without:
            add(tpl.format(service=svc, place=place, a_service=_article(svc)))
    return out


def build_parser():
    import argparse

    ap = argparse.ArgumentParser(
        prog="mentionscope questions",
        description="Expand services x places x intents into buyer questions, one per line.",
    )
    ap.add_argument("--service", action="append", required=True, help='e.g. "emergency plumber" (repeatable)')
    ap.add_argument("--place", action="append", default=[], help='e.g. "Boston" (repeatable)')
    ap.add_argument("--brand", default="", help="your brand: adds review and 'is it reliable' questions")
    ap.add_argument("--competitor", action="append", default=[], help="adds 'X or you?' questions (repeatable)")
    ap.add_argument(
        "--problem",
        action="append",
        default=[],
        help='the buyer\'s problem, e.g. "fix a burst pipe"; in Turkish write it as a noun, e.g. "su kaçağı" (repeatable)',
    )
    ap.add_argument(
        "--audience",
        action="append",
        default=[],
        help='a narrow buyer group, e.g. "restaurants" (repeatable); narrow questions are easier to win',
    )
    ap.add_argument("--lang", choices=sorted(TEMPLATES), default="en", help="question language")
    ap.add_argument(
        "--intent",
        action="append",
        choices=sorted(list(TEMPLATES["en"]) + list(EXTRA["en"])),
        help="limit to some intents",
    )
    ap.add_argument("--out", help="write to this file (UTF-8) instead of the screen")
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    qs = build(a.service, a.place or [""], a.lang, a.intent, a.brand, a.competitor, a.problem, a.audience)
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(qs) + "\n")
        print(f"{len(qs)} questions written to {a.out}")
    else:
        print("\n".join(qs))
    return 0
