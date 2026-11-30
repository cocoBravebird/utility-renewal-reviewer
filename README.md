# Utility Renewal Reviewer

A local, unattended review of an electricity renewal quote for Agentware 2026, Life Admin. Give it estimated annual use and your current tariff, plus a saved quote. It ranks the offers by annual energy cost, separates the existing tariff's exit fee, and leaves the decision with you.

## Run

Use Python 3.10 or later. For optional model advice, start Ollama locally and fetch the public `qwen2.5:0.5b` model with `ollama pull qwen2.5:0.5b`. The command needs no API key. It automatically falls back to rules if Ollama is unavailable or its response is invalid.

```sh
python3 renewal.py examples/baseline.json examples/offer.json 2>run.jsonl
```

The example uses synthetic UK tariff figures, not a household account. The expected baseline is £1,173.45 per year. The cheapest example costs £1,102.15 at the same usage, with £1,142.15 as the illustrative first-year total if switching now incurs the confirmed £40 current-plan exit fee. Future exit fees on the replacement plan are separate. Missing fees appear as null. The tool cannot determine extras that were never listed in the source.

Use `--no-model` for an explicitly offline run. Use `RENEWAL_STOP=1` to stop immediately, or pass `--stop-file /path/to/stop` so an operator can block the next checkpoint by creating the file. Exit status 130 means stopped. Exit status 2 means manual review is needed.

```sh
python3 -m unittest discover -s tests -v
```

## Inputs

- Baseline JSON is the shape in [examples/baseline.json](examples/baseline.json). Use pence per kWh, pence per day, pounds for exit fees and GBP.
- Quotes are either [structured GBP JSON](examples/offer.json) or a UTF-8 HTML table with the headers Plan, Unit rate, Standing charge, Estimated year. Save the HTML yourself. The program never follows an embedded link. The provider estimate remains separate from the household estimate.
- Inputs are capped at 256 KB apiece. This first version handles a flat, single-rate UK electricity tariff over 365 days. It does not interpret promotional credits, contract dates, tiers, time-of-use tariffs, dual-fuel tariffs or attachment formats. Confirm inclusions and tax treatment with the provider before making a decision.

The report is JSON on stdout. The numbered audit trace goes to stderr. See [an actual run](traces/demo.jsonl) and [official fixture results](tests/trap-pack/RESULTS.md).
