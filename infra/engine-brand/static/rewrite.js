/* Agora engine-brand text rewrite. Injected by the edge proxy (never part of the engines) into the chat engine (Zulip)
 * and the feed engine (Mastodon) pages: <script src="/agora-engine/rewrite.js" data-engine="chat|feed" defer>.
 * It replaces the engine's product name with "Agora" in interface text the engines compile into their JavaScript
 * bundles (no setting reaches those strings): text nodes, document.title and the alt/title/aria-label/placeholder/
 * tooltip attributes. Members' own content (messages, posts, bios, names, anything being typed) is never touched.
 * Plain DOM, no dependencies, safe to load twice. See infra/engine-brand/README.md. */
(function () {
  "use strict";
  if (window.__agoraEngineBrand) return;
  window.__agoraEngineBrand = true;
  var me = document.currentScript;
  var engine = (me && me.getAttribute("data-engine")) || (/^chat\./.test(location.hostname) ? "chat" : "feed");
  var CONF = {
    chat: {
      // "Zulip", "ZULIP", "Zulip Cloud", "Zulip Server"; never inside a host name (zulip.com) or a path.
      name: /\b(?:Zulip|ZULIP)(?: Cloud)?\b(?![.\-/]\w)/g,
      lone: /^\s*zulip\s*$/i, // e.g. the notification sound called "zulip"
      skip: ".message_content, .rendered_markdown, .sender_name, .user-name, .full_name, .compose_table, " +
        ".message_edit, textarea, pre, code, [contenteditable='true'], .user_full_name, .view_user_profile, " +
        ".user-profile-name, .stream-name, .channel-name, .topic-name, .narrow_description, .stream-description",
    },
    feed: {
      name: /\bMastodon\b(?![.\-/]\w)/g,
      lone: /^\s*mastodon\s*$/i,
      skip: ".status__content, .reply-indicator__content, .account__header__content, .account__header__fields, " +
        ".account-bio, .display-name, .display-name__html, .account__display-name, .notification__display-name, " +
        ".detailed-status__display-name, .autosuggest-textarea, textarea, pre, code, " +
        "[contenteditable='true'], .announcements__item__content, .hashtag-header",
    },
  }[engine];
  if (!CONF) return;
  var ATTRS = ["alt", "title", "aria-label", "placeholder", "data-tippy-content", "data-original-title"];
  var BRAND = "Agora";

  function fix(s) {
    if (!s) return s;
    if (CONF.lone.test(s)) return s.replace(/\S+/, BRAND);
    CONF.name.lastIndex = 0;
    return CONF.name.test(s) ? s.replace(CONF.name, BRAND) : s;
  }
  function skipped(el) {
    return !!(el && el.closest && el.closest(CONF.skip));
  }
  function text(node) {
    var v = node.nodeValue;
    var f = fix(v);
    if (f !== v && !skipped(node.parentElement)) node.nodeValue = f;
  }
  // Links to the engine's help center (e.g. in Welcome Bot messages) carry the URL as their tooltip; the edge sends
  // those URLs to Agora's help page, so the tooltip says that instead of showing the engine's name in the path.
  var HELP_URL = new RegExp("^" + location.origin.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "/help/");
  function attrs(el) {
    var t = el.getAttribute("title");
    if (t && HELP_URL.test(t) && /zulip|mastodon/i.test(t)) el.setAttribute("title", BRAND + " help");
    if (skipped(el)) return;
    for (var i = 0; i < ATTRS.length; i++) {
      var v = el.getAttribute(ATTRS[i]);
      if (v) {
        var f = fix(v);
        if (f !== v) el.setAttribute(ATTRS[i], f);
      }
    }
    if (el.tagName === "INPUT" && /^(submit|button)$/i.test(el.type) && el.value) {
      var nv = fix(el.value);
      if (nv !== el.value) el.value = nv;
    }
  }
  function walk(root) {
    if (root.nodeType === 3) return text(root);
    if (root.nodeType !== 1 && root.nodeType !== 9 && root.nodeType !== 11) return;
    if (root.nodeType === 1) attrs(root);  // attrs() and text() check the members'-content exclusions themselves
    var all = root.querySelectorAll ? root.querySelectorAll("[alt],[title],[aria-label],[placeholder],[data-tippy-content],input[type=submit],input[type=button]") : [];
    for (var i = 0; i < all.length; i++) attrs(all[i]);
    var tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    var n;
    while ((n = tw.nextNode())) text(n);
  }
  function title() {
    var f = fix(document.title);
    if (f !== document.title) document.title = f;
  }

  var pending = [];
  var scheduled = false;
  function flush() {
    scheduled = false;
    var batch = pending;
    pending = [];
    for (var i = 0; i < batch.length; i++) {
      var m = batch[i];
      if (m.type === "childList") for (var j = 0; j < m.addedNodes.length; j++) walk(m.addedNodes[j]);
      else if (m.type === "characterData") text(m.target);
      else if (m.type === "attributes" && m.target.nodeType === 1) attrs(m.target);
    }
    title();
  }
  var obs = new MutationObserver(function (list) {
    for (var i = 0; i < list.length; i++) pending.push(list[i]);
    if (!scheduled) {
      scheduled = true;
      // a microtask: rewritten before the browser paints the new nodes
      Promise.resolve().then(flush);
    }
  });
  function start() {
    walk(document.documentElement);
    title();
    obs.observe(document.documentElement, {
      childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS,
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
