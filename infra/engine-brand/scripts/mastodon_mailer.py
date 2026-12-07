"""Rewrite copies of the feed engine's (Mastodon) e-mail views: no engine logo, no engine name, no links to the engine's
own apps, no fediverse marketing. Usage: mastodon_mailer.py layout|welcome_html|welcome_text < upstream > copy.
Fails loudly if the upstream view changed, so an engine upgrade cannot silently keep a stale override."""
from __future__ import annotations

import re
import sys

RULES = {
    # app/views/layouts/mailer.html.haml
    "layout": [
        (r"^(\s*)%title Mastodon$", r"\1%title= Setting.site_title"),
        # header logo image -> the site title as plain text
        (r"^(\s*)= link_to root_url, class: 'email-header-logo-a' do\n\s*= image_tag frontend_asset_url\('images/mailer-new/common/logo-header\.png'\), alt: 'Mastodon'[^\n]*$",
         r"\1= link_to Setting.site_title, root_url, class: 'email-header-logo-a', style: 'color: #ffffff; font-size: 28px; font-weight: 700; text-decoration: none;'"),
        # footer logo image -> the site title as plain text
        (r"^(\s*)= link_to root_url, class: 'email-footer-logo-a' do\n\s*= image_tag frontend_asset_url\('images/mailer-new/common/logo-footer\.png'\), alt: 'Mastodon'[^\n]*$",
         r"\1= link_to Setting.site_title, root_url, class: 'email-footer-logo-a'"),
    ],
    # app/views/user_mailer/welcome.html.haml: drop the "get the engine's apps" step and the fediverse feature tour
    "welcome_html": [
        (r"^\s*= render 'application/mailer/checklist', key: 'apps'[^\n]*\n", ""),
        (r"^\.email-extra-wave\n(?:.*\n?)*\Z", ""),
    ],
    # app/views/user_mailer/welcome.text.erb: same two parts
    "welcome_text": [
        (r"^4\. <%= t\('user_mailer\.welcome\.apps_title'\) %>\n(?:   .*\n)+\n", ""),
        (r"^---\n\n<%= t\('user_mailer\.welcome\.feature_control_title'\) %>\n(?:.*\n?)*\Z", ""),
    ],
}

kind = sys.argv[1]
src = sys.stdin.read()
for pat, rep in RULES[kind]:
    src, n = re.subn(pat, rep, src, flags=re.M)
    if n != 1:
        sys.exit(f"mastodon_mailer.py {kind}: pattern not found (engine view changed?): {pat[:70]}")
if re.search(r"\bMastodon\b|app_store_url|feature_control", src):
    sys.exit(f"mastodon_mailer.py {kind}: the view still names the engine or links its apps")
sys.stdout.write(src)
