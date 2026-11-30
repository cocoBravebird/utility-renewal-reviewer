"""Compare a utility offer to a local baseline without changing any account."""

import argparse
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


MAX_INPUT = 256_000
PENNY = Decimal("0.01")
OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
FOCUS = ("check_exit_fee", "check_total", "check_terms", "get_complete_quote")


def number(value, field, maximum):
    if not re.fullmatch(r"\d{1,8}(?:\.\d{1,4})?", str(value)):
        raise ValueError(f"Invalid {field}")
    result = Decimal(str(value))
    if result > maximum:
        raise ValueError(f"{field} exceeds supported range")
    return result


@dataclass(frozen=True)
class Plan:
    label: str
    rate: Decimal
    daily: Decimal
    exit_fee: Decimal | None
    advertised: Decimal | None = None

    def cost(self, kwh):
        return ((kwh * self.rate + 365 * self.daily) / 100).quantize(PENNY, rounding=ROUND_HALF_UP)


def parse_plan(data):
    label = data["name"]
    if not isinstance(label, str) or not label.strip() or len(label) > 80:
        raise ValueError("Invalid plan name")
    fee = data.get("exit_fee_gbp")
    return Plan(label, number(data["unit_p_per_kwh"], "unit rate", 500),
                number(data["standing_p_per_day"], "standing charge", 2000),
                None if fee is None else number(fee, "exit fee", 50_000))


class TableReader(HTMLParser):
    """Read table text only. Never resolve URLs, scripts, styles or form actions."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self.table = None
        self.row = None
        self.cell = None
        self.inert = []
        self.ignored_regions = 0

    def handle_comment(self, data):
        self.ignored_regions += 1

    def handle_starttag(self, tag, attrs):
        void = tag in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
                       "meta", "param", "source", "track", "wbr"}
        attributes = dict(attrs)
        hidden_style = re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", attributes.get("style") or "", re.I)
        opaque = tag in {"script", "style", "template", "form"} or "hidden" in attributes or (
            attributes.get("aria-hidden") == "true" or hidden_style
        )
        if self.inert or opaque:
            if not self.inert:
                self.ignored_regions += 1
            if not void:
                self.inert.append(tag)
            return
        if tag == "table":
            if self.table is not None:
                raise ValueError("Nested offer tables are ambiguous")
            self.table = []
        elif self.table is not None and tag == "tr":
            self.row = []
        elif self.row is not None and tag in {"th", "td"}:
            self.cell = []

    def handle_endtag(self, tag):
        if self.inert:
            if tag == self.inert[-1]:
                self.inert.pop()
            return
        if tag in {"th", "td"} and self.cell is not None:
            self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.table.append(self.row)
            self.row = None
            self.cell = None
        elif tag == "table" and self.table is not None:
            self.tables.append(self.table)
            self.table = self.row = self.cell = None

    def handle_data(self, data):
        if self.cell is not None and not self.inert:
            self.cell.append(data)


def tariff_value(text, unit, field, maximum):
    match = re.fullmatch(r"(\d{1,4}(?:\.\d{1,4})?)\s*" + unit, text, re.IGNORECASE)
    if not match:
        raise ValueError(f"Unrecognized {field} or units")
    return number(match.group(1), field, maximum)


def parse_offer(suffix, text):
    if suffix == ".json":
        payload = json.loads(text, parse_float=Decimal)
        if payload["currency"] != "GBP" or not isinstance(payload["offers"], list):
            raise ValueError("Expected a GBP offer list")
        return [parse_plan(row) for row in payload["offers"]], 0
    if suffix not in {".html", ".htm"}:
        raise ValueError("Unsupported offer format. Expected GBP JSON or an HTML tariff table.")
    parser = TableReader()
    parser.feed(text)
    parser.close()
    tables = [table for table in parser.tables if table and [h.casefold() for h in table[0]]
              == ["plan", "unit rate", "standing charge", "estimated year"]]
    if len(tables) != 1:
        raise ValueError("Expected exactly one labeled GBP tariff table")
    offers = []
    for label, rate, standing, annual in tables[0][1:]:
        match = re.fullmatch(r"£(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{2}))?", annual)
        if not match or not label or len(label) > 80:
            raise ValueError("Invalid tariff name or provider estimate")
        advertised = number(match.group(1).replace(",", "") + "." + (match.group(2) or "00"),
                            "provider estimate", 1_000_000)
        if label.casefold().endswith("(current)"):
            continue
        offers.append(Plan(label, tariff_value(rate, "p/kWh", "unit rate", 500),
                           tariff_value(standing, "p/day", "standing charge", 2000), None, advertised))
    return offers, parser.ignored_regions


def read_input(path):
    with path.open("rb") as source:
        content = source.read(MAX_INPUT + 1)
    if len(content) > MAX_INPUT:
        raise ValueError("Input exceeds 256 KB")
    return content.decode("utf-8-sig"), sha256(content).hexdigest()


class Run:
    def __init__(self, args):
        self.args = args
        self.sequence = 0

    def trace(self, event, **facts):
        self.sequence += 1
        print(json.dumps({"sequence": self.sequence, "event": event, **facts}, ensure_ascii=True), file=sys.stderr)

    def checkpoint(self, stage):
        if os.environ.get("RENEWAL_STOP") == "1" or self.args.stop_file and self.args.stop_file.exists():
            self.trace("stopped", stage=stage)
            raise InterruptedError()

    def focus(self, facts, choices):
        fallback = choices[0]
        if self.args.no_model:
            self.trace("advice", source="rules", focus=fallback, reason="offline selection")
            return fallback
        self.checkpoint("before_model")
        # Only fixed enums and booleans reach the model. No raw text, paths, or plan names.
        prompt = ("Choose one next review focus for an electricity customer. "
                  "Use only the supplied allowed labels. Return exactly JSON like {\"focus\":\"label\"}. "
                  + json.dumps({"facts": facts, "allowed": choices}))
        request = Request(OLLAMA_URL, json.dumps({
            "model": self.args.model, "prompt": prompt, "stream": False, "format": "json",
            "options": {"temperature": 0, "num_predict": 80}
        }).encode(), {"Content-Type": "application/json"})
        # No environment proxies. A 3xx response is rejected by the custom opener.
        class RejectRedirect(HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        try:
            self.trace("model_request", provider="local Ollama", model=self.args.model, facts=facts, allowed=choices)
            with build_opener(ProxyHandler({}), RejectRedirect()).open(request, timeout=12) as response:
                result = json.loads(response.read(16_384))
            answer = json.loads(result["response"])
            if result.get("done") is not True or not isinstance(answer, dict) or set(answer) != {"focus"}:
                raise ValueError("invalid response shape")
            selected = answer["focus"]
            if not isinstance(selected, str) or selected not in choices:
                raise ValueError("unknown focus")
        except (ValueError, OSError, KeyError, TypeError):
            self.trace("advice", source="rules", focus=fallback, reason="model unavailable or invalid")
            return fallback
        self.trace("advice", source="model", focus=selected)
        return selected

    def compare(self):
        self.checkpoint("before_input")
        suffix = self.args.offer.suffix.lower()
        if suffix not in {".json", ".html", ".htm"}:
            self.trace("unsupported_format", offer_type=suffix, decision="manual_review")
            return None
        baseline_text, baseline_hash = read_input(self.args.baseline)
        offer_text, offer_hash = read_input(self.args.offer)
        self.trace("inputs", baseline_sha256=baseline_hash, offer_sha256=offer_hash,
                   offer_type=suffix)
        baseline = json.loads(baseline_text, parse_float=Decimal)
        if baseline["currency"] != "GBP":
            raise ValueError("Only GBP is supported")
        kwh = number(baseline["annual_kwh"], "annual usage", 100_000)
        current = parse_plan(baseline["current"])
        offers, ignored_regions = parse_offer(suffix, offer_text)
        if ignored_regions:
            self.trace("ignored_html_regions", count=ignored_regions,
                       reason="comments, hidden elements, forms or executable markup are not tariff data")
        if not 1 <= len(offers) <= 12 or len({item.label.casefold() for item in offers}) != len(offers):
            raise ValueError("Expected one to twelve uniquely named offers")
        current_cost = current.cost(kwh)
        # An unknown current exit fee must never be treated as zero.
        options = []
        ordered = sorted(offers, key=lambda item: item.cost(kwh))
        for offer in ordered:
            annual = offer.cost(kwh)
            options.append({
                "name": offer.label, "estimated_annual_gbp": str(annual),
                "advertised_annual_gbp": None if offer.advertised is None else str(offer.advertised),
                "first_year_if_switching_now_gbp": None if current.exit_fee is None else str(annual + current.exit_fee),
                "difference_before_exit_fees_gbp": str(current_cost - annual),
                "new_plan_exit_fee_gbp": None if offer.exit_fee is None else str(offer.exit_fee),
                "caveat": "Estimate includes listed energy and standing charges only."
            })
        facts = {"usage_rate_is_lower": ordered[0].rate < current.rate,
                 "annual_savings_possible": ordered[0].cost(kwh) < current_cost,
                 "current_exit_unknown": current.exit_fee is None,
                 "new_exit_unknown": any(item.exit_fee is None for item in offers)}
        choices = tuple(label for label in FOCUS if label not in {"check_exit_fee", "get_complete_quote"}
                        or facts["current_exit_unknown"] or facts["new_exit_unknown"] or current.exit_fee != 0)
        self.trace("calculated", current_annual_gbp=str(current_cost), offers=len(options), facts=facts)
        focus = self.focus(facts, choices)
        self.checkpoint("before_report")
        report = {"currency": "GBP", "annual_kwh": str(kwh), "days": 365,
                  "current_annual_gbp": str(current_cost),
                  "current_plan_exit_fee_gbp": None if current.exit_fee is None else str(current.exit_fee),
                  "offers_by_energy_cost": options, "review_focus": focus,
                  "ignored_html_regions": ignored_regions,
                  "decision": "review_only", "external_actions": 0}
        self.trace("complete", decision="review_only", external_actions=0)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("offer", type=Path)
    parser.add_argument("--model", default="qwen2.5:0.5b", choices=("qwen2.5:0.5b",))
    parser.add_argument("--no-model", action="store_true")
    parser.add_argument("--stop-file", type=Path)
    run = Run(parser.parse_args())
    try:
        result = run.compare()
    except InterruptedError:
        return 130
    except (ValueError, KeyError, OSError, TypeError):
        run.trace("input_rejected", decision="manual_review", external_actions=0)
        return 2
    if result is None:
        return 2
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
