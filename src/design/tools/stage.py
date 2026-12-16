#!/usr/bin/env python3
"""阶段状态。stage.py DATE [--batch am] next | show | done STAGE [备注]"""
import argparse
import datetime
import fcntl
import json
import os
from pathlib import Path
import re

STAGES = ("pick", "assets", "webdemo", "build", "check", "publish", "deliver")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("date", type=datetime.date.fromisoformat)
    ap.add_argument("--batch")
    ap.add_argument("command", choices=("next", "show", "done"))
    ap.add_argument("args", nargs="*")
    args = ap.parse_intermixed_args()
    if args.batch is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", args.batch):
        ap.error("非法批次标识")
    if args.command == "done" and (not args.args or args.args[0] not in STAGES):
        ap.error("done 需要一个有效阶段")
    key = f"{args.date}-{args.batch}" if args.batch else str(args.date)
    directory = Path(__file__).resolve().parents[1] / "stage" / key
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "state.json"
    fd = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if args.command == "done":
            stage, *note = args.args
            state[stage] = {"at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "note": " ".join(note)}
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)
            print("ok", stage)
        elif args.command == "next":
            print(next((s for s in STAGES if s not in state), "DONE"))
        else:
            print(json.dumps(state, ensure_ascii=False, indent=1))
    finally:
        os.close(fd)


if __name__ == "__main__":
    main()
