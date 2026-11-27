#!/usr/bin/env python3
"""Diagnose duck.ai access end to end: egress IP, /status, challenge, chat.

Usage: python scripts/diag.py [--model gpt-5.4-mini] [--proxy http://127.0.0.1:10809]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.async_api import async_playwright

from duckai_web2api.config import Config

JS_DIAG = r"""
async (opts) => {
  const out = {steps: []};
  const step = (name, value) => out.steps.push([name, value]);

  // egress IP as seen from the page origin
  try {
    const ip = await (await fetch('https://api.ipify.org?format=json')).json();
    step('ip', ip.ip);
  } catch (e) { step('ip', 'n/a: ' + e); }
  try {
    const geo = await (await fetch('https://ipinfo.io/json')).json();
    step('geo', [geo.country, geo.org, geo.city].join(' / '));
  } catch (e) { step('geo', 'n/a'); }

  // 1. status + challenge
  const st = await fetch('/duckchat/v1/status', {headers: {'x-vqd-accept': '1'}, cache: 'no-store'});
  const b64 = st.headers.get('x-vqd-hash-1');
  step('status', st.status + (b64 ? ' hash=' + b64.length : ' no-hash'));
  if (!b64) return out;
  let hash;
  try {
    hash = btoa(JSON.stringify(await eval(atob(b64))));
    step('solve', 'ok');
  } catch (e) { step('solve', 'fail ' + e); return out; }

  // 2. chat with the exact body shape the web app uses
  const kp = await crypto.subtle.generateKey(
    {name: 'RSA-OAEP', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256'},
    true, ['encrypt', 'decrypt']);
  const jwk = await crypto.subtle.exportKey('jwk', kp.publicKey);

  const body = {
    model: opts.model,
    messages: [{role: 'user', content: [{type: 'text', text: 'Reply with exactly: PONG'}]}],
    canUseTools: opts.canUseTools,
    reasoningEffort: 'none',
    canUseApproxLocation: null,
    canDelegateImageGeneration: null,
    replySuggestionsVersion: 1,
    canShowGreeting: false,
    durableStream: {messageId: crypto.randomUUID(), conversationId: crypto.randomUUID(), publicKey: jwk}
  };

  const headers = {
    'content-type': 'application/json',
    'accept': 'text/event-stream',
    'x-vqd-hash-1': hash,
    'x-fe-version': '4',
    'x-duckai-continuation': 'resubmit-context',
    'x-duckai-response-id': crypto.randomUUID(),
    'x-duckai-consent-purposes': opts.withSignals ? 'user-location,image-generation,web-search' : '',
    'x-duckai-tool-approval': opts.withSignals ? 'web-search' : ''
  };
  if (!opts.withSignals) { delete headers['x-duckai-consent-purposes']; delete headers['x-duckai-tool-approval']; }

  const resp = await fetch('/duckchat/v1/chat', {method: 'POST', headers, body: JSON.stringify(body)});
  step('chat-http', resp.status + ' ' + resp.headers.get('content-type'));
  const text = await resp.text();
  step('chat-body', text.slice(0, 400));
  out.ok = resp.status === 200;
  return out;
}
"""


async def run(model: str, proxy: str, can_use_tools: bool, with_signals: bool, headless: bool = True) -> dict:
    async with async_playwright() as p:
        launch = {"headless": headless, "args": ["--no-sandbox"], "channel": "msedge"}
        if proxy:
            launch["proxy"] = {"server": proxy}
        browser = await p.chromium.launch(**launch)
        context = await browser.new_context(locale="en-US")
        page = await context.new_page()
        await page.goto("https://duck.ai/chat", wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(3000)
        try:
            await page.click("text=Continue", timeout=3000)
            await page.wait_for_timeout(1000)
        except Exception:
            pass
        try:
            return await page.evaluate(JS_DIAG, {
                "model": model, "canUseTools": can_use_tools, "withSignals": with_signals,
            })
        finally:
            await browser.close()


def main() -> int:
    cfg = Config.load()
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="gpt-5.4-mini")
    ap.add_argument("--proxy", default=cfg.proxy)
    ap.add_argument("--tools", action="store_true")
    ap.add_argument("--signals", action="store_true")
    ap.add_argument("--show", action="store_true", help="show the browser window (headful)")
    args = ap.parse_args()

    print(f"proxy: {args.proxy or '(direct)'} | model: {args.model} | "
          f"canUseTools={args.tools} | extra-signals={args.signals} | headless={not args.show}\n")
    result = asyncio.run(run(args.model, args.proxy, args.tools, args.signals, headless=not args.show))
    for name, value in result.get("steps", []):
        print(f"  {name:12} {value}")
    print("\nverdict:", "CHAT OK" if result.get("ok") else "CHAT FAILED")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
