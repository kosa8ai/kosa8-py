# Copyright (c) 2026 kosa8. Licensed under the MIT License; see LICENSE.
"""Quick jobs in plain words: a job, a page, and a drafted command that waits."""
import unittest
from unittest import mock

from kosa8 import Kosa8Error
from kosa8.aio import AsyncCloudSandbox
from kosa8.cloud import CloudSandbox

from test_cloud_api import both, route, run

HEALTH = {"id": "health", "title": "Check it is healthy", "kind": "quick", "command": "df"}
START = {"id": "start", "title": "Start the app", "kind": "serve", "command": "npm run dev"}
DRAFT = {"kind": "command", "drafted": True, "shown": "rm x", "says": "It can delete things.", "job": {**HEALTH, "id": "words"}}


def api():
    up = []

    def answer(s):
        r, body = route(s).replace("/v1/sandboxes/sbx_1", ""), s.get("body") or {}
        if r == "GET /quick":
            return 200, {"jobs": [HEALTH, START], "suggest": "Start the app"}
        if r.endswith("/v1/start"):
            return 200, {"suggest": "Make a quiz", "needs": "file", "said": body}
        if r == "POST /quick":
            return 200, DRAFT
        if r == "POST /exec":
            if body.get("background"):
                up.append({"port": 3000})
                return 202, {"exec": {"id": "bg_1", "state": "running"}}
            return 200, {"exit": 0, "stdout": "out", "stderr": ""}
        if r == "GET /exec/bg_1":
            return 200, {"exec": {"id": "bg_1", "state": "running"}}
        if r == "GET /ports":
            return 200, {"ports": list(up)}
        if r == "POST /previews":
            return 201, {"preview": {"port": 3000, "url": "https://x.test/"}}
        if r == "POST /quick/result":
            return 200, {"ok": True, "headline": "Yes, it is healthy", "detail": ""}
        return 404, {"error": "not_found", "message": r}
    return answer


class Quick(unittest.TestCase):
    def test_recommend(self):
        cloud, aio, _ = both(lambda s: api()({**s}) if "?" not in s.get("path", "") else (200, {"suggest": "Next"}))
        self.assertEqual(cloud.recommend()["suggest"], "Make a quiz")
        self.assertEqual(cloud.plan_start("a report", file="a.csv")["said"], {"say": "a report", "file": "a.csv"})
        self.assertEqual(run(aio.recommend())["suggest"], "Make a quiz")
        self.assertEqual(run(aio.plan_start("a report"))["said"], {"say": "a report"})
        self.assertTrue(CloudSandbox(cloud, {"id": "sbx_1", "state": "running"}).quick_next())

    def test_sync(self):
        cloud, _, stub = both(api())
        box = CloudSandbox(cloud, {"id": "sbx_1", "state": "running"})
        jobs = box.quick_jobs()
        got = box.quick_run(jobs[0])
        self.assertEqual((got["headline"], got["exit"], got["output"]), ("Yes, it is healthy", 0, "out"))
        self.assertEqual(box.quick_run(jobs[1])["url"], "https://x.test/")
        plan, before = box.quick_plan("delete x"), len(stub.seen)
        with self.assertRaises(Kosa8Error):
            box.quick_run(plan)
        self.assertEqual(len(stub.seen), before, "a drafted command ran without a yes")
        self.assertTrue(box.quick_run(plan, confirmed=True)["ok"])

    def test_async(self):
        _, aio, _ = both(api())
        box = AsyncCloudSandbox(aio, {"id": "sbx_1", "state": "running"})

        async def go():
            jobs = await box.quick_jobs()
            self.assertEqual((await box.quick_run(jobs[0]))["headline"], "Yes, it is healthy")
            self.assertEqual((await box.quick_run(jobs[1]))["url"], "https://x.test/")
            with self.assertRaises(Kosa8Error):
                await box.quick_run(await box.quick_plan("delete x"))
        run(go())


def edges():
    """A port open before, one no preview reaches, a missed poll, long output, no exit code."""
    st = {"ran": [], "asked": 0, "said": 0, "port": None}

    def answer(s):
        r, body = route(s).replace("/v1/sandboxes/sbx_1", ""), s.get("body") or {}
        if r == "POST /exec":
            st["ran"].append(body)
            if body.get("background"):
                return 202, {"exec": {"id": "bg_1", "state": "running"}}
            return 200, {"exit": 0, "stdout": "out", "stderr": ""}
        if r.startswith("GET /exec/bg_1"):
            if s.get("query", {}).get("offset") == ["1984000"]:
                return 200, {"exec": {"id": "bg_1", "state": "exited", "output": "the end"}}
            st["asked"] += 1
            if st["asked"] == 1:
                return 404, {"error": "not_found", "message": "blink"}
            if st["ran"][-1]["cmd"][2] == "serve":
                return 200, {"exec": {"id": "bg_1", "state": "running"}}
            return 200, {"exec": {"id": "bg_1", "state": "exited", "exit": None, "output": None, "output_truncated": True, "output_bytes": 2000000}}
        if r == "GET /ports":
            on = [{"port": 5432}] + ([{"port": 9000, "loopback": True}, {"port": 8080}] if st["ran"] else [])
            return 200, {"ports": on}
        if r == "POST /previews":
            st["port"] = body["port"]
            return 201, {"preview": {"port": body["port"], "url": "https://x.test/"}}
        if r == "POST /quick/result":
            st["said"] += 1
            return 500, {"error": "internal", "message": "no"}
        return 404, {"error": "not_found", "message": r}
    return st, answer


class Edges(unittest.TestCase):
    def check(self, make):
        st, answer = edges()
        do = make(answer)
        with mock.patch("kosa8.quick._POLL_S", 0):
            self.assertEqual(do({"id": "app", "title": "App", "kind": "serve", "command": "serve"})["url"], "https://x.test/")
            self.assertEqual(st["port"], 8080)
            got = do({"id": "t", "title": "T", "kind": "long", "command": "test"})
        self.assertEqual((got["ok"], got["exit"], got["output"], st["said"]), (False, None, "the end", 0))
        plan = {"kind": "command", "drafted": True, "shown": "rm x", "says": "", "job": {"id": "words", "title": "delete x", "kind": "quick", "command": "rm x", "drafted": True}}
        got = do(plan, confirmed=True)
        self.assertEqual((got["ok"], got["headline"], got["output"]), (True, "Done", "out"), "wording failed, the command did not")
        self.assertEqual((st["ran"][-1]["drafted"], st["ran"][-1]["asked"]), (True, "delete x"))

    def test_sync(self):
        self.check(lambda a: CloudSandbox(both(a)[0], {"id": "sbx_1", "state": "running"}).quick_run)

    def test_async(self):
        def make(a):
            box = AsyncCloudSandbox(both(a)[1], {"id": "sbx_1", "state": "running"})
            return lambda *x, **k: run(box.quick_run(*x, **k))
        self.check(make)


if __name__ == "__main__":
    unittest.main()
