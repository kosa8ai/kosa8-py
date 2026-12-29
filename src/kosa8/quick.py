# Copyright (c) 2026 kosa8. Licensed under the MIT License; see LICENSE.
"""Quick jobs: what a cloud sandbox can do, in plain words.

>>> jobs = {job["id"]: job for job in box.quick_jobs()}  # what fits the files in it
>>> box.quick_run(jobs["health"])["headline"]            # 'Yes, it is healthy'
>>> plan = box.quick_plan("rename my photos by date")
>>> if plan["kind"] == "command":                        # kosa8 AI wrote it
...     print(plan["shown"], plan["says"])               # show it to a person first
>>> box.quick_run(plan, confirmed=True)

The jobs and the wording are the API's, the same as in the kosa8 web app,
desktop app and CLI. A command kosa8 AI wrote (``drafted``) never runs unless
``confirmed=True`` says a person agreed to it.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import quote

from .errors import Kosa8Error, Kosa8TimeoutError

_READY = {"ok": True, "headline": "It is ready", "detail": "Only people you give the link to can open it. The link works for one hour."}
_POLL_S = 1.0


def _job(plan: Mapping[str, Any], confirmed: bool) -> Dict[str, Any]:
    if plan.get("kind") == "answer":
        raise Kosa8Error(f"this is an answer, not a job: {plan.get('says')}")
    if plan.get("kind") == "agent":
        raise Kosa8Error("this is a task for the kosa8 AI agent, not a job: start it in the kosa8 app, or with `kosa8 cloud do`")
    if (plan.get("drafted") or (plan.get("job") or {}).get("drafted")) and not confirmed:
        raise Kosa8Error(f"kosa8 AI wrote this command: {plan.get('shown') or plan.get('command')!r}. {plan.get('says', '')} Show it to a person, then pass confirmed=True")
    return dict(plan["job"]) if "job" in plan else dict(plan)


def _body(job: Mapping[str, Any]) -> Dict[str, Any]:
    body: Dict[str, Any] = {"cmd": ["sh", "-c", job["command"]]}
    if job.get("drafted"):  # so the audit log says kosa8 AI wrote it, and what was asked
        body.update(drafted=True, asked=job.get("title") or "")
    if job["kind"] != "quick":
        body["background"] = True
    return body


def _part(out: str) -> str:
    return out if len(out) <= 8000 else out[:4000] + "\n" + out[-4000:]


def _ask(job: Mapping[str, Any], code: int, out: str) -> Dict[str, Any]:
    return {"job": job["id"], "exit": code, "output": _part(out)}


def _plain(code: Optional[int]) -> Dict[str, Any]:
    """The words when the API gave none. The command has run, whatever they say."""
    if code is None:
        return {"ok": False, "headline": "It stopped without an answer", "detail": "Try again."}
    return {"ok": code == 0, "headline": "Done" if code == 0 else "That did not work", "detail": ""}


def _tail(x: Mapping[str, Any]) -> Optional[int]:
    """Where to read from when the output is past the 1 MiB a status carries."""
    if x.get("output") is None and x.get("output_truncated"):
        return max(0, int(x.get("output_bytes") or 0) - 16000)
    return None


class _Ports:
    """Which port a serve job opened. One bound to 127.0.0.1 can not be previewed."""

    def __init__(self, job: Mapping[str, Any], listed: Optional[List[Mapping[str, Any]]]) -> None:
        self.want, self.known, self.local = job.get("port"), listed is not None, False
        self.had = {p["port"] for p in listed or [] if not p.get("loopback")}

    def up(self, listed: Optional[List[Mapping[str, Any]]]) -> Optional[int]:
        now = {p["port"] for p in listed or [] if not p.get("loopback")}
        if self.want is not None:
            self.local = any(p["port"] == self.want and p.get("loopback") for p in listed or []) and self.want not in now
            return self.want if self.want in now else None
        self.local = any(p.get("loopback") for p in listed or [])
        return min(now - self.had, default=None) if self.known else None

    def late(self, job: Mapping[str, Any], timeout: float, bg: str) -> Kosa8TimeoutError:
        why = "; its server listens on 127.0.0.1 only, so start it on 0.0.0.0" if self.local else ""
        return Kosa8TimeoutError(f"{job['title']}: still going after {timeout:g} s, as {bg}{why}")


class QuickJobs:
    """The quick-job calls of :class:`kosa8.CloudSandbox`."""

    def quick_jobs(self) -> List[Dict[str, Any]]:
        """Jobs that fit what the sandbox holds. Runs nothing, wakes nothing."""
        return (self._cloud._request("GET", self._path("/quick")) or {}).get("jobs", [])

    def quick_next(self, after: Optional[str] = None) -> Optional[str]:
        """What to suggest next, in words :meth:`quick_plan` takes. ``after`` is the id of the job that just went well."""
        path = self._path("/quick") + ("?after=" + quote(after, safe="") if after else "")
        return (self._cloud._request("GET", path) or {}).get("suggest")

    def quick_plan(self, say: str) -> Dict[str, Any]:
        """Plain words to a proposal: ``kind`` is ``job``, ``command`` (show
        ``shown`` and ``says`` to a person first) or ``agent``."""
        return self._cloud._request("POST", self._path("/quick"), {"say": say})

    def quick_run(self, plan: Mapping[str, Any], *, confirmed: bool = False, timeout: float = 600.0) -> Dict[str, Any]:
        """Do a job from :meth:`quick_jobs` or :meth:`quick_plan` and say how
        it went: ``ok``, ``headline``, ``detail``, and ``exit`` with
        ``output``, or ``url`` for a job that opens a page. ``exit`` is None
        when the sandbox gave no exit code."""
        job, end, misses = _job(plan, confirmed), time.monotonic() + timeout, 0
        serve = job["kind"] == "serve"
        ports = _Ports(job, self._quick_ports() if serve else [])
        if serve and job.get("port") in ports.had:
            return self._quick_ready(job["port"])
        r = self._cloud._request("POST", self._path("/exec"), _body(job))
        if job["kind"] == "quick":
            return self._quick_said(job, r.get("exit"), (r.get("stdout") or "") + (r.get("stderr") or ""))
        bg = r["exec"]["id"]
        at = self._path("/exec/" + quote(bg, safe=""))
        while True:
            try:
                x, misses = (self._cloud._request("GET", at))["exec"], 0
            except Kosa8Error as e:  # the command goes on without us
                misses += 1
                if misses >= 5:
                    raise Kosa8Error(f"{job['title']}: can not tell how {bg} is doing: {e}") from e
                x = {"state": "running"}
            if x.get("state") != "running":
                out, tail = x.get("output") or "", _tail(x)
                if tail is not None:
                    try:
                        out = (self._cloud._request("GET", f"{at}?offset={tail}"))["exec"].get("output") or ""
                    except Kosa8Error:
                        out = f"(the output is long: read {x.get('output_path')})"
                return self._quick_said(job, x.get("exit"), out)
            port = ports.up(self._quick_ports()) if serve else None
            if port is not None:
                return self._quick_ready(port)
            if time.monotonic() > end:
                raise ports.late(job, timeout, bg)
            time.sleep(_POLL_S)

    def _quick_ports(self) -> Optional[List[Mapping[str, Any]]]:
        try:
            return self.ports()
        except Kosa8Error:  # not every host can list them
            return None

    def _quick_ready(self, port: int) -> Dict[str, Any]:
        return {**_READY, "url": (self.previews.create(port, expires_in_s=3600))["url"]}

    def _quick_said(self, job: Mapping[str, Any], code: Optional[int], out: str) -> Dict[str, Any]:
        said = _plain(code)
        if code is not None:
            try:
                said = (self._cloud._request("POST", self._path("/quick/result"), _ask(job, code, out))) or said
            except Kosa8Error:
                pass
        return {**said, "exit": code, "output": out}


class AsyncQuickJobs:
    """The quick-job calls of :class:`kosa8.AsyncCloudSandbox`."""

    async def quick_jobs(self) -> List[Dict[str, Any]]:
        """See :meth:`QuickJobs.quick_jobs`."""
        return (await self._cloud._request("GET", self._path("/quick")) or {}).get("jobs", [])

    async def quick_next(self, after: Optional[str] = None) -> Optional[str]:
        """See :meth:`QuickJobs.quick_next`."""
        path = self._path("/quick") + ("?after=" + quote(after, safe="") if after else "")
        return (await self._cloud._request("GET", path) or {}).get("suggest")

    async def quick_plan(self, say: str) -> Dict[str, Any]:
        """See :meth:`QuickJobs.quick_plan`."""
        return await self._cloud._request("POST", self._path("/quick"), {"say": say})

    async def quick_run(self, plan: Mapping[str, Any], *, confirmed: bool = False, timeout: float = 600.0) -> Dict[str, Any]:
        """See :meth:`QuickJobs.quick_run`."""
        job, end, misses = _job(plan, confirmed), time.monotonic() + timeout, 0
        serve = job["kind"] == "serve"
        ports = _Ports(job, await self._quick_ports() if serve else [])
        if serve and job.get("port") in ports.had:
            return await self._quick_ready(job["port"])
        r = await self._cloud._request("POST", self._path("/exec"), _body(job))
        if job["kind"] == "quick":
            return await self._quick_said(job, r.get("exit"), (r.get("stdout") or "") + (r.get("stderr") or ""))
        bg = r["exec"]["id"]
        at = self._path("/exec/" + quote(bg, safe=""))
        while True:
            try:
                x, misses = (await self._cloud._request("GET", at))["exec"], 0
            except Kosa8Error as e:  # the command goes on without us
                misses += 1
                if misses >= 5:
                    raise Kosa8Error(f"{job['title']}: can not tell how {bg} is doing: {e}") from e
                x = {"state": "running"}
            if x.get("state") != "running":
                out, tail = x.get("output") or "", _tail(x)
                if tail is not None:
                    try:
                        out = (await self._cloud._request("GET", f"{at}?offset={tail}"))["exec"].get("output") or ""
                    except Kosa8Error:
                        out = f"(the output is long: read {x.get('output_path')})"
                return await self._quick_said(job, x.get("exit"), out)
            port = ports.up(await self._quick_ports()) if serve else None
            if port is not None:
                return await self._quick_ready(port)
            if time.monotonic() > end:
                raise ports.late(job, timeout, bg)
            await asyncio.sleep(_POLL_S)

    async def _quick_ports(self) -> Optional[List[Mapping[str, Any]]]:
        try:
            return await self.ports()
        except Kosa8Error:  # not every host can list them
            return None

    async def _quick_ready(self, port: int) -> Dict[str, Any]:
        return {**_READY, "url": (await self.previews.create(port, expires_in_s=3600))["url"]}

    async def _quick_said(self, job: Mapping[str, Any], code: Optional[int], out: str) -> Dict[str, Any]:
        said = _plain(code)
        if code is not None:
            try:
                said = (await self._cloud._request("POST", self._path("/quick/result"), _ask(job, code, out))) or said
            except Kosa8Error:
                pass
        return {**said, "exit": code, "output": out}
