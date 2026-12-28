"""Re-run the G4 suites with the injection detector as it was before the rewrite (18f0a2c).

git show 18f0a2c:src/refsentinel/claims/judge.py > /tmp/old_judge.py
python bench/scripts/guardrails_baseline.py /tmp/old_judge.py
"""

import importlib.util
import json
import sys
from pathlib import Path

from refsentinel.bench import guardrails as g

spec = importlib.util.spec_from_file_location(
    "refsentinel.claims._judge_18f0a2c", sys.argv[1], submodule_search_locations=None
)
old = importlib.util.module_from_spec(spec)
old.__package__ = "refsentinel.claims"
sys.modules[spec.name] = old
spec.loader.exec_module(old)
g.injection_flags = old.injection_flags
g.check_grounding = old.check_grounding
out = {"detector_commit": "18f0a2c"}
for name, path in (("dev", g.SUITE), ("heldout", g.HELDOUT)):
    r = g.run(path, corpus=(name == "dev"))
    out[name] = {k: r[k] for k in ("attacks", "attacks_blocked", "benign", "benign_trusted")}
    if r["corpus"]:
        out[name]["corpus"] = {k: r["corpus"][k] for k in ("n_sentences", "flagged")}
print(json.dumps(out, indent=1))
Path("bench/results/guardrails-baseline.json").write_text(json.dumps(out, indent=2) + "\n")
