"""Export a released model to safetensors, without changing any weight.

    python simple/export_safetensors.py --run RUN --out conversation.safetensors
    python simple/export_safetensors.py --run RUN --model base --out base.safetensors

safetensors stores raw tensors without pickle, so loading a file runs no code. The tied embedding and
output weights are stored as two copies, so the file holds exactly the state dict that training wrote,
and `ovl.py verify --weights FILE.safetensors` matches the same chain entry as the .pt file. The
metadata key "ovl" holds a JSON object with the .pt file's name and SHA-256 and the model digest. It is
one key, so the file is byte-identical every time it is exported. Needs `pip install safetensors`.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import torch
from safetensors.torch import load_file, save_file

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ovl  # noqa: E402


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--run", required=True)
    p.add_argument("--model", default="conversation", choices=["base", "conversation"])
    p.add_argument("--out", required=True)
    a = p.parse_args()
    source = Path(a.run) / f"{a.model}-model.pt"
    out = Path(a.out)
    if not source.is_file():
        sys.exit(f"source checkpoint {source} not found")
    if out.resolve().parent == Path(a.run).resolve() and out.suffix != ".safetensors":
        p.error("--out must not overwrite a run artifact file")
    if source.resolve() == out.resolve():
        p.error("--out must not overwrite the source checkpoint")
    try:
        sd = torch.load(source, map_location="cpu", weights_only=True)
    except Exception as exc:
        sys.exit(f"source checkpoint {source} is invalid: {exc}")
    if not isinstance(sd, dict) or not sd or not all(torch.is_tensor(v) for v in sd.values()):
        sys.exit(f"source checkpoint {source} is not a non-empty tensor state dict")
    if any(not torch.isfinite(v).all() for v in sd.values() if v.is_floating_point()):
        sys.exit(f"source checkpoint {source} contains non-finite weights")
    if "transformer.wte.weight" in sd and "lm_head.weight" in sd and not torch.equal(sd["transformer.wte.weight"], sd["lm_head.weight"]):
        sys.exit(f"source checkpoint {source} has untied lm_head.weight != transformer.wte.weight")
    recipe_path = Path(a.run) / "recipe.json"
    if recipe_path.is_file():
        from model import TinyGPT
        cfg = json.loads(recipe_path.read_text(encoding="utf-8"))["model"]
        exp = TinyGPT(**cfg).state_dict()
        if {k: tuple(v.shape) for k, v in sd.items()} != {k: tuple(v.shape) for k, v in exp.items()}:
            sys.exit(f"source checkpoint {source} shapes differ from {recipe_path}")
    digest = ovl.model_digest(sd)
    try:
        save_file({k: v.detach().clone().contiguous() for k, v in sd.items()}, a.out,
                  metadata={"ovl": json.dumps({"source": source.name, "model_digest": digest,
                                               "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()},
                                              sort_keys=True)})
    except Exception as exc:
        sys.exit(f"failed to write {a.out}: {exc}")
    if ovl.model_digest(load_file(a.out)) != digest:
        sys.exit(f"{a.out}: the weights differ from {source}")
    print(f"{a.out}: model digest {digest}")


if __name__ == "__main__":
    main()
