#!/bin/sh
# Container start: fetch the claim verifier and the retraction index if they are not
# there yet, then serve. Each step is optional; the server reports what it has at /v1/status.
set -u

if [ ! -f "$CITEPROOF_VERIFIER/config.json" ] && [ -n "${CITEPROOF_VERIFIER_REPO:-}" ]; then
    echo "downloading claim verifier from the Hugging Face Hub: $CITEPROOF_VERIFIER_REPO"
    python -c "import os; from huggingface_hub import snapshot_download; snapshot_download(os.environ['CITEPROOF_VERIFIER_REPO'], local_dir=os.environ['CITEPROOF_VERIFIER'])" \
        || echo "could not download the verifier; claim checks will be unavailable"
fi

citeproof-pipeline fetch-index \
    || echo "could not fetch the retraction index; live sources only"

exec uvicorn citeproof.api:app --host 0.0.0.0 --port "${PORT:-7860}" --proxy-headers
