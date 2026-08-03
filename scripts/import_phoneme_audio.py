#!/usr/bin/env python3
"""Validate and import open-licensed IPA recordings described by the source manifest."""

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "data" / "phoneme_audio_sources.json"
OUTPUT = ROOT / "static" / "audio"
OPEN_LICENSES = {"CC0", "CC BY 4.0", "CC BY-SA 4.0"}


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def validate(manifest, check_files=True, require_digests=True):
    errors = []
    for phoneme, entry in manifest.get("phonemes", {}).items():
        if entry.get("type") not in {"isolated", "exemplar"}:
            errors.append(f"/{phoneme}/ must declare type isolated or exemplar")
        asset = entry.get("asset", "")
        if not asset or Path(asset).is_absolute() or ".." in Path(asset).parts:
            errors.append(f"/{phoneme}/ has an unsafe or missing asset path")
        if entry.get("type") == "isolated":
            required = ["sourceUrl", "author", "license", "attribution"]
            if require_digests:
                required.append("sha256")
            missing = [key for key in required if not entry.get(key)]
            if missing:
                errors.append(f"/{phoneme}/ is missing: {', '.join(missing)}")
            if entry.get("license") not in OPEN_LICENSES:
                errors.append(f"/{phoneme}/ has a non-approved license: {entry.get('license')}")
        if check_files and asset:
            path = OUTPUT / asset
            if not path.exists():
                errors.append(f"/{phoneme}/ asset is missing: {path.relative_to(ROOT)}")
            elif entry.get("sha256") and sha256(path) != entry["sha256"]:
                errors.append(f"/{phoneme}/ asset digest does not match manifest")
    return errors


def import_assets(manifest):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("ffmpeg is required for import. Install it with: brew install ffmpeg")
    for phoneme, entry in manifest["phonemes"].items():
        if entry.get("type") != "isolated":
            continue
        target = OUTPUT / entry["asset"]
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            urllib.request.urlretrieve(entry["sourceUrl"], source)
            subprocess.run([ffmpeg, "-y", "-i", str(source), "-c:a", "aac", "-b:a", "96k", str(target)], check=True)
        entry["sha256"] = sha256(target)
        print(f"Imported /{phoneme}/ -> {target.relative_to(ROOT)}")
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Validate or import open-licensed IPA audio")
    parser.add_argument("--apply", action="store_true", help="Download and convert isolated recordings declared in the manifest")
    args = parser.parse_args()
    manifest = load_manifest()
    errors = validate(manifest, check_files=not args.apply, require_digests=not args.apply)
    if errors:
        raise SystemExit("\n".join(errors))
    if args.apply:
        import_assets(manifest)
        errors = validate(load_manifest())
        if errors:
            raise SystemExit("\n".join(errors))
    print(f"Validated {len(manifest['phonemes'])} phoneme-audio entries")


if __name__ == "__main__":
    main()
