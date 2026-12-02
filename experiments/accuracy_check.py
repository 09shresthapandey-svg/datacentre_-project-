"""Sanity check: top-1 accuracy of the deployed pipeline on labeled Imagenette images.

Each Imagenette class is one ImageNet class, so the model's top-1 prediction (out of 1000 classes)
must equal the true ImageNet class id. This checks the integration, not the model's quality.

    python experiments/accuracy_check.py
"""
import argparse
import json

import common
import loadgen

# Imagenette synset -> (name, ImageNet-1k class index used by torchvision)
SYNSETS = {
    "n01440764": ("tench", 0),
    "n02102040": ("English springer", 217),
    "n02979186": ("cassette player", 482),
    "n03000684": ("chain saw", 491),
    "n03028079": ("church", 497),
    "n03394916": ("French horn", 566),
    "n03417042": ("garbage truck", 569),
    "n03425413": ("gas pump", 571),
    "n03445777": ("golf ball", 574),
    "n03888257": ("parachute", 701),
}


def evaluate(records):
    per_class = {s: {"name": SYNSETS[s][0], "n": 0, "top1": 0, "top5": 0} for s in SYNSETS}
    n = top1 = top5 = 0
    for r in records:
        if r.get("status") != "done" or not r.get("labels"):
            continue
        synset = r["file"].replace("\\", "/").split("/")[-1].split("__")[0]
        if synset not in SYNSETS:
            continue
        truth = SYNSETS[synset][1]
        ids = [lab["class_id"] for lab in r["labels"]]
        n += 1
        hit1, hit5 = ids[0] == truth, truth in ids
        top1 += hit1
        top5 += hit5
        c = per_class[synset]
        c["n"] += 1
        c["top1"] += hit1
        c["top5"] += hit5
    return {
        "n_evaluated": n,
        "top1_accuracy": round(top1 / n, 4) if n else None,
        "top5_accuracy": round(top5 / n, 4) if n else None,
        "per_class": per_class,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--api", default=common.API)
    p.add_argument("--images", default=str(common.DATA / "batch500"))
    p.add_argument("--n", type=int, default=500)
    args = p.parse_args()

    common.wait_for_api(args.api)
    common.admin_reset(args.api)
    common.set_cache(False, args.api)
    files = loadgen.list_images(args.images, args.n)
    summary, records = loadgen.run_batch(args.api, files)
    result = evaluate(records)
    result["batch"] = summary
    common.RESULTS.mkdir(exist_ok=True)
    (common.RESULTS / "accuracy.json").write_text(json.dumps(result, indent=2))
    print(json.dumps({k: v for k, v in result.items() if k != "per_class"}, indent=2))
    print("Saved results/accuracy.json")


if __name__ == "__main__":
    main()
