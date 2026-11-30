"""The texts of the admin notices: a failed step (the alert), and the scrubbing every error text
and log line goes through before it leaves the job.

The texts are plain and channel-neutral; `router.py` sends them to the `admin` audience. The
module that decides which alerts exist, and when, is the alerts of `orchestration`.
"""

from __future__ import annotations

import os
import re

MAX_ALERT_ERROR = 600

# the shape of a Telegram bot token: it sits inside every Bot API request URL
TOKEN_PATTERN = re.compile(r"\d{6,}:[A-Za-z0-9_-]{20,}")


def scrub(text: str, token: str | None = None) -> str:
    """Remove the bot token (or anything shaped like one) from a text."""
    if token:
        text = text.replace(token, "<token>")
    return TOKEN_PATTERN.sub("<token>", text)


def logs_url(project: str | None = None, region: str | None = None, env: dict | None = None) -> str:
    """A link to the logs of the running Cloud Run execution (or of the job, when unknown)."""
    env = os.environ if env is None else env
    project = project or env.get("GCP_PROJECT") or "hari-lari"
    region = region or env.get("REGION") or "asia-southeast2"
    base = "https://console.cloud.google.com/run/jobs"
    execution = env.get("CLOUD_RUN_EXECUTION")
    if execution:
        return f"{base}/executions/details/{region}/{execution}/logs?project={project}"
    job = env.get("CLOUD_RUN_JOB") or "hari-lari-weekly"
    return f"{base}/details/{region}/{job}/logs?project={project}"


def format_alert(
    step: str,
    error: BaseException | str,
    link: str | None = None,
    subject: str = "weekly report",
    note: str | None = None,
) -> str:
    message = scrub(str(error) or type(error).__name__)
    if len(message) > MAX_ALERT_ERROR:
        message = message[: MAX_ALERT_ERROR - 1].rstrip() + "…"
    kind = f"{type(error).__name__}: " if isinstance(error, BaseException) else ""
    lines = [f"⚠️ Hari Lari {subject} failed at step: {step}", "", f"{kind}{message}"]
    if note:
        lines += ["", note]
    if link:
        lines += ["", f"Logs: {link}"]
    return "\n".join(lines)
