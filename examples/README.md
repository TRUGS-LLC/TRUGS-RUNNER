# Examples and pattern rails

- [Letter classification](letter-classification/) classifies a word one character at a time and catches a permitted but wrong worker choice in its final receipt check.
- [FAQ answer](faq-answer/) chooses an answer from a pinned FAQ graph, refusing an undeclared choice and checking a permitted answer for completion.
- [Development orchestration](development-orchestration/) composes seven independently runnable development roles into a fixture lifecycle that pauses for a person's decision.
- [Development ladder](development-ladder/) runs up to six code-and-review pairs, with feasibility after the first three rejections and a person after six.
- [Approve and record](../patterns/approve-and-record/) combines a custom node and library nodes so that a person's exact acceptance governs a recording effect and refusal withholds it.
- [Router](../patterns/router/) checks a deterministic program worker's proposed route against captured choices before invoking one of its declared tools.
- [Bounded tool loop](../patterns/bounded-tool-loop/) cycles between a deterministic program worker and a tool within a declared return bound, then reaches a person's choice.
- [Evaluator-optimizer](../patterns/evaluator-optimizer/) sends a model draft to a person, binds recorded feedback into the next draft, and reaches a summary and person pause at the discussion limit.
