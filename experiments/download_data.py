"""Download Imagenette (fast.ai 10-class ImageNet subset) and build the labeled 500-image batch.

    python experiments/download_data.py

Creates:
    data/batch500/        500 validation images (50 per class), named <synset>__<original name>.JPEG
    data/corrupt/         a few deliberately broken files for the error-handling tests
"""
import argparse
import pathlib
import random
import shutil
import tarfile
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
URLS = {
    "160": "https://s3.amazonaws.com/fast-ai-imageclas/imagenette2-160.tgz",
    "320": "https://s3.amazonaws.com/fast-ai-imageclas/imagenette2-320.tgz",
    "full": "https://s3.amazonaws.com/fast-ai-imageclas/imagenette2.tgz",
}
DIRS = {"160": "imagenette2-160", "320": "imagenette2-320", "full": "imagenette2"}


def download(url, dest):
    if dest.exists():
        print(f"  already downloaded: {dest}")
        return
    print(f"  downloading {url}\n  (this is ~100 MB for the 160px version)")
    tmp = dest.with_suffix(".part")

    def hook(blocks, block_size, total):
        if total > 0:
            print(f"\r  {min(100, blocks * block_size * 100 // total)}%", end="", flush=True)

    urllib.request.urlretrieve(url, tmp, hook)
    tmp.rename(dest)
    print()


def extract_val(archive, folder):
    target = DATA / folder / "val"
    if target.exists():
        print(f"  already extracted: {target}")
        return
    print("  extracting validation images ...")
    with tarfile.open(archive, "r:gz") as tar:
        members = [m for m in tar.getmembers() if m.name.startswith(f"{folder}/val/")]
        try:
            tar.extractall(DATA, members=members, filter="data")   # Python 3.12+
        except TypeError:
            tar.extractall(DATA, members=members)


def build_batch(folder, per_class, seed):
    val = DATA / folder / "val"
    out = DATA / "batch500"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    rng = random.Random(seed)
    classes = sorted(p for p in val.iterdir() if p.is_dir())
    for cls in classes:
        imgs = sorted(cls.glob("*.JPEG")) + sorted(cls.glob("*.jpg"))
        for img in rng.sample(imgs, per_class):
            shutil.copy(img, out / f"{cls.name}__{img.name}")
    print(f"  built {out} with {sum(1 for _ in out.iterdir())} images ({len(classes)} classes x {per_class})")


def build_corrupt():
    out = DATA / "corrupt"
    out.mkdir(exist_ok=True)
    (out / "not_an_image.jpg").write_bytes(b"this is definitely not a jpeg" * 20)
    (out / "truncated.jpg").write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
    print(f"  wrote corrupt test files to {out}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--size", choices=list(URLS), default="160", help="Imagenette variant (default 160 px)")
    p.add_argument("--per-class", type=int, default=50)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()

    DATA.mkdir(exist_ok=True)
    archive = DATA / f"{DIRS[args.size]}.tgz"
    download(URLS[args.size], archive)
    extract_val(archive, DIRS[args.size])
    build_batch(DIRS[args.size], args.per_class, args.seed)
    build_corrupt()
    print("Done.")


if __name__ == "__main__":
    main()
