#!/usr/bin/env python3
"""MCP stdio 测试客户端：不依赖 DSH，直接验证 canteen-data-mcp 的协议与数字。

用法：
  python3 tools/mcp_call.py --list
  python3 tools/mcp_call.py --tool canteen_overview --args '{"date_from":"2026-11-24","date_to":"2026-11-30"}'
  python3 tools/mcp_call.py --tool canteen_compare_periods \
    --args '{"date_from":"2026-11-24","date_to":"2026-11-30","compare_from":"2026-11-17","compare_to":"2026-11-23"}'
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SERVER = os.path.join(ROOT, "packages", "canteen-bundle", "py", "data_mcp.py")


class Client(object):
    def __init__(self, server_path, snapshot=None):
        cmd = [sys.executable, server_path]
        if snapshot:
            cmd.extend(["--snapshot", snapshot])
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, bufsize=1)
        self.next_id = 1

    def _send(self, payload):
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def request(self, method, params=None):
        req_id = self.next_id
        self.next_id += 1
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
        while True:
            line = self.proc.stdout.readline()
            if not line:
                err = self.proc.stderr.read()
                raise RuntimeError("server closed, stderr:\n%s" % err)
            msg = json.loads(line)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError("rpc error: %s" % json.dumps(msg["error"], ensure_ascii=False))
                return msg["result"]

    def notify(self, method, params=None):
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self.proc.kill()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="mcp_call")
    parser.add_argument("--snapshot", default=os.path.join(ROOT, "data", "build", "all", "latest.sqlite"))
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--tool")
    parser.add_argument("--args", default="{}")
    parser.add_argument("--raw", action="store_true", help="只打印 content 文本")
    args = parser.parse_args(argv)

    client = Client(SERVER, snapshot=args.snapshot)
    try:
        init = client.request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "mcp_call", "version": "0.1.0"},
        })
        client.notify("notifications/initialized")
        print(json.dumps({"initialize": init}, ensure_ascii=False, indent=2), file=sys.stderr)

        listed = client.request("tools/list")
        names = [t["name"] for t in listed["tools"]]
        print(json.dumps({"tools": names}, ensure_ascii=False, indent=2), file=sys.stderr)
        if args.list:
            return 0
        if not args.tool:
            parser.error("--tool is required unless --list")
        if args.tool not in names:
            raise SystemExit("unknown tool: %s" % args.tool)

        result = client.request("tools/call", {"name": args.tool, "arguments": json.loads(args.args)})
        text = result["content"][0]["text"]
        if args.raw:
            print(text)
        else:
            print(json.dumps({"isError": result.get("isError", False), "payload": json.loads(text)},
                             ensure_ascii=False, indent=2))
        return 0 if not result.get("isError") else 1
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
