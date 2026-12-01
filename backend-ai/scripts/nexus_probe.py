"""Find out which Nexus models REALLY work for your key, for text and for vision. Never prints the key.
Usage (from backend-ai/):
  python scripts/nexus_probe.py                      # tries the default candidate lists
  python scripts/nexus_probe.py --text nova-micro llama3-8b-instruct --vision gpt-4.1-nano
"""
import argparse, asyncio, struct, sys, zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv

load_dotenv()
from app.core.config import Settings
from app.nexus.client import NexusClient, NexusError

TEXT = ["nova-micro", "llama3-8b-instruct", "mistral-7b-instruct", "gpt-4.1-nano", "gpt-5-nano",
        "gemini-3.1-flash-lite", "claude-haiku-5-5", "gemma-4-e2b", "gpt-6-luna", "gpt-oss-20b"]
VISION = ["gpt-4.1-nano", "gpt-5-nano", "gemini-3.1-flash-lite", "claude-haiku-5-5", "gemma-4-e2b", "gpt-6-luna"]


def red_png(w=64, h=64):
    raw = b"".join(b"\x00" + bytes((210, 30, 30)) * w for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


async def probe(label, coro):
    try:
        r = await coro
        print(f"[OK]   {label}: {r.latency_ms} ms, tokens {r.input_tokens}/{r.output_tokens}, answer={r.data}")
    except NexusError as e:
        print(f"[FAIL] {label}: {e.code} - {str(e)[:160]}")


async def main(a):
    c = NexusClient(Settings.from_env())
    print("--- TEXT models ---")
    for m in a.text:
        await probe(m, c.complete_json("Reply with JSON only.", 'Return {"ok": true}', model=m, max_tokens=400))
    print("--- VISION models (a plain red square; the right answer is red) ---")
    png = red_png()
    for m in a.vision:
        await probe(m, c.analyze_image(png, "image/png", "Reply with JSON only.", 'What colour is this image? Return {"colour": "..."}', model=m, max_tokens=400))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", nargs="*", default=TEXT)
    ap.add_argument("--vision", nargs="*", default=VISION)
    asyncio.run(main(ap.parse_args()))
