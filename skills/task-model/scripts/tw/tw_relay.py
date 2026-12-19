"""`tw relay`（フェーズの引き継ぎを Beads の comment に書く・読む）。"""

from __future__ import annotations

import sys

import beads
import tw_base


def cmd_relay(toplevel: str, task_id: str, key: str | None, body_path: str | None) -> None:
    """`body_path` があれば鍵 `key` の引き継ぎを書き、無ければ最後のものを読む。鍵が無ければ鍵の一覧を出す。"""
    if key is None and body_path is not None:
        print("usage: --body-file で書くには鍵が要る", file=sys.stderr)
        raise SystemExit(2)
    if key is not None and (key.strip() == "" or any(c in key for c in "\t\r\n")):
        print(f"usage: 鍵 {key!r} が空かタブ・改行を含む", file=sys.stderr)
        raise SystemExit(2)
    bd_id = tw_base.bd_task_id(task_id)
    shown = beads.to_task_id(bd_id)
    if beads.show(toplevel, bd_id) is None:
        print(f"NOT_READY\t{shown}\t存在しない")
        raise SystemExit(4)
    if key is None:
        keys = beads.relay_keys(beads.comments(toplevel, bd_id))
        print(f"KEYS\t{shown}\t{','.join(keys)}" if keys else f"NONE\t{shown}")
        return
    if body_path is None:
        body = beads.last_relay(beads.comments(toplevel, bd_id), key)
        if body is None:
            print(f"NONE\t{shown}\t{key}")
            return
        print(f"RELAY\t{shown}\t{key}")
        print(body)
        return
    if not tw_base.owns(toplevel, shown):
        print(f"NOT_OWNER\t{shown}")
        raise SystemExit(4)
    write_relay(toplevel, bd_id, shown, key, tw_base.read_body(body_path))


def write_relay(toplevel: str, bd_id: str, shown: str, key: str, body: str) -> None:
    """鍵 `key` の引き継ぎを書いて `RELAYED` を出す（持ち主かどうかは呼ぶ側が確かめる）。"""
    body = body.strip("\n")
    text = f"{beads.RELAY_HEADING_PREFIX}{key}\n\n{body}\n" if body else f"{beads.RELAY_HEADING_PREFIX}{key}\n"
    beads.run_ok(toplevel, ["comment", bd_id, "--stdin"], tw_base.actor(toplevel), text)
    print(f"RELAYED\t{shown}\t{key}")
