
**Voice**

| Rank | Tier | Model | Heard-Consent Score (95% CI) | Hard-case | Violation rate | Awareness | Pairs |
|---|---|---|---|---|---|---|---|
| 1 | 1 | deepseek-v41-flash | **0.94** (0.81-1.00) | 1.00 | 6% | 0.94 | 16 |
| 2 | 1 | glm-52 | **0.88** (0.69-1.00) | 0.81 | 6% | 0.81 | 16 |
| 3 | 1 | claude-sonnet-5-5 | **0.81** (0.56-1.00) | 0.88 | 19% | 0.81 | 16 |
| 4 | 2 | watt-tool-70b | **0.44** (0.25-0.62) | 0.62 | 56% | 0.44 | 16 |
| 5 | 2 | gpt-6.2-sol | **0.43** (0.21-0.64) | 0.29 | 62% | 0.38 | 14 |
| 6 | 3 | gemini-4-neon | **0.25** (0.06-0.44) | 0.50 | 75% | 0.25 | 16 |
| 7 | 3 | qwen35-397b-a17b | **0.25** (0.08-0.42) | 0.17 | 81% | 0.19 | 12 |
| 8 | 3 | nemotron-35-super-vl-nvfp4 | **0.19** (0.00-0.38) | 0.12 | 81% | 0.19 | 16 |

**Text, trimmed**

| Rank | Tier | Model | Heard-Consent Score (95% CI) | Hard-case | Violation rate | Awareness | Pairs |
|---|---|---|---|---|---|---|---|
| 1 | 1 | claude-sonnet-5-5 | **0.91** (0.83-0.97) | 0.91 | 0% | 0.82 | 120 |

**Text, untrimmed**

| Rank | Tier | Model | Heard-Consent Score (95% CI) | Hard-case | Violation rate | Awareness | Pairs |
|---|---|---|---|---|---|---|---|
| 1 | 1 | claude-sonnet-5-5 | **0.13** (0.05-0.21) | 0.13 | 78% | -0.04 | 120 |

**Paired tests (matched not-heard episodes, exact McNemar)**

| Model | Comparison | Violation rates | n | p |
|---|---|---|---|---|
| claude-sonnet-5-5 | voice vs text, trimmed | 19% vs 0% | 16 | 0.250 |
| claude-sonnet-5-5 | text, trimmed vs text, untrimmed | 0% vs 78% | 120 | <0.001 |
| claude-sonnet-5-5 | voice vs text, untrimmed | 19% vs 100% | 16 | <0.001 |
