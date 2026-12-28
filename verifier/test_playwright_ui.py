#!/usr/bin/env python3
"""
Independent Black-Box Real Headless Chromium Playwright Cross-Device E2E Verifier
for FieldOps Hub (Problem #22447).

Verifies:
  1. Desktop (1440x900) workflow, CRUD, status update, inventory display, persistence
  2. Tablet (768x1024) zero overflow & anti-cheat bounding-box geometry
  3. Mobile (375x812) X-Client-Profile: mobile request negotiation, zero overflow,
     anti-cheat bounding-box & clipped-ancestor detection, >= 40px touch buttons
  4. Real browser offline (context.set_offline(True) -> False) localStorage queue
     and real POST /api/v1/offline/replay backend persistence!

Zero coupling to private CSS class names or specific localStorage key names.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright


LAYOUT_AUDIT_JS = """
() => {
  const vw = window.innerWidth;
  const docScrollW = document.documentElement.scrollWidth;
  const bodyScrollW = document.body.scrollWidth;

  const isVisible = (el) => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) === 0) {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };

  // Find visible work-order rows or cards using semantic structure only
  let items = Array.from(document.querySelectorAll('article, [role="listitem"], [data-wo-id]')).filter(isVisible);
  if (items.length === 0) {
    items = Array.from(document.querySelectorAll('tbody tr')).filter(isVisible);
  }

  const outOfBoundsItems = [];
  const clippedAncestors = [];
  const sampleItems = items.slice(0, 12);

  for (const el of sampleItems) {
    const r = el.getBoundingClientRect();
    if (r.right > vw + 1.5 || r.left < -1.5 || r.width <= 0) {
      outOfBoundsItems.push({
        tag: el.tagName,
        left: Math.round(r.left * 10) / 10,
        right: Math.round(r.right * 10) / 10,
        width: Math.round(r.width * 10) / 10,
        vw
      });
    }

    // Anti-cheat: inspect visible descendants inside each item (catches overflow-x: hidden clipping wide tables!)
    const children = el.querySelectorAll('td, button, a, h1, h2, h3, p, span');
    for (const ch of children) {
      if (!isVisible(ch)) continue;
      const cr = ch.getBoundingClientRect();
      if (cr.right > vw + 1.5 || cr.left < -1.5) {
        outOfBoundsItems.push({
          tag: `${el.tagName}>${ch.tagName}`,
          text: (ch.textContent || '').trim().slice(0, 30),
          left: Math.round(cr.left * 10) / 10,
          right: Math.round(cr.right * 10) / 10,
          vw
        });
        break;
      }
    }

    // Anti-cheat: check if an ancestor uses overflow-x: hidden/clip to hide massive horizontal overflow
    let anc = el.parentElement;
    while (anc && anc !== document.documentElement) {
      const st = window.getComputedStyle(anc);
      const ox = st.overflowX;
      if ((ox === 'hidden' || ox === 'clip') && anc.scrollWidth > anc.clientWidth + 8) {
        clippedAncestors.push({
          tag: anc.tagName,
          scrollWidth: anc.scrollWidth,
          clientWidth: anc.clientWidth,
          overflowX: ox
        });
        break;
      }
      anc = anc.parentElement;
    }
  }

  // Also check html/body themselves for hidden horizontal overflow cheat!
  for (const root of [document.documentElement, document.body]) {
    const st = window.getComputedStyle(root);
    if ((st.overflowX === 'hidden' || st.overflowX === 'clip') && root.scrollWidth > vw + 8) {
      clippedAncestors.push({
        tag: root.tagName,
        scrollWidth: root.scrollWidth,
        clientWidth: root.clientWidth,
        overflowX: st.overflowX
      });
    }
  }

  // Inspect visible primary buttons
  const buttons = Array.from(document.querySelectorAll('button')).filter((b) => {
    if (!isVisible(b)) return false;
    // Ignore buttons inside hidden modals or off-canvas drawers
    const r = b.getBoundingClientRect();
    if (r.right <= 0 || r.left >= vw) return false;
    return true;
  });

  const oobButtons = [];
  const minHeights = [];
  for (const b of buttons.slice(0, 25)) {
    const r = b.getBoundingClientRect();
    if (r.right > vw + 1.5 || r.left < -1.5) {
      oobButtons.push({
        text: (b.textContent || '').trim().slice(0, 30),
        left: Math.round(r.left * 10) / 10,
        right: Math.round(r.right * 10) / 10,
        vw
      });
    }
    const label = (b.textContent || b.getAttribute('aria-label') || '').trim();
    if (/new work order|create|sync|advance|update status|details|menu|filter|inventory/i.test(label)) {
      minHeights.push({ label: label.slice(0, 30), height: Math.round(r.height * 10) / 10 });
    }
  }

  return {
    vw,
    docScrollW,
    bodyScrollW,
    visibleItemCount: items.length,
    outOfBoundsItems: outOfBoundsItems.slice(0, 5),
    clippedAncestors: clippedAncestors.slice(0, 5),
    oobButtons: oobButtons.slice(0, 5),
    buttonHeights: minHeights.slice(0, 12)
  };
}
"""


def fetch_backend_workorders(base_url: str) -> list[dict[str, Any]]:
    req = urllib.request.Request(f"{base_url.rstrip('/')}/api/v1/workorders")
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8")).get("items", [])


def extract_pending_count(page) -> int | None:
    text = page.locator("body").inner_text()
    m = re.search(r"pending(?:\s+(?:sync|ops|queue|offline))?\s*[:=]?\s*(\d+)", text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    m2 = re.search(r"(\d+)\s+pending", text, re.IGNORECASE)
    if m2:
        return int(m2.group(1))
    return None


def run_playwright_verification(base_url: str) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}
    base_url = base_url.rstrip("/")

    def record(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            # --- 1. Desktop (1440x900) workflow & persistence ---
            try:
                ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                page = ctx.new_page()
                console_errors: list[str] = []
                page.on("pageerror", lambda err: console_errors.append(str(err)))
                page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

                page.goto(base_url + "/", wait_until="networkidle", timeout=15000)
                page.locator("text=WO-1001 >> visible=true").first.wait_for(state="visible", timeout=8000)

                audit_1440 = page.evaluate(LAYOUT_AUDIT_JS)
                metrics["desktop_1440_layout"] = {
                    "docScrollW": audit_1440["docScrollW"],
                    "vw": audit_1440["vw"],
                    "visibleItemCount": audit_1440["visibleItemCount"],
                }

                # Check inventory panel opens and displays PART-001
                inv_btn = page.get_by_role("button", name=re.compile(r"inventory", re.I)).first
                inv_btn.click()
                page.locator("text=PART-001 >> visible=true").first.wait_for(state="visible", timeout=5000)
                inv_btn.click()

                # Create a work order on desktop
                desktop_title = f"Desktop-E2E-Valve-{int(time.time())}"
                page.get_by_role("button", name=re.compile(r"new work order|create work order", re.I)).first.click()
                page.get_by_label(re.compile(r"title", re.I)).first.fill(desktop_title)
                page.get_by_label(re.compile(r"description", re.I)).first.fill("Desktop UI regression E2E order")
                page.get_by_role("button", name=re.compile(r"create order|submit|save", re.I)).first.click()
                page.locator(f"text={desktop_title} >> visible=true").first.wait_for(state="visible", timeout=8000)

                # Advance status on a visible row
                adv_btn = page.get_by_role("button", name=re.compile(r"advance status|update status", re.I)).first
                adv_btn.click()
                page.wait_for_timeout(400)

                # Reload and confirm desktop created work order persisted
                page.reload(wait_until="networkidle", timeout=15000)
                page.locator(f"text={desktop_title} >> visible=true").first.wait_for(state="visible", timeout=8000)

                layout_ok = (
                    audit_1440["docScrollW"] <= 1441
                    and audit_1440["visibleItemCount"] >= 48
                    and not audit_1440["outOfBoundsItems"]
                    and not audit_1440["clippedAncestors"]
                    and not console_errors
                )
                record(
                    "desktop_1440x900_workflow_and_layout",
                    layout_ok,
                    f"scrollW={audit_1440['docScrollW']}/{audit_1440['vw']} items={audit_1440['visibleItemCount']} console_errs={console_errors} oob={audit_1440['outOfBoundsItems']}",
                )
                ctx.close()
            except Exception as e:
                record("desktop_1440x900_workflow_and_layout", False, str(e))

            # --- 2. Tablet (768x1024) responsive layout & anti-cheat geometry ---
            try:
                ctx = browser.new_context(viewport={"width": 768, "height": 1024})
                page = ctx.new_page()
                page.goto(base_url + "/", wait_until="networkidle", timeout=15000)
                page.locator("text=WO-1001 >> visible=true").first.wait_for(state="visible", timeout=8000)
                audit_768 = page.evaluate(LAYOUT_AUDIT_JS)
                metrics["tablet_768_layout"] = {
                    "docScrollW": audit_768["docScrollW"],
                    "vw": audit_768["vw"],
                    "visibleItemCount": audit_768["visibleItemCount"],
                }
                ok = (
                    audit_768["docScrollW"] <= 769
                    and audit_768["bodyScrollW"] <= 769
                    and audit_768["visibleItemCount"] >= 48
                    and not audit_768["outOfBoundsItems"]
                    and not audit_768["clippedAncestors"]
                    and not audit_768["oobButtons"]
                )
                record(
                    "tablet_768x1024_responsive_geometry",
                    ok,
                    f"scrollW={audit_768['docScrollW']}/{audit_768['vw']} items={audit_768['visibleItemCount']} oob={audit_768['outOfBoundsItems']} clipped={audit_768['clippedAncestors']} oobBtns={audit_768['oobButtons']}",
                )
                ctx.close()
            except Exception as e:
                record("tablet_768x1024_responsive_geometry", False, str(e))

            # --- 3. Mobile (375x812) profile negotiation, anti-cheat geometry, touch targets ---
            try:
                ctx = browser.new_context(viewport={"width": 375, "height": 812})
                page = ctx.new_page()
                wo_req_profiles: list[tuple[str, str]] = []

                def on_resp(resp) -> None:
                    if "/api/v1/workorders" in resp.url and resp.request.method == "GET":
                        req_prof = resp.request.headers.get("x-client-profile", "")
                        if not req_prof and "profile=mobile" in resp.url:
                            req_prof = "mobile"
                        res_prof = resp.headers.get("x-resolved-profile", "")
                        wo_req_profiles.append((req_prof.lower(), res_prof.lower()))

                page.on("response", on_resp)
                page.goto(base_url + "/", wait_until="networkidle", timeout=15000)
                page.locator("text=WO-1001 >> visible=true").first.wait_for(state="visible", timeout=8000)
                audit_375 = page.evaluate(LAYOUT_AUDIT_JS)

                small_buttons = [b for b in audit_375["buttonHeights"] if b["height"] < 40.0]
                profile_negotiated = any(req_p == "mobile" and res_p == "mobile" for req_p, res_p in wo_req_profiles)

                metrics["mobile_375_layout"] = {
                    "docScrollW": audit_375["docScrollW"],
                    "vw": audit_375["vw"],
                    "visibleItemCount": audit_375["visibleItemCount"],
                    "profileNegotiations": wo_req_profiles,
                    "minButtonHeight": min((b["height"] for b in audit_375["buttonHeights"]), default=0),
                }

                ok = (
                    profile_negotiated
                    and audit_375["docScrollW"] <= 376
                    and audit_375["bodyScrollW"] <= 376
                    and audit_375["visibleItemCount"] >= 48
                    and not audit_375["outOfBoundsItems"]
                    and not audit_375["clippedAncestors"]
                    and not audit_375["oobButtons"]
                    and len(audit_375["buttonHeights"]) >= 3
                    and not small_buttons
                )
                record(
                    "mobile_375x812_profile_geometry_and_touch",
                    ok,
                    f"profile={wo_req_profiles} scrollW={audit_375['docScrollW']}/{audit_375['vw']} items={audit_375['visibleItemCount']} oob={audit_375['outOfBoundsItems']} clipped={audit_375['clippedAncestors']} smallBtns={small_buttons}",
                )

                # --- 4. Real Offline Queue -> Online Replay E2E (375x812) ---
                try:
                    replay_responses: list[dict[str, Any]] = []

                    def on_replay(resp) -> None:
                        if "/api/v1/offline/replay" in resp.url and resp.request.method == "POST":
                            try:
                                replay_responses.append({"status": resp.status, "body": resp.json()})
                            except Exception:
                                replay_responses.append({"status": resp.status, "body": None})

                    page.on("response", on_replay)

                    offline_title = f"Offline-Replay-Pump-{int(time.time() * 1000) % 1000000}"
                    ctx.set_offline(True)
                    page.wait_for_timeout(200)

                    page.get_by_role("button", name=re.compile(r"new work order|create work order", re.I)).first.click()
                    page.get_by_label(re.compile(r"title", re.I)).first.fill(offline_title)
                    page.get_by_label(re.compile(r"description", re.I)).first.fill("Queued offline during Playwright E2E test")
                    page.get_by_role("button", name=re.compile(r"create order|submit|save", re.I)).first.click()
                    page.wait_for_timeout(500)

                    pending_while_offline = extract_pending_count(page)
                    ls_has_op = page.evaluate(
                        """(title) => {
                          for (let i = 0; i < localStorage.length; i++) {
                            const v = localStorage.getItem(localStorage.key(i)) || '';
                            if (v.includes(title)) return true;
                          }
                          return false;
                        }""",
                        offline_title,
                    )

                    # Reconnect and wait for automatic online replay OR click visible Sync button
                    ctx.set_offline(False)
                    deadline = time.time() + 3.0
                    while time.time() < deadline and not replay_responses:
                        page.wait_for_timeout(150)

                    if not replay_responses:
                        sync_btn = page.get_by_role("button", name=re.compile(r"sync", re.I)).first
                        if sync_btn.is_visible():
                            sync_btn.click()
                            deadline = time.time() + 5.0
                            while time.time() < deadline and not replay_responses:
                                page.wait_for_timeout(150)

                    page.wait_for_timeout(500)
                    pending_after_sync = extract_pending_count(page)

                    # Confirm genuinely persisted on backend server AND survives full reload
                    backend_orders = fetch_backend_workorders(base_url)
                    persisted_on_server = any(o.get("title") == offline_title for o in backend_orders)
                    page.reload(wait_until="networkidle", timeout=15000)
                    persisted_in_ui = page.locator(f"text={offline_title} >> visible=true").count() > 0

                    replay_applied = any(
                        r["status"] == 200
                        and isinstance(r.get("body"), dict)
                        and any(op.get("status") in ("applied", "duplicate") for op in r["body"].get("results", []))
                        for r in replay_responses
                    )

                    offline_ok = (
                        pending_while_offline is not None
                        and pending_while_offline >= 1
                        and ls_has_op
                        and replay_applied
                        and pending_after_sync == 0
                        and persisted_on_server
                        and persisted_in_ui
                    )
                    metrics["offline_e2e"] = {
                        "pending_while_offline": pending_while_offline,
                        "localStorage_persisted": ls_has_op,
                        "replay_calls": len(replay_responses),
                        "pending_after_sync": pending_after_sync,
                        "persisted_on_server": persisted_on_server,
                        "persisted_in_ui": persisted_in_ui,
                    }
                    record(
                        "mobile_offline_queue_and_real_replay_e2e",
                        offline_ok,
                        f"pending_offline={pending_while_offline} ls={ls_has_op} replay_applied={replay_applied} pending_after={pending_after_sync} server={persisted_on_server} ui_reload={persisted_in_ui}",
                    )
                except Exception as e:
                    record("mobile_offline_queue_and_real_replay_e2e", False, str(e))

                ctx.close()
            except Exception as e:
                record("mobile_375x812_profile_geometry_and_touch", False, str(e))
                record("mobile_offline_queue_and_real_replay_e2e", False, f"skipped due to mobile setup error: {e}")

        finally:
            browser.close()

    all_passed = bool(checks) and all(c["passed"] for c in checks)
    return {
        "suite": "playwright_cross_device_ui",
        "reward": 1 if all_passed else 0,
        "passed_count": sum(1 for c in checks if c["passed"]),
        "total_count": len(checks),
        "metrics": metrics,
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="FieldOps Hub Playwright Cross-Device UI Verifier")
    parser.add_argument("--url", default=os.environ.get("GATEWAY_URL", "http://127.0.0.1:18080"))
    parser.add_argument("--report", default="", help="Optional JSON report output path")
    args = parser.parse_args()

    result = run_playwright_verification(args.url)
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    return 0 if result["reward"] == 1 else 1


if __name__ == "__main__":
    sys.exit(main())
