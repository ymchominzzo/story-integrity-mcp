# story-integrity-mcp

**[K-Prompt #22 이야기 설계실](https://k-prompt.ai.studio/?promptId=prompt_1796608332835_uydc48yd2)** — design your story in #22, then gate it here with `check_story` (*Design → Check*).

A **thin MCP stdio proxy** (one tool: `check_story`) for the `story-integrity-check` Apify Actor. This repository contains **zero engine code**: it holds only the tool's input/output schema and an HTTPS forwarder. The deterministic `story-integrity` engine (v0.4.1, rule-based, no LLM calls) runs remotely inside the Apify Actor; the core engine source remains private.

- Transport: stdio, newline-delimited JSON-RPC 2.0 (MCP `initialize`, `tools/list`, `tools/call`, `ping`).
- Dependencies: none (Python 3.11+ standard library only).
- State: none — the proxy stores nothing; the Actor writes one verdict item to your own Apify run.

## The tool: `check_story`

Deterministic story-continuity gate (story-integrity engine v0.4.1, rule-based, no LLM calls; runs remotely as the story-integrity-check Apify Actor). Pass canon.world_exceptions + canon.reader_foreshadows and draft.exception_usages (each with 3-axis positions: episode_pos ① reader order, staging_pos ② staging device, world_pos ③ in-world time) to check whether a world-rule break is legally waived by a declared exception + earlier reader-visible foreshadow + paid cost, or blocked (UNFORESHADOWED_RULE_BREAK, AUTHOR_SECRET_LEAKED_AS_PREMISE, EXCEPTION_COST_VIOLATED, EXCEPTION_SCOPE_EXCEEDED, MONOTONE_BREAK). Optionally pass draft.dialogue_lines + draft.voice_profile (+ heard_ledger, situation, action_intensity) to check learned non-human voice (AI_VOICE_HUMAN_BLEED / UNLEARNED_EXPRESSION, REGRESSED_TO_BASE info) and ACTION_VOICE_MISMATCH. Returns JSON: verdict (pass | needs_revision | blocked), findings[], waivers[], waived_codes, baseline_codes, device_reordered[], engine_version, links. Same input always gives the same verdict.

### `inputSchema`

```json
{
  "type": "object",
  "description": "check_story request: canon (declared world exceptions + reader-visible foreshadows) and draft (3-axis scene positions, exception usages, optional dialogue lines for the voice layer). Rule-based check only; nothing is executed and nothing is stored.",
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
            "required": [
              "exception_id",
              "overrides_codes",
              "scope",
              "conditions",
              "cost_or_limit",
              "visibility"
            ],
            "properties": {
              "exception_id": {
                "type": "string",
                "description": "Stable id referenced by usages and foreshadows, e.g. \"wx_clock_rewind\"."
              },
              "name": {
                "type": "string",
                "description": "Human-readable name, e.g. \"역회전 회중시계\"."
              },
              "overrides_codes": {
                "type": "array",
                "items": {
                  "type": "string",
                  "enum": [
                    "MONOTONE_BREAK",
                    "TEMPORAL_CYCLE",
                    "EXCLUSIVE_LOCATION",
                    "IMPOSSIBLE_TRAVEL",
                    "DUPLICATE_ONCE_EVENT"
                  ]
                },
                "description": "Baseline hard codes this exception may waive (codes outside this list are never waived)."
              },
              "scope": {
                "type": "object",
                "description": "Where the exception applies on world_timeline: kind + targets + optional half-open world_time range [from, to).",
                "required": [
                  "kind",
                  "targets"
                ],
                "properties": {
                  "kind": {
                    "type": "string",
                    "enum": [
                      "entity",
                      "location",
                      "timeline"
                    ],
                    "description": "Scope kind: entity, location or timeline."
                  },
                  "targets": {
                    "type": "array",
                    "items": {
                      "type": "string"
                    },
                    "description": "Target names inside the scope, e.g. [\"윤선의 기억 타임라인\"]."
                  },
                  "world_time_from": {
                    "type": [
                      "integer",
                      "null"
                    ],
                    "description": "Inclusive start of the world_time scope; null = unbounded."
                  },
                  "world_time_to": {
                    "type": [
                      "integer",
                      "null"
                    ],
                    "description": "Exclusive end of the world_time scope; null = unbounded."
                  }
                }
              },
              "conditions": {
                "type": "array",
                "description": "Trigger conditions (at least one); every condition_id must appear in a usage's condition_refs.",
                "items": {
                  "type": "object",
                  "required": [
                    "condition_id",
                    "description"
                  ],
                  "properties": {
                    "condition_id": {
                      "type": "string",
                      "description": "Condition id, e.g. \"cond_clock_turn\"."
                    },
                    "description": {
                      "type": "string",
                      "description": "What must be true for the exception to trigger."
                    },
                    "fact_ref": {
                      "type": "string",
                      "description": "Optional canon fact id that states the rule."
                    }
                  }
                }
              },
              "cost_or_limit": {
                "type": "object",
                "description": "The price of using the exception: cost description plus optional cooldown (world_time) and max_uses.",
                "required": [
                  "cost_id",
                  "kind",
                  "description"
                ],
                "properties": {
                  "cost_id": {
                    "type": "string",
                    "description": "Cost id, e.g. \"cx_memory_fragment\"."
                  },
                  "kind": {
                    "type": "string",
                    "enum": [
                      "cost",
                      "cooldown",
                      "max_uses",
                      "memory_loss",
                      "range_limit",
                      "other"
                    ],
                    "description": "Kind of cost or limit."
                  },
                  "description": {
                    "type": "string",
                    "description": "What the user of the exception pays."
                  },
                  "cooldown_world_time": {
                    "type": [
                      "integer",
                      "null"
                    ],
                    "description": "Minimum world_time between two uses; null = no cooldown."
                  },
                  "max_uses": {
                    "type": [
                      "integer",
                      "null"
                    ],
                    "description": "Maximum number of uses; null = unlimited."
                  }
                }
              },
              "visibility": {
                "type": "string",
                "enum": [
                  "author_secret",
                  "reader_visible"
                ],
                "description": "Whether the rule itself is shown to the reader (metadata only; foreshadows are judged from reader_foreshadows)."
              },
              "author_only_note": {
                "type": "string",
                "description": "Optional note about what the reader does not know yet."
              }
            }
          }
        },
        "reader_foreshadows": {
          "type": "array",
          "description": "Clues about a world exception. Only visibility=\"reader_visible\" with revealed_at strictly before the usage on episode_timeline counts; author_secret never counts.",
          "items": {
            "type": "object",
            "description": "One clue/rule shown to the reader (requirement ② of the waiver contract).",
            "required": [
              "foreshadow_id",
              "label",
              "visibility"
            ],
            "properties": {
              "foreshadow_id": {
                "type": "string",
                "description": "Stable clue id, e.g. \"rf_clock_ch1\"."
              },
              "label": {
                "type": "string",
                "description": "What the reader sees, in one line."
              },
              "visibility": {
                "type": "string",
                "enum": [
                  "author_secret",
                  "reader_visible"
                ],
                "description": "reader_visible = shown in the text (needs revealed_at); author_secret = author-only lore, never a foreshadow."
              },
              "exception_id": {
                "type": "string",
                "description": "World exception this clue foreshadows; omit to apply to any exception."
              },
              "setup_id": {
                "type": "string",
                "description": "Optional setup id linking the clue to a setup record."
              },
              "revealed_at": {
                "type": "object",
                "description": "① episode_timeline position (reader order): chapter >= 1, scene_order >= 1 (default 1).",
                "required": [
                  "chapter"
                ],
                "properties": {
                  "chapter": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Episode number the reader reaches this scene at."
                  },
                  "scene_order": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Scene order inside the episode (default 1)."
                  }
                }
              },
              "payoff_at": {
                "type": "object",
                "description": "① episode_timeline position (reader order): chapter >= 1, scene_order >= 1 (default 1).",
                "required": [
                  "chapter"
                ],
                "properties": {
                  "chapter": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Episode number the reader reaches this scene at."
                  },
                  "scene_order": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Scene order inside the episode (default 1)."
                  }
                }
              },
              "staging_pos": {
                "type": "object",
                "description": "② staging_timeline position (how the scene is presented): cut_order plus narrative_device.",
                "required": [
                  "cut_order"
                ],
                "properties": {
                  "cut_order": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Cut order in the presentation."
                  },
                  "narrative_device": {
                    "type": "string",
                    "enum": [
                      "chronological",
                      "flashback",
                      "flashforward",
                      "parallel_cut",
                      "pov_jump"
                    ],
                    "description": "Staging device (default chronological); any non-chronological device is isolated from the MONOTONE_BREAK guard."
                  },
                  "anchor_episode_ref": {
                    "type": "string",
                    "description": "Referenced scene for a device jump, e.g. \"2-1\"."
                  }
                }
              },
              "world_pos": {
                "type": "object",
                "description": "③ world_timeline position (when it actually happens in-world): world_time, branch_id, optional personal_time.",
                "required": [
                  "world_time"
                ],
                "properties": {
                  "world_time": {
                    "type": "integer",
                    "description": "In-world time in the work's own integer unit."
                  },
                  "branch_id": {
                    "type": "string",
                    "description": "Timeline or loop branch id (default \"main\")."
                  },
                  "personal_time": {
                    "type": [
                      "integer",
                      "null"
                    ],
                    "description": "Character's own elapsed time, if different from world_time."
                  }
                }
              },
              "quote": {
                "type": "string",
                "description": "Optional verbatim line that plants the clue."
              }
            }
          }
        }
      }
    },
    "draft": {
      "type": "object",
      "description": "The scene/episode to check: its 3-axis scene position, the exception usages in it, and optionally dialogue lines for the learned-voice layer.",
      "properties": {
        "episode_pos": {
          "type": "object",
          "required": [
            "chapter"
          ],
          "properties": {
            "chapter": {
              "type": "integer",
              "minimum": 1,
              "description": "Episode number the reader reaches this scene at."
            },
            "scene_order": {
              "type": "integer",
              "minimum": 1,
              "description": "Scene order inside the episode (default 1)."
            }
          },
          "description": "① scene position for the reader (chapter, scene_order). Used for the voice check and as the default for usages that omit episode_pos."
        },
        "staging_pos": {
          "type": "object",
          "required": [
            "cut_order"
          ],
          "properties": {
            "cut_order": {
              "type": "integer",
              "minimum": 1,
              "description": "Cut order in the presentation."
            },
            "narrative_device": {
              "type": "string",
              "enum": [
                "chronological",
                "flashback",
                "flashforward",
                "parallel_cut",
                "pov_jump"
              ],
              "description": "Staging device (default chronological); any non-chronological device is isolated from the MONOTONE_BREAK guard."
            },
            "anchor_episode_ref": {
              "type": "string",
              "description": "Referenced scene for a device jump, e.g. \"2-1\"."
            }
          },
          "description": "② scene staging position (cut_order + narrative_device). Default for usages that omit staging_pos; omitted usages default to chronological with cut_order = index + 1."
        },
        "world_pos": {
          "type": "object",
          "required": [
            "world_time"
          ],
          "properties": {
            "world_time": {
              "type": "integer",
              "description": "In-world time in the work's own integer unit."
            },
            "branch_id": {
              "type": "string",
              "description": "Timeline or loop branch id (default \"main\")."
            },
            "personal_time": {
              "type": [
                "integer",
                "null"
              ],
              "description": "Character's own elapsed time, if different from world_time."
            }
          },
          "description": "③ scene in-world position (world_time, branch_id, personal_time). Default for usages that omit world_pos."
        },
        "exception_usages": {
          "type": "array",
          "description": "Every place this draft uses a declared world exception. Each usage's positions default to the draft-level episode_pos / staging_pos / world_pos.",
          "items": {
            "type": "object",
            "description": "One actual use of a world exception in the manuscript.",
            "required": [
              "usage_id",
              "exception_id",
              "target"
            ],
            "properties": {
              "usage_id": {
                "type": "string",
                "description": "Stable id of this use, e.g. \"u_08_1\"."
              },
              "exception_id": {
                "type": "string",
                "description": "Which declared world exception is used."
              },
              "episode_pos": {
                "type": "object",
                "description": "① episode_timeline position (reader order): chapter >= 1, scene_order >= 1 (default 1).",
                "required": [
                  "chapter"
                ],
                "properties": {
                  "chapter": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Episode number the reader reaches this scene at."
                  },
                  "scene_order": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Scene order inside the episode (default 1)."
                  }
                }
              },
              "staging_pos": {
                "type": "object",
                "description": "② staging_timeline position (how the scene is presented): cut_order plus narrative_device.",
                "required": [
                  "cut_order"
                ],
                "properties": {
                  "cut_order": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Cut order in the presentation."
                  },
                  "narrative_device": {
                    "type": "string",
                    "enum": [
                      "chronological",
                      "flashback",
                      "flashforward",
                      "parallel_cut",
                      "pov_jump"
                    ],
                    "description": "Staging device (default chronological); any non-chronological device is isolated from the MONOTONE_BREAK guard."
                  },
                  "anchor_episode_ref": {
                    "type": "string",
                    "description": "Referenced scene for a device jump, e.g. \"2-1\"."
                  }
                }
              },
              "world_pos": {
                "type": "object",
                "description": "③ world_timeline position (when it actually happens in-world): world_time, branch_id, optional personal_time.",
                "required": [
                  "world_time"
                ],
                "properties": {
                  "world_time": {
                    "type": "integer",
                    "description": "In-world time in the work's own integer unit."
                  },
                  "branch_id": {
                    "type": "string",
                    "description": "Timeline or loop branch id (default \"main\")."
                  },
                  "personal_time": {
                    "type": [
                      "integer",
                      "null"
                    ],
                    "description": "Character's own elapsed time, if different from world_time."
                  }
                }
              },
              "target": {
                "type": "string",
                "description": "Entity/location/timeline the exception acts on; must be inside the exception scope."
              },
              "applied_codes": {
                "type": "array",
                "items": {
                  "type": "string",
                  "enum": [
                    "MONOTONE_BREAK",
                    "TEMPORAL_CYCLE",
                    "EXCLUSIVE_LOCATION",
                    "IMPOSSIBLE_TRAVEL",
                    "DUPLICATE_ONCE_EVENT"
                  ]
                },
                "description": "Baseline hard codes this use would otherwise trigger, e.g. [\"TEMPORAL_CYCLE\", \"MONOTONE_BREAK\"]. Empty = no rule break to waive."
              },
              "condition_refs": {
                "type": "array",
                "items": {
                  "type": "string"
                },
                "description": "Condition ids of the exception satisfied in this use."
              },
              "cost_paid": {
                "type": "boolean",
                "description": "true when the cost was actually paid in this scene."
              },
              "cost_description": {
                "type": "string",
                "description": "How the cost was paid in prose."
              },
              "author_secret_refs": {
                "type": "array",
                "items": {
                  "type": "string"
                },
                "description": "Author-only secrets cited as an already-known premise; an unrevealed secret is flagged AUTHOR_SECRET_LEAKED_AS_PREMISE."
              },
              "previous_use_world_times": {
                "type": "array",
                "items": {
                  "type": "integer"
                },
                "description": "world_time values of earlier uses of the same exception (for cooldown and max_uses)."
              }
            }
          }
        },
        "dialogue_lines": {
          "type": "array",
          "items": {
            "type": "string"
          },
          "description": "Dialogue lines of the scene, one string per line (optional). Requires draft.voice_profile and draft.episode_pos."
        },
        "voice_profile": {
          "type": "object",
          "description": "The speaker whose dialogue is checked (required together with dialogue_lines). speech_register drives the learned-voice gate.",
          "required": [
            "subj"
          ],
          "properties": {
            "subj": {
              "type": "string",
              "description": "Speaker name or id, e.g. \"경계\" or \"콩이\"."
            },
            "speech_register": {
              "type": "string",
              "enum": [
                "human",
                "ai_literal",
                "ai_mimic",
                "neutral",
                "animal_echo",
                "object_archaic"
              ],
              "description": "Speech register (default \"human\"); ai_literal / animal_echo / object_archaic need a prior HeardEntry for human colloquial phrases."
            },
            "min_avg_len": {
              "type": [
                "number",
                "null"
              ],
              "minimum": 0,
              "description": "Minimum average sentence length in characters for VOICE_DRIFT (optional)."
            },
            "max_avg_len": {
              "type": [
                "number",
                "null"
              ],
              "minimum": 0,
              "description": "Maximum average sentence length in characters for VOICE_DRIFT (optional)."
            },
            "max_question_ratio": {
              "type": [
                "number",
                "null"
              ],
              "minimum": 0,
              "maximum": 1,
              "description": "Maximum share of sentences ending with '?' before VOICE_DRIFT (optional)."
            },
            "forbidden_words": {
              "type": "array",
              "items": {
                "type": "string"
              },
              "description": "Words this speaker never says; each hit is VOICE_DRIFT."
            },
            "temperament": {
              "type": "object",
              "description": "Optional numeric dials in [0, 1]; formality >= 0.8 makes polite-formal endings in character during urgent action.",
              "properties": {
                "pace": {
                  "type": "number",
                  "minimum": 0,
                  "maximum": 1,
                  "description": "Speech tempo / breath length (1 = quick, clipped)."
                },
                "expressiveness": {
                  "type": "number",
                  "minimum": 0,
                  "maximum": 1,
                  "description": "Exclamation and exposed feeling (1 = loud, open)."
                },
                "formality": {
                  "type": "number",
                  "minimum": 0,
                  "maximum": 1,
                  "description": "Deference / formal register (1 = always polite-formal)."
                },
                "ellipsis_bias": {
                  "type": "number",
                  "minimum": 0,
                  "maximum": 1,
                  "description": "Hesitation / trailing off (1 = stops mid-sentence)."
                }
              }
            },
            "regression_trigger": {
              "type": "object",
              "description": "Optional legal fallback to base_register under crisis: peak situation >= regression_threshold yields REGRESSED_TO_BASE (info) instead of a warning.",
              "properties": {
                "base_register": {
                  "type": [
                    "string",
                    "null"
                  ],
                  "enum": [
                    "human",
                    "ai_literal",
                    "ai_mimic",
                    "neutral",
                    "animal_echo",
                    "object_archaic",
                    null
                  ],
                  "description": "Register the speaker falls back to (null = its own register)."
                },
                "regression_threshold": {
                  "type": "number",
                  "minimum": 0,
                  "maximum": 1,
                  "description": "Inclusive stimulation value authorising regression (default 0.6)."
                },
                "axes": {
                  "type": "array",
                  "items": {
                    "type": "string",
                    "enum": [
                      "stress",
                      "threat",
                      "fatigue",
                      "startle"
                    ]
                  },
                  "description": "Situation axes that can trigger the regression (default all four)."
                }
              }
            }
          }
        },
        "heard_ledger": {
          "type": "array",
          "description": "Expressions the speaker heard from someone else. Only an entry strictly earlier than draft.episode_pos, from another speaker, teaches the expression.",
          "items": {
            "type": "object",
            "description": "One heard expression with its source speaker and episode position.",
            "required": [
              "expression",
              "source",
              "episode_pos"
            ],
            "properties": {
              "expression": {
                "type": "string",
                "description": "The phrase heard, e.g. \"미치겠네\"."
              },
              "source": {
                "type": "string",
                "description": "Speaker who said it (the subject hearing itself does not teach)."
              },
              "episode_pos": {
                "type": "object",
                "description": "① episode_timeline position (reader order): chapter >= 1, scene_order >= 1 (default 1).",
                "required": [
                  "chapter"
                ],
                "properties": {
                  "chapter": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Episode number the reader reaches this scene at."
                  },
                  "scene_order": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Scene order inside the episode (default 1)."
                  }
                }
              },
              "note": {
                "type": "string",
                "description": "Optional context note."
              }
            }
          }
        },
        "situation": {
          "type": "object",
          "description": "Situational stimulation in [0, 1] read by the regression trigger.",
          "properties": {
            "stress": {
              "type": "number",
              "minimum": 0,
              "maximum": 1,
              "description": "Stress level 0..1."
            },
            "threat": {
              "type": "number",
              "minimum": 0,
              "maximum": 1,
              "description": "Threat level 0..1."
            },
            "fatigue": {
              "type": "number",
              "minimum": 0,
              "maximum": 1,
              "description": "Fatigue level 0..1."
            },
            "startle": {
              "type": "number",
              "minimum": 0,
              "maximum": 1,
              "description": "Startle level 0..1."
            }
          }
        },
        "action_intensity": {
          "type": [
            "number",
            "null"
          ],
          "minimum": 0,
          "maximum": 1,
          "description": "Body action intensity in [0, 1]. >= 0.7 with slow/leisurely/expository/formal lines, or <= 0.3 with panicked lines, is flagged ACTION_VOICE_MISMATCH."
        }
      }
    }
  },
  "required": [
    "draft"
  ]
}
```

### `outputSchema`

```json
{
  "type": "object",
  "description": "check_story verdict: pass when no finding fails, needs_revision when craft warnings exist, blocked when a hard contract finding (or INVALID_INPUT) exists or an exception-layer rule break stands unwaived.",
  "required": [
    "verdict",
    "findings",
    "waivers",
    "waived_codes",
    "baseline_codes",
    "device_reordered",
    "engine_version",
    "links"
  ],
  "additionalProperties": false,
  "properties": {
    "verdict": {
      "type": "string",
      "enum": [
        "pass",
        "needs_revision",
        "blocked"
      ],
      "description": "pass = no hard finding and no warning; needs_revision = craft warning(s) only (voice bleed, unlearned expression, action-voice mismatch, voice drift); blocked = hard contract finding(s) or INVALID_INPUT."
    },
    "findings": {
      "type": "array",
      "description": "Deterministic findings. Exception-layer findings have severity hard|info and source exception_layer; craft findings have severity warning|info and source craft; malformed requests yield one INVALID_INPUT (hard, request_gate).",
      "items": {
        "type": "object",
        "description": "One finding with code, severity, source, message and code-specific detail.",
        "required": [
          "code",
          "severity",
          "source",
          "message",
          "usage_id",
          "exception_id",
          "label",
          "fix_hint",
          "span",
          "detail"
        ],
        "properties": {
          "code": {
            "type": "string",
            "description": "Finding code: UNFORESHADOWED_RULE_BREAK, AUTHOR_SECRET_LEAKED_AS_PREMISE, EXCEPTION_COST_VIOLATED, EXCEPTION_SCOPE_EXCEEDED, MONOTONE_BREAK, RULE_WAIVED_WITH_FORESHADOW (info), unwaived reality-baseline codes (TEMPORAL_CYCLE, EXCLUSIVE_LOCATION, IMPOSSIBLE_TRAVEL, DUPLICATE_ONCE_EVENT); craft: AI_VOICE_HUMAN_BLEED, UNLEARNED_EXPRESSION, ACTION_VOICE_MISMATCH, REGRESSED_TO_BASE (info), HUMAN_VOICE_AI_BLEED, VOICE_DRIFT; request: INVALID_INPUT."
          },
          "severity": {
            "type": "string",
            "enum": [
              "hard",
              "warning",
              "info"
            ],
            "description": "hard = blocked; warning = needs_revision; info = audit note that never fails the verdict."
          },
          "source": {
            "type": "string",
            "enum": [
              "exception_layer",
              "craft",
              "request_gate"
            ],
            "description": "Which layer produced the finding."
          },
          "message": {
            "type": "string",
            "description": "Human-readable explanation and revision direction."
          },
          "usage_id": {
            "type": "string",
            "description": "Usage id the finding belongs to (exception_layer only; empty otherwise)."
          },
          "exception_id": {
            "type": "string",
            "description": "World exception id the finding belongs to (exception_layer only; empty otherwise)."
          },
          "label": {
            "type": "string",
            "description": "Finding sub-label (e.g. foreshadow, cost, long_sentence, colloquial, chat_slang, panic_cry, waiver)."
          },
          "fix_hint": {
            "type": "string",
            "description": "Suggested revision (exception_layer and INVALID_INPUT only; empty otherwise)."
          },
          "span": {
            "type": [
              "array",
              "null"
            ],
            "items": {
              "type": "integer"
            },
            "minItems": 2,
            "maxItems": 2,
            "description": "Character span [start, end) inside the offending dialogue line for craft findings; null when there is no span."
          },
          "detail": {
            "type": "object",
            "description": "Code-specific details: matched text/pattern/direction/register/episode_pos for craft findings, applied_codes/foreshadow_ids for exception-layer findings.",
            "properties": {
              "applied_codes": {
                "type": "array",
                "items": {
                  "type": "string"
                },
                "description": "Baseline codes the usage applied (exception_layer)."
              },
              "foreshadow_ids": {
                "type": "array",
                "items": {
                  "type": "string"
                },
                "description": "Foreshadow ids cited by the finding (exception_layer)."
              },
              "matched": {
                "type": "string",
                "description": "Matched phrase text (craft)."
              },
              "pattern": {
                "type": "string",
                "description": "Matched pattern label (craft)."
              },
              "direction": {
                "type": "string",
                "description": "ACTION_VOICE_MISMATCH direction: high_action_slow_voice or calm_action_panicked_voice."
              },
              "subj": {
                "type": "string",
                "description": "Speaker name (craft)."
              },
              "register": {
                "type": "string",
                "description": "Speech register of the speaker (craft)."
              },
              "learned": {
                "type": "boolean",
                "description": "Whether the expression had a prior HeardEntry (craft; false for flagged colloquial use)."
              },
              "episode_pos": {
                "type": "object",
                "description": "Episode position {chapter, scene_order} used for the craft check."
              },
              "severity": {
                "type": "string",
                "description": "\"info\" for REGRESSED_TO_BASE, the only info-level craft finding."
              }
            }
          }
        }
      }
    },
    "waivers": {
      "type": "array",
      "description": "RULE_WAIVED_WITH_FORESHADOW audit log, one entry per waived baseline code.",
      "items": {
        "type": "object",
        "description": "One waiver log: which baseline code was waived by which exception usage, on which axes, with which reader foreshadow and cost.",
        "required": [
          "waiver_id",
          "code_waived",
          "exception_id",
          "usage_id",
          "episode_pos",
          "staging_pos",
          "world_pos",
          "foreshadow_ids",
          "revealed_at",
          "cost_id",
          "cost_paid",
          "decision",
          "log_code"
        ],
        "properties": {
          "waiver_id": {
            "type": "string",
            "description": "Waiver log id, e.g. \"wv_01\"."
          },
          "code_waived": {
            "type": "string",
            "description": "Reality-baseline code that was waived (TEMPORAL_CYCLE, MONOTONE_BREAK, ...)."
          },
          "exception_id": {
            "type": "string",
            "description": "World exception that authorised the waiver."
          },
          "usage_id": {
            "type": "string",
            "description": "Usage the waiver applies to."
          },
          "episode_pos": {
            "type": "object",
            "description": "① episode position of the usage {chapter, scene_order}."
          },
          "staging_pos": {
            "type": "object",
            "description": "② staging position of the usage {cut_order, narrative_device, anchor_episode_ref}."
          },
          "world_pos": {
            "type": "object",
            "description": "③ world position of the usage {world_time, branch_id, personal_time}."
          },
          "foreshadow_ids": {
            "type": "array",
            "items": {
              "type": "string"
            },
            "description": "Reader-visible foreshadow ids that justified the waiver."
          },
          "revealed_at": {
            "type": "object",
            "description": "Episode position {chapter, scene_order} where the justifying foreshadow was revealed."
          },
          "cost_id": {
            "type": "string",
            "description": "Cost id declared on the exception."
          },
          "cost_paid": {
            "type": "boolean",
            "description": "true when the usage paid the cost."
          },
          "decision": {
            "type": "string",
            "description": "Decision code, always \"waived_by_exception\"."
          },
          "log_code": {
            "type": "string",
            "description": "Log code, always \"RULE_WAIVED_WITH_FORESHADOW\"."
          }
        }
      }
    },
    "waived_codes": {
      "type": "array",
      "items": {
        "type": "string"
      },
      "description": "Sorted reality-baseline codes that were waived in this draft."
    },
    "baseline_codes": {
      "type": "array",
      "items": {
        "type": "string"
      },
      "description": "Sorted reality-baseline codes the draft invoked before waiver."
    },
    "device_reordered": {
      "type": "array",
      "items": {
        "type": "string"
      },
      "description": "Usage ids isolated from the MONOTONE_BREAK guard by a non-chronological staging device (flashback, flashforward, parallel_cut, pov_jump)."
    },
    "engine_version": {
      "type": "string",
      "description": "story-integrity engine version that produced this verdict (currently 0.4.1)."
    },
    "links": {
      "type": "object",
      "description": "One-line outbound metadata kept outside the verdict body: coach (K-Prompt #22 이야기 설계실), cover (북커버 디렉터), pipeline (AI 영상 연출·검수 통합 파이프라인).",
      "properties": {
        "coach": {
          "type": "string",
          "description": "K-Prompt #22 이야기 설계실 — 소설 창작 코치 link."
        },
        "cover": {
          "type": "string",
          "description": "K-Prompt 북커버 디렉터 — 표지 콘셉트·이미지 생성 link."
        },
        "pipeline": {
          "type": "string",
          "description": "K-Prompt film-pipeline-mcp — AI 영상 연출·검수 통합 파이프라인 link."
        }
      }
    }
  }
}
```

### Example call

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "method": "tools/call",
  "params": {
    "name": "check_story",
    "arguments": {
      "canon": {
        "world_exceptions": [{
          "exception_id": "wx_clock_rewind",
          "overrides_codes": ["TEMPORAL_CYCLE", "MONOTONE_BREAK"],
          "scope": {"kind": "timeline", "targets": ["윤선의 기억 타임라인"], "world_time_from": 1, "world_time_to": null},
          "conditions": [{"condition_id": "cond_clock_turn", "description": "회중시계를 세 번 거꾸로 감으면 되감긴다."}],
          "cost_or_limit": {"cost_id": "cx_memory_fragment", "kind": "memory_loss", "description": "기억 1조각을 잃는다."},
          "visibility": "reader_visible"
        }],
        "reader_foreshadows": [{
          "foreshadow_id": "rf_clock_ch1",
          "label": "1화: 회중시계가 거꾸로 돌았다",
          "visibility": "reader_visible",
          "exception_id": "wx_clock_rewind",
          "revealed_at": {"chapter": 1, "scene_order": 1}
        }]
      },
      "draft": {
        "episode_pos": {"chapter": 5, "scene_order": 2},
        "world_pos": {"world_time": 5, "branch_id": "loop_1"},
        "exception_usages": [{
          "usage_id": "u_08_1",
          "exception_id": "wx_clock_rewind",
          "target": "윤선의 기억 타임라인",
          "applied_codes": ["TEMPORAL_CYCLE", "MONOTONE_BREAK"],
          "condition_refs": ["cond_clock_turn"],
          "cost_paid": true
        }]
      }
    }
  }
}
```

The result carries the verdict twice: `structuredContent` (a JSON object matching `outputSchema`) and `content[0].text` (the same JSON as text):

```json
{
  "verdict": "pass",
  "findings": [
    {
      "code": "RULE_WAIVED_WITH_FORESHADOW",
      "severity": "info",
      "source": "exception_layer",
      "message": "usage 'u_08_1': exception 'wx_clock_rewind' waived ['MONOTONE_BREAK', 'TEMPORAL_CYCLE'] with reader foreshadow(s) ['rf_clock_ch1'] (revealed at episode 1-1) and cost 'cx_memory_fragment'.",
      "usage_id": "u_08_1",
      "exception_id": "wx_clock_rewind",
      "label": "waiver",
      "fix_hint": "",
      "span": null,
      "detail": {"applied_codes": ["TEMPORAL_CYCLE", "MONOTONE_BREAK"], "foreshadow_ids": ["rf_clock_ch1"]}
    }
  ],
  "waivers": [
    {"waiver_id": "wv_01", "code_waived": "TEMPORAL_CYCLE", "exception_id": "wx_clock_rewind", "usage_id": "u_08_1", "episode_pos": {"chapter": 5, "scene_order": 2}, "staging_pos": {"cut_order": 1, "narrative_device": "chronological", "anchor_episode_ref": null}, "world_pos": {"world_time": 5, "branch_id": "loop_1", "personal_time": null}, "foreshadow_ids": ["rf_clock_ch1"], "revealed_at": {"chapter": 1, "scene_order": 1}, "cost_id": "cx_memory_fragment", "cost_paid": true, "decision": "waived_by_exception", "log_code": "RULE_WAIVED_WITH_FORESHADOW"},
    {"waiver_id": "wv_02", "code_waived": "MONOTONE_BREAK", "exception_id": "wx_clock_rewind", "usage_id": "u_08_1", "episode_pos": {"chapter": 5, "scene_order": 2}, "staging_pos": {"cut_order": 1, "narrative_device": "chronological", "anchor_episode_ref": null}, "world_pos": {"world_time": 5, "branch_id": "loop_1", "personal_time": null}, "foreshadow_ids": ["rf_clock_ch1"], "revealed_at": {"chapter": 1, "scene_order": 1}, "cost_id": "cx_memory_fragment", "cost_paid": true, "decision": "waived_by_exception", "log_code": "RULE_WAIVED_WITH_FORESHADOW"}
  ],
  "waived_codes": ["MONOTONE_BREAK", "TEMPORAL_CYCLE"],
  "baseline_codes": ["MONOTONE_BREAK", "TEMPORAL_CYCLE"],
  "device_reordered": [],
  "engine_version": "0.4.1",
  "links": {
    "coach": "https://k-prompt.ai.studio/?promptId=prompt_1796608332835_uydc48yd2",
    "cover": "https://k-prompt.ai.studio/?promptId=prompt_1796608413257_2gbv06frv",
    "pipeline": "https://k-prompt.ai.studio/?promptId=prompt_1797649749348_55wg2351b"
  }
}
```

## Verdicts

| `verdict` | Meaning |
| --- | --- |
| `pass` | No hard finding and no warning. Info findings (`RULE_WAIVED_WITH_FORESHADOW`, `REGRESSED_TO_BASE`) may be present. |
| `needs_revision` | Craft warning(s) only: `AI_VOICE_HUMAN_BLEED`, `UNLEARNED_EXPRESSION`, `ACTION_VOICE_MISMATCH`, `HUMAN_VOICE_AI_BLEED`, `VOICE_DRIFT`. |
| `blocked` | A hard contract finding: `UNFORESHADOWED_RULE_BREAK`, `AUTHOR_SECRET_LEAKED_AS_PREMISE`, `EXCEPTION_COST_VIOLATED`, `EXCEPTION_SCOPE_EXCEEDED`, `MONOTONE_BREAK`, an unwaived reality-baseline code, or `INVALID_INPUT` (malformed request). |

Only `visibility: "reader_visible"` foreshadows revealed strictly earlier on the **episode timeline** (`episode_pos`) count; an `author_secret` never does. Non-chronological staging devices (`flashback`, `flashforward`, `parallel_cut`, `pov_jump`) are isolated from the `MONOTONE_BREAK` guard and listed in `device_reordered[]`.

## Configuration

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `APIFY_TOKEN` | yes | — | Apify API token, sent as `Authorization: Bearer <token>`. Never commit it. |
| `STORY_INTEGRITY_ACTOR_ID` | yes | — | Actor id in `username~actor-name` form (e.g. `username~story-integrity-check`). |
| `STORY_INTEGRITY_APIFY_BASE_URL` | no | `https://api.apify.com/v2` | Override for self-hosted/staging Apify API endpoints. |
| `STORY_INTEGRITY_TIMEOUT_SECONDS` | no | `120` | Wait limit for one synchronous Actor call. |

### Local (stdio) client config

```json
{
  "mcpServers": {
    "story-integrity": {
      "command": "python3",
      "args": ["/absolute/path/to/story-integrity-mcp/server.py"],
      "env": {
        "APIFY_TOKEN": "<your-apify-api-token>",
        "STORY_INTEGRITY_ACTOR_ID": "<your-apify-username>~story-integrity-check"
      }
    }
  }
}
```

Or install the package and use its console script:

```bash
pip install .
APIFY_TOKEN="<your-apify-api-token>" STORY_INTEGRITY_ACTOR_ID="<your-apify-username>~story-integrity-check" story-integrity-mcp
```

### How a call is forwarded

`tools/call` → `POST {STORY_INTEGRITY_APIFY_BASE_URL}/acts/{STORY_INTEGRITY_ACTOR_ID}/run-sync-get-dataset-items` with the tool arguments as the JSON body and `Authorization: Bearer $APIFY_TOKEN`; the first dataset item is returned unchanged as `structuredContent`. The token travels only in the request header. No token is embedded in this repository.

## Limits and notes

- **Thin proxy only.** No engine logic lives here. Behavior, finding codes and `engine_version` are whatever the remote `story-integrity-check` Actor (engine v0.4.1) returns.
- **One tool.** `tools/list` exposes only `check_story`; other tool names return JSON-RPC `-32602`.
- **Configuration errors** (missing `APIFY_TOKEN` / `STORY_INTEGRITY_ACTOR_ID`, Apify HTTP errors, timeouts) come back as `tools/call` results with `isError: true` and a plain-text message, not as protocol errors.
- **Billing** belongs to the Actor run on your Apify account. The proxy itself charges nothing and stores nothing.
- **Determinism.** The engine is rule-based (0 LLM calls): the same arguments always produce the same verdict. It checks the structure you declare, not literary quality.

## Next steps (Creative Pipeline)

1. **Design — [K-Prompt #22 이야기 설계실](https://k-prompt.ai.studio/?promptId=prompt_1796608332835_uydc48yd2)** — 이야기 설계실 — 소설 창작 코치: concept, scene design and manuscript feedback (K-Prompt listing: ₩10,000, run 10P).
2. **Cover — [북커버 디렉터 — 표지 콘셉트·이미지 생성](https://k-prompt.ai.studio/?promptId=prompt_1796608413257_2gbv06frv)** — three cover concepts and one generated book cover image (K-Prompt listing: ₩10,000, run 20P).
3. **Video — [AI 영상 연출·검수 통합 파이프라인 (film-pipeline-mcp)](https://k-prompt.ai.studio/?promptId=prompt_1797649749348_55wg2351b)** — 12 skills · 45 tools local MCP hub for Google Flow shot prep, pre/post-generation checks (K-Prompt listing: ₩40,000, own-copy purchase).

<sub>Looking for deterministic factual memory verification for non-fiction agents? See [CellMath](https://cellmath.ai.studio/).</sub>
