import re

import pytest

from agent_eval.report import i18n
from agent_eval.report import playbook
from agent_eval.report.report_js import JS

_VI_MARKS = re.compile("[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ]", re.I)
# strings that are the same in both languages on purpose (commands, technical words, symbols)
_SAME = {"na", "fallback_en", "cmd.semantic", "cmd.report", "cmd.improve", "cmd.verify", "cmd.serve", "u.skill", "u.agent", "s.skill", "gate.frontmatter",
         "kind.agent", "kind.skill", "tool.subagent", "tool.web"}


def test_every_key_complete_in_both_languages():
    for key, v in i18n.STRINGS.items():
        assert set(v) == {"en", "vi"}, key
        assert v["en"].strip() and v["vi"].strip(), key
        assert sorted(re.findall(r"\{(\w+)\}", v["en"])) == sorted(re.findall(r"\{(\w+)\}", v["vi"])), f"placeholders differ: {key}"


def test_vietnamese_is_translated_with_diacritics():
    for key, v in i18n.STRINGS.items():
        if key in _SAME:
            continue
        assert v["vi"] != v["en"] or key.startswith("cmd."), f"untranslated: {key}"
        if len(v["en"].split()) >= 4:
            assert _VI_MARKS.search(v["vi"]), f"no Vietnamese diacritics: {key}: {v['vi']}"


def test_catalog_covers_every_playbook_rule_and_nothing_else():
    assert set(i18n.RULES_VI) == set(playbook.PLAYBOOK)
    for fid, (title, fix) in i18n.RULES_VI.items():
        assert title.strip() and fix.strip(), fid
        assert _VI_MARKS.search(title + fix), f"no diacritics: {fid}"


def test_every_key_the_page_uses_exists():
    lits = set(re.findall(r"'((?:[^'\\\n]|\\.)*)'", JS))
    dotted = [x for x in lits if re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z0-9_]*)+", x)]
    assert dotted
    for k in dotted:
        assert k in i18n.STRINGS or any(s.startswith(k) for s in i18n.STRINGS), f"missing i18n key {k}"
    for k in re.findall(r"\bT\('([a-z0-9_.]+)'\)", JS):
        assert k in i18n.STRINGS, k
    for k in ("na", "yes", "no", "btn.working", "btn.apply", "p.limits", "map.note", "map.note_obs"):
        assert k in i18n.STRINGS


def test_no_ui_prose_hardcoded_in_page_code():
    lits = set(re.findall(r"'((?:[^'\\\n]|\\.)*)'", JS))
    prose = {x for x in lits if re.search(r"[A-Za-z]{3,}\s+[A-Za-z]{2,}", x)}
    css_or_code = {"muted mono", "agent ambiguous", "btn pri", "msg er", "hint mono", "use strict", "border-bottom:1px solid var(--line)",
                   "bfill est", "bfill hatch", "facts kv", "brow band", "est hatch", "ibtn cp", "panel chart"}  # CSS class lists of the chart code
    assert not [x for x in prose - css_or_code if not x.startswith(("M", "d", "node ", "edge ", "item ", "bd ", "chip", "card", "bar-row", "fb-body"))]


def test_apply_server_error_codes_are_localised():
    apply_server = pytest.importorskip("agent_eval.apply.apply_server")
    for code in apply_server.MESSAGES:
        assert "err." + code in i18n.STRINGS, code
    assert set(apply_server.MESSAGES) <= set(i18n.ERROR_CODES)


def test_t_formats_and_falls_back():
    assert i18n.t("issues.count", "vi", n=3, m=10) == "3 trên 10"
    assert i18n.t("issues.count", "en", n=3, m=10) == "3 of 10"
    assert i18n.t("issues.count", "fr", n=1, m=2) == "1 of 2"
    assert i18n.t("no.such.key", "vi") == "no.such.key"


@pytest.mark.parametrize("arg,env,want", [
    ("vi", {"LANG": "en_US.UTF-8"}, "vi"),
    ("en", {"SKIVARO_LANG": "vi"}, "en"),
    (None, {"SKIVARO_LANG": "vi", "LANG": "en_US.UTF-8"}, "vi"),
    ("auto", {"SKIVARO_LANG": "vi_VN"}, "vi"),
    (None, {"LC_ALL": "vi_VN.UTF-8", "LANG": "en_US.UTF-8"}, "vi"),
    (None, {"LC_ALL": "en_US.UTF-8", "LANG": "vi_VN.UTF-8"}, "en"),
    (None, {"LANG": "vi_VN.UTF-8"}, "vi"),
    (None, {"LANG": "vi-VN"}, "vi"),
    (None, {"LC_ALL": "C", "LANG": "vi_VN.UTF-8"}, "en"),
    (None, {"SKIVARO_LANG": "fr", "LANG": "vi_VN.UTF-8"}, "vi"),
    ("fr", {"LANG": "vi_VN.UTF-8"}, "en"),
    (None, {}, "en"),
])
def test_resolve_lang(arg, env, want):
    assert i18n.resolve_lang(arg, env) == want
