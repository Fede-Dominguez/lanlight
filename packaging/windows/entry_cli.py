"""PyInstaller entry point for lanlight.exe (console).

  lanlight.exe on | off | color ff00aa | status | scan ...   (see `lanlight`)
  lanlight.exe sync start | test 255 255 255 | monitors      (see `lanlight-sync`)
"""
import sys

from lanlight import ambilight, cli

if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "sync":
        sys.exit(ambilight.main(args[1:]))
    sys.exit(cli.main(args))
