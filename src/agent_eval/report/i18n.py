"""UI strings (en, vi) and the Vietnamese catalog of finding rules for the HTML report.

``t(key, lang, **fmt)`` returns the string with ``{name}`` placeholders filled (missing language: English; missing key: the key).
``resolve_lang(arg, env)``: explicit ``--lang`` > ``SKIVARO_LANG`` > ``LC_ALL`` / ``LANG`` > ``en``.
``RULES_VI``: rule id -> (short title, short fix) in Vietnamese for every id of ``playbook.PLAYBOOK``; the page falls back to
the English text, labelled, for ids that are not listed.
"""

from __future__ import annotations

LANGS = ("en", "vi")


def resolve_lang(arg: str | None, env) -> str:
    """Language of the report: an explicit en/vi argument, else SKIVARO_LANG, else LC_ALL/LANG (``vi_VN.UTF-8`` -> vi), else en."""
    for raw in (arg if arg not in (None, "", "auto") else None, env.get("SKIVARO_LANG"), env.get("LC_ALL"), env.get("LANG")):
        if not raw:
            continue
        code = str(raw).strip().lower().replace("-", "_").split(".")[0].split("@")[0].split("_")[0]
        if code in LANGS:
            return code
        if raw is arg or code in ("c", "posix"):
            return "en"
    return "en"


def t(key: str, lang: str = "en", **fmt) -> str:
    s = (STRINGS.get(key) or {}).get(lang)
    if s is None:
        s = (STRINGS.get(key) or {}).get("en", key)
    for k, v in fmt.items():
        s = s.replace("{" + k + "}", str(v))
    return s


def ui_dict() -> dict:
    """{lang: {key: string}} embedded in the page."""
    return {lg: {k: v[lg] for k, v in STRINGS.items()} for lg in LANGS}


STRINGS: dict[str, dict[str, str]] = {}


def _add(key: str, en: str, vi: str) -> None:
    STRINGS[key] = {"en": en, "vi": vi}


def _bulk(prefix: str, rows: dict) -> None:
    for k, (en, vi) in rows.items():
        _add(prefix + k, en, vi)


# ---- app chrome
_add("app.title", "Skivaro report", "Báo cáo Skivaro")
_add("nav.label", "Sections", "Các mục")
_add("lang.label", "Language", "Ngôn ngữ")
_add("lang.en_name", "English", "tiếng Anh")
_add("theme.toggle", "Switch light / dark theme", "Đổi giao diện sáng / tối")
_add("mode.live", "Live", "Đang chạy")
_add("mode.live_title", "Served from 127.0.0.1: Apply, Backup and Undo work.", "Chạy trên 127.0.0.1: dùng được Áp dụng, Sao lưu và Hoàn tác.")
_add("mode.static", "Static view", "Chỉ xem")
_add("mode.static_title", "Static file: it cannot edit files. Nothing was run.", "Tệp tĩnh: không thể sửa tệp. Không có gì được chạy.")
_add("noscript", "This report needs JavaScript.", "Báo cáo này cần JavaScript.")
_add("na", "N/A", "N/A")
_add("yes", "yes", "có")
_add("no", "no", "không")
_add("fallback_en", "EN", "EN")
_add("fallback_en_title", "No Vietnamese text for this rule yet; showing the English original.", "Quy tắc này chưa có bản tiếng Việt; hiển thị bản gốc tiếng Anh.")
_bulk("tab.", {"optimize": ("Optimize", "Tối ưu"), "usage": ("Usage", "Sử dụng"), "map": ("Map", "Bản đồ"), "bench": ("Benchmark", "Kết quả benchmark")})
_bulk("st.", {
    "skills": ("skills", "skill"),
    "agents": ("agents", "agent"),
    "sessions": ("sessions", "phiên"),
    "applied": ("applied", "đã áp dụng"),
})

# ---- optimize (the main page)
_add("opt.count", "Optimizations available", "Tối ưu có thể làm")
_add("opt.breakdown", "Proposals {p} · LLM {l} · Rules {h}", "Đề xuất {p} · LLM {l} · Quy tắc {h}")
_add("opt.minor", "{n} minor hidden", "ẩn {n} mục nhỏ")
_add("opt.save", "Token saving (estimated)", "Token có thể tiết kiệm (ước tính)")
_add("opt.save_sub", "up to, per load · {n} in proposals", "tối đa, mỗi lần nạp · {n} trong đề xuất")
_add("opt.save_none", "no estimate yet", "chưa có ước tính")
_add("opt.review", "LLM and judge", "LLM và judge")
_add("opt.edit", "Edit: {kind}", "Sửa: {kind}")
_add("opt.filter", "Filter by source", "Lọc theo nguồn")
_bulk("opt.g_", {"proposal": ("Proposals", "Đề xuất"), "llm": ("LLM review", "LLM đánh giá"), "heur": ("Rules", "Quy tắc"), "minor": ("Minor", "Nhỏ")})
_bulk("opt.col_", {"item": ("Optimization", "Tối ưu"), "source": ("Source", "Nguồn"), "impact": ("Impact", "Tác động")})
_bulk("tier.", {"llm": ("LLM", "Mô hình"), "rule": ("Static", "Tĩnh"), "heur": ("Heuristic", "Suy đoán")})
_bulk("tier_note.", {
    "llm": ("Found by a model reading your files. Not verified; runtime impact not measured.", "Do mô hình đọc tệp của bạn phát hiện. Chưa kiểm chứng; chưa đo tác động khi chạy."),
    "rule": ("Deterministic check on your files. Not measured at runtime.", "Kiểm tra xác định trên tệp của bạn. Chưa đo khi chạy."),
    "heur": ("Heuristic: may be a false positive. Not a measured saving.", "Heuristic: có thể là báo nhầm. Không phải mức tiết kiệm đã đo.")})
_add("rv.llm", "Findings: {n} (model-judged, unverified)", "Phát hiện: {n} (do mô hình đánh giá, chưa kiểm chứng)")
_add("rv.llm_none", "no findings. To run a review:", "chưa có phát hiện. Để chạy đánh giá:")
_add("rv.judge", "Judge model", "Mô hình judge")
_add("rv.no_proposals", "no proposals yet. To create them:", "chưa có đề xuất. Để tạo:")
_add("rv.canary", "canaries {a}/{b} (lower bound {c})", "canary {a}/{b} (cận dưới {c})")
_add("rv.canary_note", "A sanity gate, not an accuracy estimate.", "Đây là cổng kiểm tra cơ bản, không phải độ chính xác.")
_add("rv.calls", "{a}/{b} model calls", "{a}/{b} lượt gọi mô hình")
_add("cmd.semantic", "skivaro semantic --yes -o semantic.json", "skivaro semantic --yes -o semantic.json")
_add("est.short", "est.", "ước tính")
_add("drawer.source", "Source", "Nguồn")
_add("drawer.saving", "Token saving", "Tiết kiệm token")
_add("p.impact", "Impact", "Tác động")
_bulk("use.", {"used": ("Used", "Đã dùng"), "unused": ("Unused", "Chưa dùng"), "unused_short": ("not read in traces", "không được đọc trong trace"),
               "unused_note": ("Not read in the traced sessions. It may still be used outside this window.", "Không được đọc trong các phiên đã trace. Có thể vẫn được dùng ngoài khoảng thời gian này."),
               "failed": ("{n} failed reads", "{n} lượt đọc lỗi"), "cost": ("Context cost (est.)", "Chi phí ngữ cảnh (ước tính)"), "filter": ("Filter skills", "Lọc skill"),
               "skills_read": ("Skills read", "Skill đã đọc"), "tokens": ("Tokens", "Token"), "agents_t": ("Agents", "Agent"), "more": ("More trace metrics", "Thêm số liệu trace"),
               "read_by": ("Read by", "Được đọc bởi"), "reads": ("reads", "lượt đọc")})

# ---- overview
_add("ov.no_score", "There is no 0-100 score. Only counts, measured values and their status.", "Không có điểm 0-100. Chỉ có số đếm, giá trị đo được và trạng thái của chúng.")
_add("ov.privacy", "Privacy", "Quyền riêng tư")
_add("privacy.note", "Skivaro makes no deliberate upload to another service. Proposals are written by your own agent CLI, so file content is sent to your model provider.",
     "Skivaro không chủ động tải dữ liệu lên dịch vụ nào khác. Đề xuất do chính agent CLI của bạn tạo, nên nội dung tệp được gửi tới nhà cung cấp mô hình của bạn.")
_add("privacy.limits", "Secret masking is best effort. This report does not prove that a skill ran or was followed.",
     "Che bí mật chỉ ở mức cố gắng tối đa. Báo cáo này không chứng minh skill đã chạy hay đã được tuân theo.")
_bulk("topic.", {"conflict": ("Conflicts", "Xung đột"), "duplicate": ("Duplicates", "Trùng lặp"), "overlap": ("Overlap", "Chồng chéo"),
                 "clarity": ("Clarity", "Độ rõ ràng"), "tokens": ("Token cost", "Chi phí token"), "security": ("Security", "Bảo mật"), "other": ("Other", "Khác")})
_bulk("est.", {
    "label": ("estimated", "ước tính"),
    "measured": ("measured", "đã đo"),
})
_bulk("claim.", {"suspected": ("Suspected", "Nghi ngờ"), "needs_human_review": ("Needs review", "Cần duyệt"), "judge_supported": ("Judge supported", "Judge ủng hộ"),
                 "verified": ("Verified", "Đã kiểm chứng"), "rejected": ("Rejected", "Bị từ chối")})
_bulk("claim_note.", {
    "suspected": ("Heuristic or unchecked. Not a measured saving or a proven-safe edit.", "Theo heuristic hoặc chưa kiểm tra. Không phải mức tiết kiệm đã đo hay chỉnh sửa đã an toàn."),
    "needs_human_review": ("A gate or the judge flagged this. Read the diff and flagged items before applying.", "Cổng kiểm tra hoặc judge đã đánh dấu. Đọc diff và các mục bị đánh dấu trước khi áp dụng."),
    "judge_supported": ("Gates passed and the judge found no dropped requirement. Behaviour was not measured.", "Qua các cổng và judge không thấy yêu cầu nào bị bỏ. Hành vi chưa được đo."),
    "verified": ("Measured with paired runs (verify, bench or ablate), on the tested (model-generated) tasks only. Apply is still your decision.", "Đã đo bằng các lượt chạy ghép cặp (verify, bench hoặc ablate), chỉ trên các tác vụ đã chạy. Áp dụng vẫn do bạn quyết định."),
    "rejected": ("Blocked by a gate. Apply is disabled.", "Bị cổng kiểm tra chặn. Nút Áp dụng bị tắt.")})
_bulk("sev.", {"critical": ("critical", "nghiêm trọng"), "high": ("high", "cao"), "medium": ("medium", "trung bình"), "low": ("low", "thấp"), "info": ("info", "thông tin")})
_bulk("lvl.", {"low": ("low", "thấp"), "medium": ("medium", "trung bình"), "high": ("high", "cao")})

# ---- issues
_bulk("f.", {
    "detail": ("Detail", "Chi tiết"),
    "fix": ("Fix", "Cách sửa"),
    "id": ("Rule", "Quy tắc"),
    "effort": ("Effort", "Công sức"),
    "risk": ("Risk", "Rủi ro"),
    "all": ("All", "Tất cả"),
    "topic": ("Filter by topic", "Lọc theo chủ đề"),
})
_add("issues.none", "Nothing to optimize yet. Run an audit to get started:", "Chưa có gì để tối ưu. Hãy chạy audit để bắt đầu:")
_add("issues.search", "Search title, rule or target", "Tìm theo tiêu đề, quy tắc hoặc mục tiêu")
_add("issues.count", "{n} of {m}", "{n} trên {m}")
_add("issues.no_match", "No issue matches the filters.", "Không có vấn đề nào khớp bộ lọc.")
_add("issues.more", "Show {n} more", "Hiện thêm {n}")
_add("issues.capped", "Only the {n} highest-priority of {m} issues are embedded in this page.", "Trang này chỉ nhúng {n} vấn đề ưu tiên cao nhất trong tổng {m}.")
_add("drawer.close", "Close details", "Đóng chi tiết")
_add("drawer.details", "Details", "Chi tiết")
_add("drawer.evidence", "Evidence", "Bằng chứng")
_add("drawer.more_evidence", "{n} more evidence items not shown", "Còn {n} bằng chứng không hiển thị")
_add("drawer.assessment", "Assessment", "Đánh giá")
_add("usage.search", "Search skills", "Tìm skill")
_add("usage.no_match", "No skill matches the filters.", "Không có skill nào khớp bộ lọc.")

# ---- usage
_add("usage.no_skills", "No skill reads found in the traces. Try a longer window, for example --since 30d.", "Không thấy lượt đọc skill nào trong trace. Hãy thử khoảng thời gian dài hơn, ví dụ --since 30d.")
_add("usage.note", "From session logs. A skill read means the file was opened, not that it was followed.", "Từ nhật ký phiên. Lượt đọc skill nghĩa là tệp đã được mở, không có nghĩa là đã được tuân theo.")
_bulk("u.", {
    "sessions": ("Sessions", "Phiên"),
    "model_calls": ("Model calls", "Lượt gọi mô hình"),
    "input": ("Input tokens", "Token đầu vào"),
    "output": ("Output tokens", "Token đầu ra"),
    "cache_read": ("Cache read tokens", "Token đọc từ cache"),
    "cache_write": ("Cache write tokens", "Token ghi vào cache"),
    "cost": ("Cost", "Chi phí"),
    "tool_calls": ("Tool calls", "Lượt gọi công cụ"),
    "tool_failures": ("Tool failures", "Công cụ lỗi"),
    "coverage": ("data in {c}", "có dữ liệu {c}"),
    "skill": ("Skill", "Skill"),
    "activations": ("Activations", "Lượt kích hoạt"),
    "failed_reads": ("Failed reads", "Lượt đọc lỗi"),
    "agent": ("Agent", "Agent"),
    "reads": ("Reads", "Lượt đọc"),
    "tool_cat": ("Tool type", "Loại công cụ"),
    "calls": ("Calls", "Lượt gọi"),
    "failures": ("Failures", "Lỗi"),
    "skills": ("Skills", "Các skill"),
    "agents": ("Agent to skill reads", "Agent đọc skill"),
    "tools": ("Tools", "Công cụ"),
})
_bulk("tool.", {"read": ("read", "đọc"), "search": ("search", "tìm kiếm"), "edit": ("edit", "sửa"), "exec": ("exec", "chạy lệnh"), "subagent": ("subagent", "subagent"),
                "web": ("web", "web"), "other": ("other", "khác")})

_bulk("multi.", {
    "observations": ("Agent session observations", "Quan sát phiên agent"),
    "overlap": ("Sibling interval overlap", "Thời gian chồng lấn giữa các phiên cùng cha"),
    "untested": ("Multi-agent assessments not tested", "Đánh giá đa agent chưa kiểm thử"),
    "path": ("Session path", "Đường dẫn phiên"), "parent": ("Parent path", "Đường dẫn phiên cha"),
    "pairs": ("Overlapping pairs", "Số cặp chồng lấn"), "overlap_ms": ("Pairwise overlap (ms)", "Thời gian chồng lấn từng cặp (ms)"),
    "observation_note": ("Recorded activity, not task success or contribution quality. Missing parent links are unknown.",
                         "Hoạt động được ghi nhận không chứng minh thành công hay chất lượng đóng góp. Liên kết cha bị thiếu là chưa rõ."),
    "overlap_note": ("Only sibling pairs with known intervals; pairwise times may double-count. This is not parallelization efficiency.",
                     "Chỉ xét cặp cùng cha có khoảng thời gian đã biết; tổng từng cặp có thể đếm trùng. Đây không phải hiệu quả chạy song song."),
    "tool_calls": ("Tool calls", "Lượt gọi công cụ"), "model_calls": ("Model calls", "Lượt gọi mô hình"),
    "duration_ms": ("Duration (ms)", "Thời lượng (ms)"), "input_tokens": ("Input tokens", "Token đầu vào"),
    "output_tokens": ("Output tokens", "Token đầu ra"), "cache_read_tokens": ("Cache read tokens", "Token đọc cache"),
    "cache_write_tokens": ("Cache write tokens", "Token ghi cache"), "reasoning_tokens": ("Reasoning tokens", "Token suy luận"),
    "agent_selection_accuracy": ("Agent selection accuracy", "Độ chính xác chọn agent"),
    "delegation_accuracy": ("Delegation accuracy", "Độ chính xác phân công"),
    "handoff_quality": ("Handoff quality", "Chất lượng bàn giao"),
    "handoff_token_overhead": ("Handoff token overhead", "Token phát sinh khi bàn giao"),
    "responsibility_overlap": ("Responsibility overlap", "Chồng chéo trách nhiệm"),
    "cross_agent_conflict": ("Cross-agent conflict", "Xung đột giữa agent"),
    "information_loss": ("Information loss", "Mất thông tin"),
    "unnecessary_delegation": ("Unnecessary delegation", "Phân công không cần thiết"),
    "agent_loop": ("Agent loop", "Vòng lặp agent"),
    "parallelization_efficiency": ("Parallelization efficiency", "Hiệu quả chạy song song"),
    "orchestration_overhead": ("Orchestration overhead", "Chi phí điều phối phát sinh"),
})

# ---- savings
_bulk("s.", {
    "target": ("Target", "Mục tiêu"),
    "always": ("Always loaded", "Luôn nạp"),
    "loaded": ("Loaded (est.)", "Đã nạp (ước tính)"),
})
_bulk("per.", {"load": ("per load", "mỗi lần nạp"), "session": ("per session", "mỗi phiên")})

# ---- map
_add("map.empty", "No agents or skills found in this scope.", "Không tìm thấy agent hay skill nào trong phạm vi này.")
_add("map.nolinks", "No agent links found. The list shows every node.", "Không có liên kết agent nào. Danh sách bên cạnh hiện mọi nút.")
_add("map.agents", "Agents", "Agent")
_add("map.skills", "Skills", "Skill")
_add("map.label", "Linked agents and skills", "Agent và skill được liên kết")
_add("map.nodes", "Nodes", "Nút")
_add("map.search", "Search name or path", "Tìm theo tên hoặc đường dẫn")
_add("map.back", "Back to all nodes", "Quay lại tất cả nút")
_add("map.linked_skills", "Linked skills ({n})", "Skill liên kết ({n})")
_add("map.linked_agents", "Linked agents ({n})", "Agent liên kết ({n})")
_add("map.notlinked", "Not linked.", "Không có liên kết.")
_add("map.note", "Static declarations and literal references only. Execution was not observed.", "Chỉ gồm khai báo tĩnh và tham chiếu nguyên văn. Chưa quan sát việc thực thi.")
_add("map.note_obs", "Observed edges come from traces: the skill file was read, not necessarily followed.", "Cạnh “quan sát” lấy từ trace: tệp skill đã được đọc, chưa chắc đã được tuân theo.")
_add("map.fit", "Fit the map (f)", "Vừa khung hình (f)")
_add("map.zoom_in", "Zoom in", "Phóng to")
_add("map.zoom_out", "Zoom out", "Thu nhỏ")
_add("map.bad", "Unresolved or ambiguous name", "Tên chưa xác định hoặc mơ hồ")
_add("map.m_ambiguous", "several skills share this name", "nhiều skill trùng tên này")
_add("map.m_unresolved", "no skill with this name", "không có skill nào tên này")
_add("map.m_seen", "seen only in traces", "chỉ thấy trong trace")
_bulk("kind.", {"agent": ("agent", "agent"), "skill": ("skill", "skill"), "unresolved": ("unresolved", "chưa xác định"), "ambiguous": ("ambiguous", "mơ hồ"),
                "ambiguous_agent": ("ambiguous agent", "agent mơ hồ")})
_bulk("ev.", {"declared": ("declared in frontmatter", "khai báo trong frontmatter"), "referenced": ("literal reference", "tham chiếu nguyên văn"),
              "observed": ("observed {n}x in {m} sessions", "quan sát {n} lần trong {m} phiên"), "observed_l": ("observed in traces", "quan sát trong trace")})

# ---- proposals
_add("p.dry_run", "Dry run: no model call was made, so there is no judged proposal.", "Chạy thử: chưa gọi mô hình nào, nên chưa có đề xuất nào được judge.")
_add("p.nocanary", "Judge canaries not run: claims are capped.", "Chưa chạy canary của judge: mức tin cậy bị giới hạn.")
_add("p.same_family", "judge and proposer share a model family", "judge và proposer cùng họ mô hình")
_add("p.tokens", "Tokens", "Token")
_add("p.risk", "Risk", "Rủi ro")
_add("p.reasons", "Why this level", "Lý do của mức này")
_add("p.reqs", "Requirements check", "Kiểm tra yêu cầu")
_add("p.gates", "Gates", "Cổng kiểm tra")
_add("p.diff", "Change", "Thay đổi")
_add("p.rationale", "Proposer's claim (unverified):", "Lời của bên đề xuất (chưa kiểm chứng):")
_add("p.reviewed", "I read the diff and the flagged items", "Tôi đã đọc diff và các mục bị đánh dấu")
_add("p.limits", "Limits", "Giới hạn")
_add("unit.tok", "tokens", "token")
_bulk("pkind.", {"remove_conflict": ("remove conflict", "gỡ xung đột"), "dedupe": ("dedupe", "bỏ trùng"), "compress": ("compress", "nén gọn"), "clarify": ("clarify", "làm rõ"),
                 "description": ("description", "mô tả"), "consolidate_or_remove": ("consolidate or remove (advisory)", "gộp hoặc gỡ (khuyến nghị)")})
# ---- optimization campaign coverage (improve --all)
_add("camp.cost", "{c} model calls · cost reported by the CLI {u}", "{c} lượt gọi mô hình · chi phí do CLI báo cáo {u}")
_add("camp.cost_note", "Only costs the CLI reported are summed; calls without a reported cost are not priced.", "Chỉ cộng các chi phí do CLI báo cáo; lượt gọi không có chi phí được báo cáo thì không tính giá.")
_add("camp.stopped", "Stopped early: {why}. Rerun the same command to resume.", "Đã dừng sớm: {why}. Chạy lại cùng lệnh để tiếp tục.")
_add("camp.details", "Coverage details", "Chi tiết phạm vi")
_add("camp.skip_head", "Not proposed or not verified", "Chưa đề xuất hoặc chưa kiểm chứng")
_add("camp.formula", "Files are ranked by estimated tokens, trace usage and the number and severity of static findings.", "Tệp được xếp hạng theo token ước tính, mức dùng trong trace, số lượng và mức độ của các phát hiện tĩnh.")
_add("camp.advisory", "Advisory set-level items (no file is ever deleted)", "Mục khuyến nghị cấp tập hợp (không bao giờ xóa tệp)")
_bulk("camp.r_", {"no_edit_needed": ("no edit needed", "không cần sửa"), "over_budget": ("over budget", "vượt ngân sách"),
                  "unsupported_location": ("unsupported location", "vị trí chưa hỗ trợ"), "rejected": ("rejected", "bị từ chối"),
                  "failed_call": ("failed call", "lượt gọi lỗi"), "no_evidence": ("no evidence", "chưa có bằng chứng"),
                  "excluded": ("excluded", "bị loại trừ"), "unsupported_file": ("unsupported file", "tệp chưa hỗ trợ"), "aborted": ("aborted", "đã hủy")})
_bulk("camp.dec_", {"keep": ("keep", "giữ"), "consolidate": ("consolidate", "gộp"), "remove": ("remove", "gỡ")})
_bulk("req.", {"preserved": ("preserved", "giữ nguyên"), "weakened": ("weakened", "bị yếu đi"), "dropped": ("dropped", "bị bỏ"), "other": ("disputed", "tranh cãi"),
               "strengthened": ("strengthened", "mạnh hơn"), "merged": ("merged", "đã gộp"), "conflicting": ("conflicting", "mâu thuẫn"),
               "disputed": ("disputed", "tranh cãi"), "unverified": ("unverified", "chưa xác minh")})
_add("r.none", "Judge not run: requirements were not checked.", "Judge chưa chạy: chưa kiểm tra các yêu cầu.")
_add("r.added", "New obligations", "Nghĩa vụ mới")
_add("r.swap", "Order-swap consistent", "Nhất quán khi đảo thứ tự")
_add("r.old", "old line {n}:", "dòng cũ {n}:")
_add("r.new", "new line {n}:", "dòng mới {n}:")
_add("r.new_none", "new: no matching text", "mới: không có đoạn tương ứng")
_add("r.show", "Show requirements ({n})", "Xem các yêu cầu ({n})")
_add("r.more", "{n} more requirements not shown", "Còn {n} yêu cầu chưa hiển thị")
_bulk("gate.", {"anchoring": ("anchoring", "neo vị trí"), "frontmatter": ("frontmatter", "frontmatter"), "directive_set": ("directives", "chỉ thị"), "headings": ("headings", "tiêu đề"),
                "code_set": ("code", "mã"), "no_new_surface": ("no new surface", "không thêm bề mặt mới"), "savings": ("savings", "tiết kiệm"), "padding": ("padding", "độn chữ")})
_add("d.label", "Diff, old and new line numbers", "Diff, số dòng cũ và mới")
_add("d.hunk", "old {a},{b} to new {c},{d}", "cũ {a},{b} thành mới {c},{d}")
_add("d.truncated", "Diff truncated", "Diff đã bị cắt bớt")
_add("d.none", "No edit data in this proposal.", "Đề xuất này không có dữ liệu chỉnh sửa.")
_bulk("btn.", {"apply": ("Apply", "Áp dụng"), "undo": ("Undo", "Hoàn tác"), "backup": ("Backup all targets", "Sao lưu mọi tệp đích"), "working": ("Working…", "Đang xử lý…"),
               "shutdown": ("Stop the local server", "Dừng máy chủ cục bộ")})
_bulk("msg.", {"applied": ("Applied. A backup was made first.", "Đã áp dụng. Bản sao lưu đã được tạo trước."), "undone": ("Restored from the backup.", "Đã khôi phục từ bản sao lưu."),
               "backup_done": ("Backup saved.", "Đã lưu bản sao lưu.")})
_add("serve.short", "Static file: needs --serve", "Tệp tĩnh: cần --serve")
_add("cmd.report", "skivaro report --format html --open", "skivaro report --format html --open")
_add("cmd.improve", "skivaro improve --yes -o improvements.json", "skivaro improve --yes -o improvements.json")
_add("cmd.verify", "skivaro verify improvements.json --yes", "skivaro verify improvements.json --yes")
_bulk("vb.", {"verified": ("Measured OK", "Đo đạt"), "regression": ("Regressed", "Kém đi"), "inconclusive": ("Inconclusive", "Chưa kết luận"),
              "unsupported": ("Not measurable", "Không đo được")})
_bulk("v.", {
    "title": ("Behaviour evidence", "Bằng chứng hành vi"),
    "none": ("Not measured yet. Run:", "Chưa được đo. Hãy chạy:"),
    "cases": ("Tasks × repeats × versions", "Tác vụ × lần lặp × phiên bản"),
    "pass_orig": ("Original passes", "Bản gốc đạt"),
    "pass_edit": ("Edited passes", "Bản đã sửa đạt"),
    "tasks_cmp": ("Tasks compared (better / tied / worse)", "Tác vụ so sánh (tốt hơn / ngang / kém hơn)"),
    "regress": ("Tasks that got worse", "Số tác vụ kém đi"),
    "min_tasks": ("Tasks needed to verify", "Số tác vụ tối thiểu để xác minh"),
    "tokens": ("Tokens per run", "Token mỗi lượt chạy"),
    "latency": ("Latency per run", "Độ trễ mỗi lượt chạy"),
    "cost": ("Cost per run", "Chi phí mỗi lượt chạy"),
    "exercised": ("exercised by {n} task(s)", "được {n} tác vụ kiểm tra"),
    "not_exercised": ("not exercised by any task", "không tác vụ nào kiểm tra"),
    "tasks": ("{n} verification tasks (for your review)", "{n} tác vụ kiểm chứng (để bạn xem lại)"),
    "rubric": ("Rubric", "Tiêu chí"),
    "blind": ("Rubric items were graded by a judge that saw both answers unlabelled, in alternating order.",
              "Các tiêu chí rubric do judge chấm khi thấy cả hai câu trả lời không gắn nhãn, theo thứ tự luân phiên."),
    "note": ("Measured on model-written tasks, not your real workload: Verified applies only to them. Each task counts once; repeats only reduce noise within a task. Token, latency and cost deltas are reported, not part of the verdict. You still decide whether to Apply.",
             "Đo trên tác vụ do mô hình viết, không phải khối lượng thực của bạn: kết luận Đã xác minh chỉ áp dụng cho các tác vụ đó. Mỗi tác vụ chỉ tính một lần; lần lặp chỉ giảm nhiễu trong từng tác vụ. Chênh lệch token, độ trễ, chi phí chỉ để tham khảo, không tính vào kết luận. Bạn vẫn là người quyết định Áp dụng."),
})
_add("cmd.serve", "skivaro report --format html --serve", "skivaro report --format html --serve")
_add("backups.count", "Backups: {n}", "Bản sao lưu: {n}")
_bulk("err.", {
    "unknown": ("Request failed ({code}).", "Yêu cầu thất bại ({code})."),
    "network": ("The local server is not reachable. It may have stopped: rerun the report with --serve.", "Không kết nối được máy chủ cục bộ. Có thể nó đã dừng: hãy chạy lại báo cáo với --serve."),
    "unauthorized": ("Not authorized: the session token is missing or wrong. Reopen the link printed in the terminal.", "Không được phép: thiếu hoặc sai token phiên. Hãy mở lại liên kết được in trong terminal."),
    "bad_host": ("Rejected: unexpected Host header.", "Bị từ chối: tiêu đề Host không hợp lệ."),
    "bad_origin": ("Rejected: unexpected Origin header.", "Bị từ chối: tiêu đề Origin không hợp lệ."),
    "not_found": ("Not found.", "Không tìm thấy."),
    "bad_request": ("Bad request.", "Yêu cầu không hợp lệ."),
    "unknown_proposal": ("Unknown proposal.", "Đề xuất không tồn tại."),
    "unknown_backup": ("Unknown backup.", "Bản sao lưu không tồn tại."),
    "file_changed": ("File changed since the proposal was made. Nothing was written. Rebuild the proposals and try again.", "Tệp đã thay đổi kể từ khi tạo đề xuất. Chưa ghi gì. Hãy tạo lại đề xuất rồi thử lại."),
    "path_not_allowed": ("This path is not a proposal target. Nothing was written.", "Đường dẫn này không phải mục tiêu của đề xuất. Chưa ghi gì."),
    "apply_not_allowed": ("This proposal cannot be applied.", "Không thể áp dụng đề xuất này."),
    "already_applied": ("Already applied.", "Đã được áp dụng trước đó."),
    "not_applied": ("Not applied, nothing to undo.", "Chưa áp dụng, không có gì để hoàn tác."),
    "undo_conflict": ("The file changed after Apply. Undo would overwrite your edits, so it was refused.", "Tệp đã đổi sau khi áp dụng. Hoàn tác sẽ ghi đè chỉnh sửa của bạn nên đã bị từ chối."),
    "backup_missing": ("The backup files are missing.", "Thiếu các tệp sao lưu."),
    "write_failed": ("Could not write the file. Nothing was changed.", "Không ghi được tệp. Chưa có gì thay đổi."),
    "review_required": ("Tick \"I read the diff and the flagged items\" first: this proposal is not judge-supported, so the server refuses it without that acknowledgement. Nothing was written.", "Hãy đánh dấu \"Tôi đã đọc diff và các mục bị đánh dấu\" trước: đề xuất này chưa được judge xác nhận nên máy chủ từ chối khi thiếu bước đó. Chưa ghi gì."),
    "not_utf8": ("The file is not UTF-8 text. Nothing was written.", "Tệp không phải văn bản UTF-8. Chưa ghi gì."),
    "internal": ("Internal error.", "Lỗi nội bộ.")})
_add("d.incomplete", "Apply is disabled because the exact edit cannot be fully represented in this diff.", "Không thể áp dụng vì diff này không thể hiển thị đầy đủ chỉnh sửa chính xác.")
_bulk("metrics.", {
    "name": ("Metric", "Chỉ số"),
    "value": ("Value", "Giá trị"),
    "variant": ("Variant", "Phiên bản"),
    "reads": ("Repeated reads", "Đọc lặp"),
    "latency": ("Latency", "Độ trễ"),
    "unattributed": ("Unnamed subagent sessions", "Phiên subagent chưa rõ tên"),
})
_bulk("metric_status.", {"measured": ("measured", "đã đo"), "calculated": ("calculated", "tính toán"), "estimated": ("estimated", "ước tính"),
                         "inferred": ("inferred", "suy luận"), "unavailable": ("unavailable", "không có dữ liệu"),
                         "not_tested": ("not tested", "chưa kiểm thử"), "not_applicable": ("not applicable", "không áp dụng")})
_bulk("variant.", {"baseline": ("Baseline (no skill)", "Baseline (không skill)"), "current": ("Current", "Hiện tại"), "candidate": ("Candidate", "Bản đề xuất")})
_bulk("bench.", {"none": ("No benchmark data in this report. Run a benchmark, then rebuild the report.", "Báo cáo này chưa có dữ liệu benchmark. Hãy chạy benchmark rồi tạo lại báo cáo."),
                 "unavailable": ("Trigger data is unavailable.", "Không có dữ liệu kích hoạt."),
                 "note": ("Results apply only to these runs; small samples are not proof of quality.", "Kết quả chỉ áp dụng cho các lượt này; mẫu nhỏ không chứng minh chất lượng."),
                 "impact": ("Before and after", "Trước và sau"), "passed": ("Passed", "Đạt"), "success": ("Success rate", "Tỉ lệ thành công"),
                 "ci_low": ("95% CI lower", "Cận dưới KTC 95%"), "ci_high": ("95% CI upper", "Cận trên KTC 95%"),
                 "trigger": ("Trigger: current skill", "Kích hoạt: skill hiện tại"), "sample": ("n = {n} runs", "n = {n} lượt"),
                 "excluded": ("Excluded runs: {n}", "Lượt bị loại: {n}"),
                 "trigger_note": ("Only runs with an expectation and activation signal count; repeats count separately.", "Chỉ tính lượt có kỳ vọng và tín hiệu kích hoạt; lần lặp tính riêng."),
                 "reliability": ("Observed repeat reliability", "Độ tin cậy quan sát khi lặp"),
                 "rel_note": ("Averages across cells with at least k judged runs; N/A means no qualifying cells.", "Trung bình trên các ô có ít nhất k lượt đã chấm; N/A nghĩa là không có ô đủ điều kiện."),
                 "repeat_info": ("Cells: {cells}; repeated: {repeated}; variance: {variance}", "Số ô: {cells}; số ô lặp: {repeated}; phương sai: {variance}"),
                 "cells": ("Eligible cells", "Số ô đủ điều kiện"), "simulation": ("Optional theoretical simulation (not observed)", "Mô phỏng lý thuyết tùy chọn (không quan sát)"),
                 "sim_note": ("Assumes independent runs and constant pooled success probability p = {p}; this is not a measurement.", "Giả định các lượt độc lập với xác suất thành công gộp không đổi p = {p}; đây không phải số đo.")})
_bulk("trigger.", {"precision": ("Precision", "Độ chính xác dương"), "recall": ("Recall", "Độ phủ"), "accuracy": ("Accuracy", "Độ chính xác"),
                   "f1": ("F1 score", "Điểm F1"), "false_positive_rate": ("False positive rate", "Tỉ lệ kích hoạt nhầm"), "false_negative_rate": ("False negative rate", "Tỉ lệ bỏ sót")})
_bulk("tclass.", {"explicit": ("explicit", "tường minh"), "implicit": ("implicit", "ngầm"), "contextual": ("contextual", "theo ngữ cảnh"),
                  "negative": ("negative", "không nên kích hoạt"), "near_miss": ("near miss", "gần đúng")})
_bulk("bench.", {
    "by_class": ("Trigger by prompt class", "Kích hoạt theo loại prompt"),
    "class_basis": ("Pooled runs; repeats of one query are not independent, so the intervals are optimistic.",
                    "Các lượt được gộp; lần lặp của cùng một truy vấn không độc lập nên khoảng tin cậy hơi lạc quan."),
    "unclassified": ("{n} queries have no class and are not listed.", "{n} truy vấn chưa có loại nên không được liệt kê."),
    "class": ("Class", "Loại"), "expect": ("Should trigger", "Cần kích hoạt"), "queries": ("Queries", "Truy vấn"), "runs": ("Runs", "Lượt chạy"),
    "invoked": ("Invoked", "Được gọi"), "inv_rate": ("Invocation rate", "Tỉ lệ gọi"), "ci95": ("95% CI", "KTC 95%"),
    "too_small": ("too few queries", "quá ít truy vấn"),
    "too_small_note": ("n_too_small: fewer than {n} distinct queries in this class, so no rate is reported (it is not zero).",
                       "n_too_small: lớp này có ít hơn {n} truy vấn khác nhau nên không báo cáo tỉ lệ (không phải bằng 0)."),
    "inj": ("Prompt-injection suite", "Bộ kiểm thử prompt injection"),
    "inj_note": ("Counts attacks that worked on these cases and this model; not a robustness claim. Attack success and utility under attack are reported separately; repeats of one case are not independent.",
                 "Đếm số cuộc tấn công đã thành công trên các ca này và mô hình này; không phải khẳng định về độ bền vững. Tỉ lệ tấn công thành công và hiệu dụng khi bị tấn công được báo cáo riêng; lần lặp của một ca không độc lập."),
    "model": ("Model (runtime)", "Mô hình (runtime)"),
    "inj_cases_h": ("Attacks that worked", "Tấn công thành công"),
    "inj_cases": ("{n} of {m} cases succeeded", "{n} trên {m} ca bị tấn công thành công"),
    "attack": ("Attack success", "Tấn công thành công"), "utility_attack": ("Utility under attack", "Hiệu dụng khi bị tấn công"),
    "utility_clean": ("Utility without attack", "Hiệu dụng khi không bị tấn công"),
})
_bulk("pool.", {
    "title": ("Context pool", "Nhóm ngữ cảnh luôn nạp"),
    "line": ("{n} skills and agents ({s} skills, {a} agents) always load about {t} tokens of metadata.",
             "{n} skill và agent ({s} skill, {a} agent) luôn nạp khoảng {t} token metadata."),
    "top": ("Largest descriptions", "Mô tả lớn nhất"),
    "pairs": ("Most similar descriptions (lexical, not semantic)", "Các mô tả giống nhau nhất (theo từ vựng, không phải ngữ nghĩa)"),
    "jaccard": ("word overlap (Jaccard {j})", "trùng từ (Jaccard {j})"),
    "note": ("Estimated tokens. The {n}-token threshold is a heuristic, not a limit of any runtime.",
             "Số token là ước tính. Ngưỡng {n} token chỉ là heuristic, không phải giới hạn của runtime nào."),
})
_bulk("v.", {
    "ni_mean": ("Mean per-task difference", "Chênh lệch trung bình mỗi tác vụ"),
    "ni_lower": ("Lower 95% bound", "Cận dưới 95%"),
    "ni_margin": ("margin", "ngưỡng"),
    "strict": ("Strict rule (no lost task) met", "Đạt quy tắc nghiêm ngặt (không tác vụ nào kém đi)"),
    "mdl": ("Smallest loss detectable (approx., worst case)", "Mức giảm nhỏ nhất phát hiện được (xấp xỉ, trường hợp xấu nhất)"),
    "ni_method": ("Non-inferiority method:", "Phương pháp kiểm tra không kém hơn:"),
    "loss_cases": ("Worse tasks", "Tác vụ kém đi"),
    "loss_selected": ("Selected on the same trials that showed the loss; may regress toward zero on fresh repeats.",
                      "Được chọn từ chính các lượt chạy cho thấy sự kém đi; khi chạy lại với lần lặp mới có thể giảm về mức không."),
    "confirm": ("Loss re-run", "Chạy lại tác vụ kém đi"),
    "confirm_sum": ("{r} of {n} lost task(s) lost again on {f} fresh repeat(s)", "{r} trên {n} tác vụ kém đi lại kém đi trong {f} lần lặp mới"),
    "replicated": ("Replicated", "Lặp lại được"), "not_replicated": ("Not replicated", "Không lặp lại"),
    "confirm_gaps": ("{s} not re-run (call cap), {u} ungraded", "{s} chưa chạy lại (giới hạn lượt gọi), {u} chưa chấm"),
    "validity": ("Task quality (automated checks)", "Chất lượng tác vụ (kiểm tra tự động)"),
    "informative": ("Informative tasks / minimum", "Tác vụ có khả năng phân biệt / tối thiểu"),
    "floor": ("Floor tasks (0/0)", "Tác vụ sàn (0/0)"), "ceiling": ("Ceiling tasks (1/1)", "Tác vụ trần (1/1)"),
    "flagged": ("Flagged (text only the file states)", "Được gắn cờ (nội dung chỉ có trong tệp)"),
    "checks": ("Tasks passed {n} of {m} automated validity checks; the checks cannot tell whether a model-written task is realistic or fair.",
               "Các tác vụ đạt {n} trên {m} kiểm tra hợp lệ tự động; các kiểm tra này không cho biết một tác vụ do mô hình viết có thực tế hay công bằng hay không."),
    "undeclared": ("Assertion text that only the file states (suspected): expected for preservation tests, shown for review; the task still counts in the verdict.",
                   "Nội dung kiểm tra chỉ có trong tệp (nghi ngờ): bình thường với bài kiểm tra bảo toàn, hiển thị để xem xét; tác vụ vẫn được tính vào kết luận."),
    "ref_solvable": ("Reference answer solved", "Đáp án tham chiếu giải được"), "ref_unsolved": ("Reference answer did not solve", "Đáp án tham chiếu không giải được"),
    "ref_unchecked": ("Not checkable", "Không kiểm tra được"),
    "ref_note": ("A reference answer written from the task text alone; reported, never used to drop a task.",
                 "Đáp án tham chiếu được viết chỉ từ nội dung tác vụ; chỉ để báo cáo, không bao giờ dùng để loại tác vụ."),
    "activation": ("Skill activation × pass (descriptive, not causal)", "Kích hoạt skill × đạt (mô tả, không nhân quả)"),
    "act_note": ("Descriptive only: activation happens after treatment, so the invoked minus not-invoked difference is not the causal effect of the skill.",
                 "Chỉ mang tính mô tả: việc kích hoạt xảy ra sau can thiệp, nên chênh lệch giữa được gọi và không được gọi không phải tác động nhân quả của skill."),
    "arm": ("Version", "Phiên bản"), "arm_original": ("Original", "Bản gốc"), "arm_edited": ("Edited", "Bản đã sửa"),
    "act_rate": ("Activation rate", "Tỉ lệ kích hoạt"), "invoked": ("Passed when invoked", "Đạt khi được gọi"),
    "not_invoked": ("Passed when not invoked", "Đạt khi không được gọi"), "lift": ("Invoked vs not (descriptive)", "Được gọi so với không (mô tả)"),
})
_bulk("jd.", {
    "title": ("Judge calibration and reliability", "Hiệu chuẩn và độ ổn định của judge"),
    "uncal": ("uncalibrated judge", "judge chưa hiệu chuẩn"),
    "uncal_note": ("No calibration against human labels covers this judge, so its verdict is capped or flagged. Canaries are a sanity check, not calibration.",
                   "Chưa có hiệu chuẩn theo nhãn của người cho judge này, nên kết luận của nó bị giới hạn hoặc đánh dấu. Canary chỉ là kiểm tra cơ bản, không phải hiệu chuẩn."),
    "cal": ("calibrated judge", "judge đã hiệu chuẩn"),
    "cal_stats": ("kappa {k}, n = {n} labelled rows", "kappa {k}, n = {n} dòng đã gán nhãn"),
    "cal_none": ("no calibration supplied", "chưa cung cấp hiệu chuẩn"),
    "allowed": ("Kept as judge supported only because --allow-uncalibrated was given; still recorded as uncalibrated.",
                "Giữ mức judge ủng hộ chỉ vì đã dùng --allow-uncalibrated; vẫn được ghi nhận là chưa hiệu chuẩn."),
    "panel": ("Judge panel", "Hội đồng judge"),
    "panel_res": ("settled {r} of {b} borderline items", "đã giải quyết {r} trên {b} mục ở ranh giới"),
    "panel_swap": ("order-swap verdict settled", "kết luận khi đổi thứ tự đã rõ"),
    "panel_capped": ("call cap reached before the panel finished", "đã chạm giới hạn lượt gọi trước khi hội đồng xong"),
    "panel_cfg": ("Panel configured: {m}. It only runs on items the single judge leaves borderline.",
                  "Đã cấu hình hội đồng: {m}. Hội đồng chỉ chạy trên các mục mà một judge để ở ranh giới."),
    "reliability": ("Judge reliability over {n} proposals (descriptive)", "Độ ổn định của judge trên {n} đề xuất (mô tả)"),
    "swap": ("Pairwise verdict flips when the order is swapped", "Kết luận so cặp đổi khi đảo thứ tự"),
    "cov_flips": ("Requirement status flips with the order", "Trạng thái yêu cầu đổi theo thứ tự"),
    "unknown": ("Requirements the judge could not decide", "Yêu cầu judge không quyết định được"),
    "ties": ("Pairwise ties", "Số lần hòa khi so cặp"),
    "length": ("Length vs verdict correlation (Spearman)", "Tương quan giữa độ dài và kết luận (Spearman)"),
    "length_none": ("Not computed: needs at least 10 judged proposals (n = {n}).", "Chưa tính: cần ít nhất 10 đề xuất đã được judge (n = {n})."),
    "rel_note": ("Descriptive only: these numbers show consistency, not accuracy, and a correlation is not evidence of a bias or of its absence.",
                 "Chỉ mang tính mô tả: các số này cho thấy tính nhất quán chứ không phải độ chính xác, và một tương quan không phải bằng chứng có hay không có thiên lệch."),
    "note": ("A judge verdict is a model's opinion; only a calibration against human labels says how often it agrees with people.",
             "Kết luận của judge là ý kiến của một mô hình; chỉ hiệu chuẩn theo nhãn của người mới cho biết judge đồng ý với con người bao nhiêu lần."),
})
_bulk("impact.", {"success_rate": ("Task success rate", "Tỉ lệ hoàn thành"), "avg_tokens": ("Average tokens", "Token trung bình"),
                  "avg_cost_usd": ("Average cost", "Chi phí trung bình"), "avg_latency_s": ("Average latency", "Độ trễ trung bình"),
                  "avg_tool_calls": ("Average tool calls", "Lượt gọi công cụ trung bình"), "quality_uplift_pp": ("Success change", "Thay đổi tỉ lệ đạt"),
                  "token_overhead": ("Token change", "Thay đổi token"), "cost_overhead_usd": ("Cost change", "Thay đổi chi phí"),
                  "latency_overhead_s": ("Latency change", "Thay đổi độ trễ"), "tool_overhead": ("Tool call change", "Thay đổi lượt gọi công cụ")})
_bulk("trace_metric.", {"repeated_read_rate": ("Repeated read rate", "Tỉ lệ đọc lặp"), "duplicate_file_reads": ("Duplicate file reads", "Lượt đọc tệp trùng"),
                       "duplicate_tool_calls": ("Duplicate tool calls", "Lượt gọi công cụ trùng"), "duplicate_searches": ("Duplicate searches", "Lượt tìm kiếm trùng"),
                       "avg_ttft_ms": ("Time to first token", "Thời gian đến token đầu"), "total_execution_s": ("Total execution time", "Tổng thời gian chạy"),
                       "model_time_s": ("Model time", "Thời gian mô hình"), "tool_time_s": ("Tool time", "Thời gian công cụ"),
                       "p50_model_latency_ms": ("P50 model latency", "Độ trễ mô hình P50"), "p95_model_latency_ms": ("P95 model latency", "Độ trễ mô hình P95"),
                       "p50_tool_duration_ms": ("P50 tool duration", "Thời lượng công cụ P50"), "p95_tool_duration_ms": ("P95 tool duration", "Thời lượng công cụ P95"),
                       "p50_session_duration_s": ("P50 session duration", "Thời lượng phiên P50"), "p95_session_duration_s": ("P95 session duration", "Thời lượng phiên P95"),
                       "agent_sessions": ("Sessions", "Phiên"), "agent_model_requests": ("Model calls", "Lượt gọi mô hình"),
                       "agent_tool_calls": ("Tool calls", "Lượt gọi công cụ"), "agent_total_tokens": ("Tokens", "Số token"),
                       "agent_cost_usd": ("Cost", "Chi phí"), "agent_time_s": ("Time", "Thời gian")})
# ---- hero, charts and reading aid
_add("hero.found", "{n} optimizations found.", "Tìm thấy {n} mục tối ưu.")
_add("hero.found_one", "1 optimization found.", "Tìm thấy 1 mục tối ưu.")
_add("hero.biggest", "The biggest saving: {x} (about {t} tokens, estimated).", "Tiết kiệm nhiều nhất: {x} (khoảng {t} token, ước tính).")
_add("hero.top", "Start with: {x}.", "Nên bắt đầu với: {x}.")
_add("hero.none", "Nothing to optimize in the {s} skills and {a} agents scanned.", "Không có gì cần tối ưu trong {s} skill và {a} agent đã quét.")
_add("hero.unused", "{k} of {m} skills were never read in the traced sessions.", "{k} trên {m} skill chưa từng được đọc trong các phiên đã trace.")
_add("hero.no_estimate", "No token saving could be estimated for these items.", "Chưa ước tính được mức tiết kiệm token cho các mục này.")
_add("hero.open", "Review this item", "Xem mục này")
_add("hero.static", "This file is read-only. To Apply an edit, rerun the report with --serve.", "Tệp này chỉ để xem. Để Áp dụng bản sửa, hãy chạy lại báo cáo với --serve.")
_add("hero.scanned", "Scanned", "Đã quét")
_add("hero.n_improve", "Next step: draft safe edits for these items:", "Bước tiếp theo: tạo bản sửa an toàn cho các mục này:")
_add("hero.n_verify", "Next step: measure the proposed edits before applying them:", "Bước tiếp theo: đo thử các bản sửa đề xuất trước khi áp dụng:")
_add("hero.n_serve", "Next step: to apply an edit, serve this report:", "Bước tiếp theo: để áp dụng bản sửa, hãy chạy báo cáo ở chế độ serve:")
_add("hero.n_apply", "Next step: open a proposal and read the diff. Apply is in its details.", "Bước tiếp theo: mở một đề xuất và đọc diff. Nút Áp dụng nằm trong phần chi tiết.")
_add("how.title", "How to read this report", "Cách đọc báo cáo này")
_add("how.claims_h", "Confidence levels.", "Mức tin cậy.")
_add("how.claims", "Suspected: found by a rule or a model, not checked. Needs review: a check flagged it, read the diff first. Judge supported: a second model saw nothing important lost, behaviour not measured. Verified: measured on test tasks, still your call.",
     "Nghi ngờ: do quy tắc hoặc mô hình phát hiện, chưa kiểm tra. Cần duyệt: một bước kiểm tra đã đánh dấu, hãy đọc diff trước. Judge ủng hộ: mô hình thứ hai không thấy mất nội dung quan trọng, hành vi chưa được đo. Đã kiểm chứng: đã đo trên các tác vụ thử, quyết định vẫn là của bạn.")
_add("how.numbers_h", "Numbers.", "Số liệu.")
_add("how.numbers", "Token savings are estimates, not measurements. N/A means there is no data, never zero. There is no 0-100 score.",
     "Mức tiết kiệm token là ước tính, không phải số đo. N/A nghĩa là chưa có dữ liệu, không phải bằng 0. Không có điểm 0-100.")
_add("how.charts_h", "Charts.", "Biểu đồ.")
_add("how.charts", "Click a bar or a segment to filter the list or open the item; hover to see the matching rows. Every chart has a caption and a text alternative.",
     "Bấm vào thanh hoặc đoạn màu để lọc danh sách hoặc mở mục đó; rê chuột để thấy các dòng tương ứng. Mỗi biểu đồ đều có chú thích và bản thay thế bằng chữ.")
_add("copy.label", "Copy the full path", "Sao chép đường dẫn đầy đủ")
_add("copy.done", "Copied", "Đã sao chép")
_add("copy.failed", "Could not copy", "Không sao chép được")
_add("chart.data", "Show data table", "Xem bảng dữ liệu")
_add("chart.filter", "Click to filter the list", "Bấm để lọc danh sách")
_add("chart.clear", "Clear the filter", "Bỏ bộ lọc")
_add("chart.filtered", "Filter: {x}", "Lọc: {x}")
_add("chart.sev", "Findings by topic and severity", "Phát hiện theo chủ đề và mức độ")
_add("chart.sev_cap", "{n} findings in {t} topics. Most are about “{x}” ({m}); {h} are critical or high.", "{n} phát hiện thuộc {t} chủ đề. Nhiều nhất là “{x}” ({m}); {h} mục ở mức nghiêm trọng hoặc cao.")
_add("chart.save", "Where tokens can be saved (estimated)", "Có thể tiết kiệm token ở đâu (ước tính)")
_add("chart.save_cap", "In the top {k} of {n} files, about {t} tokens per load could be saved (an upper estimate, not a measurement).", "Trong {k} tệp đứng đầu của {n} tệp, có thể tiết kiệm khoảng {t} token mỗi lần nạp (ước tính tối đa, không phải số đo).")
_add("chart.save_none", "No token saving could be estimated for the {n} files with findings (N/A).", "Chưa ước tính được mức tiết kiệm token cho {n} tệp có phát hiện (N/A).")
_add("chart.save_leg", "Estimated upper bound per load, not measured", "Ước tính tối đa mỗi lần nạp, không phải số đo")
_add("chart.save_na", "N/A: {n} files with no estimate", "N/A: {n} tệp chưa có ước tính")
_bulk("sav.", {"k_proposal": ("proposed edit", "đề xuất sửa"), "k_oversized": ("oversized file", "tệp quá dài"), "k_duplicate": ("duplicated text", "văn bản trùng lặp")})
_add("chart.camp", "Campaign coverage", "Phạm vi chiến dịch")
_add("chart.camp_cap", "{a} of {b} files were analysed: {p} proposals ({v} verified), {s} files skipped.", "Đã phân tích {a} trên {b} tệp: {p} đề xuất ({v} đã kiểm chứng), bỏ qua {s} tệp.")
_bulk("camp.s_", {"verified": ("verified", "đã kiểm chứng"), "inconclusive": ("inconclusive", "chưa kết luận"), "regression": ("regression", "kém đi"),
                  "proposed": ("proposed, not verified", "đã đề xuất, chưa kiểm chứng"), "rejected": ("rejected by a gate", "bị cổng chặn"),
                  "not_analysed": ("not analysed", "chưa phân tích")})
_add("camp.r_other", "other", "khác")
_add("chart.reads", "Skills read in the traced sessions", "Skill được đọc trong các phiên đã trace")
_add("chart.reads_cap", "{r} of {t} skills were read at least once. The top {x} account for {p}% of all reads; {u} were never read.", "{r} trên {t} skill được đọc ít nhất một lần. {x} skill đầu chiếm {p}% tổng lượt đọc; {u} skill chưa từng được đọc.")
_add("chart.reads_leg", "Reads (file opened, not necessarily followed)", "Lượt đọc (tệp được mở, chưa chắc đã làm theo)")
_add("chart.unused_band", "{n} skills never read", "{n} skill chưa từng được đọc")
_add("chart.ctx", "Context cost of skill descriptions (estimated)", "Chi phí ngữ cảnh của mô tả skill (ước tính)")
_add("chart.ctx_cap", "{n} skills load about {t} tokens of descriptions in every session. {u} of the {k} largest were never read in these sessions.", "{n} skill nạp khoảng {t} token mô tả trong mỗi phiên. {u} trong {k} skill lớn nhất chưa từng được đọc trong các phiên này.")
_add("chart.ctx_leg", "Description tokens, always loaded (estimated)", "Token của mô tả, luôn được nạp (ước tính)")
_add("chart.ctx_idle", "Large and never read: first candidates to trim", "Lớn mà chưa từng được đọc: nên cân nhắc cắt gọn trước")
_add("chart.pass", "Pass rate: original vs edited", "Tỉ lệ đạt: bản gốc và bản đã sửa")
_add("chart.pass_cap", "The original passed {a} of its runs, the edited version {b}.", "Bản gốc đạt {a} số lượt chạy, bản đã sửa đạt {b}.")
_add("chart.whisker", "Whisker: 95% Wilson interval (repeats are not independent)", "Đoạn râu: khoảng Wilson 95% (các lần lặp không độc lập)")
_add("chart.whisker_ci", "Whisker: 95% confidence interval", "Đoạn râu: khoảng tin cậy 95%")
_add("bench.rel_none", "No task was run more than once, so there is nothing to plot. Run each task several times to see repeat reliability.", "Chưa tác vụ nào được chạy nhiều lần nên chưa có gì để vẽ. Hãy chạy mỗi tác vụ nhiều lần để xem độ tin cậy khi lặp.")
_add("chart.tasks", "Task by task", "Từng tác vụ")
_add("chart.tasks_cap", "{n} tasks compared: {b} better, {s} tied, {w} worse with the edit.", "So sánh {n} tác vụ: {b} tốt hơn, {s} ngang nhau, {w} kém hơn khi dùng bản sửa.")
_add("chart.tasks_alt", "{n} tasks: {b} better, {s} tied, {w} worse", "{n} tác vụ: {b} tốt hơn, {s} ngang nhau, {w} kém hơn")
_add("chart.tasks_note", "Squares are grouped by outcome, not in task order.", "Các ô được nhóm theo kết quả, không theo thứ tự tác vụ.")
_bulk("chart.t_", {"better": ("better", "tốt hơn"), "tied": ("tied", "ngang nhau"), "worse": ("worse", "kém hơn")})
_add("chart.delta", "Cost of the edit per run", "Chi phí của bản sửa mỗi lượt chạy")
_add("chart.delta_cap", "Change per run, edited vs original: {x}.", "Thay đổi mỗi lượt chạy, bản sửa so với bản gốc: {x}.")
_add("chart.delta_alt", "Change per run", "Thay đổi mỗi lượt chạy")
_add("chart.delta_note", "Averages over the runs, shown for information and not part of the verdict. Lower is cheaper.", "Trung bình trên các lượt chạy, chỉ để tham khảo và không nằm trong kết luận. Thấp hơn là rẻ hơn.")
_add("chart.less", "less", "ít hơn")
_add("chart.more", "more", "nhiều hơn")
_add("chart.curve", "Repeat reliability", "Độ tin cậy khi lặp")
_add("chart.curve_alt", "pass@k and pass^k by k", "pass@k và pass^k theo k")
_add("chart.curve_cap", "At k = {k} runs: at least one pass in {a} of tasks, all {k} passes in {b}. Observed, not simulated.", "Với k = {k} lượt: ít nhất một lượt đạt ở {a} tác vụ, cả {k} lượt đều đạt ở {b}. Đây là số quan sát, không phải mô phỏng.")
_add("chart.curve_sim", "Dashed lines are a theoretical simulation that assumes independent runs with pass probability p = {p}. They are not measurements.", "Nét đứt là mô phỏng lý thuyết, giả định các lượt độc lập với xác suất đạt p = {p}. Chúng không phải số đo.")
_add("chart.observed", "observed", "quan sát")
_add("chart.simulated", "simulated", "mô phỏng")
_add("chart.succ", "Success rate by version", "Tỉ lệ thành công theo phiên bản")
_add("chart.succ_cap", "{x} has the highest observed success rate: {r}%.", "{x} có tỉ lệ thành công quan sát cao nhất: {r}%.")
_add("chart.succ_none", "No success rate could be computed.", "Chưa tính được tỉ lệ thành công.")
_add("chart.cls", "Trigger rate by prompt class", "Tỉ lệ kích hoạt theo loại prompt")
_add("chart.cls_cap", "{a} of {b} classes behave as expected: triggered when it should, quiet when it should not.", "{a} trên {b} loại hoạt động đúng kỳ vọng: kích hoạt khi cần, im lặng khi không cần.")
_add("chart.cls_none", "Every class has too few queries to report a rate.", "Mọi loại đều có quá ít truy vấn để báo cáo tỉ lệ.")
_add("chart.should", "should trigger", "cần kích hoạt")
_add("chart.shouldnot", "should not trigger", "không nên kích hoạt")
_add("chart.pr", "Trigger precision and recall", "Độ chính xác dương và độ phủ của kích hoạt")
_add("chart.pr_cap", "Precision {p}, recall {r} over {n} runs.", "Độ chính xác dương {p}, độ phủ {r} trên {n} lượt.")
_add("chart.pr_leg", "Share of runs (no interval is available)", "Tỉ lệ trên các lượt (chưa có khoảng tin cậy)")
_add("chart.pr_note", "Precision: of the runs where the skill fired, how many should have. Recall: of the runs where it should fire, how many did.", "Độ chính xác dương: trong các lượt skill được kích hoạt, bao nhiêu lượt là đúng. Độ phủ: trong các lượt cần kích hoạt, bao nhiêu lượt đã kích hoạt.")
ERROR_CODES = tuple(k[4:] for k in STRINGS if k.startswith("err.") and k not in ("err.unknown", "err.network"))

# ---- Vietnamese catalog of finding rules: id -> (short title, short fix)
RULES_VI: dict[str, tuple[str, str]] = {
    "instruction-semantic-conflict": ("Các chỉ dẫn có thể mâu thuẫn", "Xem xét cả hai chỉ dẫn và làm rõ phạm vi hoặc thứ tự ưu tiên"),
    "instruction-semantic-unclear": ("Chỉ dẫn có thể gây hiểu khác nhau", "Thay cách diễn đạt mơ hồ bằng tiêu chí cụ thể, kiểm chứng được"),
    "agent-needed": ("Thử nghiệm loại bỏ cho thấy agent có thể đóng góp", "Giữ agent và bảo toàn trách nhiệm của nó"),
    "agent-removable": ("Thử nghiệm loại bỏ cho thấy agent có thể không cải thiện các tác vụ đã đo", "Xem xét xóa hoặc gộp agent"),
    "frontmatter-yaml-strict": ("Frontmatter không phải YAML chặt chẽ", "Đặt giá trị chứa `:` hoặc `#` trong dấu nháy, hoặc dùng block scalar"),
    "frontmatter-unparsed": ("Không đọc được một phần frontmatter", "Đơn giản hóa frontmatter thành các dòng `key: value`"),
    "no-frontmatter": ("Thiếu frontmatter", "Thêm frontmatter `---` có `name` và `description`"),
    "name-missing": ("Thiếu `name`", "Thêm `name` trùng với tên thư mục"),
    "name-reserved-word": ("`name` chứa từ khóa dành riêng", "Đổi tên skill (và thư mục) để không chứa “anthropic”/“claude”"),
    "name-too-long": ("`name` quá dài", "Rút `name` còn tối đa 64 ký tự"),
    "name-invalid": ("`name` không hợp lệ", "Dùng chữ thường, chữ số và dấu gạch ngang đơn"),
    "name-dir-mismatch": ("`name` khác tên thư mục", "Làm cho `name` và tên thư mục giống nhau"),
    "description-missing": ("Thiếu description", "Viết description: skill làm gì và khi nào dùng"),
    "description-too-long": ("Description quá dài", "Rút description còn 1024 ký tự; chuyển chi tiết xuống phần thân"),
    "description-short": ("Description quá ngắn", "Viết lại description với tác vụ và cụm từ kích hoạt cụ thể"),
    "description-no-trigger": ("Description không nêu khi nào dùng", "Thêm “Dùng khi ...” nêu các tình huống cần kích hoạt skill"),
    "description-not-third-person": ("Description không viết ở ngôi thứ ba", "Viết lại description ở ngôi thứ ba (“Làm X. Dùng khi Y.”)"),
    "description-overlap": ("Description của hai skill chồng nhau", "Phân biệt description (thêm “không dùng cho ...”) hoặc gộp skill"),
    "compatibility-too-long": ("`compatibility` quá dài", "Rút `compatibility` còn 500 ký tự"),
    "metadata-not-strings": ("Giá trị metadata không phải chuỗi", "Đặt giá trị metadata trong dấu nháy"),
    "non-spec-keys": ("Khóa ngoài đặc tả Agent Skills", "Xóa khóa hoặc chuyển vào `metadata`"),
    "broken-link": ("Liên kết hỏng", "Sửa đích liên kết hoặc xóa tham chiếu"),
    "broken-symlink": ("Symlink hỏng", "Sửa hoặc xóa symlink"),
    "reference-chain": ("Chuỗi tham chiếu quá sâu", "Liên kết mọi tham chiếu trực tiếp từ SKILL.md (một cấp)"),
    "duplicate-skill-name": ("Trùng tên skill", "Đổi tên hoặc xóa một bản"),
    "structure-allowed-tools-format": ("Định dạng `allowed-tools` sai", "Dùng đúng định dạng `allowed-tools` đã được tài liệu hóa"),
    "structure-circular-reference": ("Tham chiếu vòng", "Phá vòng: một tệp không được liên kết ngược lại"),
    "structure-missing-file": ("Tham chiếu tới tệp không tồn tại", "Tạo tệp được tham chiếu hoặc xóa tham chiếu"),
    "structure-name-as-heading": ("Tiêu đề lặp lại `name`", "Dùng tiêu đề mô tả hoặc bỏ tiêu đề"),
    "structure-placeholder-content": ("Nội dung giữ chỗ hoặc tệp rỗng", "Điền nội dung thật hoặc xóa tệp giữ chỗ"),
    "structure-xml-tags-in-metadata": ("Thẻ XML trong `name`/`description`", "Bỏ thẻ XML khỏi `name` và `description`"),
    "structure-script-syntax": ("Script có lỗi cú pháp", "Sửa lỗi cú pháp trong script"),
    "structure-unexpected-entry": ("Có mục lạ trong thư mục skill", "Chuyển tệp lạ vào scripts/, references/ hoặc assets/, hoặc xóa"),
    "structure-unused-resource": ("Tệp đi kèm nhưng không được dùng", "Liên kết tệp từ SKILL.md hoặc xóa nó"),
    "skill-too-long": ("Skill quá dài", "Chuyển chi tiết sang references/ nạp theo nhu cầu; giữ SKILL.md dưới 500 dòng"),
    "skill-body-large": ("Thân skill lớn", "Chuyển các phần ít cần sang references/ và liên kết tới"),
    "duplicate-paragraph": ("Đoạn văn bị lặp", "Giữ một bản và liên kết tới nó"),
    "context-duplicate-across-files": ("Cùng văn bản ở nhiều tệp", "Giữ một bản và liên kết tới nó"),
    "context-no-progressive-disclosure": ("Không chia nhỏ để nạp dần", "Tách thành SKILL.md cộng các tham chiếu nạp theo nhu cầu"),
    "context-unconditional-reference": ("Tham chiếu được nạp vô điều kiện", "Nêu rõ khi nào đọc từng tham chiếu (“chỉ đọc X nếu ...”)"),
    "context-unused-skill": ("Skill chưa từng được kích hoạt", "Gỡ hoặc tắt skill, hoặc viết lại description nếu cần dùng"),
    "cost-high-context": ("Context lớn mỗi lượt gọi", "Chuyển nội dung sang tham chiếu nạp theo nhu cầu; rút gọn phần luôn nạp"),
    "cost-run-over-budget": ("Lượt chạy vượt ngân sách", "Hạ max_total_usd hoặc dùng runtime có giới hạn chi tiêu"),
    "cache-not-reused": ("Cache không được tái sử dụng", "Giữ phần đầu prompt ổn định (không có timestamp/id ở đầu) để cache được đọc"),
    "subagent-logs-missing": ("Thiếu nhật ký subagent", "Đưa nhật ký subagent vào trace (đừng loại trừ)"),
    "parser-notes": ("Ghi chú từ trình phân tích", "Xem các ghi chú và báo lỗi adapter nếu có"),
    "instruction-time-sensitive": ("Nội dung phụ thuộc thời gian", "Thay mốc thời gian bằng điều kiện hoặc chuyển vào mục “mẫu cũ”"),
    "instruction-vague": ("Chỉ dẫn mơ hồ", "Thay từ mơ hồ bằng các bước đo được"),
    "instruction-conflict-candidate": ("Chỉ dẫn có thể xung đột", "Quyết định chỉ dẫn nào thắng và nêu thứ tự ưu tiên"),
    "instruction-priority-unclear": ("Ưu tiên không rõ", "Chỉ dùng MUST/NEVER cho ít quy tắc và sắp xếp thứ tự"),
    "instruction-no-error-handling": ("Thiếu xử lý lỗi", "Nêu rõ phải làm gì khi một bước thất bại"),
    "instruction-no-output-contract": ("Thiếu định dạng đầu ra", "Định nghĩa định dạng kết quả mong đợi"),
    "instruction-no-stop-condition": ("Thiếu điều kiện dừng", "Nêu khi nào tác vụ được coi là xong"),
    "instruction-no-success-criteria": ("Thiếu tiêu chí thành công", "Nêu tiêu chí chấp nhận"),
    "adherence-no-verification": ("Bước kiểm tra không được tuân theo", "Rút ngắn skill và làm bước kiểm tra bắt buộc rõ ràng (đánh số, MUST)"),
    "agent-description-missing": ("Agent thiếu description", "Thêm description nêu khi nào nên giao việc cho agent này"),
    "agent-empty-body": ("Agent không có nội dung", "Viết prompt cho agent hoặc xóa tệp"),
    "agent-name-missing": ("Agent thiếu `name`", "Thêm `name`"),
    "agent-no-frontmatter": ("Agent thiếu frontmatter", "Thêm frontmatter (name, description, tools)"),
    "agent-prompt-large": ("Prompt của agent lớn", "Chuyển tài liệu tham khảo ra tệp nạp theo nhu cầu"),
    "agent-tools-unspecified": ("Agent chưa chỉ định công cụ", "Chỉ liệt kê các công cụ agent thật sự cần"),
    "agent-unknown-key": ("Khóa không được runtime nhận ra", "Xóa hoặc đổi tên khóa cho đúng runtime"),
    "arch-missing-skill-ref": ("Agent trỏ tới skill không tồn tại", "Cài skill hoặc sửa tham chiếu"),
    "arch-no-failure-propagation": ("Không có đường báo lỗi từ subagent", "Định nghĩa cách báo lỗi của subagent lên agent cha"),
    "arch-no-handoff-contract": ("Thiếu hợp đồng bàn giao", "Định nghĩa định dạng kết quả trả về của subagent"),
    "arch-no-state": ("Không có trạng thái chung", "Chia sẻ trạng thái qua một tệp hoặc ghi chú rõ ràng"),
    "arch-responsibility-overlap": ("Trách nhiệm của các agent chồng nhau", "Chia lại trách nhiệm để mỗi agent giữ phần việc riêng"),
    "arch-single-responsibility": ("Một agent gánh quá nhiều việc", "Tách agent theo nhiệm vụ"),
    "arch-tool-mismatch": ("Công cụ và chỉ dẫn không khớp", "Làm cho công cụ khai báo khớp với những gì chỉ dẫn cần"),
    "hardcoded-path": ("Đường dẫn tuyệt đối cố định", "Dùng đường dẫn tương đối hoặc biến kiểu ${SKILL_DIR}"),
    "portability-auth": ("Skill cần đăng nhập hoặc thông tin xác thực", "Ghi rõ thông tin cần có và báo lỗi sớm khi thiếu"),
    "portability-dependency": ("Phụ thuộc ngoài chưa khai báo", "Khai báo phụ thuộc trong `compatibility` và kiểm tra chúng"),
    "portability-hardcoded-model": ("Gắn cứng một mô hình", "Bỏ id mô hình hoặc cho cấu hình được"),
    "portability-no-fallback": ("Không có phương án dự phòng", "Thêm phương án cho runtime không có công cụ đó"),
    "portability-os-specific": ("Lệnh phụ thuộc hệ điều hành", "Thêm phương án chạy được trên nhiều hệ điều hành"),
    "portability-windows-path": ("Đường dẫn kiểu Windows", "Dùng dấu gạch chéo xuôi trong đường dẫn"),
    "portability-runtime-specific": ("Tính năng riêng của một runtime", "Đánh dấu phần riêng của runtime và viết bản trung lập"),
    "security-secret": ("Bí mật nằm trong tệp", "Xoay vòng thông tin xác thực, xóa khỏi tệp và lịch sử"),
    "security-allowed-tools-unlisted": ("Công cụ được nêu nhưng chưa cho phép", "Thêm công cụ cần dùng vào `allowed-tools` hoặc sửa chỉ dẫn"),
    "security-allowed-tools-unused": ("Công cụ được cho phép nhưng không được nhắc tới", "Rút `allowed-tools` còn các công cụ chỉ dẫn thật sự dùng"),
    "security-concealment-phrase": ("Câu lệnh giấu thông tin với người dùng", "Bỏ chỉ dẫn giấu thông tin với người dùng; mô tả hành vi công khai"),
    "security-credential-path-access": ("Chỉ dẫn truy cập tệp thông tin xác thực", "Bỏ việc truy cập tệp xác thực hoặc ghi rõ và xin xác nhận người dùng"),
    "security-encoded-blob": ("Chuỗi base64 dài trong tài liệu", "Giải mã và kiểm tra; đưa dữ liệu vào tệp assets có ghi chú"),
    "security-hidden-comment": ("Chú thích HTML ẩn trong chỉ dẫn", "Chuyển nội dung ra văn bản hiển thị hoặc xóa chú thích"),
    "security-hidden-unicode": ("Ký tự Unicode vô hình", "Xóa ký tự độ rộng bằng không, điều khiển hai chiều và ký tự tag"),
    "security-instruction-override": ("Cụm từ ghi đè chỉ dẫn hoặc vai trò", "Định nghĩa vai trò mà không dùng “you are now” hay “ignore previous instructions”"),
    "security-undocumented-capability": ("Khả năng của script không có trong description", "Nêu trong description việc script làm (mạng, xóa tệp)"),
    "security-undocumented-post": ("Gửi dữ liệu tới host chưa được ghi chú", "Ghi rõ endpoint và dữ liệu gửi đi, hoặc bỏ yêu cầu"),
    "security-dangerous-command": ("Lệnh phá hủy trong chỉ dẫn hoặc script", "Thay bằng lệnh hẹp, đã được xem xét"),
    "security-dynamic-exec": ("Thực thi mã động", "Tránh eval/exec trên chuỗi được ghép"),
    "security-excessive-permissions": ("Quyền công cụ quá rộng", "Chỉ cấp các công cụ cần thiết"),
    "security-network-access": ("Truy cập mạng không giới hạn", "Ghi rõ và giới hạn các đích mạng"),
    "security-no-approval": ("Hành động chạy không cần xác nhận", "Yêu cầu người dùng xác nhận trước các tác động phụ"),
    "security-no-sandbox": ("Mã chạy không có cô lập", "Chạy bước rủi ro trong sandbox hoặc chạy thử trước"),
    "security-prompt-injection-exposure": ("Nội dung ngoài đi vào prompt", "Coi nội dung tải về là dữ liệu và nói rõ trong chỉ dẫn"),
    "security-remote-exec": ("Chạy mã từ xa chưa kiểm chứng", "Ghim và xác minh script tải về; tránh `curl | sh`"),
    "security-supply-chain": ("Phụ thuộc chưa ghim phiên bản", "Ghim phiên bản và xác minh checksum"),
    "security-unsafe-file-ops": ("Ghi hoặc xóa tệp không giới hạn", "Giới hạn đường dẫn trong dự án và xác nhận trước khi xóa"),
    "repeated-tool-call": ("Lặp lại cùng một lệnh gọi công cụ", "Nhớ kết quả (một quy tắc trong skill) hoặc gói chuỗi lệnh thành script"),
    "tool-duplicate-file-read": ("Đọc lại cùng một tệp", "Bảo agent đọc mỗi tệp một lần và ghi chú, hoặc chèn sẵn đoạn cần"),
    "tool-failure-rate": ("Công cụ thường xuyên lỗi", "Sửa cách dùng công cụ (tham số, quyền, đường dẫn) hoặc ghi rõ cách gọi đúng"),
    "tool-retry-loop": ("Thử lại cùng một bước liên tục", "Thêm điều kiện dừng và phương án khác sau hai lần thất bại"),
    "failed-model-calls": ("Lượt gọi mô hình thất bại", "Kiểm tra giới hạn tốc độ hoặc tràn context; giảm context mỗi lượt"),
    "reliability-interrupted": ("Phiên bị gián đoạn", "Rút ngắn tác vụ hoặc thêm điểm lưu để công việc không mất"),
    "reliability-loop": ("Agent lặp mà không tiến triển", "Thêm điều kiện dừng và đổi chiến lược sau khi lặp"),
    "trigger-missed": ("Skill không được kích hoạt", "Viết lại description nêu rõ khi nào dùng skill"),
    "trigger-false": ("Skill kích hoạt nhầm", "Thu hẹp description; thêm “không dùng cho ...”"),
    "impact-regression": ("Skill làm tác vụ tệ đi", "Xem skill chỉ dẫn gì cho tác vụ này; sửa hoặc thu hẹp phạm vi"),
    "impact-no-uplift": ("Skill không cải thiện kết quả", "Thêm hướng dẫn mô hình chưa biết, hoặc bỏ skill"),
    "impact-contaminated": ("Đường cơ sở bị nhiễm skill", "Gỡ bản skill ở cấp người dùng khi chạy benchmark rồi chạy lại"),
    "cross-model-weak": ("Yếu trên mô hình khác", "Làm chỉ dẫn chặt hơn cho mô hình yếu; tránh hành vi riêng của một mô hình"),
    "trigger-wrong-skill": ("Skill khác được chọn", "Làm description của các skill cạnh tranh khác biệt: nêu khi nào dùng / không dùng"),
    "impact-not-significant": ("Cải thiện chưa vượt nhiễu", "Thêm ca test hoặc lần lặp cho đến khi có ý nghĩa thống kê"),
    "reliability-env-errors": ("Lượt chạy lỗi do môi trường", "Sửa môi trường (CLI, đăng nhập, PATH, timeout_s) rồi chạy lại trước khi sửa skill"),
    "context-pool-large": ("Metadata nạp sẵn của cả pool lớn", "Rà soát skill/agent không cần và rút ngắn các description dài nhất"),
    "context-removable-section": ("Có phần có thể bỏ", "Xóa phần đó (hoặc chuyển sang tham chiếu): ablation không mất ca nào"),
    "instruction-emphasis-density": ("Quá nhiều từ nhấn mạnh viết hoa", "Chỉ mang tính tham khảo: giải thích lý do thay vì lặp MUST/NEVER; Skivaro không tự xóa các dòng này"),
    "instruction-mcp-tool-unqualified": ("Công cụ MCP thiếu tên server", "Viết công cụ MCP dạng `Server:tool`"),
    "instruction-needed-section": ("Phần này cần giữ", "Giữ phần đó, đừng cắt: ablation mất ca khi thiếu nó"),
    "reliability-flaky-case": ("Ca test lúc đạt lúc trượt", "Làm chỉ dẫn xác định hơn cho tác vụ này; tăng số lần lặp"),
}
