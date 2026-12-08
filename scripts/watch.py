#!/usr/bin/env python3
"""Print alerts and state changes from a running backend. Stop with Ctrl+C.

make watch            (add PORT=9000 if the backend uses another port)
"""

import asyncio
import json
import os
import sys
import time

import websockets


async def watch(url: str) -> None:
    last: dict[str, str] = {}
    printed_at = 0.0
    token = os.environ.get("IDAI_API_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else None
    async with websockets.connect(url, additional_headers=headers) as socket:
        await socket.send(
            json.dumps(
                {
                    "type": "subscribe",
                    "data": {"topics": ["alert", "sos", "collision", "dms", "road"]},
                }
            )
        )
        async for raw in socket:
            message = json.loads(raw)
            kind, data = message["type"], message["data"]
            line = None
            if kind == "alert":
                simulated = " (simulated)" if data["is_simulated"] else ""
                print(f"ALERT {data['level'].upper():8} {data['message']}{simulated}", flush=True)
            elif kind == "sos":
                key = f"{data['id']} {data['state']} {data['seconds_remaining']}"
                line = f"SOS: {data['state']}"
                if not data["contacts_someone"]:
                    line += " (mock: nobody is contacted)"
                if data["seconds_remaining"] is not None:
                    line += f", {data['seconds_remaining']} s to cancel (id {data['id']})"
                found = data["services"]
                key += found["status"]
                if found["services"]:
                    line += "".join(
                        f"\n  {s['kind']:8} {s['distance_m']:>6} m  {s['lat']:.5f},{s['lon']:.5f}  "
                        f"{s['name']}"
                        for s in found["services"]
                    )
            elif kind == "collision":
                line = f"collision: {data['stage']}"
                threat = data.get("threat")
                if threat and data["stage"] != "none":
                    line += f" ({threat['distance_m']} m, {threat['source']})"
                key = data["stage"]
            elif kind == "dms":
                key = f"{data['state']} {data['level']} {data['reason']}"
                line = f"driver: {data['state']}, level {data['level']}, {data['reason']}"
                # While a face is visible, show the numbers once a second for tuning.
                if data["ear"] is not None and time.monotonic() - printed_at >= 1.0:
                    printed_at = time.monotonic()
                    print(
                        f"  eyes {data['ear']:.2f}  mouth {data['mar']:.2f}  "
                        f"head {data['pitch_deg']:+.0f} deg  [{data['source']}]",
                        flush=True,
                    )
            elif kind == "road":
                key, line = data["condition"], f"road: {data['condition']}"
            if line and last.get(kind) != key:
                last[kind] = key
                print(line, flush=True)


def main() -> None:
    port = os.environ.get("IDAI_PORT") or "8010"
    try:
        asyncio.run(watch(f"ws://127.0.0.1:{port}/ws/v1/live"))
    except KeyboardInterrupt:
        pass
    except websockets.ConnectionClosed:
        print("The backend closed the connection.")
    except OSError:
        sys.exit(f"No backend on port {port}. Start it first with: make run")


if __name__ == "__main__":
    main()
