#!/usr/bin/env python3
"""POC: play a local MP4 on an AirPlay TV.

    airplay.py scan
    airplay.py pair TV_IP          (once; the TV shows a PIN)
    airplay.py play TV_IP FILE

AirPlay video is pull-based: we send the TV a URL and it fetches the file from
a small HTTP server in this process, so this must keep running during playback.
"""
import argparse
import asyncio
import json
import logging
import mimetypes
import os
import sys
from pathlib import Path

import pyatv
from aiohttp import web
from pyatv.const import Protocol
from pyatv.exceptions import HttpError
from pyatv.support.net import get_local_address_reaching

CREDS = Path(__file__).resolve().parent / "credentials.json"


def load_creds():
    return json.loads(CREDS.read_text()) if CREDS.exists() else {}


def save_creds(creds):
    fd = os.open(CREDS, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(creds, f, indent=2)


async def find(ip):
    found = await pyatv.scan(asyncio.get_running_loop(), hosts=[ip], timeout=5)
    if not found or not found[0].get_service(Protocol.AirPlay):
        sys.exit(f"No AirPlay device at {ip}. Is the TV on? Try: airplay.py scan")
    return found[0]


async def scan():
    for conf in await pyatv.scan(asyncio.get_running_loop(), timeout=5):
        service = conf.get_service(Protocol.AirPlay)
        if service:
            paired = "paired" if conf.identifier in load_creds() else "not paired"
            print(f"{conf.address}  {conf.name}  "
                  f"({service.properties.get('model', '?')}, {paired})")


async def pair(ip):
    conf = await find(ip)
    handler = await pyatv.pair(conf, Protocol.AirPlay, asyncio.get_running_loop())
    try:
        await handler.begin()
        handler.pin((await asyncio.to_thread(input, "PIN shown on the TV: ")).strip())
        await handler.finish()
        if not handler.has_paired:
            sys.exit("Pairing failed")
        save_creds(load_creds() | {conf.identifier: handler.service.credentials})
        print("Paired.")
    finally:
        await handler.close()


def media_type(path):
    if Path(path).suffix.lower() == ".mkv":
        return "video/x-matroska"
    return mimetypes.guess_type(path)[0] or "video/mp4"


async def serve(path, host):
    """Serve one file; return (runner, url, list of requests received)."""
    hits = []

    async def handle(request):
        hits.append(request.remote)
        print(f"  {request.remote} {request.method} "
              f"{request.headers.get('Range', '(whole file)')}")
        # FileResponse handles Range requests, which video players need to seek
        return web.FileResponse(path, headers={"Content-Type": media_type(path)})

    app = web.Application()
    name = "video" + Path(path).suffix.lower()
    app.router.add_get(f"/{name}", handle)  # also answers HEAD
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, host, 0).start()
    return runner, f"http://{host}:{runner.addresses[0][1]}/{name}", hits


async def play(ip, file):
    path = Path(file).expanduser().resolve()
    if not path.is_file():
        sys.exit(f"No such file: {path}")
    conf = await find(ip)
    creds = load_creds().get(conf.identifier)
    if not creds:
        sys.exit(f"Not paired yet. Run: airplay.py pair {ip}")
    conf.set_credentials(Protocol.AirPlay, creds)

    runner, url, hits = await serve(path, str(get_local_address_reaching(conf.address)))
    atv = None
    try:
        atv = await pyatv.connect(conf, asyncio.get_running_loop())
        print(f"Sending {url} to {conf.name} (Ctrl+C stops)")
        await atv.stream.play_url(url)  # returns when playback ends
    except HttpError as ex:
        sys.exit(f"AirPlay playback failed: {ex}\nSome TVs lack the older AirPlay "
                 "video command pyatv uses; try dlna.py instead.")
    finally:
        if atv:
            await asyncio.gather(*atv.close())
        await runner.cleanup()
    if not hits:
        sys.exit("The TV accepted the command but never fetched the file.")
    print("Playback ended.")


def main():
    parser = argparse.ArgumentParser(description="Play an MP4 on an AirPlay TV")
    parser.add_argument("-v", "--verbose", action="store_true", help="protocol logs")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan")
    sub.add_parser("pair").add_argument("ip")
    p = sub.add_parser("play")
    p.add_argument("ip")
    p.add_argument("file")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING)

    if args.cmd == "scan":
        job = scan()
    elif args.cmd == "pair":
        job = pair(args.ip)
    else:
        job = play(args.ip, args.file)
    try:
        asyncio.run(job)
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
