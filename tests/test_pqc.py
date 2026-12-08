"""Post-quantum cryptography: cloud.pqc (sync and async)."""

import asyncio
import json
import unittest
import urllib.parse
from unittest import mock

import kosa8
from kosa8 import Kosa8Cloud, Kosa8NotFoundError, Kosa8TimeoutError
from kosa8.aio import AsyncCloud
from kosa8.retry import RetryPolicy

KEY = "k8c_live_testkey"
SIG = {"alg": "Ed25519+ML-DSA-65", "signed": "kosa8-pqc-report-v1:ab", "ed25519": {"public_key": "e", "sig": "s"},
       "ml_dsa_65": {"public_key": "m", "sig": "t"}, "verify": "https://api.kosa8.com/v1/pqc/verify"}
CONTENT = {"format": "kosa8.pqc-report.v1", "job_id": "pqc_1", "score": 80}
JOB = {"id": "pqc_1", "repo": "acme/api", "state": "running", "items": [], "fix": [], "url": "u"}
DONE = {**JOB, "state": "done", "score": 80, "report": {"content": CONTENT, "sha256": "ab", "signature": SIG}}
ATT = {"id": "pqa_1", "score": 70, "shared": False, "share_url": None}
ATT_FULL = {**ATT, "content": {"format": "kosa8.pq-attestation.v1"}, "sha256": "cd", "signature": SIG}
PROGRAM = {"id": "pqp_1", "repos": 2, "state": "running", "jobs": []}
MD = "# Post-quantum report\n\nA self-assessment.\n"


class Fake:
    def __init__(self, answer=None):
        self.answer = answer or default_answer
        self.seen = []

    def __call__(self, method, url, headers, body, timeout):
        u = urllib.parse.urlsplit(url)
        self.seen.append({"method": method, "path": u.path, "query": u.query, "headers": headers,
                          "body": json.loads(body) if body else None})
        st, payload = self.answer(self.seen[-1])
        if isinstance(payload, str):
            return st, payload.encode(), {"Content-Type": "text/markdown; charset=utf-8"}
        return st, json.dumps(payload).encode(), {}

    async def aopen(self, *a):
        return self(*a)

    def calls(self):
        return [(s["method"], s["path"], s["body"]) for s in self.seen]


def default_answer(s):
    p, m = s["path"], s["method"]
    if p == "/v1/pqc/catalog":
        return 200, {"checks": [{"id": "pq_present"}], "agents": [{"id": "pq-inventory"}], "statement": "Self-assessment"}
    if p == "/v1/pqc/jobs" and m == "POST":
        if "repos" in s["body"]:
            return 202, {"program": PROGRAM}
        return 202, {"job": JOB}
    if p == "/v1/pqc/jobs":
        return 200, {"jobs": [JOB]}
    if p.endswith("/report"):
        return 200, MD
    if p.endswith("/cancel"):
        return 200, {"job": {**JOB, "state": "cancelled"}}
    if p == "/v1/pqc/jobs/pqc_1":
        return 200, {"job": DONE}
    if p == "/v1/pqc/programs/pqp_1":
        return 200, {"program": {**PROGRAM, "state": "done"}, "report": {"content": {"score": 75}, "sha256": "x", "signature": SIG}}
    if p == "/v1/pqc/posture":
        return 200, {"sandboxes": {}, "swarms": {}, "runs": {}, "agents": None, "tool_policy": None, "attestation": None}
    if p == "/v1/pqc/attestations" and m == "POST":
        return 201, {"attestation": ATT_FULL}
    if p == "/v1/pqc/attestations":
        return 200, {"attestations": [ATT]}
    if p.endswith("/share"):
        shared = m == "POST"
        return 200, {"attestation": {**ATT, "shared": shared, "share_url": "https://app.kosa8.com/attest/t" if shared else None}}
    if p == "/v1/pqc/attestations/pqa_1":
        return 200, {"attestation": ATT_FULL}
    if p == "/v1/pqc/key":
        return 200, {"alg": "Ed25519+ML-DSA-65", "ed25519": "e", "ml_dsa_65": "m", "both_required": True}
    if p == "/v1/pqc/verify":
        ok = s["body"]["signature"] == SIG
        return 200, {"valid": ok, "ed25519": ok, "ml_dsa_65": ok, "sha256": "ab", "signed": ok}
    return 404, {"error": "not_found", "message": "no such post-quantum job"}


class PQC(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()
        self.cloud = Kosa8Cloud(KEY, env={}, opener=self.fake, retry=RetryPolicy(attempts=1))
        self.pqc = self.cloud.pqc

    def test_catalog_and_scan(self):
        self.assertEqual(self.pqc.catalog()["agents"][0]["id"], "pq-inventory")
        job = self.pqc.scan("acme/api", ref="main", endpoints=["api.acme.com"], checks=["pq_present"],
                            agents=["pq-inventory"], agent="claude", gate={"min_score": 70, "fail_on_fail": True})
        self.assertEqual(job["id"], "pqc_1")
        self.assertEqual(self.fake.calls()[-1], ("POST", "/v1/pqc/jobs", {
            "repo": "acme/api", "ref": "main", "endpoints": ["api.acme.com"], "checks": ["pq_present"],
            "agents": ["pq-inventory"], "agent": "claude", "gate": {"min_score": 70, "fail_on_fail": True}}))

    def test_scan_platform(self):
        program = self.pqc.scan(["acme/api", "acme/web"], validate=True)
        self.assertEqual(program["id"], "pqp_1")
        self.assertEqual(self.fake.seen[-1]["body"], {"repos": ["acme/api", "acme/web"], "validate": True})

    def test_scan_checks_arguments_before_sending(self):
        bad = [
            lambda: self.pqc.scan(""),
            lambda: self.pqc.scan([]),
            lambda: self.pqc.scan(["a/b", "c/d"], ref="main"),
            lambda: self.pqc.scan("a/b", endpoints="api.acme.com"),
            lambda: self.pqc.scan("a/b", endpoints=[f"h{i}.example.com" for i in range(11)]),
            lambda: self.pqc.scan([f"o/r{i}" for i in range(51)]),
            lambda: self.pqc.scan("a/b", checks=[]),
            lambda: self.pqc.scan("a/b", validate=False),
            lambda: self.pqc.scan("a/b", gate={"min_score": 101}),
            lambda: self.pqc.scan("a/b", gate={"min_score": True}),
            lambda: self.pqc.scan("a/b", gate={"nope": 1}),
            lambda: self.pqc.scan("a/b", gate={"fail_on_fail": "yes"}),
            lambda: self.pqc.job(""),
            lambda: self.pqc.attest(share="yes"),
        ]
        for f in bad:
            with self.assertRaises(ValueError):
                f()
        self.assertEqual(self.fake.seen, [])
        # validate=False is fine with an agent.
        self.pqc.scan("a/b", validate=False, agents=["pq-inventory"])
        self.assertEqual(self.fake.seen[-1]["body"]["validate"], False)

    def test_jobs_job_cancel_report(self):
        self.assertEqual(self.pqc.jobs()[0]["id"], "pqc_1")
        self.assertEqual(self.pqc.job("pqc_1")["report"]["sha256"], "ab")
        self.assertEqual(self.pqc.cancel("pqc_1")["state"], "cancelled")
        self.assertEqual(self.pqc.report("pqc_1"), MD)
        self.assertEqual(self.fake.calls()[2], ("POST", "/v1/pqc/jobs/pqc_1/cancel", {}))
        self.assertEqual(self.fake.seen[-1]["path"], "/v1/pqc/jobs/pqc_1/report")

    def test_ids_are_escaped(self):
        with self.assertRaises(Kosa8NotFoundError):
            self.pqc.job("../x")
        self.assertEqual(self.fake.seen[-1]["path"], "/v1/pqc/jobs/..%2Fx")

    def test_wait_polls_until_finished(self):
        states = iter(["queued", "running", "done"])

        def answer(s):
            return 200, {"job": {**JOB, "state": next(states)}}
        self.fake.answer = answer
        with mock.patch("kosa8.cloud_pqc.time.sleep") as sleep:
            job = self.pqc.wait("pqc_1", interval=2)
        self.assertEqual(job["state"], "done")
        self.assertEqual(sleep.call_count, 2)
        sleep.assert_called_with(2)

    def test_wait_ends_on_cancelled_and_failed(self):
        for state in ("cancelled", "failed", "skipped"):
            self.fake.answer = lambda s, st=state: (200, {"job": {**JOB, "state": st}})
            self.assertEqual(self.pqc.wait("pqc_1")["state"], state)

    def test_wait_times_out(self):
        self.fake.answer = lambda s: (200, {"job": JOB})
        with mock.patch("kosa8.cloud_pqc.time.sleep"):
            with self.assertRaises(Kosa8TimeoutError):
                self.pqc.wait("pqc_1", timeout=0)

    def test_wait_on_a_program(self):
        with mock.patch("kosa8.cloud_pqc.time.sleep"):
            got = self.pqc.wait("pqp_1")
        self.assertEqual(got["program"]["state"], "done")
        self.assertIn("report", got)
        self.assertEqual(self.fake.seen[-1]["path"], "/v1/pqc/programs/pqp_1")

    def test_posture_and_attestations(self):
        self.assertIn("sandboxes", self.pqc.posture())
        att = self.pqc.attest()
        self.assertEqual(att["sha256"], "cd")
        self.assertEqual(self.fake.calls()[-1], ("POST", "/v1/pqc/attestations", {}))
        self.pqc.attest(share=True)
        self.assertEqual(self.fake.seen[-1]["body"], {"share": True})
        self.assertEqual(self.pqc.attestations()[0]["id"], "pqa_1")
        self.assertEqual(self.pqc.attestation("pqa_1")["signature"], SIG)
        self.assertEqual(self.pqc.attestation_report("pqa_1"), MD)
        self.assertEqual(self.pqc.share("pqa_1")["share_url"], "https://app.kosa8.com/attest/t")
        self.assertIsNone(self.pqc.unshare("pqa_1")["share_url"])
        self.assertEqual(self.fake.seen[-1]["method"], "DELETE")
        self.assertEqual(self.fake.seen[-1]["path"], "/v1/pqc/attestations/pqa_1/share")

    def test_key_and_verify(self):
        self.assertTrue(self.pqc.key()["both_required"])
        # A finished job, its report, an attestation, a program answer and a bare {content, signature}.
        for doc in (DONE, DONE["report"], ATT_FULL, {"attestation": ATT_FULL}, {"content": CONTENT, "signature": SIG},
                    self.pqc.program("pqp_1")):
            self.assertTrue(self.pqc.verify(doc)["valid"])
            self.assertEqual(set(self.fake.seen[-1]["body"]), {"content", "signature"})
        self.assertFalse(self.pqc.verify({"content": CONTENT, "signature": {**SIG, "alg": "x"}})["valid"])
        n = len(self.fake.seen)
        for bad in (JOB, {}, "text", {"content": CONTENT}):
            with self.assertRaises(ValueError):
                self.pqc.verify(bad)
        self.assertEqual(len(self.fake.seen), n)

    def test_exports(self):
        self.assertEqual(kosa8.EXPERT_HELP_URL, "https://kosa8.com/post-quantum-migration")
        self.assertIn("cancelled", kosa8.PQC_FINAL_STATES)
        self.assertIsInstance(self.cloud.pqc, kosa8.CloudPQC)
        self.assertIn("self-assessment", (kosa8.CloudPQC.scan.__doc__ or "").lower())

    def test_services_and_checkout_url(self):
        from kosa8 import cloud_pqc
        svc = self.cloud.pqc.services()
        self.assertEqual([x["item"] for x in svc], ["pq_review", "pq_review_large", "pq_essentials", "pq_growth",
                                                   "pq_fix_pack", "enterprise"])
        self.assertEqual(svc[0], {"item": "pq_review", "name": "Readiness Review (up to 10 repositories)",
                                  "kind": "one_time"})
        self.assertEqual({x["kind"] for x in svc}, {"one_time", "monthly", "contact"})
        svc[0]["item"] = "changed"
        self.assertEqual(cloud_pqc.services()[0]["item"], "pq_review")
        n = len(self.fake.seen)
        url = self.cloud.pqc.checkout_url
        self.assertEqual(url("pq_review"), "https://app.kosa8.com/pay/service/pq_review")
        self.assertEqual(url("pq_growth", code="SPRING 25", email="a+b@acme.com"),
                         "https://app.kosa8.com/pay/service/pq_growth?code=SPRING%2025&email=a%2Bb%40acme.com")
        self.assertEqual(url("pq_fix_pack", email="x@y.io"), "https://app.kosa8.com/pay/service/pq_fix_pack?email=x%40y.io")
        self.assertEqual(url("enterprise", code="X"), "https://cal.com/kosa8/30min")
        for bad in ("nope", "", "PQ_REVIEW"):
            with self.assertRaises(ValueError):
                url(bad)
        self.assertEqual(len(self.fake.seen), n)

    def test_async(self):
        fake = Fake()
        states = iter(["running", "done"])

        def answer(s):
            if s["path"] == "/v1/pqc/jobs/pqc_1":
                return 200, {"job": {**DONE, "state": next(states)}}
            return default_answer(s)
        fake.answer = answer

        async def go():
            async with AsyncCloud(KEY, env={}, async_opener=fake.aopen, retry=RetryPolicy(attempts=1)) as cloud:
                self.assertIsInstance(cloud.pqc, kosa8.AsyncCloudPQC)
                self.assertEqual((await cloud.pqc.scan("acme/api"))["id"], "pqc_1")
                with mock.patch("kosa8.cloud_pqc.asyncio.sleep", new=mock.AsyncMock()) as sleep:
                    job = await cloud.pqc.wait("pqc_1", interval=1)
                self.assertEqual(job["state"], "done")
                self.assertEqual(sleep.await_count, 1)
                self.assertEqual(await cloud.pqc.report("pqc_1"), MD)
                self.assertTrue((await cloud.pqc.verify(job))["valid"])
                self.assertEqual((await cloud.pqc.attest())["id"], "pqa_1")
                self.assertEqual(len(await cloud.pqc.attestations()), 1)
                self.assertTrue((await cloud.pqc.share("pqa_1"))["shared"])
                self.assertIn("ml_dsa_65", await cloud.pqc.key())
                with self.assertRaises(ValueError):
                    await cloud.pqc.scan("a/b", gate={"min_score": -1})
                self.assertEqual(cloud.pqc.checkout_url("pq_essentials"),
                                 "https://app.kosa8.com/pay/service/pq_essentials")
                self.assertEqual(len(cloud.pqc.services()), 6)
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
