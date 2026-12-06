import argparse
import json
import sys
from pathlib import Path

from .config import load, save
from .providers import AndroidProvider, CaptureError, directshow_devices, make_provider


def main():
    parser = argparse.ArgumentParser(prog="python -m inksync")
    commands = parser.add_subparsers(dest="command", required=True)
    configure = commands.add_parser("configure")
    configure.add_argument("--adb")
    configure.add_argument("--serial")
    configure.add_argument("--provider", choices=("android", "webcam", "scrcpy"))
    configure.add_argument("--scrcpy-server")
    commands.add_parser("status")
    commands.add_parser("webcams")
    controls = commands.add_parser("controls")
    controls.add_argument("values", help="JSON camera controls")
    raw = commands.add_parser("original")
    raw.add_argument("destination", type=Path)
    args = parser.parse_args()
    settings = load()
    if args.command == "configure":
        for key in ("adb", "serial"):
            if (value := getattr(args, key)) is not None:
                settings["android"][key] = value
        if args.provider is not None:
            settings["provider"] = args.provider
        if args.scrcpy_server is not None:
            settings["scrcpy"]["server"] = args.scrcpy_server
        save(settings)
        return 0
    if args.command == "webcams":
        print("\n".join(directshow_devices()) or "No camera names detected.")
        return 0
    try:
        provider = make_provider(settings)
        try:
            if args.command == "status":
                status = provider.status() if isinstance(provider, AndroidProvider) else provider.preview().metrics
                print(json.dumps(status, indent=2))
            else:
                if not isinstance(provider, AndroidProvider):
                    raise CaptureError("Select the Android provider first.")
                if args.command == "controls":
                    values = json.loads(args.values)
                    if not isinstance(values, dict) or values.keys() & {"id", "v", "token", "op"}:
                        raise ValueError("Specify the controls as a JSON object.")
                    print(json.dumps(provider.controls(**values), indent=2))
                elif args.command == "original":
                    data = provider.capture().jpeg
                    if data is None:
                        raise CaptureError("No original JPEG returned.")
                    with args.destination.open("xb") as destination:
                        destination.write(data)
                    print(args.destination.resolve())
        finally:
            provider.close()
    except (CaptureError, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
