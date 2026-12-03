"""Chromium launch helpers for Claude's macOS sandbox.

Seatbelt denies the Mach registration multi-process Chromium needs at start
(`bootstrap_check_in ... Permission denied (1100)`). `--single-process` starts
and renders, with one limit: a second BrowserContext kills the browser. So
inside the sandbox (SANDBOX_RUNTIME is set) pages share one context.
Outside it, behaviour is unchanged.
"""
from __future__ import annotations

import os

IN_SANDBOX = bool(os.environ.get("SANDBOX_RUNTIME"))


def launch(playwright, **kwargs):
    if IN_SANDBOX:
        kwargs["args"] = [*kwargs.get("args", []), "--single-process", "--no-zygote"]
    return playwright.chromium.launch(**kwargs)


def new_page(browser, **kwargs):
    """A page in its own context, or in the one shared context when sandboxed."""
    if not IN_SANDBOX:
        return browser.new_page(**kwargs)
    ctx = getattr(browser, "_shared_context", None)
    if ctx is None:
        ctx = browser._shared_context = browser.new_context()
    page = ctx.new_page()
    if "viewport" in kwargs:
        page.set_viewport_size(kwargs["viewport"])
    return page
