"""End-to-end test of accounts, saved reports and the admin console with the real supabase-js.

Needs dev/serve.sh running (fresh database, admin@turngap.test as admin) and Playwright + Chromium.
  python web/test/accounts_e2e.py [--shots DIR]
"""

import json
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from turngap.synth import make_call, write_wav  # noqa: E402

BASE = "http://127.0.0.1:54321/"
SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
tmp = Path(tempfile.mkdtemp())
WAV = tmp / "support-line.wav"
NASTY = tmp / '<img src=x onerror="window.__xss=1">.wav'
call = make_call([700, 1300, 950], seed=3)
write_wav(WAV, call.stereo, call.sample_rate)
write_wav(NASTY, call.stereo, call.sample_rate)


def mail(to, kind):
    box = json.load(urllib.request.urlopen(BASE + "dev/mail"))
    return [m for m in box if m["to"] == to and m["type"] == kind][-1]["link"]


def shot(page, name):
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def signup_and_confirm(page, email, pw):
    page.get_by_role("button", name="Sign in").first.click()
    page.locator("#authTabs [data-tab=signup]").click()
    page.fill("#authEmail", email)
    page.fill("#authPw", pw)
    page.click("#authSubmit")
    expect(page.locator("#authTitle")).to_have_text("Check your email")
    page.goto(mail(email, "signup"))
    expect(page.locator("#userEmail")).to_have_text(email)


def sign_in(page, email, pw):
    page.click("#signInBtn")
    page.fill("#authEmail", email)
    page.fill("#authPw", pw)
    page.click("#authSubmit")


def sign_out(page):
    page.click("#menu summary")
    page.click("#signOutBtn")
    expect(page.locator("#signInBtn")).to_be_visible()


errors = []
with sync_playwright() as p:
    browser = p.chromium.launch()
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE)

    # Guest: tool works, sample can't be saved, a real file asks to sign in.
    expect(page.locator("#signInBtn")).to_be_visible()
    expect(page.locator("#saveNote")).to_contain_text("sample call can't be saved")
    page.click("#sample")
    page.set_input_files("#file", str(WAV))
    expect(page.locator("#repFile")).to_contain_text("support-line.wav")
    page.click("#saveBtn")
    expect(page.locator("#authDlg")).to_be_visible()
    expect(page.locator("#authMsg")).to_contain_text("Sign in or create an account")
    page.fill("#authEmail", "alice@example.com"); page.fill("#authPw", "wrongpass1"); page.click("#authSubmit")
    expect(page.locator("#authMsg")).to_contain_text("don't match an account")
    shot(page, "01-sign-in-dialog")
    page.locator("#authDlg [data-close]").click()

    # Sign up, confirm by email link, save, open, delete.
    signup_and_confirm(page, "alice@example.com", "alicepass1")
    expect(page.locator("#status")).to_contain_text("Email confirmed")
    expect(page.locator("#saved")).to_be_visible()
    expect(page.locator("#savedTable")).to_contain_text("No saved reports yet")
    page.set_input_files("#file", str(WAV))
    page.click("#saveBtn")
    expect(page.locator("#saveBtn")).to_have_text("Saved")
    expect(page.locator("#savedTable tbody tr")).to_have_count(1)
    page.set_input_files("#file", str(NASTY))
    page.click("#saveBtn")
    expect(page.locator("#savedTable tbody tr")).to_have_count(2)
    page.click("#sample")
    page.locator("#savedTable [data-open]").last.click()
    expect(page.locator("#repNo")).to_have_text("Saved report")
    expect(page.locator("#repFile")).to_contain_text("support-line.wav")
    expect(page.locator("#turns tbody tr")).to_have_count(3)
    shot(page, "02-signed-in-saved-reports")
    page.locator("#savedTable [data-del]").last.click()
    page.click("#confirmOk")
    expect(page.locator("#savedTable tbody tr")).to_have_count(1)

    # Reload keeps the session.
    page.reload()
    expect(page.locator("#userEmail")).to_have_text("alice@example.com")
    sign_out(page)

    # Password reset by email link.
    page.click("#signInBtn")
    page.click("#authLinks [data-panel=forgot]")
    page.fill("#authEmail", "alice@example.com")
    page.click("#authSubmit")
    expect(page.locator("#authLead")).to_contain_text("reset link is on its way")
    page.goto(mail("alice@example.com", "recovery"))
    expect(page.locator("#authTitle")).to_have_text("Set a new password")
    page.fill("#authPw", "newpass123"); page.fill("#authPw2", "newpass12")
    page.click("#authSubmit")
    expect(page.locator("#authMsg")).to_contain_text("don't match")
    page.fill("#authPw2", "newpass123")
    page.click("#authSubmit")
    expect(page.locator("#status")).to_contain_text("Password updated")
    sign_out(page)
    sign_in(page, "alice@example.com", "newpass123")
    expect(page.locator("#userEmail")).to_have_text("alice@example.com")
    expect(page.locator("#viewBtn")).to_be_hidden()
    expect(page.locator("#admin")).to_be_hidden()
    sign_out(page)

    # Admin: same form, the console replaces the tool, URL unchanged.
    signup_and_confirm(page, "admin@turngap.test", "adminpass1")
    expect(page.locator("#admin")).to_be_visible()
    expect(page.locator("#top")).to_be_hidden()
    assert urllib.parse.urlparse(page.url).path == "/", page.url
    expect(page.locator("#readout")).to_contain_text("Calls measured")
    expect(page.locator("#usersTable")).to_contain_text("alice@example.com")
    expect(page.locator("#recentTable")).to_contain_text('<img src=x onerror="window.__xss=1">.wav')
    assert page.locator("#admin img").count() == 0 and page.evaluate("window.__xss") is None, "file name rendered as HTML"
    page.wait_for_timeout(300)
    shot(page, "03-admin-console")
    row = page.locator("#usersTable tr", has_text="alice@example.com")
    row.get_by_role("button", name="Disable").click()
    page.click("#confirmOk")
    expect(page.locator("#usersTable tr", has_text="alice@example.com")).to_contain_text("Disabled")
    page.fill("#userSearch", "nobody")
    expect(page.locator("#usersTable")).to_contain_text("No accounts match")
    page.fill("#userSearch", "")
    expect(page.locator("#usersTable")).to_contain_text("alice@example.com")
    page.locator("input[name=period][value='7']").check(force=True)
    expect(page.locator("#adminLead")).to_contain_text("last 7 days")
    page.click("#viewBtn")
    expect(page.locator("#top")).to_be_visible()
    page.click("#viewBtn")
    expect(page.locator("#admin")).to_be_visible()
    page.reload()
    expect(page.locator("#admin")).to_be_visible()

    # Phone and dark views of the console.
    mobile = browser.new_context(viewport={"width": 390, "height": 844}, color_scheme="dark", storage_state=ctx.storage_state())
    m = mobile.new_page(); m.on("pageerror", lambda e: errors.append(str(e)))
    m.goto(BASE)
    expect(m.locator("#admin")).to_be_visible()
    expect(m.locator("#readout")).to_contain_text("Accounts")
    m.wait_for_timeout(300)
    shot(m, "04-admin-phone-dark")
    overflow = m.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 0, f"phone admin view overflows by {overflow}px"
    mobile.close()

    # Disabled user is refused.
    sign_out(page)
    sign_in(page, "alice@example.com", "newpass123")
    expect(page.locator("#authMsg")).to_contain_text("disabled")
    page.locator("#authDlg [data-close]").click()

    # Admin deletes alice.
    sign_in(page, "admin@turngap.test", "adminpass1")
    expect(page.locator("#admin")).to_be_visible()
    page.locator("#usersTable tr", has_text="alice@example.com").get_by_role("button", name="Delete").click()
    page.click("#confirmOk")
    expect(page.locator("#usersTable")).not_to_contain_text("alice@example.com")
    expect(page.locator("#usersCount")).to_have_text("1–1 of 1 account")

    # Footer.
    page.click("#viewBtn")
    expect(page.locator(".foot-base")).to_contain_text("All rights reserved")
    shot(page, "05-footer")
    expect(page.locator(".foot")).not_to_contain_text("Privacy")

    browser.close()

assert not errors, errors
print("accounts e2e: all flows passed")
