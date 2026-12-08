# Copyright (c) 2026 kosa8. Licensed under the MIT License; see LICENSE.
"""Post-quantum cryptography (``cloud.pqc``): validate and migrate a repository
(or a whole platform of them) to post-quantum cryptography, see each
sandbox's post-quantum posture, attest the organization, and check a signed
report. :mod:`kosa8.cloud` wires this onto :class:`~kosa8.Kosa8Cloud` and
:mod:`kosa8.aio` onto :class:`~kosa8.AsyncCloud`, where every call is a
coroutine. Answers are the API's own dicts; the ``TypedDict`` classes here
name their main fields.

A job runs kosa8's scanner and live TLS handshakes in a fresh sandbox, then
the ``pq-*`` AI agents you pick (each opens a draft pull request), and signs
its report with Ed25519 and ML-DSA-65. Reports and attestations are
**self-assessments** of what kosa8 observed, not certifications: FIPS 140-3
(CMVP) validates cryptographic modules, not applications, and no body
certifies an application as post-quantum.

For expert help with a migration: https://kosa8.com/post-quantum-migration
"""

from __future__ import annotations

import asyncio
import time
import urllib.parse
from typing import Any, Dict, List, Mapping, Optional, Sequence, TypedDict, Union

from ._calls import AsyncCalls, Calls, as_dict, key, q
from .errors import Kosa8TimeoutError

#: Where to ask kosa8's people for help with a post-quantum migration.
EXPERT_HELP_URL = "https://kosa8.com/post-quantum-migration"

#: States a post-quantum job ends in.
PQC_FINAL_STATES = ("done", "failed", "skipped", "cancelled")

#: The most endpoints, and repositories, one job takes.
PQC_MAX_ENDPOINTS = 10
PQC_MAX_REPOS = 50

#: Where a post-quantum service is paid for: ``<base><item>``.
PQ_CHECKOUT_BASE = "https://app.kosa8.com/pay/service/"

#: Where the Enterprise service starts: a call with kosa8's people.
PQ_ENTERPRISE_URL = "https://cal.com/kosa8/30min"

#: kosa8's post-quantum services; prices are at https://kosa8.com/pricing/#pq-services.
_PQ_SERVICES = (
    ("pq_review", "Readiness Review (up to 10 repositories)", "one_time"),
    ("pq_review_large", "Readiness Review (up to 50 repositories)", "one_time"),
    ("pq_essentials", "Essentials retainer", "monthly"),
    ("pq_growth", "Growth retainer (3-month minimum)", "monthly"),
    ("pq_fix_pack", "5 extra fix pull requests", "one_time"),
    ("enterprise", "Enterprise", "contact"),
)

#: Fields a gate takes.
_GATE_FIELDS = ("min_score", "fail_on_fail", "require")


class PqcCheck(TypedDict, total=False):
    """One line of a report's checklist."""
    id: str
    area: str
    title: str
    status: str  # pass, warn, fail or na
    evidence: str


class PqcSignature(TypedDict, total=False):
    """Both signatures over ``kosa8-pqc-report-v1:<sha256 of the content>``."""
    alg: str  # "Ed25519+ML-DSA-65"
    signed: str
    ed25519: Dict[str, str]  # {"public_key", "sig"}
    ml_dsa_65: Dict[str, str]
    verify: str


class PqcSignedReport(TypedDict, total=False):
    """A signed report: POST ``{content, signature}`` to verify it."""
    content: Dict[str, Any]
    sha256: str
    signature: PqcSignature


class PqcJobItem(TypedDict, total=False):
    key: str
    kind: str  # scan or agent
    id: Optional[str]
    title: str
    state: str
    detail: Optional[str]
    phase: Optional[str]
    since: Optional[int]
    pr_url: Optional[str]
    task_id: Optional[str]
    summary: Optional[str]


class PqcJob(TypedDict, total=False):
    """A post-quantum job. ``report`` is there once it is done (from :meth:`CloudPQC.job`)."""
    id: str
    repo: str
    ref: Optional[str]
    state: str  # queued, running, done, failed, skipped, cancelled
    created_at: int
    finished_at: Optional[int]
    updated_at: Optional[int]
    created_by: str
    endpoints: List[str]
    checks: Optional[List[str]]
    agent: Optional[str]
    items: List[PqcJobItem]
    score: Optional[int]
    error: Optional[str]
    program_id: Optional[str]
    counts: Optional[Dict[str, int]]
    fix: List[str]
    gate: Optional[Dict[str, Any]]
    url: str
    report: PqcSignedReport


class PqcProgram(TypedDict, total=False):
    """A whole-platform run: one job per repository."""
    id: str
    repos: int
    state: str  # queued, running, done
    score: Optional[int]
    gate_passed: Optional[bool]
    pull_requests: List[str]
    jobs: List[PqcJob]
    url: str


class PqcAttestation(TypedDict, total=False):
    """A post-quantum attestation of the organization, valid 30 days.
    ``content``, ``sha256`` and ``signature`` come with a single one."""
    id: str
    created_at: int
    expires_at: int
    expired: bool
    created_by: Optional[str]
    score: Optional[int]
    counts: Optional[Dict[str, int]]
    kosa8: Optional[Dict[str, int]]
    actions: int
    shared: bool
    share_url: Optional[str]
    url: str
    content: Dict[str, Any]
    sha256: str
    signature: PqcSignature


class PqService(TypedDict):
    """One of :func:`services`: ``kind`` is ``one_time``, ``monthly`` or ``contact``."""
    item: str
    name: str
    kind: str


def services() -> List[PqService]:
    """kosa8's post-quantum services, a fresh list each call:
    ``[{"item", "name", "kind"}]``. No prices here; they are at
    https://kosa8.com/pricing/#pq-services."""
    return [PqService(item=i, name=n, kind=k) for i, n, k in _PQ_SERVICES]


def checkout_url(item: str, code: Optional[str] = None, email: Optional[str] = None) -> str:
    """The page that pays for one post-quantum service (no network call):
    ``https://app.kosa8.com/pay/service/<item>``, with ``code`` (a discount or
    referral code) and ``email`` as URL-encoded query parameters when given.
    ``enterprise`` answers the booking page, ``https://cal.com/kosa8/30min``.
    An item not in :func:`services` raises ``ValueError``."""
    items = [i for i, _, _ in _PQ_SERVICES]
    if item not in items:
        raise ValueError(f"unknown post-quantum service {item!r}; it is one of {', '.join(items)}")
    if item == "enterprise":
        return PQ_ENTERPRISE_URL
    params = [(k, v) for k, v in (("code", code), ("email", email)) if v]
    query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    return PQ_CHECKOUT_BASE + item + ("?" + query if query else "")


class PqcVerification(TypedDict, total=False):
    """What :meth:`CloudPQC.verify` answers. ``valid`` needs both signatures."""
    valid: bool
    ed25519: bool
    ml_dsa_65: bool
    sha256: str
    signed: bool


def _need(name: str, v: Any) -> None:
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{name} is required")


def _strs(name: str, v: Any, most: Optional[int] = None) -> List[str]:
    if isinstance(v, str) or not isinstance(v, (list, tuple)) or not all(isinstance(x, str) and x.strip() for x in v):
        raise ValueError(f"{name} must be a list of strings")
    if most is not None and len(v) > most:
        raise ValueError(f"{name} takes at most {most}, got {len(v)}")
    return list(v)


def _gate(gate: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(gate, Mapping):
        raise ValueError("gate is a mapping: {min_score, fail_on_fail, require}")
    for k in gate:
        if k not in _GATE_FIELDS:
            raise ValueError(f"gate has no field {k!r}; it takes {', '.join(_GATE_FIELDS)}")
    ms = gate.get("min_score")
    if ms is not None and (not isinstance(ms, int) or isinstance(ms, bool) or not 0 <= ms <= 100):
        raise ValueError(f"gate min_score is a whole number from 0 to 100, got {ms!r}")
    if gate.get("fail_on_fail") is not None and not isinstance(gate["fail_on_fail"], bool):
        raise ValueError("gate fail_on_fail is True or False")
    out = dict(gate)
    if gate.get("require") is not None:
        out["require"] = _strs("gate require", gate["require"])
    return out


def _signed(document: Mapping[str, Any]) -> Dict[str, Any]:
    """``{content, signature}`` from a signed report, a job (its ``report``),
    a program answer (its ``report``) or an attestation."""
    if not isinstance(document, Mapping):
        raise ValueError("document is a signed report: {content, signature}, a job, a program or an attestation")
    doc: Mapping[str, Any] = document
    if "content" not in doc and isinstance(doc.get("report"), Mapping):
        doc = doc["report"]
    if "content" not in doc and isinstance(doc.get("attestation"), Mapping):
        doc = doc["attestation"]
    content, signature = doc.get("content"), doc.get("signature")
    if not isinstance(content, Mapping) or not isinstance(signature, Mapping):
        raise ValueError("document has no signed report: get the job (once done) or the attestation by id first")
    return {"content": dict(content), "signature": dict(signature)}


def _text(answer: Any) -> str:
    if isinstance(answer, (bytes, bytearray)):
        return bytes(answer).decode("utf-8", "replace")
    return "" if answer is None else str(answer)


def _is_program(job_id: str) -> bool:
    return job_id.startswith("pqp_")


def _finished(x: Mapping[str, Any], program: bool) -> bool:
    state = x.get("state")
    return state == "done" if program else state in PQC_FINAL_STATES


class CloudPQC(Calls):
    """Post-quantum jobs, posture and attestations (``cloud.pqc``)::

        job = cloud.pqc.scan("acme/api", endpoints=["api.acme.com"], agents=["pq-inventory"])
        job = cloud.pqc.wait(job["id"])
        print(job["score"], job["counts"], job["fix"])
        print(cloud.pqc.report(job["id"]))          # Markdown
        assert cloud.pqc.verify(job)["valid"]

    Every report and attestation is a self-assessment signed by kosa8
    (Ed25519 + ML-DSA-65), not a certification. Expert help with a migration:
    https://kosa8.com/post-quantum-migration"""

    # -- jobs

    def catalog(self) -> Dict[str, Any]:
        """The checks a job runs and the ``pq-*`` AI agents it can start:
        ``{"checks": [{id, area, title}], "agents": [{id, title, says, read_only, kind}], "statement"}``."""
        return self._call("GET", "/v1/pqc/catalog", then=as_dict)

    def scan(self, repo: Union[str, Sequence[str]], *, ref: Optional[str] = None,
             endpoints: Optional[Sequence[str]] = None, checks: Optional[Sequence[str]] = None,
             agents: Optional[Sequence[str]] = None, agent: Optional[str] = None,
             validate: Optional[bool] = None, gate: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        """Start a post-quantum job and return it (state ``queued`` or ``running``).

        ``repo`` is ``"owner/name"`` (or its GitHub URL) of a repository the
        org's GitHub connection reaches; a list of them (up to 50) is a whole
        platform, one job each, and answers the :class:`PqcProgram` instead.
        ``ref`` (one repository only) is a branch, tag or commit. ``endpoints``
        (up to 10 ``host`` or ``host:port``) get live TLS handshakes.
        ``checks`` limits the checklist (ids from :meth:`catalog`); ``agents``
        are ``pq-*`` agent ids that open draft pull requests; ``agent`` picks
        the AI agent that runs them. ``validate=False`` skips the scan (then
        give at least one agent). ``gate`` (``{"min_score": 0-100,
        "fail_on_fail": bool, "require": [check ids]}``) makes the job pass or
        fail for CI.

        The signed report is a self-assessment, not a certification."""
        body: Dict[str, Any] = {}
        many = not isinstance(repo, str)
        if many:
            repos = _strs("repo", repo, PQC_MAX_REPOS)
            if not repos:
                raise ValueError("repo is required: owner/name, or a list of them")
            if ref is not None:
                raise ValueError("ref is for one repository; each repository of a platform uses its default branch")
            body["repos"] = repos
        else:
            _need("repo", repo)
            body["repo"] = repo.strip()
        if ref is not None:
            _need("ref", ref)
            body["ref"] = ref
        if endpoints is not None:
            body["endpoints"] = _strs("endpoints", endpoints, PQC_MAX_ENDPOINTS)
        if checks is not None:
            body["checks"] = _strs("checks", checks)
            if not body["checks"]:
                raise ValueError("checks, when given, names at least one check")
        if agents is not None:
            body["agents"] = _strs("agents", agents)
        if agent is not None:
            _need("agent", agent)
            body["agent"] = agent
        if validate is not None:
            if not isinstance(validate, bool):
                raise ValueError("validate is True or False")
            if not validate and not body.get("agents"):
                raise ValueError("validate=False needs at least one agent")
            body["validate"] = validate
        if gate is not None:
            body["gate"] = _gate(gate)
        return self._call("POST", "/v1/pqc/jobs", body, then=key("program" if many else "job", dict))

    def jobs(self) -> List[Dict[str, Any]]:
        """The org's post-quantum jobs, newest first (at most 30)."""
        return self._call("GET", "/v1/pqc/jobs", then=key("jobs", list))

    def job(self, job_id: str) -> Dict[str, Any]:
        """One job (``pqc_...``), with its signed ``report`` once it is done."""
        _need("job_id", job_id)
        return self._call("GET", f"/v1/pqc/jobs/{q(job_id)}", then=key("job", dict))

    def cancel(self, job_id: str) -> Dict[str, Any]:
        """Stop a job; its running agents are cancelled. 409 ``job_finished`` when it already ended."""
        _need("job_id", job_id)
        return self._call("POST", f"/v1/pqc/jobs/{q(job_id)}/cancel", {}, then=key("job", dict))

    def report(self, job_id: str) -> str:
        """The signed report as Markdown (a self-assessment, not a certification).
        409 ``no_report`` until the job finishes."""
        _need("job_id", job_id)
        return self._call("GET", f"/v1/pqc/jobs/{q(job_id)}/report", raw=True, then=_text)

    def program(self, program_id: str) -> Dict[str, Any]:
        """A whole-platform run (``pqp_...``): ``{"program": ...}``, plus a combined
        signed ``report`` once every repository is done."""
        _need("program_id", program_id)
        return self._call("GET", f"/v1/pqc/programs/{q(program_id)}", then=as_dict)

    def _poll(self, job_id: str) -> Any:
        if _is_program(job_id):
            return self.program(job_id)
        return self.job(job_id)

    def wait(self, job_id: str, *, timeout: float = 3600.0, interval: float = 5.0) -> Dict[str, Any]:
        """Poll a job until it ends (``done``, ``failed``, ``skipped`` or ``cancelled``)
        and return it with its report; raise :class:`~kosa8.Kosa8TimeoutError` past
        ``timeout`` seconds. A program id (``pqp_...``) waits for the whole
        program and returns :meth:`program`'s answer."""
        _need("job_id", job_id)
        program = _is_program(job_id)
        end = time.monotonic() + timeout
        while True:
            x = self._poll(job_id)
            if _finished(x.get("program", {}) if program else x, program):
                return x
            if time.monotonic() >= end:
                raise Kosa8TimeoutError(f"post-quantum job {job_id} not finished after {timeout} s")
            time.sleep(interval)

    # -- posture and attestations

    def posture(self) -> Dict[str, Any]:
        """Each running or sleeping sandbox's post-quantum status, by swarm and RL run,
        each agent key (with ``audit:read``) and the latest attestation:
        ``{"sandboxes", "swarms", "runs", "agents", "tool_policy", "attestation"}``."""
        return self._call("GET", "/v1/pqc/posture", then=as_dict)

    def attest(self, *, share: bool = False) -> Dict[str, Any]:
        """Attest the org's sandboxes, agents, keys and audit log against post-quantum
        migration, signed with Ed25519 + ML-DSA-65 and valid 30 days (``audit:read``).
        ``share=True`` (``admin``) also makes a public link. An attestation of what
        kosa8 observed, a self-assessment, not a certification."""
        if not isinstance(share, bool):
            raise ValueError("share is True or False")
        return self._call("POST", "/v1/pqc/attestations", {"share": True} if share else {},
                          then=key("attestation", dict))

    def attestations(self) -> List[Dict[str, Any]]:
        """The org's attestations, newest first."""
        return self._call("GET", "/v1/pqc/attestations", then=key("attestations", list))

    def attestation(self, attestation_id: str) -> Dict[str, Any]:
        """One attestation (``pqa_...``) with its signed ``content``, ``sha256`` and ``signature``."""
        _need("attestation_id", attestation_id)
        return self._call("GET", f"/v1/pqc/attestations/{q(attestation_id)}", then=key("attestation", dict))

    def attestation_report(self, attestation_id: str) -> str:
        """The signed attestation as Markdown (a self-assessment, not a certification)."""
        _need("attestation_id", attestation_id)
        return self._call("GET", f"/v1/pqc/attestations/{q(attestation_id)}/report", raw=True, then=_text)

    def share(self, attestation_id: str) -> Dict[str, Any]:
        """A public link (``share_url``) to the attestation until it expires (``admin``).
        409 ``expired`` once it has."""
        _need("attestation_id", attestation_id)
        return self._call("POST", f"/v1/pqc/attestations/{q(attestation_id)}/share", {},
                          then=key("attestation", dict))

    def unshare(self, attestation_id: str) -> Dict[str, Any]:
        """Take the public link down (``admin``)."""
        _need("attestation_id", attestation_id)
        return self._call("DELETE", f"/v1/pqc/attestations/{q(attestation_id)}/share",
                          then=key("attestation", dict))

    # -- checking a report

    def key(self) -> Dict[str, Any]:
        """kosa8's public keys for checking a report offline:
        ``{"alg", "ed25519", "ml_dsa_65", "encoding", "signs", "both_required"}``."""
        return self._call("GET", "/v1/pqc/key", then=as_dict)

    def verify(self, document: Mapping[str, Any]) -> Dict[str, Any]:
        """Check a signed report against kosa8's keys: ``{"valid", "ed25519", "ml_dsa_65",
        "sha256", "signed"}``; ``valid`` needs both signatures. ``document`` is
        ``{content, signature}``, a finished job from :meth:`job` / :meth:`wait`,
        :meth:`program`'s answer, or an attestation from :meth:`attestation`.
        A valid signature says kosa8 wrote the report unchanged; the report is
        still a self-assessment, not a certification."""
        return self._call("POST", "/v1/pqc/verify", _signed(document), then=as_dict)

    # -- services (no network)

    @staticmethod
    def services() -> List[PqService]:
        """kosa8's post-quantum services (see :func:`kosa8.cloud_pqc.services`).
        Prices: https://kosa8.com/pricing/#pq-services"""
        return services()

    @staticmethod
    def checkout_url(item: str, code: Optional[str] = None, email: Optional[str] = None) -> str:
        """The page that pays for one service (see :func:`kosa8.cloud_pqc.checkout_url`);
        a plain function, also on :class:`~kosa8.AsyncCloud` (not a coroutine)."""
        return checkout_url(item, code, email)


class AsyncCloudPQC(AsyncCalls, CloudPQC):
    """:class:`CloudPQC` for :class:`~kosa8.AsyncCloud`."""

    async def _poll(self, job_id: str) -> Any:  # type: ignore[override]
        if _is_program(job_id):
            return await self.program(job_id)
        return await self.job(job_id)

    async def wait(self, job_id: str, *, timeout: float = 3600.0,  # type: ignore[override]
                   interval: float = 5.0) -> Dict[str, Any]:
        _need("job_id", job_id)
        program = _is_program(job_id)
        end = time.monotonic() + timeout
        while True:
            x = await self._poll(job_id)
            if _finished(x.get("program", {}) if program else x, program):
                return x
            if time.monotonic() >= end:
                raise Kosa8TimeoutError(f"post-quantum job {job_id} not finished after {timeout} s")
            await asyncio.sleep(interval)


__all__ = [
    "CloudPQC", "AsyncCloudPQC", "EXPERT_HELP_URL", "PQC_FINAL_STATES", "PQC_MAX_ENDPOINTS", "PQC_MAX_REPOS",
    "PqcCheck", "PqcSignature", "PqcSignedReport", "PqcJobItem", "PqcJob", "PqcProgram", "PqcAttestation",
    "PqcVerification", "PqService", "services", "checkout_url", "PQ_CHECKOUT_BASE", "PQ_ENTERPRISE_URL",
]
