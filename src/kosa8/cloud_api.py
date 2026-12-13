# Copyright (c) 2026 kosa8. Licensed under the MIT License; see LICENSE.
"""kosa8 Cloud account and platform calls: pricing, limits, usage insights,
images, lineage and checkpoints (:class:`CloudAccount`), API keys, webhooks,
the audit log, ready-made benchmarks, RL runs with compare and alerts, and
functions. :mod:`kosa8.cloud` wires these onto :class:`~kosa8.Kosa8Cloud`
(``cloud.api_keys``, ``cloud.webhooks``, ``cloud.audit``,
``cloud.benchmarks``, ``cloud.rl``, ``cloud.functions``, and
``cloud.pricing()``, ``cloud.limits()``, ...) and :mod:`kosa8.aio` onto
:class:`~kosa8.AsyncCloud`, where every call is a coroutine. Answers are the
API's own dicts.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

from ._calls import AsyncCalls, Calls, as_dict, key, q, query
from ._calls import query as _query


def _whole(name: str, v: Any, lo: int, hi: Optional[int] = None) -> None:
    if not isinstance(v, int) or isinstance(v, bool) or v < lo or (hi is not None and v > hi):
        rng = f"from {lo} to {hi}" if hi is not None else f"of at least {lo}"
        raise ValueError(f"{name} must be a whole number {rng}, got {v!r}")


def _need(name: str, v: Any) -> None:
    if not isinstance(v, str) or not v:
        raise ValueError(f"{name} is required")


# ---------------------------------------------------------------------------
# The account: prices, limits, usage, images, lineage, checkpoints


class CloudAccount(Calls):
    """Read-mostly calls about the org (``cloud.account``; the same methods
    are on the client itself: ``cloud.pricing()``, ``cloud.limits()``...)."""

    def pricing(self) -> Dict[str, Any]:
        """The rate card (``GET /v1/pricing``, public): ``rates`` (``vcpu_h``,
        ``gb_h``, ``browser_h``, ...), ``sizes``, ``plans``..."""
        return self._call("GET", "/v1/pricing", then=as_dict)

    def limits(self) -> Dict[str, Any]:
        """The running-sandbox limit: ``active``, ``max_running`` and the last request to raise it."""
        return self._call("GET", "/v1/limits", then=as_dict)

    def request_limit(self, max_running: int, *, reason: Optional[str] = None) -> Dict[str, Any]:
        """Ask kosa8 for a higher running-sandbox limit (answered by email to the owner)."""
        _whole("max_running", max_running, 1)
        body: Dict[str, Any] = {"max_running": max_running}
        if reason is not None:
            if not isinstance(reason, str) or len(reason) > 500:
                raise ValueError("reason is text of at most 500 characters")
            body["reason"] = reason
        return self._call("POST", "/v1/limits/request", body, then=as_dict)

    def usage(self) -> Dict[str, Any]:
        """This month's usage, bill estimate and whether work is paused for payment."""
        return self._call("GET", "/v1/usage", then=as_dict)

    def usage_insights(self) -> Dict[str, Any]:
        """Daily spend, top sandboxes, credit left and projected month-end spend."""
        return self._call("GET", "/v1/usage/insights", then=as_dict)

    def upgrade(self, plan: Optional[str] = None, *, seats: Optional[int] = None, yearly: Optional[bool] = None) -> Dict[str, Any]:
        """What an upgrade costs and adds, and the link where the person
        presses Upgrade (``GET /v1/billing/upgrade``). With no plan, the next
        one up. Never charges and never changes the plan: give
        ``agent_message`` to the person."""
        q: List[str] = []
        if plan is not None:
            if plan not in ("solo", "pro", "team", "scale"):
                raise ValueError("plan is solo, pro, team or scale")
            q.append("plan=" + plan)
        if seats is not None:
            if not isinstance(seats, int) or not 1 <= seats <= 1000:
                raise ValueError("seats is a whole number from 1 to 1000")
            q.append("seats=" + str(seats))
        if yearly is not None:
            q.append("yearly=" + ("1" if yearly else "0"))
        return self._call("GET", "/v1/billing/upgrade" + ("?" + "&".join(q) if q else ""), then=as_dict)

    def images(self) -> List[Dict[str, Any]]:
        """Images behind the templates the org's hosts offer, with tag and digest."""
        return self._call("GET", "/v1/images", then=key("images", list))

    def lineage(self) -> Dict[str, Any]:
        """Sandboxes with their fork parents: ``nodes``, ``roots``, ``forked``."""
        return self._call("GET", "/v1/lineage", then=as_dict)

    def checkpoints(self) -> Dict[str, Any]:
        """Checkpoints of the org's running and sleeping sandboxes (up to 25), as
        each host reports them: ``sandboxes`` (each with ``checkpoints``, or
        ``None`` and why)."""
        return self._call("GET", "/v1/checkpoints", then=as_dict)


class AsyncCloudAccount(AsyncCalls, CloudAccount):
    """:class:`CloudAccount` for :class:`~kosa8.AsyncCloud`."""


# ---------------------------------------------------------------------------
# API keys


class CloudApiKeys(Calls):
    """The org's API keys (``cloud.api_keys``; needs the ``keys:manage`` scope).
    A secret is in the answer of ``create`` and ``rotate`` only, once."""

    def list(self) -> List[Dict[str, Any]]:  # noqa: A003
        """Keys, newest first (never secrets)."""
        return self._call("GET", "/v1/api-keys", then=key("api_keys", list))

    def create(self, name: str, *, scopes: Optional[Sequence[str]] = None,
               expires_in_s: Optional[int] = None) -> Dict[str, Any]:
        """A new key: ``{"api_key": {id, name, scopes, ..., secret}, "note"}``. Store the secret now."""
        _need("name", name)
        body: Dict[str, Any] = {"name": name}
        if scopes is not None:
            body["scopes"] = [scopes] if isinstance(scopes, str) else list(scopes)
        if expires_in_s is not None:
            _whole("expires_in_s", expires_in_s, 1)
            body["expires_in_s"] = expires_in_s
        return self._call("POST", "/v1/api-keys", body, then=as_dict)

    def revoke(self, key_id: str) -> Dict[str, Any]:
        """Revoke a key now."""
        _need("key_id", key_id)
        return self._call("DELETE", f"/v1/api-keys/{q(key_id)}", then=as_dict)

    delete = revoke

    def rotate(self, key_id: str, *, grace_s: Optional[int] = None) -> Dict[str, Any]:
        """A new key with the same name and scopes; the old one works ``grace_s``
        more seconds. ``{"api_key": {..., secret}, "old_key": {id, expires_at}}``."""
        _need("key_id", key_id)
        body: Dict[str, Any] = {}
        if grace_s is not None:
            _whole("grace_s", grace_s, 0)
            body["grace_s"] = grace_s
        return self._call("POST", f"/v1/api-keys/{q(key_id)}/rotate", body, then=as_dict)


class AsyncCloudApiKeys(AsyncCalls, CloudApiKeys):
    """:class:`CloudApiKeys` for :class:`~kosa8.AsyncCloud`."""


# ---------------------------------------------------------------------------
# Webhooks


class CloudWebhooks(Calls):
    """Webhook endpoints the org's events are sent to (``cloud.webhooks``).
    Each delivery is signed with the endpoint's ``whsec_`` secret, shown once."""

    def list(self) -> List[Dict[str, Any]]:  # noqa: A003
        return self._call("GET", "/v1/webhooks", then=key("webhooks", list))

    def events(self) -> List[str]:
        """The event names an endpoint can subscribe to."""
        return self._call("GET", "/v1/webhooks", then=key("events", list))

    def create(self, url: str, *, events: Optional[Sequence[str]] = None,
               description: Optional[str] = None) -> Dict[str, Any]:
        """Add an endpoint (https). Returns the webhook with its ``secret`` (once)."""
        _need("url", url)
        body: Dict[str, Any] = {"url": url}
        if events is not None:
            body["events"] = [events] if isinstance(events, str) else list(events)
        if description is not None:
            body["description"] = description
        return self._call("POST", "/v1/webhooks", body, then=key("webhook", dict))

    def delete(self, webhook_id: str) -> Dict[str, Any]:
        """Stop sending to it, retries included."""
        _need("webhook_id", webhook_id)
        return self._call("DELETE", f"/v1/webhooks/{q(webhook_id)}", then=as_dict)

    def deliveries(self, webhook_id: str, *, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Recent deliveries, newest first."""
        _need("webhook_id", webhook_id)
        if limit is not None:
            _whole("limit", limit, 1, 200)
        return self._call("GET", f"/v1/webhooks/{q(webhook_id)}/deliveries" + query({"limit": limit}),
                          then=key("deliveries", list))

    def test(self, webhook_id: str) -> Dict[str, Any]:
        """Send a ``webhook.test`` event now; returns the delivery."""
        _need("webhook_id", webhook_id)
        return self._call("POST", f"/v1/webhooks/{q(webhook_id)}/test", {}, then=key("delivery", dict))


class AsyncCloudWebhooks(AsyncCalls, CloudWebhooks):
    """:class:`CloudWebhooks` for :class:`~kosa8.AsyncCloud`."""


# ---------------------------------------------------------------------------
# Audit log


def _ndjson(data: Any) -> List[Dict[str, Any]]:
    text = data.decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else str(data or "")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


class CloudAudit(Calls):
    """The org's hash-chained audit log (``cloud.audit``)."""

    def list(self, *, sandbox_id: Optional[str] = None, actor: Optional[str] = None, action: Optional[str] = None,  # noqa: A003
             since: Optional[Union[int, str]] = None, until: Optional[Union[int, str]] = None,
             before_seq: Optional[int] = None, limit: Optional[int] = None) -> Dict[str, Any]:
        """One page, newest first: ``{"events": [...], "next_before_seq"}``;
        pass ``next_before_seq`` as ``before_seq`` for the next page."""
        if limit is not None:
            _whole("limit", limit, 1)
        return self._call("GET", "/v1/audit" + query({
            "sandbox_id": sandbox_id, "actor": actor, "action": action, "since": since, "until": until,
            "before_seq": before_seq, "limit": limit,
        }), then=as_dict)

    def verify(self) -> Dict[str, Any]:
        """Recompute the hash chain: ``ok``, ``count``, ``head`` or ``first_broken_seq`` and ``reason``."""
        return self._call("GET", "/v1/audit/verify", then=as_dict)

    def export(self) -> List[Dict[str, Any]]:
        """Every event, oldest first, with its hashes (the NDJSON export, parsed)."""
        return self._call("GET", "/v1/audit/export", raw=True, then=_ndjson)

    def export_raw(self) -> bytes:
        """The NDJSON export as sent, to keep as evidence."""
        return self._call("GET", "/v1/audit/export", raw=True)


class AsyncCloudAudit(AsyncCalls, CloudAudit):
    """:class:`CloudAudit` for :class:`~kosa8.AsyncCloud`."""


# ---------------------------------------------------------------------------
# Benchmarks


class CloudBenchmarks(Calls):
    """Ready-made benchmarks (``cloud.benchmarks``): each instance is a
    template ``"<benchmark>/<instance>"`` to create a sandbox from, or a job's
    ``benchmark``. A create before its environment is built answers 409
    ``template_building`` with a ``retry_after_s``, which the client waits out
    and retries by itself."""

    def list(self) -> List[Dict[str, Any]]:  # noqa: A003
        return self._call("GET", "/v1/benchmarks", then=key("benchmarks", list))

    def get(self, name: str) -> Dict[str, Any]:
        _need("name", name)
        return self._call("GET", f"/v1/benchmarks/{q(name)}", then=key("benchmark", dict))

    def instances(self, name: str, *, state: Optional[str] = None, limit: Optional[int] = None,
                  cursor: Optional[str] = None) -> Dict[str, Any]:
        """One page of instances in the dataset's order: ``{"instances": [...], "next_cursor"}``."""
        _need("name", name)
        if limit is not None:
            _whole("limit", limit, 1)
        return self._call("GET", f"/v1/benchmarks/{q(name)}/instances" + query(
            {"state": state, "limit": limit, "cursor": cursor}), then=as_dict)

    def instance(self, name: str, instance_id: str) -> Dict[str, Any]:
        """One instance: the solver's input and its environment's state and ETA."""
        _need("name", name)
        _need("instance_id", instance_id)
        return self._call("GET", f"/v1/benchmarks/{q(name)}/instances/{q(instance_id)}", then=key("instance", dict))

    def prepare(self, name: str, instances: Union[str, int, Sequence[str]] = "all", *,
                seed: Optional[int] = None) -> Dict[str, Any]:
        """Build environments ahead of use (at most 100 a call): ids, ``"all"``
        or a number of instances (sampled with ``seed``)."""
        _need("name", name)
        inst: Any = instances if isinstance(instances, (str, int)) else list(instances)
        body: Dict[str, Any] = {"instances": inst}
        if seed is not None:
            body["seed"] = seed
        return self._call("POST", f"/v1/benchmarks/{q(name)}/prepare", body, then=as_dict)


class AsyncCloudBenchmarks(AsyncCalls, CloudBenchmarks):
    """:class:`CloudBenchmarks` for :class:`~kosa8.AsyncCloud`."""


# ---------------------------------------------------------------------------
# RL runs, compare and alerts

#: The webhook event sent once when a run leaves ``running`` (finished or
#: failed, by PATCH or its eval job ending): ``run``, ``job_id``,
#: ``summary`` (rollouts, passed, pass_rate, ...), ``url``, ``export_path``.
RL_RUN_FINISHED = "rl.run.finished"
#: The webhook event an RL alert rule sends.
RL_ALERT = "rl.alert"
RUN_STATUSES = ("running", "finished", "failed")
ROLLOUT_SORTS = ("reward", "duration_ms", "step", "created_at", "exit")
TASK_SORTS = ("fail", "n", "reward")
FAILURE_CLASSES = ("ok", "exit_nonzero", "timeout", "oom", "infra", "quota", "client")
OUTCOMES = ("ok", "failed", "infra", "model")
TIMELINE_KINDS = ("exec", "file", "network", "lifecycle")
_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.:-]{0,39}$")
_FILTERS = ("step", "failure_class", "min_reward", "max_reward", "sandbox_id", "id", "task", "group",
            "review", "label", "outcome", "variance")


def _format(fmt: Any) -> None:
    if fmt not in ("jsonl", "csv"):
        raise ValueError(f"format must be jsonl or csv, got {fmt!r}")


def _status(status: Any) -> None:
    if status is not None and status not in RUN_STATUSES:
        raise ValueError(f"status must be one of {', '.join(RUN_STATUSES)}, got {status!r}")


def _compare_query(run_ids: Sequence[str], mask_infra: Optional[bool]) -> str:
    ids = [run_ids] if isinstance(run_ids, str) else list(dict.fromkeys(run_ids))
    if not 2 <= len(ids) <= 4:
        raise ValueError("compare takes 2 to 4 different run ids, the baseline first")
    return query({"ids": ids, "mask_infra": mask_infra})


def _rollout_filters(**f: Any) -> Dict[str, Any]:
    """The rollout filters :meth:`CloudRL.rollouts`, ``stats`` and ``export``
    take, checked before sending; an unknown keyword is a TypeError."""
    bad = [k for k in f if k not in _FILTERS]
    if bad:
        raise TypeError(f"unknown rollout filter {bad[0]!r}; the filters are {', '.join(_FILTERS)}")
    out = {k: v for k, v in f.items() if v is not None}
    if "step" in out:
        _whole("step", out["step"], 0)
    if "failure_class" in out and out["failure_class"] not in FAILURE_CLASSES:
        raise ValueError(f"failure_class must be one of {', '.join(FAILURE_CLASSES)}, got {out['failure_class']!r}")
    if "outcome" in out and out["outcome"] not in OUTCOMES:
        raise ValueError(f"outcome must be one of {', '.join(OUTCOMES)}, got {out['outcome']!r}")
    if "review" in out and out["review"] not in ("reviewed", "unreviewed"):
        raise ValueError(f"review must be reviewed or unreviewed, got {out['review']!r}")
    if "variance" in out:
        if out["variance"] is True:
            out["variance"] = "high"
        if out["variance"] != "high":
            raise ValueError(f"variance must be 'high', got {out['variance']!r}")
    if "label" in out and not _LABEL_RE.match(str(out["label"])):
        raise ValueError("label is 1-40 letters, digits, spaces or _.:-, starting with a letter or digit")
    for k in ("task", "group"):
        if k in out and not (isinstance(out[k], str) and 1 <= len(out[k]) <= 128):
            raise ValueError(f"{k} must be 1 to 128 characters")
    if "id" in out and not re.match(r"^ro_[A-Za-z0-9]{1,40}$", str(out["id"])):
        raise ValueError(f"id is not a rollout id (ro_...), got {out['id']!r}")
    return out


class CloudRL(Calls):
    """RL runs as the API keeps them (``cloud.rl``). :class:`kosa8.rl.Run`
    records rollouts into a run; these read and manage runs, compare them and
    set alert rules on them."""

    def runs(self, *, project: Optional[str] = None, status: Optional[str] = None, name: Optional[str] = None,
             limit: Optional[int] = None, cursor: Optional[str] = None) -> Dict[str, Any]:
        """One page, newest first: ``{"runs": [...], "next_cursor"}``."""
        return self._call("GET", "/v1/rl/runs" + query(
            {"project": project, "status": status, "name": name, "limit": limit, "cursor": cursor}), then=as_dict)

    def create_run(self, name: Optional[str] = None, *, project: Optional[str] = None,
                   config: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        for k, v in (("name", name), ("project", project), ("config", dict(config) if config is not None else None)):
            if v is not None:
                body[k] = v
        return self._call("POST", "/v1/rl/runs", body, then=as_dict)

    def run(self, run_id: str) -> Dict[str, Any]:
        """A run with its summary and recommended actions."""
        _need("run_id", run_id)
        return self._call("GET", f"/v1/rl/runs/{q(run_id)}", then=as_dict)

    def update_run(self, run_id: str, *, status: Optional[str] = None, name: Optional[str] = None) -> Dict[str, Any]:
        _need("run_id", run_id)
        body = {k: v for k, v in (("status", status), ("name", name)) if v is not None}
        if not body:
            raise ValueError("give status or name")
        return self._call("PATCH", f"/v1/rl/runs/{q(run_id)}", body, then=as_dict)

    def rollouts(self, run_id: str, *, step: Optional[int] = None, failure_class: Optional[str] = None,
                 min_reward: Optional[float] = None, max_reward: Optional[float] = None,
                 sandbox_id: Optional[str] = None, id: Optional[str] = None,  # noqa: A002
                 task: Optional[str] = None, group: Optional[str] = None,
                 review: Optional[str] = None, label: Optional[str] = None, outcome: Optional[str] = None,
                 variance: Optional[str] = None, sort: Optional[str] = None, order: Optional[str] = None,
                 limit: Optional[int] = None, cursor: Optional[str] = None) -> Dict[str, Any]:
        """One page of a run's rollouts: ``{"rollouts": [...], "next_cursor"}``.

        Newest first by default. ``sort`` (``reward``, ``duration_ms``,
        ``step``, ``created_at``, ``exit``) and ``order`` (``asc``/``desc``)
        change the order; then the answer has ``more`` instead of a cursor
        (a cursor pages only the default order). The filters are the ones
        :meth:`stats` and :meth:`export` take, so a review queue is::

            page = cloud.rl.rollouts("run_a", outcome="model", review="unreviewed",
                                     sort="reward", order="asc", limit=50)

        ``task`` is the task as :meth:`tasks` names it (or a group);
        ``group`` a GRPO group or an eval job's task id; ``id`` one rollout;
        ``outcome`` one of ``ok``, ``failed``, ``infra`` (kosa8's side) or
        ``model`` (the policy's); ``review`` ``reviewed`` or ``unreviewed``;
        ``label`` an annotation label; ``variance="high"`` the groups whose
        rewards spread over half the run's range.
        """
        _need("run_id", run_id)
        if sort is not None and sort not in ROLLOUT_SORTS:
            raise ValueError(f"sort must be one of {', '.join(ROLLOUT_SORTS)}, got {sort!r}")
        if order is not None and order not in ("asc", "desc"):
            raise ValueError(f"order must be asc or desc, got {order!r}")
        if cursor is not None and ((sort or "created_at") != "created_at" or (order or "desc") != "desc"):
            raise ValueError("cursor pages only the default order (sort='created_at', order='desc')")
        if limit is not None:
            _whole("limit", limit, 1, 500)
        params = _rollout_filters(step=step, failure_class=failure_class, min_reward=min_reward, max_reward=max_reward,
                                  sandbox_id=sandbox_id, id=id, task=task, group=group, review=review, label=label,
                                  outcome=outcome, variance=variance)
        params.update({"sort": sort, "order": order, "limit": limit, "cursor": cursor})
        return self._call("GET", f"/v1/rl/runs/{q(run_id)}/rollouts" + query(params), then=as_dict)

    def stats(self, run_id: str, **filters: Any) -> Dict[str, Any]:
        """Aggregates over the rollouts the filters match (the same keywords
        as :meth:`rollouts`, without paging): ``count``, ``ok``,
        ``success_rate``, ``infra_failures`` vs ``model_failures``,
        ``reward`` (with a 20-bin ``histogram``), ``reviewed`` and
        ``labels``::

            cloud.rl.stats("run_a", step=40)["reward"]["mean"]
        """
        _need("run_id", run_id)
        return self._call("GET", f"/v1/rl/runs/{q(run_id)}/stats" + query(_rollout_filters(**filters)),
                          then=key("stats", dict))

    def export(self, run_id: str, *, format: str = "jsonl", **filters: Any) -> bytes:  # noqa: A002
        """Every rollout of a run the filters match (all of them without
        filters), oldest first, each with its annotation, as the file the API
        sends: JSON lines (``format="jsonl"``, the default) or CSV
        (``format="csv"``). The filters are :meth:`rollouts`'s::

            open("infra.csv", "wb").write(cloud.rl.export("run_a", format="csv", outcome="infra"))
        """
        _need("run_id", run_id)
        _format(format)
        params: Dict[str, Any] = {"format": format}
        params.update(_rollout_filters(**filters))
        return self._call("GET", f"/v1/rl/runs/{q(run_id)}/export" + query(params), raw=True)

    def export_rows(self, run_id: str, **filters: Any) -> List[Dict[str, Any]]:
        """:meth:`export` as JSON lines, parsed: a list of rollout dicts."""
        _need("run_id", run_id)
        params: Dict[str, Any] = {"format": "jsonl"}
        params.update(_rollout_filters(**filters))
        return self._call("GET", f"/v1/rl/runs/{q(run_id)}/export" + query(params), raw=True, then=_ndjson)

    def tasks(self, run_id: str, *, sort: Optional[str] = None, limit: Optional[int] = None,
              mask_infra: Optional[bool] = None, cursor: Optional[str] = None) -> Dict[str, Any]:
        """A run's rollouts by task, the worst first, and the eval numbers.

        A task is ``meta.task_id``, else ``meta.task``, else the group. The
        answer has ``tasks`` (each ``task``, ``attempts``, ``passed``,
        ``pass_rate``, ``any_pass``, ``reward_mean``, ``duration_ms``,
        ``top_failure``), ``total``, ``without_task``, ``more`` and
        ``summary``: ``pass_at_1`` with ``stderr`` and ``ci95`` (over tasks,
        never pooled rollouts), ``pass_at_k`` and ``pass_hat_k`` (``{"1":
        ..., "2": ..., ...}`` for every k all tasks reach), ``attempts`` and
        ``seeds`` (the run by ``meta.seed``, with the spread across seeds).
        ``mask_infra=True`` leaves out what failed on kosa8's side (infra,
        quota). ``sort`` is ``fail`` (default), ``n`` or ``reward``.
        ``next_cursor`` (``None`` on the last page) pages on: pass it back as
        ``cursor`` with the same ``sort`` and ``mask_infra``::

            s = cloud.rl.tasks("run_a", mask_infra=True)["summary"]
            print(s["pass_at_1"], s["ci95"], s["pass_at_k"])
        """
        _need("run_id", run_id)
        if sort is not None and sort not in TASK_SORTS:
            raise ValueError(f"sort must be one of {', '.join(TASK_SORTS)}, got {sort!r}")
        if limit is not None:
            _whole("limit", limit, 1, 500)
        return self._call("GET", f"/v1/rl/runs/{q(run_id)}/tasks" + query(
            {"sort": sort, "limit": limit, "mask_infra": mask_infra, "cursor": cursor}), then=as_dict)

    def export_tasks(self, run_id: str, *, format: str = "csv", sort: Optional[str] = None,  # noqa: A002
                     mask_infra: Optional[bool] = None) -> bytes:
        """Every task of a run (up to 50,000) as CSV (default) or JSON lines,
        the same rows as :meth:`tasks`."""
        _need("run_id", run_id)
        _format(format)
        if sort is not None and sort not in TASK_SORTS:
            raise ValueError(f"sort must be one of {', '.join(TASK_SORTS)}, got {sort!r}")
        return self._call("GET", f"/v1/rl/runs/{q(run_id)}/tasks" + query(
            {"format": format, "sort": sort, "mask_infra": mask_infra}), raw=True)

    def grid(self, run_id: str) -> Dict[str, Any]:
        """One tile per rollout (or eval-job task), in order: ``tiles`` (a
        string of state letters: w waiting, r running, d done, e error, c
        cancelled), ``ids``, ``names``, ``group`` (tiles per letter past
        10,000), ``source`` and ``counts``."""
        _need("run_id", run_id)
        return self._call("GET", f"/v1/rl/runs/{q(run_id)}/grid", then=as_dict)

    def timeline(self, run_id: str, *, rollout_id: Optional[str] = None, sandbox_id: Optional[str] = None,
                 kind: Optional[str] = None, text: Optional[str] = None, limit: Optional[int] = None,
                 before_seq: Optional[int] = None) -> Dict[str, Any]:
        """What the run's sandboxes did, newest first: ``{"events": [...],
        "next_before_seq", "argv_shown"}``. ``kind`` is ``exec``, ``file``,
        ``network`` or ``lifecycle``; ``text`` searches the action and its
        detail. From the audit log, so never output or file contents."""
        _need("run_id", run_id)
        if kind is not None and kind not in TIMELINE_KINDS:
            raise ValueError(f"kind must be one of {', '.join(TIMELINE_KINDS)}, got {kind!r}")
        if limit is not None:
            _whole("limit", limit, 1, 500)
        return self._call("GET", f"/v1/rl/runs/{q(run_id)}/timeline" + query({
            "rollout_id": rollout_id, "sandbox_id": sandbox_id, "kind": kind, "q": text, "limit": limit,
            "before_seq": before_seq}), then=as_dict)

    def annotate(self, run_id: str, rollout_id: str, *, label: Optional[str] = None, score: Optional[float] = None,
                 comment: Optional[str] = None) -> Dict[str, Any]:
        """Label, score and comment on a rollout; answers the annotation.
        It replaces the whole annotation: fields left out are cleared::

            cloud.rl.annotate("run_a", "ro_1", label="reward-hack", score=0, comment="edited the test")
        """
        _need("run_id", run_id)
        _need("rollout_id", rollout_id)
        if label is None and score is None and comment is None:
            raise ValueError("give label, score or comment (unannotate() removes an annotation)")
        if label is not None and not _LABEL_RE.match(label):
            raise ValueError("label is 1-40 letters, digits, spaces or _.:-, starting with a letter or digit")
        if comment is not None and len(comment) > 2000:
            raise ValueError("comment is at most 2000 characters")
        body = {k: v for k, v in (("label", label), ("score", score), ("comment", comment)) if v is not None}
        return self._call("PUT", f"/v1/rl/runs/{q(run_id)}/rollouts/{q(rollout_id)}/annotation", body,
                          then=key("annotation", dict))

    def unannotate(self, run_id: str, rollout_id: str) -> Dict[str, Any]:
        """Remove a rollout's annotation: ``{"rollout_id", "deleted"}``."""
        _need("run_id", run_id)
        _need("rollout_id", rollout_id)
        return self._call("DELETE", f"/v1/rl/runs/{q(run_id)}/rollouts/{q(rollout_id)}/annotation", then=as_dict)

    def compare(self, run_ids: Sequence[str], *, mask_infra: Optional[bool] = None) -> List[Dict[str, Any]]:
        """Two to four runs side by side, the first the baseline: each
        ``{"run", "summary"}``, the summary with ``pass_at_1`` (``value``,
        ``stderr``, ``ci95``, ``tasks``); each run after the first also has
        ``paired``, the test against the baseline on the tasks both ran:
        ``diff``, ``ci95``, ``verdict`` (``better``, ``worse``, ``same`` or
        ``insufficient``), ``regressed`` and ``fixed`` (the first 20 of
        each; ``regressed_count``, ``fixed_count``)::

            base, new = cloud.rl.compare(["run_base", "run_new"], mask_infra=True)
            if new["paired"]["verdict"] == "worse":
                print("regressed:", new["paired"]["regressed"])
        """
        return self._call("GET", "/v1/rl/compare" + _compare_query(run_ids, mask_infra), then=key("runs", list))

    def compare_full(self, run_ids: Sequence[str], *, mask_infra: Optional[bool] = None) -> Dict[str, Any]:
        """:meth:`compare`'s whole answer: ``{"runs", "baseline_id", "mask_infra"}``."""
        return self._call("GET", "/v1/rl/compare" + _compare_query(run_ids, mask_infra), then=as_dict)

    def export_compare(self, run_ids: Sequence[str], *, format: str = "csv",  # noqa: A002
                       mask_infra: Optional[bool] = None) -> bytes:
        """:meth:`compare` as a file, one line per run with its paired test:
        CSV (default) or JSON lines."""
        _format(format)
        return self._call("GET", "/v1/rl/compare" + _compare_query(run_ids, mask_infra) + "&" + query(
            {"format": format}).lstrip("?"), raw=True)

    def leaderboard(self, *, project: Optional[str] = None, status: Optional[str] = None,
                    mask_infra: Optional[bool] = None, limit: Optional[int] = None) -> Dict[str, Any]:
        """The org's newest 100 runs (by ``project`` and ``status``) ranked by
        pass@1 over their tasks: ``{"runs": [...], "considered", "ranked",
        "mask_infra"}``. Each row has ``rank``, ``run``, ``tasks``,
        ``pass_at_1``, ``stderr``, ``ci95`` and ``vs_leader`` (``leader``,
        ``tied`` within the error bars, or ``behind``). Unpaired: use
        :meth:`compare` for a paired test of two runs::

            for row in cloud.rl.leaderboard(project="swe", mask_infra=True)["runs"]:
                print(row["rank"], row["run"]["name"], row["pass_at_1"], row["ci95"], row["vs_leader"])
        """
        _status(status)
        if limit is not None:
            _whole("limit", limit, 1, 100)
        return self._call("GET", "/v1/rl/leaderboard" + query(
            {"project": project, "status": status, "mask_infra": mask_infra, "limit": limit}), then=as_dict)

    def export_leaderboard(self, *, format: str = "csv", project: Optional[str] = None,  # noqa: A002
                           status: Optional[str] = None, mask_infra: Optional[bool] = None,
                           limit: Optional[int] = None) -> bytes:
        """:meth:`leaderboard`'s ranked runs as a file: CSV (default) or JSON lines."""
        _format(format)
        _status(status)
        if limit is not None:
            _whole("limit", limit, 1, 100)
        return self._call("GET", "/v1/rl/leaderboard" + query(
            {"format": format, "project": project, "status": status, "mask_infra": mask_infra, "limit": limit}), raw=True)

    def export_runs(self, *, format: str = "csv", project: Optional[str] = None,  # noqa: A002
                    status: Optional[str] = None) -> bytes:
        """The org's runs (newest 1,000, by ``project`` and ``status``), each
        with its summary, as CSV (default) or JSON lines: for a
        spreadsheet, W&B or MLflow::

            open("runs.csv", "wb").write(cloud.rl.export_runs(project="grpo"))
        """
        _format(format)
        _status(status)
        return self._call("GET", "/v1/rl/runs/export" + query({"format": format, "project": project, "status": status}),
                          raw=True)

    def alerts(self, *, run_id: Optional[str] = None) -> Dict[str, Any]:
        """Alert rules (``alerts``), the ``kinds`` a rule can watch and the webhook ``event`` it sends."""
        return self._call("GET", "/v1/rl/alerts" + query({"run_id": run_id}), then=as_dict)

    def create_alert(self, kind: str, threshold: float, *, run_id: Optional[str] = None,
                     window: Optional[int] = None) -> Dict[str, Any]:
        """A rule on one run (``run_id``) or every run; see :meth:`alerts` for the kinds."""
        _need("kind", kind)
        body: Dict[str, Any] = {"kind": kind, "threshold": threshold}
        if run_id is not None:
            body["run_id"] = run_id
        if window is not None:
            body["window"] = window
        return self._call("POST", "/v1/rl/alerts", body, then=key("alert", dict))

    def update_alert(self, alert_id: str, *, threshold: Optional[float] = None, window: Optional[int] = None,
                     enabled: Optional[bool] = None) -> Dict[str, Any]:
        """Change, pause (``enabled=False``) or resume a rule."""
        _need("alert_id", alert_id)
        body = {k: v for k, v in (("threshold", threshold), ("window", window), ("enabled", enabled)) if v is not None}
        if not body:
            raise ValueError("give threshold, window or enabled")
        return self._call("PATCH", f"/v1/rl/alerts/{q(alert_id)}", body, then=key("alert", dict))

    def delete_alert(self, alert_id: str) -> Dict[str, Any]:
        _need("alert_id", alert_id)
        return self._call("DELETE", f"/v1/rl/alerts/{q(alert_id)}", then=as_dict)


class AsyncCloudRL(AsyncCalls, CloudRL):
    """:class:`CloudRL` for :class:`~kosa8.AsyncCloud`."""


# ---------------------------------------------------------------------------
# Functions


class CloudFunctions(Calls):
    """Functions on kosa8 Cloud (``cloud.functions``): deploy code, call it,
    map it over events, read its recent invocations."""

    @staticmethod
    def _path(name: str, suffix: str = "") -> str:
        _need("name", name)
        return f"/v1/functions/{q(name)}{suffix}"

    def deploy(self, name: str, spec: Mapping[str, Any]) -> Dict[str, Any]:
        """Deploy (create or replace) a function; every deploy bumps its version."""
        return self._call("PUT", self._path(name), dict(spec))

    def list(self) -> List[Dict[str, Any]]:  # noqa: A003
        return self._call("GET", "/v1/functions", then=key("functions", list))

    def get(self, name: str) -> Dict[str, Any]:
        return self._call("GET", self._path(name))

    def delete(self, name: str) -> None:
        return self._call("DELETE", self._path(name), then=lambda _r: None)

    def invoke(self, name: str, event: Any = None) -> Dict[str, Any]:
        """Call it once. A handler that raises answers ``ok: False``, not an exception."""
        return self._call("POST", self._path(name, "/invoke"), {"event": event})

    def map(self, name: str, events: Sequence[Any], *, concurrency: Optional[int] = None) -> Dict[str, Any]:  # noqa: A003
        """One call per event (up to 100), results in input order."""
        body: Dict[str, Any] = {"events": list(events)}
        if concurrency is not None:
            body["concurrency"] = concurrency
        return self._call("POST", self._path(name, "/map"), body)

    def invocations(self, name: str, *, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Recent calls, newest first."""
        _need("name", name)
        if limit is not None:
            _whole("limit", limit, 1)
        return self._call("GET", f"/v1/functions/{q(name)}/invocations" + query({"limit": limit}),
                          then=key("invocations", list))


class AsyncCloudFunctions(AsyncCalls, CloudFunctions):
    """:class:`CloudFunctions` for :class:`~kosa8.AsyncCloud`."""


# ---------------------------------------------------------------------------
# Serverless runs: POST /v1/run, GET /v1/runs, GET /v1/runs/{id}


#: The longest ``timeout_s`` a run takes (serverless.js RUN_MAX_TIMEOUT_S).
RUN_MAX_TIMEOUT_S = 3600


class CloudRuns(Calls):
    """One-call serverless runs (``cloud.runs``): code or a command in a fresh
    sandbox, output, exit code and files back, the sandbox deleted. Billed per
    second like any sandbox."""

    def create(
        self,
        code: Optional[str] = None,
        *,
        command: Union[str, Sequence[str], None] = None,
        language: Optional[str] = None,
        filename: Optional[str] = None,
        template: Optional[str] = None,
        files: Union[Mapping[str, str], Sequence[Mapping[str, Any]], None] = None,
        env: Optional[Mapping[str, str]] = None,
        size: Optional[str] = None,
        timeout_s: Optional[int] = None,
        outputs: Optional[Sequence[str]] = None,
        share: Union[bool, Mapping[str, Any], None] = None,
        repo: Union[str, Mapping[str, Any], None] = None,
    ) -> Dict[str, Any]:
        """Run ``code`` (written to ``filename``, default ``main.<ext>``) or
        ``command`` and wait for it. Returns the run: ``id``, ``status``
        (``ok``, ``failed``, ``timeout`` or ``error``), ``exit``, ``stdout``,
        ``stderr``, ``files`` (the ``outputs`` asked for, base64),
        ``duration_ms``, ``cost_usd``, ``view_url``. A command that exits
        non-zero is ``status: failed``, not an exception.

        ``repo`` runs it in a checkout of a repo of the org's connected
        GitHub (``"owner/name"``, ``"owner/name@ref"`` or ``{"name", "ref",
        "path", "depth"}``); the command runs in /workspace/<name>."""
        if code is None and command is None:
            raise ValueError("give code or command")
        body: Dict[str, Any] = {}
        if code is not None:
            body["code"] = code
        if command is not None:
            body["command"] = command if isinstance(command, str) else list(command)
        for k, v in (("language", language), ("filename", filename), ("template", template), ("size", size)):
            if v is not None:
                body[k] = v
        if files is not None:
            body["files"] = dict(files) if isinstance(files, Mapping) else [dict(f) for f in files]
        if env:
            body["env"] = dict(env)
        if timeout_s is not None:
            _whole("timeout_s", timeout_s, 1, RUN_MAX_TIMEOUT_S)
            body["timeout_s"] = timeout_s
        if outputs:
            body["outputs"] = list(outputs)
        if share is not None:
            body["share"] = share if isinstance(share, bool) else dict(share)
        if repo is not None:
            body["repo"] = repo_body(repo)
        # The answer comes when the command ends: wait past its timeout_s.
        wait = max(float(self._cloud.timeout), float(timeout_s if timeout_s is not None else 60) + 60.0)
        return self._call("POST", "/v1/run", body, then=key("run", dict), timeout=wait)

    def list(self, *, limit: Optional[int] = None) -> List[Dict[str, Any]]:  # noqa: A003
        """The org's recent runs, newest first (kept 30 days)."""
        if limit is not None:
            _whole("limit", limit, 1, 100)
        return self._call("GET", "/v1/runs" + query({"limit": limit}), then=key("runs", list))

    def get(self, run_id: str) -> Dict[str, Any]:
        """One run, with the saved tail of its output."""
        _need("run_id", run_id)
        return self._call("GET", f"/v1/runs/{q(run_id)}", then=key("run", dict))

    def share(self, run_id: str, public: bool, *, code: Optional[bool] = None) -> Dict[str, Any]:
        """Publish (or unpublish) the run's read-only card; ``code`` shows its code too."""
        _need("run_id", run_id)
        body: Dict[str, Any] = {"public": bool(public)}
        if code is not None:
            body["code"] = bool(code)
        return self._call("POST", f"/v1/runs/{q(run_id)}/share", body, then=key("run", dict))


class AsyncCloudRuns(AsyncCalls, CloudRuns):
    """:class:`CloudRuns` for :class:`~kosa8.AsyncCloud`."""


# ---------------------------------------------------------------------------
# GitHub repos: connect once, start sandboxes and runs from a repo, push and
# open pull requests. kosa8 mints a token for one repo and one operation
# (at most an hour); it never enters the sandbox and every use is audited.

#: owner/name, as GitHub allows them.
REPO_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


def _repo_name(name: Any) -> str:
    if not isinstance(name, str) or not REPO_NAME_RE.match(name):
        raise ValueError(f"repo must be owner/name (optionally @ref), got {name!r}")
    return name


def repo_body(spec: Union[str, Mapping[str, Any]]) -> Union[str, Dict[str, Any]]:
    """The ``repo`` field of a create or run, checked: ``"owner/name"`` or
    ``"owner/name@ref"`` stays a string; a mapping is sent as ``{name, ref?,
    path?, depth?}``."""
    if isinstance(spec, str):
        name, at, ref = spec.partition("@")
        _repo_name(name)
        if at and not ref:
            raise ValueError(f"repo {spec} has an empty ref after @")
        return spec
    if not isinstance(spec, Mapping):
        raise ValueError('repo must be "owner/name[@ref]" or {"name", "ref", "path", "depth"}')
    out: Dict[str, Any] = {"name": _repo_name(spec.get("name"))}
    for k in ("ref", "path"):
        if spec.get(k) is not None:
            out[k] = spec[k]
    if spec.get("depth") is not None:
        _whole("depth", spec["depth"], 1)
        out["depth"] = spec["depth"]
    return out


def push_body(branch: Optional[str] = None, message: Optional[str] = None, path: Optional[str] = None) -> Dict[str, Any]:
    """The body of ``POST /v1/sandboxes/{id}/github/push``."""
    return {k: v for k, v in (("branch", branch), ("message", message), ("path", path)) if v is not None}


def pull_request_body(title: Optional[str] = None, body: Optional[str] = None, base: Optional[str] = None,
                      branch: Optional[str] = None, draft: Optional[bool] = None) -> Dict[str, Any]:
    """The body of ``POST /v1/sandboxes/{id}/github/pull-request``."""
    return {k: v for k, v in (("title", title), ("body", body), ("base", base), ("branch", branch), ("draft", draft))
            if v is not None}


def _repos_page(answer: Any) -> Dict[str, Any]:
    a = answer if isinstance(answer, dict) else {}
    return {"repos": a.get("repos") or [], "next_page": a.get("next_page")}


class CloudGitHub(Calls):
    """The org's connected GitHub (``cloud.github``). An admin connects it
    once (app.kosa8.com Settings, or ``kosa8 github connect``); listing repos
    needs only the normal sandbox scope."""

    def status(self) -> Dict[str, Any]:
        """``configured``, ``connected``, ``can_manage``, ``install_url``
        (admins only) and ``installations`` (each with ``manage_url`` and
        ``missing_permissions``)."""
        return self._call("GET", "/v1/github", then=as_dict)

    def repos_page(self, query: Optional[str] = None, *, page: Optional[int] = None) -> Dict[str, Any]:
        """One page of :meth:`repos`: ``{"repos": [...], "next_page": n or None}``."""
        return self._call("GET", "/v1/github/repos" + _query({"q": query or None, "page": page}), then=_repos_page)

    def repos(self, query: Optional[str] = None, *, page: Optional[int] = None) -> Any:
        """Repos the org's installations can see, most recently pushed first
        (``full_name``, ``private``, ``default_branch``, ``html_url``, ...);
        ``query`` filters by substring."""
        return self._call("GET", "/v1/github/repos" + _query({"q": query or None, "page": page}),
                          then=lambda a: _repos_page(a)["repos"])

    def branches(self, repo: str) -> Dict[str, Any]:
        """A repo's (``owner/name``) ``default_branch`` and ``branches`` (the first 100)."""
        owner, name = _repo_name(repo).split("/")
        return self._call("GET", f"/v1/github/repos/{q(owner)}/{q(name)}/branches", then=as_dict)


class AsyncCloudGitHub(AsyncCalls, CloudGitHub):
    """:class:`CloudGitHub` for :class:`~kosa8.AsyncCloud`."""


__all__ = [
    "CloudGitHub", "AsyncCloudGitHub", "repo_body", "REPO_NAME_RE",
    "CloudAccount", "AsyncCloudAccount",
    "CloudApiKeys", "AsyncCloudApiKeys",
    "CloudWebhooks", "AsyncCloudWebhooks",
    "CloudAudit", "AsyncCloudAudit",
    "CloudBenchmarks", "AsyncCloudBenchmarks",
    "CloudRL", "AsyncCloudRL",
    "CloudFunctions", "AsyncCloudFunctions",
    "CloudRuns", "AsyncCloudRuns",
]
