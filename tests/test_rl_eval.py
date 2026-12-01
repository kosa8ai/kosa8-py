# Copyright (c) 2026 kosa8. Licensed under the MIT License; see LICENSE.
"""cloud.rl's eval and review calls against a mocked API: rollout filters,
filtered CSV/JSONL export, tasks with pass@k, paired compare, leaderboard,
runs export, stats, grid, timeline and annotations. Sync and async."""

from __future__ import annotations

import unittest

import kosa8
from test_cloud_api import both, route, run

SUMMARY = {"tasks": 3, "pass_at_1": 0.5, "stderr": 0.1, "ci95": [0.3, 0.7], "pass_at_k": {"1": 0.5, "2": 0.66},
           "pass_hat_k": {"1": 0.5, "2": 0.33}, "attempts": {"min": 2, "max": 2, "mean": 2}, "seeds": None}
TASKS = {"run_id": "run_1", "tasks": [{"task": "t1", "attempts": 2, "passed": 0, "pass_rate": 0}], "total": 3,
         "without_task": 0, "more": False, "summary": SUMMARY}
COMPARE = {"baseline_id": "run_1", "mask_infra": True, "runs": [
    {"run": {"id": "run_1"}, "summary": {"pass_at_1": {"value": 0.6}}},
    {"run": {"id": "run_2"}, "summary": {"pass_at_1": {"value": 0.4}},
     "paired": {"baseline_id": "run_1", "verdict": "worse", "diff": -0.2, "regressed": ["t1"], "fixed": []}}]}
LEADER = {"runs": [{"rank": 1, "run": {"id": "run_1"}, "pass_at_1": 0.6, "vs_leader": "leader"}], "considered": 2,
          "ranked": 1, "mask_infra": False}
ROLLOUTS_CSV = b"id,step,group\nro_1,0,t1\n"
ROLLOUTS_JSONL = b'{"id":"ro_1","reward":1}\n{"id":"ro_2","reward":0}\n'

ANSWERS = {
    "GET /v1/rl/runs/run_1/rollouts": {"rollouts": [{"id": "ro_1"}], "next_cursor": None},
    "GET /v1/rl/runs/run_1/stats": {"run_id": "run_1", "stats": {"count": 2, "ok": 1}},
    "GET /v1/rl/runs/run_1/grid": {"run_id": "run_1", "tiles": "de", "counts": {"done": 1, "error": 1}},
    "GET /v1/rl/runs/run_1/timeline": {"events": [{"seq": 9}], "next_before_seq": None, "argv_shown": True},
    "PUT /v1/rl/runs/run_1/rollouts/ro_1/annotation": {"rollout_id": "ro_1", "annotation": {"label": "hack", "score": 0}},
    "DELETE /v1/rl/runs/run_1/rollouts/ro_1/annotation": {"rollout_id": "ro_1", "deleted": True},
    "GET /v1/rl/compare": COMPARE,
    "GET /v1/rl/leaderboard": LEADER,
}


def api(s):
    r = route(s)
    fmt = (s["query"].get("format") or [None])[0]
    if r == "GET /v1/rl/runs/run_1/export":
        return 200, ROLLOUTS_CSV if fmt == "csv" else ROLLOUTS_JSONL
    if r == "GET /v1/rl/runs/run_1/tasks":
        return (200, b"task,attempts\nt1,2\n") if fmt == "csv" else (200, b'{"task":"t1"}\n') if fmt == "jsonl" else (200, TASKS)
    if r in ("GET /v1/rl/compare", "GET /v1/rl/leaderboard") and fmt:
        return 200, b"id,rank\nrun_1,1\n" if fmt == "csv" else b'{"id":"run_1"}\n'
    if r == "GET /v1/rl/runs/export":
        return 200, b"id,name\nrun_1,a\n" if fmt == "csv" else b'{"id":"run_1"}\n'
    a = ANSWERS.get(r)
    return (200, a) if a is not None else (404, {"error": "not_found", "message": r})


class RLEval(unittest.TestCase):
    def check(self, call, want_route, *, query=None, body=None):
        sync, aio, stub = both(api)
        got = call(sync)
        self.assertEqual(route(stub.seen[-1]), want_route)
        if query is not None:
            self.assertEqual(stub.seen[-1]["query"], query)
        if body is not None:
            self.assertEqual(stub.seen[-1]["body"], body)
        agot = run(call(aio))
        self.assertEqual(route(stub.seen[-1]), want_route)
        if query is not None:
            self.assertEqual(stub.seen[-1]["query"], query)
        self.assertEqual(got, agot)
        return got

    def refuses(self, call, exc=ValueError):
        sync, _, stub = both(api)
        with self.assertRaises(exc):
            call(sync)
        self.assertEqual(stub.seen, [], "nothing is sent for a bad argument")

    def test_rollout_filters_sort_and_review(self):
        page = self.check(lambda c: c.rl.rollouts("run_1", task="t1", group="g", id="ro_1", outcome="model",
                                                  review="unreviewed", label="hack", variance=True, sort="reward",
                                                  order="asc", limit=50),
                          "GET /v1/rl/runs/run_1/rollouts",
                          query={"task": ["t1"], "group": ["g"], "id": ["ro_1"], "outcome": ["model"],
                                 "review": ["unreviewed"], "label": ["hack"], "variance": ["high"],
                                 "sort": ["reward"], "order": ["asc"], "limit": ["50"]})
        self.assertEqual(page["rollouts"][0]["id"], "ro_1")
        self.check(lambda c: c.rl.rollouts("run_1", step=3, failure_class="infra", min_reward=0.5, cursor="cur"),
                   "GET /v1/rl/runs/run_1/rollouts",
                   query={"step": ["3"], "failure_class": ["infra"], "min_reward": ["0.5"], "cursor": ["cur"]})
        self.refuses(lambda c: c.rl.rollouts("run_1", sort="loss"))
        self.refuses(lambda c: c.rl.rollouts("run_1", order="up"))
        self.refuses(lambda c: c.rl.rollouts("run_1", sort="reward", cursor="cur"))
        self.refuses(lambda c: c.rl.rollouts("run_1", outcome="bad"))
        self.refuses(lambda c: c.rl.rollouts("run_1", review="maybe"))
        self.refuses(lambda c: c.rl.rollouts("run_1", id="sbx_1"))
        self.refuses(lambda c: c.rl.rollouts("run_1", failure_class="segfault"))
        self.refuses(lambda c: c.rl.rollouts("run_1", limit=501))
        self.refuses(lambda c: c.rl.rollouts("run_1", task="x" * 129))

    def test_export_csv_and_jsonl_with_filters(self):
        data = self.check(lambda c: c.rl.export("run_1", format="csv", outcome="infra", task="t1"),
                          "GET /v1/rl/runs/run_1/export",
                          query={"format": ["csv"], "outcome": ["infra"], "task": ["t1"]})
        self.assertEqual(data, ROLLOUTS_CSV)
        data = self.check(lambda c: c.rl.export("run_1"), "GET /v1/rl/runs/run_1/export", query={"format": ["jsonl"]})
        self.assertEqual(data, ROLLOUTS_JSONL)
        rows = self.check(lambda c: c.rl.export_rows("run_1", review="reviewed"), "GET /v1/rl/runs/run_1/export",
                          query={"format": ["jsonl"], "review": ["reviewed"]})
        self.assertEqual([r["id"] for r in rows], ["ro_1", "ro_2"])
        self.refuses(lambda c: c.rl.export("run_1", format="parquet"))
        self.refuses(lambda c: c.rl.export("run_1", colour="red"), TypeError)

    def test_stats(self):
        st = self.check(lambda c: c.rl.stats("run_1", step=2, outcome="ok"), "GET /v1/rl/runs/run_1/stats",
                        query={"step": ["2"], "outcome": ["ok"]})
        self.assertEqual(st, {"count": 2, "ok": 1})
        self.refuses(lambda c: c.rl.stats("run_1", step=-1))

    def test_tasks_summary_and_files(self):
        out = self.check(lambda c: c.rl.tasks("run_1", mask_infra=True, sort="reward", limit=10),
                         "GET /v1/rl/runs/run_1/tasks", query={"mask_infra": ["1"], "sort": ["reward"], "limit": ["10"]})
        self.assertEqual(out["summary"]["ci95"], [0.3, 0.7])
        self.assertEqual(out["summary"]["pass_at_k"]["2"], 0.66)
        csv = self.check(lambda c: c.rl.export_tasks("run_1", mask_infra=True), "GET /v1/rl/runs/run_1/tasks",
                         query={"format": ["csv"], "mask_infra": ["1"]})
        self.assertTrue(csv.startswith(b"task,attempts"))
        js = self.check(lambda c: c.rl.export_tasks("run_1", format="jsonl"), "GET /v1/rl/runs/run_1/tasks",
                        query={"format": ["jsonl"]})
        self.assertEqual(js, b'{"task":"t1"}\n')
        self.check(lambda c: c.rl.tasks("run_1", sort="n", cursor="tc_1"), "GET /v1/rl/runs/run_1/tasks",
                   query={"sort": ["n"], "cursor": ["tc_1"]})
        self.refuses(lambda c: c.rl.tasks("run_1", sort="worst"))
        self.refuses(lambda c: c.rl.export_tasks("run_1", format="xlsx"))

    def test_compare_paired_against_baseline(self):
        rows = self.check(lambda c: c.rl.compare(["run_1", "run_2"], mask_infra=True), "GET /v1/rl/compare",
                          query={"ids": ["run_1,run_2"], "mask_infra": ["1"]})
        self.assertEqual(rows[1]["paired"]["verdict"], "worse")
        self.assertEqual(rows[1]["paired"]["regressed"], ["t1"])
        full = self.check(lambda c: c.rl.compare_full(["run_1", "run_2", "run_1"]), "GET /v1/rl/compare",
                          query={"ids": ["run_1,run_2"]})
        self.assertEqual(full["baseline_id"], "run_1")
        self.refuses(lambda c: c.rl.compare_full(["a", "b", "c", "d", "e"]))
        f = self.check(lambda c: c.rl.export_compare(["run_1", "run_2"], mask_infra=True), "GET /v1/rl/compare",
                       query={"ids": ["run_1,run_2"], "mask_infra": ["1"], "format": ["csv"]})
        self.assertEqual(f, b"id,rank\nrun_1,1\n")
        self.refuses(lambda c: c.rl.export_compare(["run_1", "run_2"], format="xlsx"))

    def test_leaderboard(self):
        lb = self.check(lambda c: c.rl.leaderboard(project="swe", status="finished", mask_infra=False, limit=5),
                        "GET /v1/rl/leaderboard",
                        query={"project": ["swe"], "status": ["finished"], "mask_infra": ["0"], "limit": ["5"]})
        self.assertEqual(lb["runs"][0]["vs_leader"], "leader")
        self.check(lambda c: c.rl.leaderboard(), "GET /v1/rl/leaderboard", query={})
        self.refuses(lambda c: c.rl.leaderboard(status="done"))
        self.refuses(lambda c: c.rl.leaderboard(limit=101))
        f = self.check(lambda c: c.rl.export_leaderboard(format="jsonl", project="swe"), "GET /v1/rl/leaderboard",
                       query={"format": ["jsonl"], "project": ["swe"]})
        self.assertEqual(f, b'{"id":"run_1"}\n')
        self.refuses(lambda c: c.rl.export_leaderboard(format="tsv"))

    def test_export_runs(self):
        csv = self.check(lambda c: c.rl.export_runs(project="p"), "GET /v1/rl/runs/export",
                         query={"format": ["csv"], "project": ["p"]})
        self.assertEqual(csv, b"id,name\nrun_1,a\n")
        js = self.check(lambda c: c.rl.export_runs(format="jsonl", status="running"), "GET /v1/rl/runs/export",
                        query={"format": ["jsonl"], "status": ["running"]})
        self.assertEqual(js, b'{"id":"run_1"}\n')
        self.refuses(lambda c: c.rl.export_runs(format="tsv"))

    def test_grid_timeline_annotations(self):
        g = self.check(lambda c: c.rl.grid("run_1"), "GET /v1/rl/runs/run_1/grid")
        self.assertEqual(g["tiles"], "de")
        self.check(lambda c: c.rl.timeline("run_1", rollout_id="ro_1", kind="exec", text="pytest", limit=20, before_seq=99),
                   "GET /v1/rl/runs/run_1/timeline",
                   query={"rollout_id": ["ro_1"], "kind": ["exec"], "q": ["pytest"], "limit": ["20"], "before_seq": ["99"]})
        ann = self.check(lambda c: c.rl.annotate("run_1", "ro_1", label="hack", score=0),
                         "PUT /v1/rl/runs/run_1/rollouts/ro_1/annotation", body={"label": "hack", "score": 0})
        self.assertEqual(ann, {"label": "hack", "score": 0})
        d = self.check(lambda c: c.rl.unannotate("run_1", "ro_1"), "DELETE /v1/rl/runs/run_1/rollouts/ro_1/annotation")
        self.assertTrue(d["deleted"])
        self.refuses(lambda c: c.rl.timeline("run_1", kind="disk"))
        self.refuses(lambda c: c.rl.annotate("run_1", "ro_1"))
        self.refuses(lambda c: c.rl.annotate("run_1", "ro_1", label="-bad"))
        self.refuses(lambda c: c.rl.annotate("run_1", "ro_1", comment="x" * 2001))

    def test_webhook_event_names(self):
        self.assertEqual(kosa8.RL_RUN_FINISHED, "rl.run.finished")
        self.assertEqual(kosa8.RL_ALERT, "rl.alert")


if __name__ == "__main__":
    unittest.main()
