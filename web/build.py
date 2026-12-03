"""Build the static site into web/dist (or --out DIR).

  index.html     page.html with core.js and account.js inlined
  supabase.js    vendored supabase-js, only when accounts are configured

Accounts turn on when both environment variables are set at build time:
  SUPABASE_URL        e.g. https://abcd1234.supabase.co
  SUPABASE_ANON_KEY   the project's public anon key (safe to ship; access is enforced by RLS)
Optional:
  TURNGAP_REPO_URL    adds a "Source code and CLI" link to the footer
Without them the page is the plain in-browser tool, as before.
"""

import argparse
import json
import os
import shutil
from pathlib import Path

root = Path(__file__).parent
src = root / "src"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(root / "dist"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)

    page = (src / "page.html").read_text(encoding="utf-8")
    for marker in ("/*__CORE__*/", "/*__ACCOUNT__*/", "<!--__CONFIG__-->"):
        if marker not in page:
            raise SystemExit(f"placeholder {marker} missing from page.html")

    url, key = os.environ.get("SUPABASE_URL", "").strip(), os.environ.get("SUPABASE_ANON_KEY", "").strip()
    if bool(url) != bool(key):
        raise SystemExit("set both SUPABASE_URL and SUPABASE_ANON_KEY, or neither")
    cfg = {}
    if url:
        cfg.update(supabaseUrl=url.rstrip("/"), supabaseAnonKey=key)
    if os.environ.get("TURNGAP_REPO_URL"):
        cfg["repoUrl"] = os.environ["TURNGAP_REPO_URL"]
    head = ""
    if cfg:
        head = "<script>window.TG_CONFIG = " + json.dumps(cfg).replace("</", "<\\/") + ";</script>"
    if url:
        head += '\n<script src="supabase.js"></script>'
        shutil.copyfile(root / "vendor" / "supabase.js", out / "supabase.js")
    elif (out / "supabase.js").exists():
        (out / "supabase.js").unlink()

    page = (page.replace("/*__CORE__*/", (src / "core.js").read_text(encoding="utf-8"))
                .replace("/*__ACCOUNT__*/", (src / "account.js").read_text(encoding="utf-8"))
                .replace("<!--__CONFIG__-->", head))
    (out / "index.html").write_text(page, encoding="utf-8")

    for stale in ("privacy.html", "terms.html", "LICENSE.txt"):
        (out / stale).unlink(missing_ok=True)

    print(f"wrote {out}/index.html ({(out / 'index.html').stat().st_size // 1024} KB), accounts {'on' if url else 'off'}")


if __name__ == "__main__":
    main()
