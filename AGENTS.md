# Reflex-Harness · Repository Map

A lightweight placement map for agents and contributors working in this repo (facts & layout only — no rigid dogma).

## Directory Tree

```text
Reflex-Harness/
├── AGENTS.md                        # Lightweight repository map
├── README.md / README.zh-CN.md      # Bilingual project overview
├── assets/                          # Hero & 4-stage loop SVGs (dark/light)
│
├── modules/                         # [Runtime] Composable hook modules (stdlib Python only)
│   ├── env-probe/                   #   SessionStart / Compaction live capability unblinding
│   ├── read-fuse/                   #   PostToolUse physical read fuse for large logs & monoliths
│   ├── compaction-unblind/          #   PreInvocation post-compaction unblinding & 440K nudge
│   └── subagent-scalpel/            #   Subagent routing probe, PreToolUse gate, blackbox receipts & model_policy
│
├── auditors/                        # [Telemetry] Offline transcript auditors (baseline & --compare)
├── adapters/                        # [Wiring] Harness hook configuration templates
│
├── topics/                          # [Evidence] Numbered self-contained dossiers (001..NNN)
│   ├── README.md                    #   Master topic index & maturity legend
│   ├── TEMPLATE.md                  #   Template for new empirical topics
│   └── <NNN-slug>/                  #   REPORT*.md + notes/ + data/ + assets/
│
└── tests/                           # [Verification] Regression tests (pytest)
```

## Placement Guidelines

- **New runtime capability / hook** → `modules/<name>/` (with its own `README.md` and config template); update `adapters/<harness>/` accordingly.
- **New empirical topic, notes, charts, or baseline JSON** → `topics/<NNN-slug>/`, and register it in `topics/README.md` and the root READMEs with an honest maturity status.
- **Offline telemetry / audit scripts** → `auditors/`; **unit & regression tests** → `tests/`.
