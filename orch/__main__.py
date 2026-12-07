"""CLI:  python -m orch submit qa_run plan.json [--priority N]   | list | show ID | approve ID | deny ID | cancel ID | resume ID | work
        python -m orch route "run the regression tests"        (shows which mode/workflow a request maps to)"""
import argparse, json, sys, time
from pathlib import Path
from . import orchestrator as O


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="orch")
    ap.add_argument("cmd"); ap.add_argument("args", nargs="*"); ap.add_argument("--priority", type=int, default=5)
    a = ap.parse_args(argv)
    if a.cmd == "route":
        print(O.classify(" ".join(a.args))); return 0
    o = O.Orchestrator()
    if a.cmd == "submit":
        wf, src = a.args[0], a.args[1]
        inp = {"plan": json.loads(Path(src).read_text())} if wf == "qa_run" else json.loads(Path(src).read_text())
        print(o.submit(wf, inp, a.priority))
    elif a.cmd == "list":
        for t in o.store.list():
            print(f"{t['id']}  {t['status']:18} p{t['priority']}  {t['workflow']}  {t['title']}")
    elif a.cmd == "show":
        print(json.dumps(o.detail(a.args[0]), indent=1, default=str))
    elif a.cmd in ("approve", "deny"):
        print(o.approve(a.args[0], "approved" if a.cmd == "approve" else "denied", "cli"))
    elif a.cmd == "cancel": print(o.cancel(a.args[0]))
    elif a.cmd == "resume": print(o.resume(a.args[0]))
    elif a.cmd == "work":
        while True:
            n = o.store.next_queued()
            if n: print(n["id"], o.run_task(n["id"]))
            else: time.sleep(1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
