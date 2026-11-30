"""Prepare and run a local OSRM instance with the Vietnam OpenStreetMap extract."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from urllib.request import urlopen


DIRECTORY = Path(__file__).resolve().parent
MAP_URL = "https://download.geofabrik.de/asia/vietnam-latest.osm.pbf"
SAMPLE_ROUTE = "/route/v1/driving/106.6825,10.7628;106.7959,10.8761?overview=false"
GRAPH_FILES = ("partition", "cells", "mldgr", "cell_metrics")


def run_compose(environment, *arguments):
    subprocess.run(
        ["docker", "compose", "-f", str(DIRECTORY / "compose.yaml"), *arguments],
        env=environment, check=True,
    )


def prepare(data, environment, osm_file=None):
    map_file = data / "vietnam.osm.pbf"
    ready = data / ".osrm-ready"
    if ready.is_file() and all((data / f"vietnam.osrm.{suffix}").is_file() for suffix in GRAPH_FILES):
        if osm_file is not None:
            raise ValueError("Choose a new OSRM_DATA_DIR to import a different map.")
        return

    data.mkdir(parents=True, exist_ok=True)
    if osm_file is not None or not map_file.is_file():
        partial = data / "vietnam.osm.pbf.part"
        try:
            if osm_file is not None:
                shutil.copyfile(osm_file, partial)
            else:
                print(f"Downloading {MAP_URL}", flush=True)
                with urlopen(MAP_URL, timeout=60) as response, partial.open("wb") as output:
                    shutil.copyfileobj(response, output)
            partial.replace(map_file)
        finally:
            partial.unlink(missing_ok=True)

    for command in (
        ("osrm-extract", "-p", "/opt/car.lua", "/data/vietnam.osm.pbf"),
        ("osrm-partition", "/data/vietnam.osrm"),
        ("osrm-customize", "/data/vietnam.osrm"),
    ):
        run_compose(environment, "run", "--rm", "prepare", *command)
    if not all((data / f"vietnam.osrm.{suffix}").is_file() for suffix in GRAPH_FILES):
        raise ValueError("OSRM preprocessing did not produce the expected MLD graph files.")
    ready.touch()


def check(base_url):
    with urlopen(base_url.rstrip("/") + SAMPLE_ROUTE, timeout=5) as response:
        result = json.load(response)
    if result.get("code") != "Ok" or not result.get("routes"):
        raise ValueError(f"OSRM did not return a route ({result.get('code', 'unknown error')}).")
    print(f"OSRM ready. Sample route: {result['routes'][0]['duration'] / 60:.1f} minutes.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    up = commands.add_parser("up", help="Prepare the data if needed and start local OSRM.")
    up.add_argument("--osm-file", type=Path, help="Import a local .osm.pbf instead of downloading Vietnam.")
    probe = commands.add_parser("check", help="Request a sample driving route in Ho Chi Minh City.")
    probe.add_argument("--url", help="Override the default localhost routing URL.")
    commands.add_parser("down", help="Stop local OSRM and keep the map data.")
    args = parser.parse_args()

    environment = os.environ.copy()
    data = Path(environment.get("OSRM_DATA_DIR") or DIRECTORY / "data").resolve()
    environment["OSRM_DATA_DIR"] = str(data)
    base_url = f"http://127.0.0.1:{environment.get('OSRM_PORT') or '5000'}"
    try:
        if args.command == "check":
            check(args.url or base_url)
        elif args.command == "down":
            run_compose(environment, "down")
        else:
            run_compose(environment, "version")
            engine = subprocess.check_output(
                ["docker", "info", "--format", "{{.OSType}}"], env=environment, text=True,
            ).strip()
            if engine != "linux":
                raise ValueError("OSRM requires Docker in Linux-container mode.")
            prepare(data, environment, args.osm_file)
            run_compose(environment, "up", "-d", "osrm")
            print(f"Local OSRM starting at {base_url}")
            print(f"Set MODULE4_OSRM_URL={base_url} after running the check command.")
    except FileNotFoundError as error:
        parser.exit(1, f"OSRM setup failed: {error}. Install Docker with Compose if the docker command is missing.\n")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"OSRM {args.command} failed: {error}\n")


if __name__ == "__main__":
    main()
