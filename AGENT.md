# Agent architecture

Track: Life Admin. Trigger: one command with two file arguments. The runner completes without interaction.

1. Check the stop controls, then read and hash the two bounded local inputs.
2. Parse a validated tariff schema and annualize comparable rows using decimal arithmetic. Keep advertised prices, current exit fee, replacement exit fee and unknown values distinct.
3. Ask local Ollama to choose one review focus from a finite set. The prompt contains boolean facts, the labels, and a JSON shape. Raw tariff text and names are never passed to the model. Accept precisely one permitted label, otherwise use deterministic advice.
4. Recheck the stop controls and emit a review-only result plus a structured trace.

Default model: Qwen 2.5 0.5B through the local Ollama service. It needs no account, key, cloud credits or outbound network at runtime. The model is optional for sizing and gives no authority over numbers, paths or actions.
