"""Write test/fixtures/pair/: a pairing QR made by the desktop's own code
(io_assistant.service.pairing), as an 8-bit grayscale PGM, plus the payload it
holds. The phone's decoder test reads it, proving desktop QR -> phone decode ->
parse end to end. Run from the repo root:  uv run python phone/tool/make_pair_fixture.py
"""
from pathlib import Path

import segno

from io_assistant.service.pairing import pair_payload

OUT = Path(__file__).resolve().parents[1] / "test" / "fixtures" / "pair"
URL = "http://100.101.102.103:8765"
TOKEN = "Zq3_fixture-token-not-a-secret-0123456789abcd"   # token_urlsafe(32) shape


def main():
    payload = pair_payload(URL, TOKEN)
    # same symbol settings as pairing.qr_svg (error "m"); 6 px modules, 3-module border
    rows = segno.make(payload, error="m", micro=False).matrix
    scale, border = 6, 3
    n = len(rows) + 2 * border
    px = bytearray()
    for y in range(n * scale):
        r = y // scale - border
        for x in range(n * scale):
            c = x // scale - border
            dark = 0 <= r < len(rows) and 0 <= c < len(rows) and rows[r][c]
            px.append(0 if dark else 255)
    side = n * scale
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "desktop_qr.pgm").write_bytes(f"P5 {side} {side} 255\n".encode() + bytes(px))
    (OUT / "desktop_qr.txt").write_text(payload + "\n")
    print(side, payload)


if __name__ == "__main__":
    main()
