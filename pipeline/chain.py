#!/usr/bin/env python3
"""Start the next publishing run after the shared upload gap."""

from __future__ import annotations

import csv
import io
import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from pipeline import common

KEY_CHECK_TITLE = "Naveen Daily Shorts (key check)"
RENDER_ONLY_TITLE = "Naveen Daily Shorts (render only)"
AUX_TITLES = {KEY_CHECK_TITLE, RENDER_ONLY_TITLE}
ACTIVE = ("queued", "in_progress", "waiting", "pending", "requested")
FAILED = {"failure", "timed_out", "startup_failure"}
MAX_FAILURES = 3
BUFFER_SECONDS = 15
RUN_STEP = "Pick, render and upload one video"
STOP_STEP = "Credential error stopped chaining"
HANDOFF_STEP = "Publishing chain handed to next run"
PERSIST_STEP = "Commit posted.csv, state.json, tutorials.json and long_topics.json if they changed"


def log(message: str) -> None:
    print(f"CHAIN: {message}", flush=True)


def mark_stop(reason: str) -> None:
    path = os.environ.get("CHAIN_STOP_FILE")
    if path:
        try:
            Path(path).write_text(reason + "\n", encoding="utf-8")
        except OSError:
            pass


def output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(name + "=" + value + chr(10))


def record_exception(exc: BaseException) -> None:
    """Record repeatable credential failures without changing the original error."""
    if not os.environ.get("CHAIN_STOP_FILE"):
        return
    seen = set()
    pending = [exc]
    while pending:
        cur = pending.pop()
        if cur is None or id(cur) in seen:
            continue
        seen.add(id(cur))
        text = str(cur).lower()
        status = getattr(getattr(cur, "resp", None), "status", None)
        if (
            type(cur).__name__ == "TokenExpiredError"
            or status == 401
            or any(s in text for s in (
                "invalid_grant", "invalid_client", "unauthorized_client",
                "missing youtube secrets", "api_key_invalid", "api key not valid",
                "unauthenticated", "token has been expired", "token has been revoked",
            ))
        ):
            mark_stop("credential failure")
            return
        pending.extend([cur.__cause__, cur.__context__])


def command(args: list[str]) -> str:
    result = subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return result.stdout


def retry(fn, attempts: int = 3):
    for i in range(attempts):
        try:
            return fn()
        except (subprocess.CalledProcessError, json.JSONDecodeError) as exc:
            if i + 1 == attempts:
                raise
            detail = getattr(exc, "stderr", "") or str(exc)
            log(f"Request failed ({detail.strip()}); retrying")
            time.sleep(5 * (i + 1))


class GitHub:
    def __init__(self, repo: str, run_id: int):
        self.repo = repo
        self.run_id = run_id
        self.base = f"repos/{repo}/actions"

    def get(self, path: str) -> dict:
        return retry(lambda: json.loads(command(["gh", "api", path])))

    def recent(self) -> list[dict]:
        return self.get(f"{self.base}/workflows/shorts.yml/runs?per_page=100&branch=main")["workflow_runs"]

    def others_active(self) -> list[dict]:
        found = {}
        for status in ACTIVE:
            data = self.get(f"{self.base}/workflows/shorts.yml/runs?status={status}&per_page=100")
            for run in data["workflow_runs"]:
                if int(run["id"]) != self.run_id and run.get("display_title") != KEY_CHECK_TITLE:
                    found[int(run["id"])] = run
        return list(found.values())

    def steps(self, run_id: int) -> list[dict]:
        data = self.get(f"{self.base}/runs/{run_id}/jobs?filter=latest&per_page=100")
        return [s for job in data.get("jobs", []) if job.get("name") == "publish" for s in job.get("steps", [])]

    def dispatch(self) -> None:
        command(["gh", "workflow", "run", "shorts.yml", "--repo", self.repo, "--ref", "main"])


def read_remote() -> tuple[list[dict], dict]:
    retry(lambda: command(["git", "fetch", "--depth=1", "origin", "main"]))
    rows = list(csv.DictReader(io.StringIO(command(["git", "show", "FETCH_HEAD:data/posted.csv"]))))
    state = json.loads(command(["git", "show", "FETCH_HEAD:data/state.json"]))
    if not isinstance(state, dict):
        raise ValueError("data/state.json is not an object")
    return rows, state


def counts(rows: list[dict], now: datetime) -> tuple[int, int, int]:
    today = common.posted_today(rows, now.astimezone(common.IST).date().isoformat())
    longs = len(common.rows_of_kind(today, common.KIND_LONG))
    shorts = len(common.rows_of_kind(today, common.KIND_SHORT))
    return longs, shorts, len(today)


def blocked_until(state: dict, now: datetime) -> datetime | None:
    raw = state.get("upload_blocked_until")
    until = common.parse_iso(raw if isinstance(raw, str) else None)
    return until if until and now < until else None


def gate(rows: list[dict], state: dict, now: datetime) -> str | None:
    if not common.publishing_started(now):
        return "publishing has not started"
    longs, shorts, total = counts(rows, now)
    log(f"{now.astimezone(common.IST).date()} IST: {longs}/{common.LONG_DAILY_CAP} long videos, "
        f"{shorts}/{common.SHORTS_DAILY_CAP} Shorts")
    if longs >= common.LONG_DAILY_CAP and shorts >= common.SHORTS_DAILY_CAP:
        return "daily caps reached"
    if total >= common.TOTAL_DAILY_CAP:
        return "daily total cap reached"
    if common.longs_are_paused(now=now) and shorts >= common.SHORTS_DAILY_CAP:
        return "long videos are paused and the Shorts cap is reached"
    until = blocked_until(state, now)
    if until:
        return f"YouTube uploads blocked until {common.format_utc_ist(until)}; backup schedule can resume later"
    return None


def last_upload(rows: list[dict], state: dict) -> datetime | None:
    candidates = []
    dt = common.parse_iso(state.get("last_posted_at"))
    if dt:
        candidates.append(dt)
    for row in reversed(rows):
        dt = common.parse_iso(row.get("posted_at") or "")
        if dt:
            candidates.append(dt)
            break
    return max(candidates) if candidates else None


def history(gh: GitHub, now: datetime) -> tuple[int, str | None]:
    """Consecutive publishing failures today, ignoring auxiliary and no-op runs."""
    failures = 0
    terminal = None
    day = now.astimezone(common.IST).date()
    runs = sorted(gh.recent(), key=lambda r: int(r["id"]), reverse=True)
    for run in runs:
        rid = int(run["id"])
        if rid >= gh.run_id:
            continue
        created = common.parse_iso(run.get("created_at"))
        if created and created.astimezone(common.IST).date() < day:
            break
        if run.get("display_title") in AUX_TITLES or run.get("status") != "completed":
            continue
        conclusion = run.get("conclusion")
        if conclusion == "cancelled":
            continue
        steps = {s.get("name"): s.get("conclusion") for s in gh.steps(rid)}
        if conclusion in FAILED:
            failures += 1
            if failures == 1:
                if steps.get(PERSIST_STEP) == "failure":
                    terminal = "previous run could not save published data"
                elif steps.get(STOP_STEP) == "success":
                    terminal = "previous run stopped because of a credential error"
            if failures >= MAX_FAILURES:
                break
        elif conclusion == "success" and steps.get(RUN_STEP) == "success":
            break
    return failures, terminal


def main() -> int:
    env = os.environ
    gh = GitHub(env["GITHUB_REPOSITORY"], int(env["GITHUB_RUN_ID"]))
    failed = env.get("CHAIN_FAILED") == "true"
    attempted = env.get("CHAIN_ATTEMPTED") == "true"

    if env.get("CHAIN_PERSIST") == "failure":
        log("Stopped: published data could not be saved to main")
        return 0

    marker = Path(env["CHAIN_STOP_FILE"]) if env.get("CHAIN_STOP_FILE") else None
    if marker and marker.exists():
        output("credential_stop", "true")
        log(f"Stopped: {marker.read_text(encoding='utf-8').strip()}; fix the credentials before restarting")
        return 0
    now = common.now_utc()
    rows, state = read_remote()
    reason = gate(rows, state, now)
    if reason:
        log(f"Stopped: {reason}")
        return 0

    # A successful publishing attempt resets the failure streak.
    if attempted and not failed:
        failures = 0
    else:
        previous, terminal = history(gh, now)
        failures = previous + (1 if failed else 0)
        if not attempted and not failed and terminal:
            log(f"Stopped: {terminal}")
            return 0
    if failures >= MAX_FAILURES:
        log(f"Stopped: {failures} failed runs in a row")
        return 0
    if failed:
        log(f"Failed runs in a row: {failures}/{MAX_FAILURES}; another attempt is allowed")

    before = Path(env["CHAIN_BEFORE_FILE"]) if env.get("CHAIN_BEFORE_FILE") else None
    uploaded = False
    if before and before.exists():
        old = list(csv.DictReader(io.StringIO(before.read_text(encoding="utf-8"))))
        key = lambda r: (r.get("video_url"), r.get("posted_at"))
        old_keys = {key(r) for r in old}
        uploaded = any(key(r) not in old_keys for r in rows)

    retry_at = now
    if failed or (attempted and not uploaded):
        retry_at = now + timedelta(minutes=common.MIN_GAP_MINUTES)
        log("This run did not complete a new upload; waiting 25 minutes before the next attempt")

    # The wait is bounded well below GitHub's six-hour job limit.
    slept = 0.0
    max_sleep = (2 * common.MIN_GAP_MINUTES + 5) * 60
    while True:
        now = common.now_utc()
        reason = gate(rows, state, now)
        if reason:
            log(f"Stopped: {reason}")
            return 0
        deadline = max(now, retry_at)
        last = last_upload(rows, state)
        if last:
            deadline = max(deadline, last + timedelta(minutes=common.MIN_GAP_MINUTES, seconds=BUFFER_SECONDS))
        ist = deadline.astimezone(common.IST)
        if ist.hour == 0 and ist.minute == 0 and not common.longs_are_paused(now=deadline):
            deadline = ist.replace(minute=1, second=5, microsecond=0)
        wait = math.ceil((deadline - now).total_seconds())
        if wait <= 0:
            break
        if slept + wait > max_sleep:
            log("Stopped: required wait is unexpectedly long; leaving restart to the backup schedule")
            return 0
        log(f"Waiting {wait} seconds until {deadline.astimezone(common.IST).strftime('%Y-%m-%d %H:%M:%S %Z')}")
        time.sleep(wait)
        slept += wait
        rows, state = read_remote()

    # If a render-only run is next, leave it a handoff marker so the chain continues.
    for attempt in range(3):
        others = gh.others_active()
        if others:
            ids = ", ".join(str(r["id"]) for r in others)
            render = [r for r in others if r.get("display_title") == RENDER_ONLY_TITLE]
            if render:
                output("handoff", "true")
            log(f"Not dispatching: another run is already queued or in progress ({ids})")
            return 0
        try:
            gh.dispatch()
            log("Dispatched the next run of shorts.yml on main")
            return 0
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or str(exc)).strip()
            if attempt == 2:
                raise
            log(f"Dispatch failed ({detail}); checking for another run before retrying")
            time.sleep(10)
    return 1


def handoff_exists(gh: GitHub) -> bool:
    runs = sorted(gh.recent(), key=lambda r: int(r["id"]), reverse=True)
    for run in runs:
        rid = int(run["id"])
        if rid >= gh.run_id or run.get("display_title") == KEY_CHECK_TITLE:
            continue
        if run.get("conclusion") == "cancelled":
            continue
        return any(step.get("name") == HANDOFF_STEP and step.get("conclusion") == "success"
                   for step in gh.steps(rid))
    return False


if __name__ == "__main__":
    try:
        if len(sys.argv) > 1 and sys.argv[1] == "--render-only":
            g = GitHub(os.environ["GITHUB_REPOSITORY"], int(os.environ["GITHUB_RUN_ID"]))
            if not handoff_exists(g):
                log("Render-only run; no publishing chain handed off to it")
                raise SystemExit(0)
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        print(f"::error::Could not start the next publishing run: {(exc.stderr or str(exc)).strip()}", file=sys.stderr)
        raise SystemExit(1)
