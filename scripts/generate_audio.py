#!/usr/bin/env python3
"""Generate and validate local-only Sound Step audio with macOS speech synthesis."""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORDS_FILE = ROOT / "data" / "words.json"
EXAMPLES_FILE = ROOT / "data" / "phoneme_examples.json"
OUTPUT = ROOT / "static" / "audio"


def run(command):
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def valid_audio(path):
    if not path.exists() or path.stat().st_size == 0:
        return False
    result = subprocess.run(["afinfo", str(path)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    match = re.search(r"estimated duration:\s*([0-9.]+)", result.stdout, re.IGNORECASE)
    return result.returncode == 0 and bool(match) and float(match.group(1)) > 0


def synthesize(text, path, voice, rate):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".aiff", delete=False) as temporary:
        intermediate = Path(temporary.name)
    try:
        run(["say", "-v", voice, "-r", str(rate), "-o", str(intermediate), text])
        if not valid_audio(intermediate):
            raise RuntimeError("macOS 语音服务没有生成可用音频；请在已启用语音服务的本机终端运行此脚本。")
        # macOS 26 may not choose a default M4A data format automatically.
        # Specify PCM explicitly so afconvert creates a playable M4A reliably.
        run(["afconvert", str(intermediate), "-o", str(path), "-f", "m4af", "-d", "LEI16"])
    finally:
        intermediate.unlink(missing_ok=True)
    if not valid_audio(path):
        raise RuntimeError(f"生成的文件无法解码：{path}")


def main():
    parser = argparse.ArgumentParser(description="生成 Sound Step 的本地英式发音 M4A 文件")
    parser.add_argument("--voice", default="Daniel", help="macOS 英式声音，默认 Daniel")
    parser.add_argument("--rate", type=int, default=155, help="每分钟词数")
    parser.add_argument("--limit", type=int, help="只生成前 N 个单词，用于试听")
    parser.add_argument("--force", action="store_true", help="重新生成已有文件")
    parser.add_argument("--verify-only", action="store_true", help="只检查现有文件")
    args = parser.parse_args()

    words = json.loads(WORDS_FILE.read_text(encoding="utf-8"))
    examples = json.loads(EXAMPLES_FILE.read_text(encoding="utf-8"))
    word_by_spelling = {item["word"].lower(): item for item in words}
    if args.limit:
        words = words[:args.limit]
    missing_examples = sorted(word for word in examples.values() if word.lower() not in word_by_spelling)
    if missing_examples:
        raise SystemExit(f"示例词不在词库中：{', '.join(missing_examples)}")

    targets = [(item["word"], OUTPUT / item["audio"]) for item in words]
    if not args.limit:
        targets.extend((example, OUTPUT / "phonemes" / f"{sound}.m4a") for sound, example in examples.items())
    completed = 0
    for text, path in targets:
        if args.verify_only:
            if not valid_audio(path):
                print(f"INVALID {path}")
                return 1
            completed += 1
            continue
        if args.force or not valid_audio(path):
            synthesize(text, path, args.voice, args.rate)
        completed += 1
        print(f"[{completed}/{len(targets)}] {path.relative_to(ROOT)}")

    if not args.verify_only and not args.limit:
        metadata = {
            "generatedAt": datetime.now(timezone.utc).isoformat(), "voice": args.voice, "rate": args.rate,
            "format": "PCM M4A, mono, 16-bit", "license": "Generated with macOS system speech synthesis for this local Sound Step deployment only.",
            "phonemes": {sound: {"isExemplar": True, "exampleWord": word} for sound, word in examples.items()},
        }
        (OUTPUT / "README.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"验证完成：{completed} 个音频文件")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (subprocess.CalledProcessError, RuntimeError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
