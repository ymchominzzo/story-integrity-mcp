#!/usr/bin/env python3
"""story-integrity-mcp — thin MCP stdio proxy for the story-integrity-check Actor.

This repository contains NO engine code. It exposes exactly one MCP tool,
``check_story``, whose schema describes the request/response contract and whose
implementation forwards the arguments over HTTPS to the remote
``story-integrity-check`` Apify Actor (``run-sync-get-dataset-items``). The
deterministic engine runs remotely and its source remains private.

Environment variables
---------------------
APIFY_TOKEN                  Apify API token (required; never hard-code it).
STORY_INTEGRITY_ACTOR_ID     Actor id, e.g. ``username~story-integrity-check``.
STORY_INTEGRITY_APIFY_BASE_URL  Override of ``https://api.apify.com/v2``.
STORY_INTEGRITY_TIMEOUT_SECONDS  Wait limit for one call (default 120).

Run (stdio transport, newline-delimited JSON-RPC 2.0):

    APIFY_TOKEN=... STORY_INTEGRITY_ACTOR_ID=... python3 server.py
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

SERVER_NAME = "story-integrity-mcp"
SERVER_VERSION = "0.1.0"
TOOL_NAME = "check_story"
DEFAULT_APIFY_BASE_URL = "https://api.apify.com/v2"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]

K_PROMPT_BASE = "https://k-prompt.ai.studio/?promptId="
LINKS = {
    "coach": K_PROMPT_BASE + "prompt_1796608332835_uydc48yd2",
    "cover": K_PROMPT_BASE + "prompt_1796608413257_2gbv06frv",
    "pipeline": K_PROMPT_BASE + "prompt_1797649749348_55wg2351b",
}

_INSTRUCTIONS = (
    "check_story runs a deterministic story-continuity gate over a canon and a draft. "
    "Call it before publishing an episode that breaks a declared world rule: it returns "
    "verdict pass | needs_revision | blocked with findings, waivers, waived_codes, "
    "baseline_codes, device_reordered, engine_version and links. The engine runs remotely "
    "behind the story-integrity-check Apify Actor; this proxy stores nothing."
)

# ---------------------------------------------------------------------------
# check_story inputSchema — mirrors the Actor's input contract, no engine logic.
# ---------------------------------------------------------------------------

_POS_EPISODE = {
    "type": "object",
    "description": "① episode_timeline position (reader order): chapter >= 1, scene_order >= 1 (default 1).",
    "required": ["chapter"],
    "properties": {
        "chapter": {"type": "integer", "minimum": 1, "description": "Episode number the reader reaches this scene at."},
        "scene_order": {"type": "integer", "minimum": 1, "description": "Scene order inside the episode (default 1)."},
    },
}

_POS_STAGING = {
    "type": "object",
    "description": "② staging_timeline position (how the scene is presented): cut_order plus narrative_device.",
    "required": ["cut_order"],
    "properties": {
        "cut_order": {"type": "integer", "minimum": 1, "description": "Cut order in the presentation."},
        "narrative_device": {
            "type": "string",
            "enum": ["chronological", "flashback", "flashforward", "parallel_cut", "pov_jump"],
            "description": "Staging device (default chronological); any non-chronological device is isolated from the MONOTONE_BREAK guard.",
        },
        "anchor_episode_ref": {"type": "string", "description": "Referenced scene for a device jump, e.g. \"2-1\"."},
    },
}

_POS_WORLD = {
    "type": "object",
    "description": "③ world_timeline position (when it actually happens in-world): world_time, branch_id, optional personal_time.",
    "required": ["world_time"],
    "properties": {
        "world_time": {"type": "integer", "description": "In-world time in the work's own integer unit."},
        "branch_id": {"type": "string", "description": "Timeline or loop branch id (default \"main\")."},
        "personal_time": {"type": ["integer", "null"], "description": "Character's own elapsed time, if different from world_time."},
    },
}

_BASELINE_CODES = ["MONOTONE_BREAK", "TEMPORAL_CYCLE", "EXCLUSIVE_LOCATION", "IMPOSSIBLE_TRAVEL", "DUPLICATE_ONCE_EVENT"]

_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": (
        "check_story request: canon (declared world exceptions + reader-visible foreshadows) and draft "
        "(3-axis scene positions, exception usages, optional dialogue lines for the voice layer). "
        "Rule-based check only; nothing is executed and nothing is stored."
    ),
    "properties": {
        "canon": {
            "type": "object",
            "description": "Rules the story world has already established. Optional; omit when the draft uses no world exceptions.",
            "properties": {
                "world_exceptions": {
                    "type": "array",
                    "description": "World exceptions that may waive default-reality hard codes. Each needs id, overrides_codes, scope, >= 1 condition, and a cost/limit contract.",
                    "items": {
                        "type": "object",
                        "description": "One declared world exception (requirement ① of the waiver contract).",
                        "required": ["exception_id", "overrides_codes", "scope", "conditions", "cost_or_limit", "visibility"],
                        "properties": {
                            "exception_id": {"type": "string", "description": "Stable id referenced by usages and foreshadows, e.g. \"wx_clock_rewind\"."},
                            "name": {"type": "string", "description": "Human-readable name, e.g. \"역회전 회중시계\"."},
                            "overrides_codes": {
                                "type": "array",
                                "items": {"type": "string", "enum": _BASELINE_CODES},
                                "description": "Baseline hard codes this exception may waive (codes outside this list are never waived).",
                            },
                            "scope": {
                                "type": "object",
                                "description": "Where the exception applies on world_timeline: kind + targets + optional half-open world_time range [from, to).",
                                "required": ["kind", "targets"],
                                "properties": {
                                    "kind": {"type": "string", "enum": ["entity", "location", "timeline"], "description": "Scope kind: entity, location or timeline."},
                                    "targets": {"type": "array", "items": {"type": "string"}, "description": "Target names inside the scope, e.g. [\"윤선의 기억 타임라인\"]."},
                                    "world_time_from": {"type": ["integer", "null"], "description": "Inclusive start of the world_time scope; null = unbounded."},
                                    "world_time_to": {"type": ["integer", "null"], "description": "Exclusive end of the world_time scope; null = unbounded."},
                                },
                            },
                            "conditions": {
                                "type": "array",
                                "description": "Trigger conditions (at least one); every condition_id must appear in a usage's condition_refs.",
                                "items": {
                                    "type": "object",
                                    "required": ["condition_id", "description"],
                                    "properties": {
                                        "condition_id": {"type": "string", "description": "Condition id, e.g. \"cond_clock_turn\"."},
                                        "description": {"type": "string", "description": "What must be true for the exception to trigger."},
                                        "fact_ref": {"type": "string", "description": "Optional canon fact id that states the rule."},
                                    },
                                },
                            },
                            "cost_or_limit": {
                                "type": "object",
                                "description": "The price of using the exception: cost description plus optional cooldown (world_time) and max_uses.",
                                "required": ["cost_id", "kind", "description"],
                                "properties": {
                                    "cost_id": {"type": "string", "description": "Cost id, e.g. \"cx_memory_fragment\"."},
                                    "kind": {"type": "string", "enum": ["cost", "cooldown", "max_uses", "memory_loss", "range_limit", "other"], "description": "Kind of cost or limit."},
                                    "description": {"type": "string", "description": "What the user of the exception pays."},
                                    "cooldown_world_time": {"type": ["integer", "null"], "description": "Minimum world_time between two uses; null = no cooldown."},
                                    "max_uses": {"type": ["integer", "null"], "description": "Maximum number of uses; null = unlimited."},
                                },
                            },
                            "visibility": {"type": "string", "enum": ["author_secret", "reader_visible"], "description": "Whether the rule itself is shown to the reader (metadata only; foreshadows are judged from reader_foreshadows)."},
                            "author_only_note": {"type": "string", "description": "Optional note about what the reader does not know yet."},
                        },
                    },
                },
                "reader_foreshadows": {
                    "type": "array",
                    "description": "Clues about a world exception. Only visibility=\"reader_visible\" with revealed_at strictly before the usage on episode_timeline counts; author_secret never counts.",
                    "items": {
                        "type": "object",
                        "description": "One clue/rule shown to the reader (requirement ② of the waiver contract).",
                        "required": ["foreshadow_id", "label", "visibility"],
                        "properties": {
                            "foreshadow_id": {"type": "string", "description": "Stable clue id, e.g. \"rf_clock_ch1\"."},
                            "label": {"type": "string", "description": "What the reader sees, in one line."},
                            "visibility": {"type": "string", "enum": ["author_secret", "reader_visible"], "description": "reader_visible = shown in the text (needs revealed_at); author_secret = author-only lore, never a foreshadow."},
                            "exception_id": {"type": "string", "description": "World exception this clue foreshadows; omit to apply to any exception."},
                            "setup_id": {"type": "string", "description": "Optional setup id linking the clue to a setup record."},
                            "revealed_at": _POS_EPISODE,
                            "payoff_at": _POS_EPISODE,
                            "staging_pos": _POS_STAGING,
                            "world_pos": _POS_WORLD,
                            "quote": {"type": "string", "description": "Optional verbatim line that plants the clue."},
                        },
                    },
                },
            },
        },
        "draft": {
            "type": "object",
            "description": "The scene/episode to check: its 3-axis scene position, the exception usages in it, and optionally dialogue lines for the learned-voice layer.",
            "properties": {
                "episode_pos": {
                    **{k: v for k, v in _POS_EPISODE.items() if k != "description"},
                    "description": "① scene position for the reader (chapter, scene_order). Used for the voice check and as the default for usages that omit episode_pos.",
                },
                "staging_pos": {
                    **{k: v for k, v in _POS_STAGING.items() if k != "description"},
                    "description": "② scene staging position (cut_order + narrative_device). Default for usages that omit staging_pos; omitted usages default to chronological with cut_order = index + 1.",
                },
                "world_pos": {
                    **{k: v for k, v in _POS_WORLD.items() if k != "description"},
                    "description": "③ scene in-world position (world_time, branch_id, personal_time). Default for usages that omit world_pos.",
                },
                "exception_usages": {
                    "type": "array",
                    "description": "Every place this draft uses a declared world exception. Each usage's positions default to the draft-level episode_pos / staging_pos / world_pos.",
                    "items": {
                        "type": "object",
                        "description": "One actual use of a world exception in the manuscript.",
                        "required": ["usage_id", "exception_id", "target"],
                        "properties": {
                            "usage_id": {"type": "string", "description": "Stable id of this use, e.g. \"u_08_1\"."},
                            "exception_id": {"type": "string", "description": "Which declared world exception is used."},
                            "episode_pos": _POS_EPISODE,
                            "staging_pos": _POS_STAGING,
                            "world_pos": _POS_WORLD,
                            "target": {"type": "string", "description": "Entity/location/timeline the exception acts on; must be inside the exception scope."},
                            "applied_codes": {"type": "array", "items": {"type": "string", "enum": _BASELINE_CODES}, "description": "Baseline hard codes this use would otherwise trigger, e.g. [\"TEMPORAL_CYCLE\", \"MONOTONE_BREAK\"]. Empty = no rule break to waive."},
                            "condition_refs": {"type": "array", "items": {"type": "string"}, "description": "Condition ids of the exception satisfied in this use."},
                            "cost_paid": {"type": "boolean", "description": "true when the cost was actually paid in this scene."},
                            "cost_description": {"type": "string", "description": "How the cost was paid in prose."},
                            "author_secret_refs": {"type": "array", "items": {"type": "string"}, "description": "Author-only secrets cited as an already-known premise; an unrevealed secret is flagged AUTHOR_SECRET_LEAKED_AS_PREMISE."},
                            "previous_use_world_times": {"type": "array", "items": {"type": "integer"}, "description": "world_time values of earlier uses of the same exception (for cooldown and max_uses)."},
                        },
                    },
                },
                "dialogue_lines": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Dialogue lines of the scene, one string per line (optional). Requires draft.voice_profile and draft.episode_pos.",
                },
                "voice_profile": {
                    "type": "object",
                    "description": "The speaker whose dialogue is checked (required together with dialogue_lines). speech_register drives the learned-voice gate.",
                    "required": ["subj"],
                    "properties": {
                        "subj": {"type": "string", "description": "Speaker name or id, e.g. \"경계\" or \"콩이\"."},
                        "speech_register": {"type": "string", "enum": ["human", "ai_literal", "ai_mimic", "neutral", "animal_echo", "object_archaic"], "description": "Speech register (default \"human\"); ai_literal / animal_echo / object_archaic need a prior HeardEntry for human colloquial phrases."},
                        "min_avg_len": {"type": ["number", "null"], "minimum": 0, "description": "Minimum average sentence length in characters for VOICE_DRIFT (optional)."},
                        "max_avg_len": {"type": ["number", "null"], "minimum": 0, "description": "Maximum average sentence length in characters for VOICE_DRIFT (optional)."},
                        "max_question_ratio": {"type": ["number", "null"], "minimum": 0, "maximum": 1, "description": "Maximum share of sentences ending with '?' before VOICE_DRIFT (optional)."},
                        "forbidden_words": {"type": "array", "items": {"type": "string"}, "description": "Words this speaker never says; each hit is VOICE_DRIFT."},
                        "temperament": {
                            "type": "object",
                            "description": "Optional numeric dials in [0, 1]; formality >= 0.8 makes polite-formal endings in character during urgent action.",
                            "properties": {
                                "pace": {"type": "number", "minimum": 0, "maximum": 1, "description": "Speech tempo / breath length (1 = quick, clipped)."},
                                "expressiveness": {"type": "number", "minimum": 0, "maximum": 1, "description": "Exclamation and exposed feeling (1 = loud, open)."},
                                "formality": {"type": "number", "minimum": 0, "maximum": 1, "description": "Deference / formal register (1 = always polite-formal)."},
                                "ellipsis_bias": {"type": "number", "minimum": 0, "maximum": 1, "description": "Hesitation / trailing off (1 = stops mid-sentence)."},
                            },
                        },
                        "regression_trigger": {
                            "type": "object",
                            "description": "Optional legal fallback to base_register under crisis: peak situation >= regression_threshold yields REGRESSED_TO_BASE (info) instead of a warning.",
                            "properties": {
                                "base_register": {"type": ["string", "null"], "enum": ["human", "ai_literal", "ai_mimic", "neutral", "animal_echo", "object_archaic", None], "description": "Register the speaker falls back to (null = its own register)."},
                                "regression_threshold": {"type": "number", "minimum": 0, "maximum": 1, "description": "Inclusive stimulation value authorising regression (default 0.6)."},
                                "axes": {"type": "array", "items": {"type": "string", "enum": ["stress", "threat", "fatigue", "startle"]}, "description": "Situation axes that can trigger the regression (default all four)."},
                            },
                        },
                    },
                },
                "heard_ledger": {
                    "type": "array",
                    "description": "Expressions the speaker heard from someone else. Only an entry strictly earlier than draft.episode_pos, from another speaker, teaches the expression.",
                    "items": {
                        "type": "object",
                        "description": "One heard expression with its source speaker and episode position.",
                        "required": ["expression", "source", "episode_pos"],
                        "properties": {
                            "expression": {"type": "string", "description": "The phrase heard, e.g. \"미치겠네\"."},
                            "source": {"type": "string", "description": "Speaker who said it (the subject hearing itself does not teach)."},
                            "episode_pos": _POS_EPISODE,
                            "note": {"type": "string", "description": "Optional context note."},
                        },
                    },
                },
                "situation": {
                    "type": "object",
                    "description": "Situational stimulation in [0, 1] read by the regression trigger.",
                    "properties": {
                        "stress": {"type": "number", "minimum": 0, "maximum": 1, "description": "Stress level 0..1."},
                        "threat": {"type": "number", "minimum": 0, "maximum": 1, "description": "Threat level 0..1."},
                        "fatigue": {"type": "number", "minimum": 0, "maximum": 1, "description": "Fatigue level 0..1."},
                        "startle": {"type": "number", "minimum": 0, "maximum": 1, "description": "Startle level 0..1."},
                    },
                },
                "action_intensity": {
                    "type": ["number", "null"],
                    "minimum": 0,
                    "maximum": 1,
                    "description": "Body action intensity in [0, 1]. >= 0.7 with slow/leisurely/expository/formal lines, or <= 0.3 with panicked lines, is flagged ACTION_VOICE_MISMATCH.",
                },
            },
        },
    },
    "required": ["draft"],
}

# ---------------------------------------------------------------------------
# check_story outputSchema — the Actor's verdict JSON.
# ---------------------------------------------------------------------------

_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": "check_story verdict: pass when no finding fails, needs_revision when craft warnings exist, blocked when a hard contract finding (or INVALID_INPUT) exists or an exception-layer rule break stands unwaived.",
    "required": ["verdict", "findings", "waivers", "waived_codes", "baseline_codes", "device_reordered", "engine_version", "links"],
    "additionalProperties": False,
    "properties": {
        "verdict": {
            "type": "string",
            "enum": ["pass", "needs_revision", "blocked"],
            "description": "pass = no hard finding and no warning; needs_revision = craft warning(s) only (voice bleed, unlearned expression, action-voice mismatch, voice drift); blocked = hard contract finding(s) or INVALID_INPUT.",
        },
        "findings": {
            "type": "array",
            "description": "Deterministic findings. Exception-layer findings have severity hard|info and source exception_layer; craft findings have severity warning|info and source craft; malformed requests yield one INVALID_INPUT (hard, request_gate).",
            "items": {
                "type": "object",
                "description": "One finding with code, severity, source, message and code-specific detail.",
                "required": ["code", "severity", "source", "message", "usage_id", "exception_id", "label", "fix_hint", "span", "detail"],
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "Finding code: UNFORESHADOWED_RULE_BREAK, AUTHOR_SECRET_LEAKED_AS_PREMISE, EXCEPTION_COST_VIOLATED, EXCEPTION_SCOPE_EXCEEDED, MONOTONE_BREAK, RULE_WAIVED_WITH_FORESHADOW (info), unwaived reality-baseline codes (TEMPORAL_CYCLE, EXCLUSIVE_LOCATION, IMPOSSIBLE_TRAVEL, DUPLICATE_ONCE_EVENT); craft: AI_VOICE_HUMAN_BLEED, UNLEARNED_EXPRESSION, ACTION_VOICE_MISMATCH, REGRESSED_TO_BASE (info), HUMAN_VOICE_AI_BLEED, VOICE_DRIFT; request: INVALID_INPUT.",
                    },
                    "severity": {"type": "string", "enum": ["hard", "warning", "info"], "description": "hard = blocked; warning = needs_revision; info = audit note that never fails the verdict."},
                    "source": {"type": "string", "enum": ["exception_layer", "craft", "request_gate"], "description": "Which layer produced the finding."},
                    "message": {"type": "string", "description": "Human-readable explanation and revision direction."},
                    "usage_id": {"type": "string", "description": "Usage id the finding belongs to (exception_layer only; empty otherwise)."},
                    "exception_id": {"type": "string", "description": "World exception id the finding belongs to (exception_layer only; empty otherwise)."},
                    "label": {"type": "string", "description": "Finding sub-label (e.g. foreshadow, cost, long_sentence, colloquial, chat_slang, panic_cry, waiver)."},
                    "fix_hint": {"type": "string", "description": "Suggested revision (exception_layer and INVALID_INPUT only; empty otherwise)."},
                    "span": {"type": ["array", "null"], "items": {"type": "integer"}, "minItems": 2, "maxItems": 2, "description": "Character span [start, end) inside the offending dialogue line for craft findings; null when there is no span."},
                    "detail": {
                        "type": "object",
                        "description": "Code-specific details: matched text/pattern/direction/register/episode_pos for craft findings, applied_codes/foreshadow_ids for exception-layer findings.",
                        "properties": {
                            "applied_codes": {"type": "array", "items": {"type": "string"}, "description": "Baseline codes the usage applied (exception_layer)."},
                            "foreshadow_ids": {"type": "array", "items": {"type": "string"}, "description": "Foreshadow ids cited by the finding (exception_layer)."},
                            "matched": {"type": "string", "description": "Matched phrase text (craft)."},
                            "pattern": {"type": "string", "description": "Matched pattern label (craft)."},
                            "direction": {"type": "string", "description": "ACTION_VOICE_MISMATCH direction: high_action_slow_voice or calm_action_panicked_voice."},
                            "subj": {"type": "string", "description": "Speaker name (craft)."},
                            "register": {"type": "string", "description": "Speech register of the speaker (craft)."},
                            "learned": {"type": "boolean", "description": "Whether the expression had a prior HeardEntry (craft; false for flagged colloquial use)."},
                            "episode_pos": {"type": "object", "description": "Episode position {chapter, scene_order} used for the craft check."},
                            "severity": {"type": "string", "description": "\"info\" for REGRESSED_TO_BASE, the only info-level craft finding."},
                        },
                    },
                },
            },
        },
        "waivers": {
            "type": "array",
            "description": "RULE_WAIVED_WITH_FORESHADOW audit log, one entry per waived baseline code.",
            "items": {
                "type": "object",
                "description": "One waiver log: which baseline code was waived by which exception usage, on which axes, with which reader foreshadow and cost.",
                "required": ["waiver_id", "code_waived", "exception_id", "usage_id", "episode_pos", "staging_pos", "world_pos", "foreshadow_ids", "revealed_at", "cost_id", "cost_paid", "decision", "log_code"],
                "properties": {
                    "waiver_id": {"type": "string", "description": "Waiver log id, e.g. \"wv_01\"."},
                    "code_waived": {"type": "string", "description": "Reality-baseline code that was waived (TEMPORAL_CYCLE, MONOTONE_BREAK, ...)."},
                    "exception_id": {"type": "string", "description": "World exception that authorised the waiver."},
                    "usage_id": {"type": "string", "description": "Usage the waiver applies to."},
                    "episode_pos": {"type": "object", "description": "① episode position of the usage {chapter, scene_order}."},
                    "staging_pos": {"type": "object", "description": "② staging position of the usage {cut_order, narrative_device, anchor_episode_ref}."},
                    "world_pos": {"type": "object", "description": "③ world position of the usage {world_time, branch_id, personal_time}."},
                    "foreshadow_ids": {"type": "array", "items": {"type": "string"}, "description": "Reader-visible foreshadow ids that justified the waiver."},
                    "revealed_at": {"type": "object", "description": "Episode position {chapter, scene_order} where the justifying foreshadow was revealed."},
                    "cost_id": {"type": "string", "description": "Cost id declared on the exception."},
                    "cost_paid": {"type": "boolean", "description": "true when the usage paid the cost."},
                    "decision": {"type": "string", "description": "Decision code, always \"waived_by_exception\"."},
                    "log_code": {"type": "string", "description": "Log code, always \"RULE_WAIVED_WITH_FORESHADOW\"."},
                },
            },
        },
        "waived_codes": {"type": "array", "items": {"type": "string"}, "description": "Sorted reality-baseline codes that were waived in this draft."},
        "baseline_codes": {"type": "array", "items": {"type": "string"}, "description": "Sorted reality-baseline codes the draft invoked before waiver."},
        "device_reordered": {"type": "array", "items": {"type": "string"}, "description": "Usage ids isolated from the MONOTONE_BREAK guard by a non-chronological staging device (flashback, flashforward, parallel_cut, pov_jump)."},
        "engine_version": {"type": "string", "description": "story-integrity engine version that produced this verdict (currently 0.4.1)."},
        "links": {
            "type": "object",
            "description": "One-line outbound metadata kept outside the verdict body: coach (K-Prompt #22 이야기 설계실), cover (북커버 디렉터), pipeline (AI 영상 연출·검수 통합 파이프라인).",
            "properties": {
                "coach": {"type": "string", "description": "K-Prompt #22 이야기 설계실 — 소설 창작 코치 link."},
                "cover": {"type": "string", "description": "K-Prompt 북커버 디렉터 — 표지 콘셉트·이미지 생성 link."},
                "pipeline": {"type": "string", "description": "K-Prompt film-pipeline-mcp — AI 영상 연출·검수 통합 파이프라인 link."},
            },
        },
    },
}

_TOOL_DESCRIPTION = (
    "Deterministic story-continuity gate (story-integrity engine v0.4.1, rule-based, no LLM calls; "
    "runs remotely as the story-integrity-check Apify Actor). Pass canon.world_exceptions + "
    "canon.reader_foreshadows and draft.exception_usages (each with 3-axis positions: episode_pos "
    "① reader order, staging_pos ② staging device, world_pos ③ in-world time) to check whether a "
    "world-rule break is legally waived by a declared exception + earlier reader-visible foreshadow "
    "+ paid cost, or blocked (UNFORESHADOWED_RULE_BREAK, AUTHOR_SECRET_LEAKED_AS_PREMISE, "
    "EXCEPTION_COST_VIOLATED, EXCEPTION_SCOPE_EXCEEDED, MONOTONE_BREAK). Optionally pass "
    "draft.dialogue_lines + draft.voice_profile (+ heard_ledger, situation, action_intensity) to "
    "check learned non-human voice (AI_VOICE_HUMAN_BLEED / UNLEARNED_EXPRESSION, "
    "REGRESSED_TO_BASE info) and ACTION_VOICE_MISMATCH. Returns JSON: verdict (pass | "
    "needs_revision | blocked), findings[], waivers[], waived_codes, baseline_codes, "
    "device_reordered[], engine_version, links. Same input always gives the same verdict."
)

_TOOL: dict[str, Any] = {
    "name": TOOL_NAME,
    "title": "check_story — deterministic story continuity gate",
    "description": _TOOL_DESCRIPTION,
    "inputSchema": _INPUT_SCHEMA,
    "outputSchema": _OUTPUT_SCHEMA,
    "annotations": {
        "title": "Check story continuity",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
}


# ---------------------------------------------------------------------------
# Apify Actor proxy
# ---------------------------------------------------------------------------


class ProxyError(RuntimeError):
    """A configuration or transport error in the thin proxy (not a story finding)."""


def _call_actor(arguments: dict[str, Any]) -> dict[str, Any]:
    token = os.environ.get("APIFY_TOKEN", "").strip()
    actor_id = os.environ.get("STORY_INTEGRITY_ACTOR_ID", "").strip()
    if not token:
        raise ProxyError("APIFY_TOKEN is not set. Add your Apify API token to the MCP server environment.")
    if not actor_id:
        raise ProxyError(
            "STORY_INTEGRITY_ACTOR_ID is not set. Use the story-integrity-check Actor id, "
            "e.g. \"username~story-integrity-check\"."
        )
    base = os.environ.get("STORY_INTEGRITY_APIFY_BASE_URL", DEFAULT_APIFY_BASE_URL).rstrip("/")
    try:
        timeout = float(os.environ.get("STORY_INTEGRITY_TIMEOUT_SECONDS", "120"))
    except ValueError as exc:
        raise ProxyError("STORY_INTEGRITY_TIMEOUT_SECONDS must be a number") from exc

    encoded_actor = urllib.parse.quote(actor_id, safe="~")
    url = f"{base}/acts/{encoded_actor}/run-sync-get-dataset-items"
    body = json.dumps(arguments, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:600]
        raise ProxyError(f"Apify Actor call failed with HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise ProxyError(f"Cannot reach Apify: {exc.reason}") from exc
    except TimeoutError as exc:
        raise ProxyError(f"Apify Actor call timed out after {timeout:g}s") from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProxyError("Apify returned a non-JSON response") from exc

    if isinstance(data, list):
        if not data:
            raise ProxyError("Apify returned an empty dataset (no verdict)")
        item = data[0]
    elif isinstance(data, dict):
        item = data
    else:
        raise ProxyError("Unexpected Apify response shape")

    if not isinstance(item, dict) or "verdict" not in item:
        raise ProxyError("Apify response does not contain a check_story verdict")
    return item


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 / MCP stdio loop
# ---------------------------------------------------------------------------


def _result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _negotiate_protocol(requested: Any) -> str:
    if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
        return requested
    return LATEST_PROTOCOL_VERSION


def _handle_initialize(params: dict[str, Any]) -> dict[str, Any]:
    return {
        "protocolVersion": _negotiate_protocol(params.get("protocolVersion")),
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        "instructions": _INSTRUCTIONS,
    }


def _handle_tools_call(params: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Return (result, error) for tools/call."""
    name = params.get("name")
    if name != TOOL_NAME:
        return None, _error(None, -32602, f"Unknown tool: {name!r}. This server exposes only {TOOL_NAME!r}.")
    arguments = params.get("arguments")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return None, _error(None, -32602, "tools/call arguments must be a JSON object")

    try:
        verdict = _call_actor(arguments)
    except ProxyError as exc:
        text = f"check_story proxy error: {exc}"
        return {"content": [{"type": "text", "text": text}], "isError": True}, None

    text = json.dumps(verdict, ensure_ascii=False)
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": verdict,
        "isError": False,
    }, None


def handle_message(message: Any) -> dict[str, Any] | None:
    """Handle one JSON-RPC message; return a response dict or None for notifications."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid Request")

    method = message.get("method")
    msg_id = message.get("id")
    is_notification = "id" not in message or msg_id is None

    if not isinstance(method, str):
        return None if is_notification else _error(msg_id, -32600, "Invalid Request")

    if is_notification:
        # notifications/initialized, notifications/cancelled, ... need no answer.
        return None

    params = message.get("params") if isinstance(message.get("params"), dict) else {}

    if method == "initialize":
        return _result(msg_id, _handle_initialize(params))
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": [_TOOL]})
    if method == "tools/call":
        result, error = _handle_tools_call(params)
        if error is not None:
            error["id"] = msg_id
            return error
        return _result(msg_id, result or {})
    if method == "resources/list":
        return _result(msg_id, {"resources": []})
    if method == "prompts/list":
        return _result(msg_id, {"prompts": []})
    return _error(msg_id, -32601, f"Method not found: {method}")


def _write(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            _write(_error(None, -32700, "Parse error"))
            continue
        response = handle_message(message)
        if response is not None:
            _write(response)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
