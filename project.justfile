## Project recipes, imported by the main justfile.

store := "data/packet_store"
packets_url := "https://raw.githubusercontent.com/semanticly-ai/mondo-ai/main/packet_store_merged"
port := "8000"

# Download the current Mondo release, used to split records into the two tabs
[group('data')]
fetch-mondo:
    mkdir -p data
    curl -sSL --fail -o data/mondo.obo https://purl.obolibrary.org/obo/mondo.obo
    grep -m1 '^data-version:' data/mondo.obo

# Download mondo-ai's current packet store (the one the live site is built from)
[group('data')]
fetch-packets:
    #!/usr/bin/env bash
    set -euo pipefail
    mkdir -p {{store}}
    rm -f {{store}}/packets_*.jsonl {{store}}/packets_*.jsonl.gz
    curl -sSL --fail -o {{store}}/manifest.json {{packets_url}}/manifest.json
    curl -sSL --fail -o {{store}}/stats.md {{packets_url}}/stats.md
    for file in $(python3 -c 'import json,sys; print(" ".join(f["filename"] for f in json.load(open(sys.argv[1]))["files"]))' {{store}}/manifest.json); do
        curl -sSL --fail -o "{{store}}/$file" "{{packets_url}}/$file"
    done
    python3 -c 'import json,sys; m = json.load(open(sys.argv[1])); print("{:,} packets in {} file(s)".format(m["total_packets"], len(m["files"])))' {{store}}/manifest.json

# Build the index and the static site; the local service serves it (same origin)
[group('build')]
build store_dir=store:
    uv run mondo-evidence-browser build --store {{store_dir}} --service-url ""

# Build a read-only static site, as GitHub Pages gets it without a sign-off service
[group('build')]
build-static store_dir=store:
    uv run mondo-evidence-browser build --store {{store_dir}}

# Print the view spec derived from the schema
[group('build')]
spec:
    uv run mondo-evidence-browser spec

# Serve the built site and the sign-off service on http://127.0.0.1:8000
[group('app')]
serve:
    uv run mondo-evidence-browser serve --port {{port}}

# Unit tests only (no browser)
[group('checks')]
test-unit:
    uv run pytest -m "not browser"

# Browser smoke tests only (Playwright, Chromium)
[group('checks')]
test-browser:
    uv run pytest -m browser

# Re-vendor the evidence schema from a mondo-ai checkout, then run `just test`
[group('build')]
vendor-schema mondo_ai="../mondo-ai":
    cp {{mondo_ai}}/src/mondo_ai/schema/mondo_ai_sieve.yaml {{mondo_ai}}/src/mondo_ai/schema/sieve.yaml {{mondo_ai}}/src/mondo_ai/schema/sepio_core.yaml src/mondo_evidence_browser/schema/vendor/
    git -C {{mondo_ai}} log -1 --format='Vendored mondo-ai %h (%cs)' -- src/mondo_ai/schema/
